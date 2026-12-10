"""One click's rungs, timed (fix F4, trace ``click_rung``)."""

import pytest

from nova.actions.ladder import Ladder, Rungs


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now


def test_each_rung_is_timed_and_the_one_that_answered_is_named():
    clock = Clock()
    ladder = Ladder(clock)
    with ladder.rung("page"):
        clock.now += 0.05
    with ladder.rung("model"):
        clock.now += 0.6
    assert ladder.left(1.5) == pytest.approx(0.85)
    assert ladder.answer("model", "the step") == "the step"
    rungs = ladder.done()
    assert rungs == Rungs("model", (("page", pytest.approx(50.0)), ("model", pytest.approx(600.0))))
    assert rungs.trace() == {"answered": "model", "page": 50.0, "model": 600.0}


def test_a_rung_that_raises_is_still_timed_and_nothing_answered():
    clock = Clock()
    ladder = Ladder(clock)
    with pytest.raises(ValueError), ladder.rung("page"):
        clock.now += 0.02
        raise ValueError
    assert ladder.done().trace() == {"answered": "", "page": 20.0}
