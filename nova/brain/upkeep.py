"""The brain's upkeep (fix F1): one background thread that wakes every 15 s.

- VRAM watch: Nova's GPU model loaded and idle while free VRAM fell under ``headroom_gb`` -> unloaded
  (``Governor.squeeze``).
- ``llm.keep_alive: plugged``: at start on AC the model loads in the background, without a word in the island.
  Unplugged, the loaded model gets 10 m again; plugged back in, it loads and stays (``nova.power``).
- The brain status is checked again every other beat (30 s): Ollama updated, a model pulled, the GPU gone.

Never on a request's path; a failed beat is logged and the next one runs.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Protocol

from ..power import PLUGGED, keep_alive_for

_log = logging.getLogger(__name__)

BEAT_S = 15.0
STATUS_EVERY = 2  # beats: the status check runs every 30 s


class _Status(Protocol):
    @property
    def offline(self) -> bool: ...
    def check(self) -> object: ...


class _Governor(Protocol):
    def squeeze(self) -> bool: ...


class _Tier1(Protocol):
    def keep_warm(self, *, only_if_resident: bool = False) -> None: ...


class Upkeep:
    def __init__(self, status: _Status, governor: _Governor, tier1: _Tier1, keep: Callable[[], str],
                 ac: Callable[[], bool | None]) -> None:
        """``keep``: ``llm.keep_alive`` as written. ``ac``: on AC power now (None = Windows doesn't know)."""
        self._status = status
        self._governor = governor
        self._tier1 = tier1
        self._keep = keep
        self._read_ac = ac
        self._ac: bool | None = None
        self._beats = 0

    def _plugged(self) -> bool:
        return self._keep() == PLUGGED

    def start(self) -> None:
        """Nova started: the status now; on AC with ``plugged``, the model loads quietly (no island line)."""
        self._status.check()
        self._ac = self._read_ac()
        if self._plugged() and self._ac and not self._status.offline:
            _log.info("on AC: loading the model to keep it warm")
            self._tier1.keep_warm()

    def beat(self) -> None:
        self._beats += 1
        if self._beats % STATUS_EVERY == 0:
            self._status.check()
        self._governor.squeeze()
        ac = self._read_ac()
        if ac == self._ac:
            return
        was, self._ac = self._ac, ac
        if not self._plugged():
            return
        _log.info("power: %s (keep_alive %s)", "AC" if ac else "battery", keep_alive_for(PLUGGED, ac))
        if ac:
            if not self._status.offline:
                self._tier1.keep_warm()  # load now, kept while plugged in
        elif was:
            self._tier1.keep_warm(only_if_resident=True)  # the loaded model unloads 10 m from now; never loads

    def run(self, stop: threading.Event, *, every: float = BEAT_S) -> None:
        """``start``, then a beat every ``every`` s until ``stop`` (a thread of its own)."""
        self._guarded(self.start)
        while not stop.wait(every):
            self._guarded(self.beat)

    @staticmethod
    def _guarded(step: Callable[[], None]) -> None:
        try:
            step()
        except Exception:  # noqa: BLE001 - upkeep must never take the brain down
            _log.exception("brain upkeep failed")
