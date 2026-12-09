"""The VRAM watch moves the model instead of leaving it cold (fix F1b): GPU -> CPU right after the GPU model is
unloaded, CPU -> GPU after two beats with room. Plugged in, on AC, never during a request or a session."""

import pytest

from nova.brain.upkeep import ROOM_BEATS, Upkeep
from nova.governor import Choice


class Fakes:
    """The status, governor and Tier 1 in one, recording what the upkeep asks for."""

    def __init__(self, ac=True, keep="plugged", offline=False):
        self.ac, self.keep, self.offline = ac, keep, offline
        self.busy = False
        self.squeezes = []  # what the next squeeze() calls return
        self.room = False
        self.current = Choice("big:4b", "gpu")
        self.calls = []
        self.jobs = []  # background jobs, run by hand when ``hold``
        self.hold = False

    def upkeep(self):
        def background(job):
            self.jobs.append(job)
            if not self.hold:
                self.jobs.pop()()

        upkeep = Upkeep(self, self, self, lambda: self.keep, lambda: self.ac, busy=lambda: self.busy,
                        quiet=lambda: self.calls.append("quiet"), background=background)
        upkeep.start()
        self.calls.clear()
        return upkeep

    # status
    def check(self):
        pass

    # governor
    def squeeze(self):
        unloaded = self.squeezes.pop(0) if self.squeezes else False
        if unloaded:
            self.current = None
        return unloaded

    def gpu_room(self):
        return self.room

    # tier1
    def keep_warm(self, *, only_if_resident=False):
        self.calls.append(("keep_warm", only_if_resident))

    def warm(self, choice=None):
        self.current = Choice("small:2b", "cpu") if self.current is None else Choice("big:4b", "gpu")
        self.calls.append(("warm", self.current.device))
        return 20000.0


def test_gpu_needed_elsewhere_loads_the_cpu_model_quietly_right_after():
    fakes = Fakes()
    upkeep = fakes.upkeep()
    fakes.squeezes = [True]
    upkeep.beat()
    assert fakes.calls == ["quiet", ("warm", "cpu")]  # quiet first: the child starts below normal


def test_room_on_two_beats_in_a_row_brings_the_gpu_model_back():
    fakes = Fakes()
    fakes.current = Choice("small:2b", "cpu")
    upkeep = fakes.upkeep()
    assert ROOM_BEATS == 2
    fakes.room = True
    upkeep.beat()
    assert fakes.calls == []
    upkeep.beat()
    assert fakes.calls == [("warm", "gpu")]  # at normal priority: the GPU does the work


def test_room_must_hold_on_consecutive_beats():
    fakes = Fakes()
    fakes.current = Choice("small:2b", "cpu")
    upkeep = fakes.upkeep()
    for room in (True, False, True, False, True):
        fakes.room = room
        upkeep.beat()
    assert fakes.calls == []


def test_the_order_gpu_then_cpu_then_gpu():
    fakes = Fakes()
    upkeep = fakes.upkeep()
    fakes.squeezes = [True]
    upkeep.beat()
    fakes.room = True
    upkeep.beat()
    upkeep.beat()
    assert fakes.calls == ["quiet", ("warm", "cpu"), ("warm", "gpu")]


def test_no_move_during_a_request_or_session_and_the_move_waits_for_the_end():
    fakes = Fakes()
    upkeep = fakes.upkeep()
    fakes.busy = True
    fakes.squeezes = [True]
    upkeep.beat()
    upkeep.beat()
    assert fakes.calls == []
    fakes.busy = False
    upkeep.beat()
    assert fakes.calls == ["quiet", ("warm", "cpu")]


def test_a_request_that_loaded_a_model_meanwhile_cancels_the_move():
    fakes = Fakes()
    upkeep = fakes.upkeep()
    fakes.busy = True
    fakes.squeezes = [True]
    upkeep.beat()
    fakes.current = Choice("small:2b", "cpu")  # the request chose (and loaded) a model itself
    fakes.busy = False
    upkeep.beat()
    assert fakes.calls == []


def test_busy_resets_the_two_beat_count():
    fakes = Fakes()
    fakes.current = Choice("small:2b", "cpu")
    upkeep = fakes.upkeep()
    fakes.room = True
    upkeep.beat()
    fakes.busy = True
    upkeep.beat()
    fakes.busy = False
    upkeep.beat()
    assert fakes.calls == []
    upkeep.beat()
    assert fakes.calls == [("warm", "gpu")]


@pytest.mark.parametrize(("ac", "keep", "offline"), [(False, "plugged", False), (None, "plugged", False),
                                                     (True, "10m", False), (True, "plugged", True)])
def test_no_move_on_battery_without_plugged_or_offline(ac, keep, offline):
    fakes = Fakes(ac=ac, keep=keep, offline=offline)
    upkeep = fakes.upkeep()
    fakes.squeezes = [True]
    upkeep.beat()  # today's unload stays
    fakes.current = Choice("small:2b", "cpu")
    fakes.room = True
    for _ in range(4):
        upkeep.beat()
    assert [c for c in fakes.calls if c != ("keep_warm", True)] == []


def test_one_move_at_a_time():
    fakes = Fakes()
    upkeep = fakes.upkeep()
    fakes.hold = True
    fakes.squeezes = [True]
    upkeep.beat()  # the CPU warm starts and is still loading
    fakes.room = True
    for _ in range(3):
        upkeep.beat()
    assert len(fakes.jobs) == 1 and fakes.calls == []  # no second move behind it
    fakes.hold = False
    fakes.jobs.pop()()
    assert fakes.calls == ["quiet", ("warm", "cpu")]
    upkeep.beat()
    upkeep.beat()
    assert fakes.calls[-1] == ("warm", "gpu")


def test_a_failed_move_is_logged_and_the_watch_goes_on(caplog):
    fakes = Fakes()
    upkeep = fakes.upkeep()

    def boom(choice=None):
        raise RuntimeError("llama-server didn't come up")

    fakes.warm = boom
    fakes.squeezes = [True]
    upkeep.beat()
    assert "move" in caplog.text
    fakes.current = Choice("small:2b", "cpu")
    fakes.room = True
    del fakes.warm
    upkeep.beat()
    upkeep.beat()
    assert fakes.calls[-1] == ("warm", "gpu")
