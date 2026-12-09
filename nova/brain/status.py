"""One brain status (fix F1): ``ready | warming | offline(why)``, from checks cheap enough for a request's path.

The disk says whether llama-server can run: Ollama's ``lib/ollama/llama-server.exe``, its ``cuda_v13`` folder when
there is an NVIDIA GPU, and the model files in Ollama's store (``nova.brain.store``). Ollama's own API is asked
(``ollama_answers``, ≤ 0.25 s) only when the disk isn't enough and the runtime may fall back to it — and only from
the background check or the very first request, never on a request after that.

A status is published only when it changes; a Tier 1 request while offline ends at once with ``BRAIN_OFFLINE``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from ..config import Llm, Settings
from ..events import BRAIN_OFFLINE, BrainStatus
from ..governor import nvml_free_gb
from . import store
from .llama_server import EXE, lib_dir
from .llm import ollama_answers

_log = logging.getLogger(__name__)

FROM_DISK = "llama-server from disk"
BY_OLLAMA = "Ollama"
UPDATED = "Ollama's update changed its files"
NOT_INSTALLED = "Ollama isn't installed"
NO_FILES = "no model files: ollama pull {model}"
CPU_ONLY = "CPU only: {model} isn't pulled"  # fix F1b: one model is enough to be ready
NO_CPU_MODEL = "no CPU model: {model} isn't pulled"
OLLAMA_DOWN = "Ollama isn't running"


@dataclass(frozen=True)
class Found:
    """What one check found."""

    exe: bool  # Ollama's llama-server.exe
    cuda: bool  # its cuda_v13 folder
    gpu: bool  # NVML sees an NVIDIA GPU (and llm.device isn't cpu): llama-server needs cuda_v13
    installed: bool  # Ollama's own folder is there
    stored: tuple[str, ...]  # the configured models Ollama's store has
    wanted: tuple[str, ...]  # the models llm.device can use (GPU first)
    ollama: bool | None = None  # Ollama answered (None: not asked)


def assess(runtime: str, found: Found) -> BrainStatus:
    """``llm.runtime`` + what the checks found -> the status (without warming: ``Status`` adds that)."""
    if runtime == "ollama":
        return BrainStatus("offline", OLLAMA_DOWN) if found.ollama is False else BrainStatus("ready", BY_OLLAMA)
    files = found.exe and (found.cuda or not found.gpu)
    if files and found.stored:
        if len(found.wanted) == 2 and found.wanted[0] not in found.stored:
            return BrainStatus("ready", CPU_ONLY.format(model=found.wanted[0]))
        if len(found.wanted) == 2 and found.wanted[1] not in found.stored:
            return BrainStatus("ready", NO_CPU_MODEL.format(model=found.wanted[1]))
        return BrainStatus("ready", FROM_DISK)
    if runtime == "auto" and found.ollama:
        return BrainStatus("ready", BY_OLLAMA)
    if not files:
        return BrainStatus("offline", UPDATED if found.installed else NOT_INSTALLED)
    return BrainStatus("offline", NO_FILES.format(model=found.wanted[0] if found.wanted else "qwen3.5:4b"))


def on_disk(llm: Llm, *, lib: Path | None = None, root: Path | None = None,
            vram: Callable[[], float | None] = nvml_free_gb) -> Found:
    """The cheap checks: two stats, the store's manifests, NVML (~1-3 ms together; no network)."""
    lib = lib if lib is not None else lib_dir()
    models = {"cpu": (llm.cpu_model,), "gpu": (llm.gpu_model,)}.get(llm.device, (llm.gpu_model, llm.cpu_model))
    wanted = tuple(dict.fromkeys(models))
    stored = tuple(model for model in wanted if store.resolve(model, root=root) is not None)
    gpu = llm.device != "cpu" and vram() is not None
    return Found(exe=(lib / EXE).is_file(), cuda=(lib / "cuda_v13").is_dir(), gpu=gpu,
                 installed=lib.parent.parent.is_dir(), stored=stored, wanted=wanted)


class Status:
    """The brain's status over time. Thread-safe: checked by a background watch, by requests, by loads."""

    def __init__(self, disk: Callable[[], Found], runtime: Callable[[], str], ollama: Callable[[], bool],
                 publish: Callable[[BrainStatus], None] = lambda status: None) -> None:
        """``disk``: ``on_disk`` for the settings as they are now; ``ollama``: does Ollama answer (≤ 0.25 s);
        ``publish``: a changed status (the bus)."""
        self._disk = disk
        self._runtime = runtime
        self._ollama_up = ollama
        self._publish = publish
        self._lock = threading.RLock()
        self._ollama: bool | None = None  # Ollama's last answer (None: never asked)
        self._base: BrainStatus | None = None  # ready / offline, from the last check (None: none yet)
        self._loads = 0
        self._said: BrainStatus | None = None

    @property
    def said(self) -> BrainStatus | None:
        """The status last published (None before the first check): for a listener that subscribed late."""
        with self._lock:
            return self._said

    @property
    def now(self) -> BrainStatus:
        with self._lock:
            return self._shown()

    def _shown(self) -> BrainStatus:
        base = self._base or BrainStatus("ready")
        if self._loads and base.state != "offline":
            return BrainStatus("warming", base.why)
        return base

    def _changed(self) -> None:
        """Under the lock: publish the status if it differs from the last one published."""
        shown = self._shown()
        if shown != self._said:
            self._said = shown
            _log.info("%s", shown.line)
            self._publish(shown)

    def check(self, *, network: bool = True) -> BrainStatus:
        """Check again. ``network``: Ollama may be asked (when the disk isn't enough and the runtime falls back
        to it); False = its last answer stands."""
        found = self._disk()
        runtime = self._runtime()
        status = assess(runtime, replace(found, ollama=self._ollama))
        if network and (runtime == "ollama" or (runtime == "auto" and status.state == "offline")):
            self._ollama = self._ollama_up()
            status = assess(runtime, replace(found, ollama=self._ollama))
        with self._lock:
            self._base = status
            self._changed()
            return self._shown()

    def gate(self) -> str | None:
        """A Tier 1 request: ``BRAIN_OFFLINE`` when the brain can't run, else None. Ready: nothing is checked.
        Offline: the disk is checked again (he may have fixed it) but not Ollama — except on the first check ever."""
        with self._lock:
            base = self._base
        if base is None or base.state == "offline":
            base = self.check(network=self._ollama is None)
        return BRAIN_OFFLINE if base.state == "offline" else None

    @property
    def offline(self) -> bool:
        """The last check said offline (nothing is checked: for preloads, which must stay free)."""
        with self._lock:
            return self._base is not None and self._base.state == "offline"

    @contextmanager
    def loading(self) -> Iterator[None]:
        """A model loads meanwhile: warming until the last load ends."""
        with self._lock:
            self._loads += 1
            self._changed()
        try:
            yield
        finally:
            with self._lock:
                self._loads -= 1
                self._changed()

def for_settings(settings: Callable[[], Settings],
                 publish: Callable[[BrainStatus], None] = lambda status: None) -> Status:
    """The status for Nova's settings as they are at each check."""
    return Status(lambda: on_disk(settings().llm), lambda: settings().llm.runtime,
                  lambda: ollama_answers(settings().ollama.url), publish)
