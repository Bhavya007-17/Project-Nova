"""The Nova process: single instance, logs, settings watcher, bus, tray."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes

from . import __version__, paths
from .actions.catalog import CatalogStore
from .brain.brain import Brain
from .brain.tier0 import Tier0Resolver
from .bus import Bus
from .chrome.bridge import Bridge, BridgeInfo
from .config import settings_store
from .events import ConfigChanged, MicChanged, PowerChanged, SpeechReady
from .health import HealthMeter
from .hook import TriggerHook
from .keys import TriggerKeys
from .log import TraceLog, setup_app_log
from .mic_notice import MicNotice
from .session import LockWatcher
from .speech import standard_worker
from .triggers import Triggers, running_now
from .vocab import VocabFile

MUTEX_NAME = "Local\\Nova.VoiceLayer"
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183
_MB_ICONINFORMATION = 0x40

_log = logging.getLogger(__name__)

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def _claim_single_instance() -> int | None:
    """Named mutex: returns its handle, or None if another Nova already holds it."""
    handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        error = ctypes.get_last_error()
        if error == _ERROR_ACCESS_DENIED:  # held by a Nova started as administrator
            return None
        raise ctypes.WinError(error)
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None
    return handle


def _log_uncaught() -> None:
    # Under pythonw there is no console, so anything uncaught must land in logs/nova.log.
    sys.excepthook = lambda kind, error, tb: _log.critical("uncaught error", exc_info=(kind, error, tb))
    threading.excepthook = lambda args: _log.critical(
        "uncaught error in thread %s", args.thread.name if args.thread else "?",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def run() -> int:
    mutex = _claim_single_instance()
    if mutex is None:
        message = "Nova is already running (look for its tray icon)."
        if sys.stdout is None:  # pythonw / novaw: no console to print to
            ctypes.windll.user32.MessageBoxW(None, message, "Nova", _MB_ICONINFORMATION)
        else:
            print(message)
        return 0
    close_log = setup_app_log(paths.LOGS, console=sys.stderr is not None)
    _log_uncaught()
    _log.info("Nova %s starting (pid %d)", __version__, os.getpid())
    bus = Bus()
    store = settings_store(bus)
    store.load()
    stop_watching = store.watch()
    trace = TraceLog(paths.LOGS, transcripts=store.settings.logs.transcripts)
    # Ears (Stage 01): models load on the speech thread, so the tray shows up at once.
    vocab = VocabFile(paths.VOCAB)
    audio = store.settings.audio
    speech = standard_worker(bus, vocab=vocab, trace=trace, device=audio.device,
                             name_window_s=audio.name_window_s, short_s=audio.short_s)

    def on_config(event: ConfigChanged) -> None:
        speech.set_device(event.settings.audio.device)
        speech.set_hearing(event.settings.audio.name_window_s, event.settings.audio.short_s)
        trace.transcripts = event.settings.logs.transcripts

    mic_said: list[MicChanged | None] = [None]
    unsubscribe = [
        bus.subscribe(PowerChanged, lambda event: speech.set_enabled(event.on)),
        bus.subscribe(ConfigChanged, on_config),
        bus.subscribe(MicChanged, lambda e: _log.info("mic %s: %s (%s)", "open" if e.open else "closed", e.why, e.device)),
        bus.subscribe(MicChanged, lambda e: mic_said.__setitem__(0, e)),  # the tray subscribes later (fix F2)
        bus.subscribe(MicChanged, MicNotice(bus)),  # a missing mic is told beside the island, once (fix F2)
        bus.subscribe(SpeechReady, lambda e: _log.log(logging.INFO if e.ok else logging.ERROR, "speech: %s", e.detail)),
    ]
    # Hands + Tier 0 (Stage 04): the app catalog (cached list now, Start menu re-read every 10 min) feeds the gate's
    # always-listening resolver and the brain.
    catalogs = CatalogStore(paths.CATALOG_CACHE, paths.ALIASES)
    # Triggers (Stage 02): the state machine thread and the keyboard hook; it hands the resolver the running apps
    # for each final.
    keys = TriggerKeys()
    triggers = Triggers(bus, speech, store.settings, keys=keys, trace=trace, running=running_now(catalogs))
    hook = TriggerHook(keys, triggers.key_event)
    catalogs.subscribe(lambda catalog: triggers.set_resolver(Tier0Resolver(catalog)))
    catalogs.start()
    # Chrome (Stage 06): the extension's native host connects to this pipe; page clicks, tabs and Canvas go through it.
    notices: list[tuple[str, str]] = []
    bridge = Bridge(BridgeInfo.ensure(paths.CHROME_BRIDGE))
    if not bridge.start():
        notices.append(("Nova + Chrome", f"Page clicks and Canvas won't work: {bridge.error}"))
    # Local brain (Stage 05): Tier 1 behind Tier 0; the LLM warms on key down / wake name.
    brain = Brain(bus, catalogs, settings=lambda: store.settings, trace=trace, bridge=bridge,
                  terms=lambda: vocab.current().terms)
    brain.start()
    triggers.start()
    if not hook.start():
        notices.append(("Nova keys", f"The Copilot key and the chord won't work: {hook.error}. \"Nova ...\" still does."))
    lock = LockWatcher(speech.set_locked)
    lock.start()
    speech.start()
    # The health line (fix F2): CPU, memory, decodes, hook, mic and brain in nova.log once a minute.
    stats = hook.hook.stats
    health = HealthMeter(
        decodes=lambda: speech.decodes,
        hook=lambda: (stats.late, stats.reinstalls),
        mic=lambda: speech.source.name if speech.source.is_open else "closed",
        brain=lambda: getattr(brain.status.said, "line", ""),
    )
    health.start()
    try:
        from .tray import run_tray

        return run_tray(bus, store, tuple(notices), brain=lambda: brain.status.said, mic=lambda: mic_said[0])
    except Exception:
        _log.exception("Nova crashed")
        raise
    finally:
        for stop in unsubscribe:
            stop()
        health.close()
        hook.close()
        brain.close()
        bridge.close()
        catalogs.close()
        triggers.close()
        speech.close()
        lock.close()
        trace.close()
        stop_watching()
        _log.info("Nova stopped")
        close_log()
        _kernel32.CloseHandle(mutex)
