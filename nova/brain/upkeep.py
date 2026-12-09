"""The brain's upkeep (fix F1): one background thread that wakes every 15 s.

- VRAM watch: Nova's GPU model loaded and idle while free VRAM fell under ``headroom_gb`` -> unloaded
  (``Governor.squeeze``). Plugged in and on AC (``keep_alive: plugged``) the model moves instead of going cold
  (fix F1b): right after the unload the CPU model loads in the background, its child below normal priority until
  ready; while the CPU model runs, two beats in a row with room on the GPU (``Governor.gpu_room``) bring the GPU model
  back. One child: the swap drops the old model as the new one starts. Never during a request, a talk session or a
  dictation; one move at a time. On battery the unload stays an unload.
- ``llm.keep_alive: plugged``: at start on AC the model loads in the background, without a word in the island.
  Unplugged, the loaded model gets 10 m again; plugged back in, it loads and stays (``nova.power``). On AC its
  keep-alive is renewed every 12 h, so a day without a command doesn't unload it (fix F1b); a renewal never loads.
- The brain status is checked again every other beat (30 s): Ollama updated, a model pulled, the GPU gone.

Never on a request's path; a failed beat is logged and the next one runs.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Protocol

from ..power import PLUGGED, keep_alive_for

_log = logging.getLogger(__name__)

BEAT_S = 15.0
STATUS_EVERY = 2  # beats: the status check runs every 30 s
RENEW_S = 12 * 3600.0  # on AC with plugged: half of the "24h" keep_alive (nova.power.ON_AC_KEEP)
ROOM_BEATS = 2  # beats in a row with room on the GPU before the GPU model comes back (30 s)


class _Status(Protocol):
    @property
    def offline(self) -> bool: ...
    def check(self) -> object: ...


class _Governor(Protocol):
    @property
    def current(self) -> object: ...
    def squeeze(self) -> bool: ...
    def gpu_room(self) -> bool: ...


class _Tier1(Protocol):
    def keep_warm(self, *, only_if_resident: bool = False) -> None: ...
    def warm(self) -> float: ...


def _in_background(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="nova-llm-move", daemon=True).start()


class Upkeep:
    def __init__(self, status: _Status, governor: _Governor, tier1: _Tier1, keep: Callable[[], str],
                 ac: Callable[[], bool | None], *, clock: Callable[[], float] = time.monotonic,
                 busy: Callable[[], bool] = lambda: False, quiet: Callable[[], None] = lambda: None,
                 background: Callable[[Callable[[], None]], None] = _in_background) -> None:
        """``keep``: ``llm.keep_alive`` as written. ``ac``: on AC power now (None = Windows doesn't know). ``busy``: a
        request, a talk session or a dictation is under way (no move). ``quiet``: the next CPU start runs below
        normal priority until ready (``LlamaServer.quiet_cpu_start``)."""
        self._status = status
        self._governor = governor
        self._tier1 = tier1
        self._keep = keep
        self._read_ac = ac
        self._ac: bool | None = None
        self._beats = 0
        self._clock = clock
        self._kept_at = clock()  # when the model was last loaded or renewed for AC
        self._busy = busy
        self._quiet = quiet
        self._background = background
        self._to_cpu = False  # the GPU model was unloaded for VRAM: load the CPU model once nothing runs
        self._room = 0  # beats in a row with room on the GPU while the CPU model runs
        self._moving = False  # a move is loading (one at a time)
        self._move_lock = threading.Lock()

    def _plugged(self) -> bool:
        return self._keep() == PLUGGED

    def start(self) -> None:
        """Nova started: the status now; on AC with ``plugged``, the model loads quietly (no island line)."""
        self._status.check()
        self._ac = self._read_ac()
        if self._plugged() and self._ac and not self._status.offline:
            _log.info("on AC: loading the model to keep it warm")
            self._tier1.keep_warm()
            self._kept_at = self._clock()

    def beat(self) -> None:
        self._beats += 1
        if self._beats % STATUS_EVERY == 0:
            self._status.check()
        if self._governor.squeeze():
            self._to_cpu = True
        ac = self._read_ac()
        if ac == self._ac:
            self._renew()
        else:
            self._power(ac)
        self._move()

    def _power(self, ac: bool | None) -> None:
        was, self._ac = self._ac, ac
        if not self._plugged():
            return
        _log.info("power: %s (keep_alive %s)", "AC" if ac else "battery", keep_alive_for(PLUGGED, ac))
        if ac:
            if not self._status.offline:
                self._tier1.keep_warm()  # load now, kept while plugged in
                self._kept_at = self._clock()
        elif was:
            self._tier1.keep_warm(only_if_resident=True)  # the loaded model unloads 10 m from now; never loads

    def _renew(self) -> None:
        """On AC with ``plugged``: every 12 h, the loaded model is told "24h" again (nothing loads for it)."""
        if not (self._plugged() and self._ac) or self._status.offline:
            return
        if self._clock() - self._kept_at >= RENEW_S:
            self._kept_at = self._clock()
            _log.info("on AC: renewing the model's keep-alive")
            self._tier1.keep_warm(only_if_resident=True)

    def _move(self) -> None:
        """The VRAM watch moves the model (see the module doc)."""
        if not (self._plugged() and self._ac) or self._status.offline:
            self._to_cpu, self._room = False, 0  # on battery the unload stays
            return
        with self._move_lock:
            if self._moving:
                return
        if self._busy():
            self._room = 0  # the 30 s start again after the request or session
            return
        if self._to_cpu:
            self._to_cpu = False
            if self._governor.current is None:  # (a request since chose and loaded a model itself)
                self._start("CPU", quiet=True)
            return
        self._room = self._room + 1 if self._governor.gpu_room() else 0
        if self._room >= ROOM_BEATS:
            self._room = 0
            self._start("GPU", quiet=False)

    def _start(self, to: str, *, quiet: bool) -> None:
        with self._move_lock:
            self._moving = True

        def job() -> None:
            try:
                _log.info("VRAM watch: moving the model to the %s", to)
                if quiet:
                    self._quiet()
                ms = self._tier1.warm()  # the governor chooses afresh: the device the VRAM allows now
                _log.info("VRAM watch: model moved to the %s in %.0f ms", to, ms)
            except Exception as error:  # noqa: BLE001 - the next request loads what it needs
                _log.warning("VRAM watch: model move to the %s failed: %s", to, error)
            finally:
                with self._move_lock:
                    self._moving = False

        self._background(job)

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
