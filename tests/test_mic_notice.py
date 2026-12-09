"""Fix F2: when the configured mic is missing, the island says so once and the tray shows the mic in use."""

from nova.bus import Bus
from nova.events import JobChip, MicChanged
from nova.mic_notice import MicNotice
from nova.tray import mic_line, tooltip

ARRAY = "Microphone Array"
USB = "USB PnP Audio Device"


class Timers:
    def __init__(self):
        self.pending = []

    def __call__(self, delay, fn):
        self.pending.append((delay, fn))

    def fire(self):
        for _, fn in self.pending:
            fn()
        self.pending = []


def rig():
    bus, chips, timers = Bus(), [], Timers()
    bus.subscribe(JobChip, chips.append)
    notice = MicNotice(bus, later=timers)
    bus.subscribe(MicChanged, notice)
    return bus, chips, timers


def test_a_missing_mic_is_told_once_beside_the_island_then_the_chip_goes():
    bus, chips, timers = rig()
    bus.publish(MicChanged(True, USB, "listening", fallback=ARRAY))
    assert [(c.text, c.status) for c in chips] == [(f"{ARRAY} not found: using {USB}", "failed")]
    bus.publish(MicChanged(False, USB, "the Windows default mic changed"))
    bus.publish(MicChanged(True, "Headset", "the Windows default mic changed", fallback=ARRAY))  # same episode
    assert len(chips) == 1
    timers.fire()
    assert chips[-1].status == "gone" and chips[-1].id == chips[0].id


def test_once_the_mic_is_back_a_new_loss_is_told_again():
    bus, chips, _ = rig()
    bus.publish(MicChanged(True, USB, "listening", fallback=ARRAY))
    bus.publish(MicChanged(True, ARRAY, f"{ARRAY} is back"))
    bus.publish(MicChanged(True, USB, "listening", fallback=ARRAY))
    assert len([c for c in chips if c.status == "failed"]) == 2


def test_a_closed_mic_or_the_default_tells_nothing():
    bus, chips, _ = rig()
    bus.publish(MicChanged(False, ARRAY, "screen locked"))
    bus.publish(MicChanged(True, USB, "listening"))
    assert chips == []


def test_the_tray_shows_the_mic_in_use():
    assert mic_line(MicChanged(True, f"{ARRAY} (Intel Smart Sound Technology for Digital Microphones)", "x")) == (
        f"Mic: {ARRAY}")
    assert mic_line(MicChanged(True, USB, "x", fallback=ARRAY)) == f"Mic: {USB} ({ARRAY} not found)"
    assert mic_line(MicChanged(False, ARRAY, "screen locked")) == "Mic: closed (screen locked)"
    assert tooltip(True, None, "Mic: USB") == "Nova - on\nMic: USB"
    assert len(mic_line(MicChanged(False, ARRAY, "x" * 200))) <= 60  # Windows cuts tray tips at 127 characters
