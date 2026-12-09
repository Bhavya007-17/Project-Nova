"""Fix F2: the configured mic is missing and another one listens. Say so beside the island, once per time it goes
missing, not just in the log (the Nov 27 surprise: a day on the wrong mic and nobody knew)."""

from __future__ import annotations

import threading
from collections.abc import Callable

from .bus import Bus
from .events import JobChip, MicChanged

NOTICE_S = 8.0  # like dictation's "saved instead" notice


def _timer(delay: float, fn: Callable[[], None]) -> None:
    timer = threading.Timer(delay, fn)
    timer.daemon = True
    timer.start()


class MicNotice:
    """Subscribe to MicChanged. ``later(delay, fn)`` runs ``fn`` after ``delay`` seconds (tests pass their own)."""

    def __init__(self, bus: Bus, *, later: Callable[[float, Callable[[], None]], None] = _timer) -> None:
        self._bus = bus
        self._later = later
        self._told = ""  # the missing mic already told about; "" once the configured mic (or the default) is back

    def __call__(self, event: MicChanged) -> None:
        if not event.open:
            return  # closing for a reopen, a lock or Off says nothing about which mic will listen
        if not event.fallback:
            self._told = ""
            return
        if event.fallback == self._told:
            return
        self._told = event.fallback
        chip = JobChip("mic", f"{event.fallback} not found: using {event.device}", "failed")
        self._bus.publish(chip)
        self._later(NOTICE_S, lambda: self._bus.publish(JobChip(chip.id, chip.text, "gone")))
