"""keep_alive: plugged (fix F1) — warm while on AC, 10 m on battery — and the brain's 15 s upkeep."""

import threading

import pytest

from nova.brain.upkeep import Upkeep
from nova.config import ConfigError, Llm, load_text
from nova.power import ON_AC_KEEP, ON_BATTERY_KEEP, PLUGGED, keep_alive_for, live, on_ac


# --- the setting -----------------------------------------------------------------------------------------------------


def test_plugged_is_a_day_on_ac_and_ten_minutes_on_battery():
    assert keep_alive_for(PLUGGED, True) == ON_AC_KEEP == "24h"  # not "-1": Ollama rejects the string
    assert keep_alive_for(PLUGGED, False) == ON_BATTERY_KEEP == "10m"
    assert keep_alive_for(PLUGGED, None) == "10m"  # unknown power: as on battery
    assert keep_alive_for("5m", True) == "5m" and keep_alive_for("0", False) == "0"


def test_live_settings_replace_only_plugged():
    llm = Llm(keep_alive="plugged", gpu_model="big:4b")
    assert live(llm, True) == Llm(keep_alive="24h", gpu_model="big:4b")
    assert live(llm, False).keep_alive == "10m"
    fixed = Llm(keep_alive="10m")
    assert live(fixed, True) is fixed


def test_settings_accept_plugged():
    assert load_text("llm:\n  keep_alive: plugged\n").llm.keep_alive == "plugged"
    with pytest.raises(ConfigError, match="plugged"):
        load_text("llm:\n  keep_alive: plug\n")


def test_power_line_status():
    assert on_ac(read=lambda: 1) is True
    assert on_ac(read=lambda: 0) is False
    assert on_ac(read=lambda: 255) is None  # unknown
    assert on_ac(read=lambda: None) is None  # the call failed
    assert on_ac() in (True, False, None)  # the real call: never raises


# --- the upkeep -------------------------------------------------------------------------------------------------------


class Fakes:
    def __init__(self, ac=True, keep="plugged", offline=False):
        self.ac = ac
        self.keep = keep
        self.offline = offline
        self.calls = []

    def upkeep(self):
        return Upkeep(self, self, self, lambda: self.keep, lambda: self.ac)

    # status
    def check(self):
        self.calls.append("check")

    # governor
    current = None

    def squeeze(self):
        self.calls.append("squeeze")

    def gpu_room(self):  # the VRAM watch's moves: tests/test_upkeep_move.py
        return False

    # tier1
    def keep_warm(self, *, only_if_resident=False):
        self.calls.append(("keep_warm", only_if_resident))


def test_start_on_ac_loads_the_model_quietly():
    fakes = Fakes(ac=True)
    fakes.upkeep().start()
    assert fakes.calls == ["check", ("keep_warm", False)]


@pytest.mark.parametrize(("ac", "keep", "offline"), [(False, "plugged", False), (True, "10m", False),
                                                     (True, "plugged", True), (None, "plugged", False)])
def test_start_loads_nothing_otherwise(ac, keep, offline):
    fakes = Fakes(ac=ac, keep=keep, offline=offline)
    fakes.upkeep().start()
    assert fakes.calls == ["check"]


def test_unplugging_rearms_ten_minutes_and_plugging_in_loads_again():
    fakes = Fakes(ac=True)
    upkeep = fakes.upkeep()
    upkeep.start()
    fakes.calls.clear()
    upkeep.beat()
    assert fakes.calls == ["squeeze"]  # nothing changed
    fakes.ac = False
    fakes.calls.clear()
    upkeep.beat()
    assert fakes.calls == ["check", "squeeze", ("keep_warm", True)]  # loaded? then 10 m from now
    fakes.ac = True
    fakes.calls.clear()
    upkeep.beat()
    assert fakes.calls == ["squeeze", ("keep_warm", False)]  # load now, kept for the day


def test_power_changes_do_nothing_without_plugged():
    fakes = Fakes(ac=True, keep="10m")
    upkeep = fakes.upkeep()
    upkeep.start()
    fakes.ac = False
    upkeep.beat()
    fakes.ac = True
    upkeep.beat()
    assert ("keep_warm", True) not in fakes.calls and ("keep_warm", False) not in fakes.calls


def test_no_load_on_plugging_in_while_offline():
    fakes = Fakes(ac=False, offline=True)
    upkeep = fakes.upkeep()
    upkeep.start()
    fakes.ac = True
    upkeep.beat()
    assert ("keep_warm", False) not in fakes.calls


def test_status_is_checked_every_other_beat():
    fakes = Fakes(ac=False)
    upkeep = fakes.upkeep()
    upkeep.start()
    for _ in range(4):
        upkeep.beat()
    assert fakes.calls.count("check") == 1 + 2 and fakes.calls.count("squeeze") == 4


def test_run_beats_until_stopped_and_survives_errors():
    fakes = Fakes(ac=False)

    def boom():
        fakes.calls.append("squeeze")
        raise RuntimeError("nvml went away")

    fakes.squeeze = boom
    stop = threading.Event()
    thread = threading.Thread(target=fakes.upkeep().run, args=(stop,), kwargs={"every": 0.01})
    thread.start()
    threading.Event().wait(0.1)
    stop.set()
    thread.join(1)
    assert not thread.is_alive() and fakes.calls.count("squeeze") >= 3


# --- plugged means plugged: the keep-alive is renewed on AC (fix F1b) ---------------------------------------------


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def renewals(fakes):
    return fakes.calls.count(("keep_warm", True))


def ticking(ac=True, keep="plugged", offline=False):
    from nova.brain.upkeep import Upkeep

    fakes, clock = Fakes(ac=ac, keep=keep, offline=offline), FakeClock()
    upkeep = Upkeep(fakes, fakes, fakes, lambda: fakes.keep, lambda: fakes.ac, clock=clock)
    upkeep.start()
    return fakes, clock, upkeep


def test_on_ac_the_loaded_model_is_renewed_every_12_hours():
    from nova.brain.upkeep import RENEW_S

    fakes, clock, upkeep = ticking()
    assert RENEW_S == 12 * 3600
    clock.now = RENEW_S - 1
    upkeep.beat()
    assert renewals(fakes) == 0  # the start's load counts as the first
    clock.now = RENEW_S
    upkeep.beat()
    assert renewals(fakes) == 1  # only if it's still loaded: a renewal never loads
    clock.now = RENEW_S + 60
    upkeep.beat()
    assert renewals(fakes) == 1
    clock.now = 2 * RENEW_S
    upkeep.beat()
    assert renewals(fakes) == 2


@pytest.mark.parametrize(("ac", "keep", "offline"), [(False, "plugged", False), (None, "plugged", False),
                                                     (True, "10m", False), (True, "plugged", True)])
def test_no_renewal_on_battery_without_plugged_or_offline(ac, keep, offline):
    from nova.brain.upkeep import RENEW_S

    fakes, clock, upkeep = ticking(ac=ac, keep=keep, offline=offline)
    for hours in range(1, 50):
        clock.now = hours * 3600.0
        upkeep.beat()
    assert renewals(fakes) == 0 and clock.now > 4 * RENEW_S


def test_plugging_in_restarts_the_12_hours():
    from nova.brain.upkeep import RENEW_S

    fakes, clock, upkeep = ticking(ac=False)
    clock.now = RENEW_S - 100
    fakes.ac = True
    upkeep.beat()  # plugged in: loads now, kept for the day
    clock.now = RENEW_S + 100
    upkeep.beat()
    assert renewals(fakes) == 0
    clock.now = 2 * RENEW_S - 100
    upkeep.beat()
    assert renewals(fakes) == 1
