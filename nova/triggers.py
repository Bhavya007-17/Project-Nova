"""The controller thread that runs Nova's state machine (SPEC §5).

Everything that can change Nova's state arrives on one queue and is handled in
order on the "nova-triggers" thread: trigger keys from the hook, speech events,
settings, tray toggles, results. So the pure machine (``nova.state``) and gate
(``nova.gate``) need no locks, and nothing here runs inside the hook callback.
Effects go out as bus events (StateChanged, PreloadHint, Gated, ...) and as calls
on the speech worker (end the utterance now, drop it, bridge pauses, stay attentive).

Detectors are sampled here, around utterances only: which other apps are
recording (once when speech starts) and the speaker meter (10x a second while
someone talks). Nothing runs while the room is quiet.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from .bus import Bus
from .config import Settings
from .events import (
    AlwaysListeningChanged,
    AnswerHeard,
    BrainProgress,
    ClausesSkipped,
    CommandFinished,
    ConfigChanged,
    MarksHidden,
    MarksHide,
    MarksShown,
    SteadyScroll,
    DictatedText,
    DictationChanged,
    FinalTranscript,
    Gated,
    IslandAction,
    PartialTranscript,
    PassthroughStopped,
    PinToggled,
    PowerChanged,
    PreloadHint,
    SessionCancelled,
    SleepRequested,
    SpeechEnded,
    SpeechStarted,
    StateChanged,
    TalkChanged,
    TalkEndRequested,
    TaskRunning,
    TaskSteered,
)
from .gate import Decision, Env, NoResolver, Resolver, WakeName, strip_wake
from .keys import Cancel, Gestures, TriggerEvent, TriggerKeys, parse_chord
from .log import TraceLog
from .state import (
    Answer,
    Cancelled,
    Command,
    Dictated,
    Dictation,
    Done,
    Dropped,
    DropUtterance,
    EndTalk,
    EndUtterance,
    Heard,
    Ignored,
    Machine,
    Outputs,
    PassthroughEnded,
    Power,
    Preload,
    Progress,
    Queued,
    Skipped,
    Sleep,
    Steered,
    SpeechEnd,
    SpeechStart,
    State,
    TalkEvent,
    Tick,
    Transition,
    WakeHeard,
    Warming,
    Woke,
    next_deadline,
    outputs,
    step,
)

_log = logging.getLogger(__name__)

SPEAKER_EVERY_S = 0.1  # speaker meter samples while someone talks
_KEEP_UTTERANCES = 8  # per-utterance detector notes kept for finals still on their way


class SpeechControl(Protocol):
    def end_now(self) -> None: ...
    def cancel(self) -> None: ...
    def set_held(self, held: bool) -> None: ...
    def set_attentive(self, on: bool) -> None: ...
    def set_dictating(self, on: bool) -> None: ...
    def set_talking(self, on: bool) -> None: ...
    def set_expecting(self, on: bool) -> None: ...
    def set_named(self, named: Callable[[str], bool]) -> None: ...


class Detector(Protocol):
    def recording_apps(self) -> list[str]: ...
    def refresh_speakers(self) -> None: ...
    def speaker_peak(self) -> float | None: ...
    def turn_down(self, to: float) -> int: ...
    def turn_back(self) -> int: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class _Resolver:
    resolver: Resolver


_STOP = object()
_SUBSCRIBED = (
    SpeechStarted, SpeechEnded, PartialTranscript, FinalTranscript, PowerChanged, ConfigChanged,
    AlwaysListeningChanged, CommandFinished, BrainProgress, IslandAction, SleepRequested, TalkEndRequested,
    MarksShown, MarksHidden, SteadyScroll, TaskRunning,
)
_STATES = {state.value: state for state in State}


def _audio_detector() -> Detector:
    from .detect import AudioDetector

    return AudioDetector()


class Triggers:
    def __init__(
        self,
        bus: Bus,
        speech: SpeechControl,
        settings: Settings,
        *,
        keys: TriggerKeys | None = None,
        detector: Callable[[], Detector] | None = _audio_detector,
        trace: TraceLog | None = None,
        clock: Callable[[], float] = time.perf_counter,
        running: Callable[[], Iterable[str]] | None = None,
        talks: bool = False,
    ) -> None:
        """``running``: the apps running now (a ~1 ms snapshot), taken here for each final and handed to the
        resolver, so the gate stays pure. ``talks``: the name and the key open talk sessions (off since fix F4b;
        on only for the talk tests)."""
        self._bus = bus
        self._speech = speech
        self._keys = keys
        self._make_detector = detector
        self._detector: Detector | None = None
        self._down: float | None = None  # other apps play at this share of their volume (a talk session listens)
        self._trace = trace
        self._clock = clock
        self._queue: queue.SimpleQueue[object] = queue.SimpleQueue()
        self._machine = Machine(talks=talks)
        self._gestures = Gestures()
        self._resolver: Resolver = NoResolver()  # until the app catalog is read
        self._running = running
        self._running_failed = False
        self._settings = settings
        self._always = settings.triggers.always_listening
        self._marks_up = False  # numbers / a grid are on screen (Esc hides them first)
        self._scrolling = False  # steady scrolling runs (a bare "stop" reaches it)
        self._expecting: bool | None = None  # last pushed to speech (fix F2); None = not yet
        self._task = ""  # a task runs in this mode: its steers reach it (gate.steers)
        self._wake = WakeName.of(settings.wake_name)
        self._apply_settings(settings, first=True)
        # Per-utterance detector notes (controller thread only).
        self._talking: int | None = None
        self._next_sample = 0.0
        self._peaks: dict[int, list[float]] = {}
        self._recording: dict[int, list[str]] = {}
        self._wake_seen: list[int] = []
        self._note: CommandFinished | None = None  # the last island note published from here
        self._unsubscribe = [
            bus.subscribe(kind, self._finished if kind is CommandFinished else self._queue.put) for kind in _SUBSCRIBED
        ]
        self._thread = threading.Thread(target=self._run, name="nova-triggers", daemon=True)

    # --- any thread ------------------------------------------------------------------------------

    def start(self) -> None:
        # Fix F2: speech decodes un-addressed chatter only until the name could have come; it checks the name itself
        # with the same rule as the gate, so a partial that shows it never waits for a trip through this thread.
        self._speech.set_named(self._named)
        self._push_expecting(outputs(self._machine))
        self._thread.start()

    def _named(self, text: str) -> bool:
        """Speech thread: does this partial start with the wake name (SPEC §5)?"""
        wake = self._wake
        return wake.enabled and strip_wake(text, wake) is not None

    def _push_expecting(self, after: Outputs) -> None:
        expecting = after.expecting or self._always or self._marks_up or self._scrolling
        if expecting != self._expecting:
            self._expecting = expecting
            self._speech.set_expecting(expecting)

    def close(self, timeout: float = 3.0) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._queue.put(_STOP)
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def key_event(self, event: TriggerEvent) -> None:
        """From inside the hook callback: hand over only."""
        self._queue.put(event)

    def set_resolver(self, resolver: Resolver) -> None:
        """The always-listening resolver: strict Tier 0 against the app catalog."""
        self._queue.put(_Resolver(resolver))

    @property
    def machine(self) -> Machine:
        return self._machine

    @property
    def known_names(self) -> int:
        return self._resolver.count

    # --- controller thread -----------------------------------------------------------------------

    def _run(self) -> None:
        if self._make_detector is not None:
            try:
                self._detector = self._make_detector()
                self._turn_back()  # left down by a crash or a killed Nova
            except Exception:  # noqa: BLE001 - Nova still works; the gate just can't see calls / speakers
                _log.exception("audio detectors unavailable: calls and playing speakers won't be noticed")
        try:
            while True:
                timeout = self._timeout()
                try:
                    item = self._queue.get(timeout=timeout)
                except queue.Empty:
                    item = None
                if item is _STOP:
                    return
                now = self._clock()
                try:
                    if item is not None:
                        self._handle(item, now)
                    self._feed(Tick(now), now)
                    self._sample(now)
                except Exception:  # noqa: BLE001 - one bad event must not stop the controller
                    _log.exception("trigger controller error on %r", item)
        finally:
            if self._detector is not None:
                self._turn_back()
                self._detector.close()

    def _timeout(self) -> float | None:
        now = self._clock()
        times = [t for t in (next_deadline(self._machine),) if t is not None]
        if self._talking is not None and self._detector is not None:
            times.append(self._next_sample)
        if not times:
            return None
        return max(0.0, min(times) - now)

    def _handle(self, item: object, now: float) -> None:
        if isinstance(item, TriggerEvent):
            if item.source == "answer":
                self._answer_key(item, now)
                return
            if item.source == "pin":
                if item.down:
                    self._bus.publish(PinToggled(now))
                return
            if item.source == "esc" and self._marks_up:
                if item.down:  # one Esc, one thing: the numbers go first, a second Esc cancels the session
                    self._bus.publish(MarksHide("esc"))
                return
            for gesture in self._gestures.feed(item):
                self._feed(gesture, now)
        elif isinstance(item, SpeechStarted):
            self._speech_started(item, now)
        elif isinstance(item, SpeechEnded):
            if self._talking == item.utterance:
                self._talking = None
            if item.reason == "cancel":
                self._forget(item.utterance)
            self._feed(SpeechEnd(item.utterance, item.reason, item.speech_end_at), now)
        elif isinstance(item, PartialTranscript):
            if self._wake.enabled and item.utterance not in self._wake_seen and strip_wake(item.text, self._wake) is not None:
                self._wake_seen = [*self._wake_seen[-_KEEP_UTTERANCES:], item.utterance]
                self._feed(WakeHeard(item.utterance, now), now)
        elif isinstance(item, FinalTranscript):
            self._feed(Heard(item.utterance, item.text, now, self._env(item.utterance)), now)
        elif isinstance(item, PowerChanged):
            self._feed(Power(item.on, now), now)
            self._configure_keys()
        elif isinstance(item, ConfigChanged):
            self._apply_settings(item.settings, first=False)
        elif isinstance(item, AlwaysListeningChanged):
            self._always = item.on
        elif isinstance(item, CommandFinished):
            self._feed(Done(item.ok, now, item.detail, item.hold), now)
        elif isinstance(item, BrainProgress):
            state = _STATES.get(item.state)
            if item.state == "warming":  # a signal, not a state: the command waits for the model to load
                self._feed(Warming(now), now)
            elif state is None:
                _log.warning("brain asked for an unknown state %r", item.state)
            else:
                self._feed(Progress(state, now, item.why, item.choices), now)
        elif isinstance(item, IslandAction):
            if item.what == "no" and outputs(self._machine).asking:
                self._feed(Cancel(now, "No"), now)  # the island's No = Esc; Yes / a choice is the brain's
            elif item.what == "stop-session":
                self._feed(Cancel(now, "stop button"), now)  # closes the talk like Esc
            elif item.what == "stop":
                self._feed(Cancel(now, "Stop"), now)  # guide mode's Stop: ends the guide like Esc
        elif isinstance(item, TalkEndRequested):
            self._feed(EndTalk(now, item.why), now)  # the brain ran "that's all"
        elif isinstance(item, _Resolver):
            self._resolver = item.resolver
        elif isinstance(item, SleepRequested):
            self._feed(Sleep(item.on, now), now)
        elif isinstance(item, (MarksShown, MarksHidden)):
            self._marks_up = isinstance(item, MarksShown)
            if self._keys is not None:
                self._keys.marks_up = self._marks_up
        elif isinstance(item, SteadyScroll):
            self._scrolling = item.on
        elif isinstance(item, TaskRunning):
            self._task = item.mode

    def _answer_key(self, event: TriggerEvent, now: float) -> None:
        """Enter / 1-4 from the hook while the island asks: the same as clicking it."""
        asking = outputs(self._machine).asking
        if event.key == "enter" and (asking == "confirm" or asking == "clarify" and len(self._machine.choices) == 1):
            self._bus.publish(IslandAction("yes", now, via="key"))  # a one-choice question ("Open Notepad?") too
        elif asking == "clarify" and event.key.isdigit():
            self._bus.publish(IslandAction("choice", now, index=int(event.key) - 1, via="key"))

    def _apply_settings(self, settings: Settings, first: bool) -> None:
        triggers = settings.triggers
        self._wake = WakeName.of(settings.wake_name, settings.wake_spellings, enabled=triggers.wake_name)
        if first or triggers.always_listening != self._settings.triggers.always_listening:
            self._always = triggers.always_listening  # a tray toggle stays until the file says otherwise
        self._settings = settings
        self._machine = replace(self._machine, idle_s=settings.session.idle_s)  # an open talk keeps its clock
        self._configure_keys()

    def _configure_keys(self) -> None:
        if self._keys is None:
            return
        triggers = self._settings.triggers
        on = self._machine.state is not State.OFF  # Off: the keys go back to Windows
        try:
            chord = parse_chord(self._settings.chord) if triggers.chord and on else None
        except ValueError:
            chord = None
        self._keys.configure(chord=chord, copilot=triggers.copilot_key and on)

    def _speech_started(self, event: SpeechStarted, now: float) -> None:
        utterance = event.utterance
        self._talking = utterance
        self._peaks[utterance] = []
        self._recording[utterance] = []
        detector = self._detector
        if detector is not None:
            detector.refresh_speakers()
            self._recording[utterance] = detector.recording_apps()
            self._next_sample = now
        for notes in (self._peaks, self._recording):
            while len(notes) > _KEEP_UTTERANCES:
                notes.pop(next(iter(notes)))
        self._feed(SpeechStart(utterance, event.at), now)
        m = self._machine
        # Inside a talk the model is kept warm for the whole session already (the brain preloads on TalkChanged).
        if m.state in (State.IDLE, State.DONE, State.ERROR) and m.session is None and m.talk is None:
            # A follow-up may need the LLM; always-listening only acts on what Tier 0 resolves, so "always" is a
            # hint the LLM ignores (room chatter must not keep a model loaded).
            if now < m.follow_up_until:
                self._bus.publish(PreloadHint("follow-up", now))
            elif self._always and not m.asleep:
                self._bus.publish(PreloadHint("always", now))

    def _sample(self, now: float) -> None:
        if self._talking is None or self._detector is None or now < self._next_sample:
            return
        peak = self._detector.speaker_peak()
        if peak is not None:
            self._peaks.setdefault(self._talking, []).append(peak)
        self._next_sample = now + SPEAKER_EVERY_S

    def _forget(self, utterance: int) -> None:
        self._peaks.pop(utterance, None)
        self._recording.pop(utterance, None)

    def _env(self, utterance: int) -> Env:
        from .detect import PEAK_THRESHOLD, speakers_playing

        peaks = self._peaks.pop(utterance, [])
        recording = sorted(set(self._recording.pop(utterance, [])))
        threshold = PEAK_THRESHOLD * (self._down or 1.0)  # turned down, a video still plays
        return Env(
            self._wake, self._always, self._seen(),
            mic_busy=", ".join(recording) or None, speakers=speakers_playing(peaks, threshold),
            numbers=self._marks_up, scrolling=self._scrolling, task=self._task,
        )

    def _seen(self) -> Resolver:
        """The resolver with a snapshot of the apps running now (when it can use one)."""
        seeing = getattr(self._resolver, "seeing", None)
        if self._running is None or seeing is None:
            return self._resolver
        try:
            running = frozenset(self._running())
        except Exception:  # noqa: BLE001 - the gate still works, just without knowing what is open
            if not self._running_failed:
                self._running_failed = True
                _log.warning("running apps unavailable: always-listening resolves without them", exc_info=True)
            running = frozenset()
        return seeing(running)

    def _feed(self, event: object, now: float) -> None:
        before = outputs(self._machine)
        result = step(self._machine, event)
        self._machine = result.machine
        for effect in result.effects:
            self._effect(effect, now)
        after = outputs(self._machine)
        if after.held != before.held:
            self._speech.set_held(after.held)
        if after.attentive != before.attentive:
            self._speech.set_attentive(after.attentive)
        if after.dictating != before.dictating:
            self._speech.set_dictating(after.dictating)
        if after.talking != before.talking:
            self._speech.set_talking(after.talking)
        if self._keys is not None and after.esc != before.esc:
            self._keys.esc_armed = after.esc
        if self._keys is not None and after.asking != before.asking:
            self._keys.asking = after.asking
        self._push_expecting(after)  # also after always-listening / numbers / scrolling changed (a Tick follows each)

    def _effect(self, effect: object, now: float) -> None:
        bus = self._bus
        if isinstance(effect, Transition):
            _log.info("state %s -> %s (%s)", effect.old.value, effect.new.value, effect.why)
            bus.publish(StateChanged(effect.old.value, effect.new.value, effect.why, effect.trigger, now))
        elif isinstance(effect, EndUtterance):
            self._speech.end_now()
        elif isinstance(effect, DropUtterance):
            self._speech.cancel()
        elif isinstance(effect, Preload):
            bus.publish(PreloadHint(effect.reason, now))
        elif isinstance(effect, (Command, Ignored, Woke)):
            self._gated(effect, now)
        elif isinstance(effect, Queued):  # logged now; the brain and the island hear of it when its turn comes
            self._trace_gate(effect.utterance, effect.decision, queued=True)
        elif isinstance(effect, Dropped):
            self._trace_gate(effect.utterance, effect.decision, accepted=False, via="dropped", why=effect.why)
            if effect.stale and not effect.decision.talk:  # a talk's skipped clauses go out as ClausesSkipped
                self._note = CommandFinished(False, f"Skipped “{_cut(effect.decision.text)}” — it waited too long")
                bus.publish(self._note)  # the island's result line (not a result of the running command)
        elif isinstance(effect, Answer):
            bus.publish(AnswerHeard(effect.utterance, effect.text, now))
        elif isinstance(effect, Dictated):
            bus.publish(DictatedText(effect.utterance, effect.text, now))
        elif isinstance(effect, Dictation):
            bus.publish(DictationChanged(effect.on, effect.why, now))
        elif isinstance(effect, Cancelled):
            bus.publish(SessionCancelled(effect.why, now))
        elif isinstance(effect, PassthroughEnded):
            bus.publish(PassthroughStopped(effect.why, now))
        elif isinstance(effect, TalkEvent):
            _log.info("talk session %s (%s)", effect.what, effect.why)
            if effect.what == "opened":
                self._turn_down()
            elif effect.what == "closed":
                self._turn_back()
            bus.publish(TalkChanged(effect.what, effect.why, effect.closes_at, now))
        elif isinstance(effect, Skipped):
            bus.publish(ClausesSkipped(effect.texts, effect.why, now))
        elif isinstance(effect, Steered):
            _log.info("task steered: %s", effect.what)
            bus.publish(TaskSteered(effect.what, now))

    def _turn_down(self) -> None:
        """His choice after the fix F4 demo, where a video drowned his "stop the video": other apps go down while a
        talk session listens."""
        to = self._settings.audio.duck_to
        if self._detector is None or self._down is not None or to >= 1:
            return
        began = time.perf_counter()
        try:
            turned = self._detector.turn_down(to)
        except Exception:  # noqa: BLE001 - the session still opens; the video just stays loud
            _log.exception("couldn't turn other apps down")
            return
        self._down = to if turned else None
        if turned:
            _log.info("other apps down to %.0f%% (%d sessions, %.0f ms)", to * 100, turned,
                      (time.perf_counter() - began) * 1000)

    def _turn_back(self) -> None:
        if self._detector is None:
            return
        began = time.perf_counter()
        self._down = None
        try:
            back = self._detector.turn_back()
        except Exception:  # noqa: BLE001 - data/ducked.json keeps them for the next start
            _log.exception("couldn't turn other apps back up")
            return
        if back:
            _log.info("other apps back up (%d sessions, %.0f ms)", back, (time.perf_counter() - began) * 1000)

    def _gated(self, effect: Command | Ignored | Woke, now: float) -> None:
        d = effect.decision
        waited = effect.waited if isinstance(effect, Command) else None
        if waited is None:  # a queued one was logged when accepted
            self._trace_gate(effect.utterance, d)
        self._bus.publish(Gated(effect.utterance, d.accepted, d.via, d.text, d.heard, d.why, d.safe_only, d.wake_only,
                                now, d.talk, d.request, d.clause, waited))

    def _trace_gate(self, utterance: int, d: Decision, **changes: object) -> None:
        if self._trace is not None:
            record = {"accepted": d.accepted, "via": d.via, "why": d.why, "safe_only": d.safe_only, "text": d.heard}
            if d.talk:
                record = {**record, "talk": True, "clause": d.clause, "request": d.request, "act_on": d.text}
            self._trace.write(kind="gate", utterance=utterance, **{**record, **changes})

    def _finished(self, event: CommandFinished) -> None:
        """From the bus: the brain's results go to the state machine; the controller's own island notes don't."""
        if event is not self._note:
            self._queue.put(event)


def _cut(text: str, limit: int = 32) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def running_now(catalogs: Any) -> Callable[[], frozenset[str]]:
    """The running-apps provider for ``Triggers`` (0.4-0.9 ms a call after the first): the catalog names of the
    open top-level windows. ``catalogs``: anything with ``current() -> Catalog``."""
    from .actions import native  # imported now, not on the first final
    from .actions.context import snapshot
    from .brain.router import running_apps

    def running() -> frozenset[str]:
        native.com_init()  # once per thread
        return running_apps(snapshot(catalogs.current()))

    return running


def stub_brain(bus: Bus) -> Callable[[], None]:
    """No actions (`nova listen --gate`): every accepted command "runs" at once, opening the follow-up window.
    The island shows ✓ + the command it would act on. The tray app runs the real brain (``nova.brain.brain``)."""

    def on_gated(event: Gated) -> None:
        if event.accepted and not event.wake_only:
            bus.publish(CommandFinished(True, event.text))

    return bus.subscribe(Gated, on_gated)
