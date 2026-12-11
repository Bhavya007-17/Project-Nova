"""One click's ladder, timed (fix F4): which rung answered and what each one cost, for the trace (``click_rung``)
and ``nova latency``.

Chrome in front: page (the page map) -> chrome_ui (Chrome's own controls through UI Automation, never the page) ->
model (Tier 1 picks from the page rows) -> vision -> numbers. An empty or blocked page map: the other windows' ladder,
uia -> ocr -> meaning -> vision -> numbers (or grid). Vision (fix F6) runs only when nothing was named like it and the
model is loaded on the GPU.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")

CHROME_S = 1.5  # "click on X" lands this fast with Chrome in front (F4)...
APP_S = 1.0  # ...and in any other window
PICK_LEAST_S = 1.0  # fix F7: with a look to come (1-2.4 s), the model's pick from the named rows (0.45-0.8 s) gets this


@dataclass(frozen=True)
class Rungs:
    answered: str  # "" when none did (the click failed)
    ms: tuple[tuple[str, float], ...]  # (rung, ms) in the order they ran

    def trace(self) -> dict[str, Any]:
        return {"answered": self.answered, **{name: round(ms, 1) for name, ms in self.ms}}


class Ladder:
    """The rungs of one click as they run (one resolve, one thread)."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._began = clock()
        self._ms: list[tuple[str, float]] = []
        self._answered = ""

    @contextmanager
    def rung(self, name: str) -> Iterator[None]:
        began = self._clock()
        try:
            yield
        finally:
            self._ms.append((name, (self._clock() - began) * 1000))

    def left(self, budget_s: float) -> float:
        """What is left of ``budget_s`` since the click began."""
        return budget_s - (self._clock() - self._began)

    def pick_time(self, budget_s: float, *, look_next: bool) -> float:
        """The model's time to pick a row: what is left of ``budget_s``. With a look to come after it (fix F7), at
        least ``PICK_LEAST_S``: names read faster and surer than a look, so a spent budget never skips the pick only
        to spend more on the look."""
        left = self.left(budget_s)
        return max(left, PICK_LEAST_S) if look_next else left

    def answer(self, name: str, result: T) -> T:
        self._answered = name
        return result

    def done(self) -> Rungs:
        return Rungs(self._answered, tuple(self._ms))
