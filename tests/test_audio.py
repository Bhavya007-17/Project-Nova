import logging
import threading
import wave

import numpy as np
import pytest

from nova import audio
from nova.audio import POLL_DEFAULT_S, Mic, Ring, level_of, mme_match, read_wav


def test_ring_reads_back_by_absolute_position():
    ring = Ring(capacity=8)
    ring.write(np.arange(5, dtype=np.float32), at=1.0)
    assert ring.end == 5
    np.testing.assert_array_equal(ring.read(1, 4), [1, 2, 3])
    assert ring.arrival == (5, 1.0)


def test_ring_wraps_around():
    ring = Ring(capacity=8)
    ring.write(np.arange(6, dtype=np.float32), at=1.0)
    ring.write(np.arange(6, 12, dtype=np.float32), at=2.0)
    np.testing.assert_array_equal(ring.read(5, 12), [5, 6, 7, 8, 9, 10, 11])


def test_ring_refuses_overwritten_or_future_samples():
    ring = Ring(capacity=8)
    ring.write(np.arange(12, dtype=np.float32), at=1.0)
    assert ring.read(3, 6) is None  # overwritten
    assert ring.read(10, 13) is None  # not written yet
    assert ring.oldest == 4


def test_ring_read_is_a_copy():
    ring = Ring(capacity=8)
    ring.write(np.ones(4, dtype=np.float32), at=1.0)
    block = ring.read(0, 4)
    block[:] = 7
    np.testing.assert_array_equal(ring.read(0, 4), [1, 1, 1, 1])


def test_ring_accepts_raw_bytes():
    ring = Ring(capacity=8)
    ring.write_bytes(np.array([0.5, -0.5], dtype=np.float32).tobytes(), at=3.0)
    np.testing.assert_array_equal(ring.read(0, 2), [0.5, -0.5])


def test_mme_match_prefers_name_substring():
    names = {0: "Microsoft Sound Mapper - Input", 1: "Microphone Array (Intel® Smart ", 7: "Headset Microphone (Jabra Evol"}
    full = ["Microphone Array (Intel® Smart Sound Technology for Digital Microphones)", "Headset Microphone (Jabra Evolve2 65)"]
    assert mme_match("jabra", names, full) == 7
    assert mme_match("Digital Microphones", names, full) == 1  # only in the full (WASAPI) name
    assert mme_match("usb", names, full) is None
    assert mme_match("mapper", names, full) is None  # the mapper is "default", never a match


def test_read_wav(tmp_path):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.array([0, 16384, -32768], dtype="<i2").tobytes())
    np.testing.assert_allclose(read_wav(path), [0.0, 0.5, -1.0])


def test_read_wav_rejects_other_formats(tmp_path):
    path = tmp_path / "b.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0\0\0")
    with pytest.raises(ValueError, match="16 kHz mono"):
        read_wav(path)


def test_ring_wakes_the_reader_only_when_it_has_enough():
    import threading

    wake = threading.Event()
    ring = Ring(capacity=64, wake=wake)
    ring.wake_at = 8
    ring.write(np.zeros(4, dtype=np.float32), at=0.0)
    assert not wake.is_set()
    ring.write(np.zeros(4, dtype=np.float32), at=0.0)
    assert wake.is_set()


def test_level_of_maps_minus_60_to_minus_12_dbfs_onto_0_to_1():
    assert level_of(0.0) == 0.0 and level_of(-1.0) == 0.0
    assert level_of(10 ** -7) == 0.0  # -70 dB: flat
    assert level_of(10 ** -3.6) == pytest.approx(0.5)  # -36 dB
    assert level_of(10 ** -1.2) == pytest.approx(1.0)
    assert level_of(1.0) == 1.0  # clipping: full, not more


# --- fix F2: a named mic stays pinned; a missing one is told and comes back -------------------------------------


ARRAY, USB = "Microphone Array (Intel Smart", "USB PnP Audio Device"


class FakeSd:
    """sounddevice's MME / WASAPI lists, enough for Mic._resolve."""

    def __init__(self, names):
        self.names = list(names)

    def query_hostapis(self):
        return [{"name": "MME", "default_input_device": 0}, {"name": "Windows WASAPI"}]

    def query_devices(self):
        mme = [{"index": 0, "name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2}]
        mme += [{"index": i + 1, "name": n, "hostapi": 0, "max_input_channels": 2} for i, n in enumerate(self.names)]
        return mme


def open_mic(monkeypatch, setting, names, preferred):
    monkeypatch.setattr(audio, "preferred_input_name", lambda: preferred["now"])
    monkeypatch.setattr(audio, "input_names", lambda: list(names))
    mic = Mic(audio.Ring(), threading.Event(), setting)
    index, mic.name = mic._resolve(FakeSd(names))
    mic._stream = object()  # open, as far as check() cares
    mic._opened_at = mic._next_poll = 0.0
    return mic, index


def poll(mic, at):
    mic._ring.write(np.zeros(audio.BLOCK, np.float32), at)  # audio keeps flowing: no stall
    return mic.check(at)


def test_a_named_mic_that_is_there_is_used_and_not_a_fallback(monkeypatch):
    mic, index = open_mic(monkeypatch, "Microphone Array", [ARRAY, USB], {"now": USB})
    assert index == 1 and not mic.fallback


def test_a_named_mic_ignores_a_windows_default_change(monkeypatch, caplog):
    preferred = {"now": ARRAY}
    mic, _ = open_mic(monkeypatch, "Microphone Array", [ARRAY, USB], preferred)
    preferred["now"] = USB  # plugged in; Windows made it the default at the next unlock
    with caplog.at_level(logging.INFO, logger="nova.audio"):
        assert poll(mic, POLL_DEFAULT_S + 0.1) is None
        assert poll(mic, 2 * POLL_DEFAULT_S + 0.2) is None
    said = [r.getMessage() for r in caplog.records if "default" in r.getMessage()]
    assert len(said) == 1 and USB in said[0]  # logged, once


def test_a_missing_named_mic_falls_back_and_comes_back(monkeypatch):
    names = [USB]
    mic, index = open_mic(monkeypatch, "Microphone Array", names, {"now": USB})
    assert index == 0 and mic.fallback  # the Sound Mapper: the Windows default
    assert poll(mic, POLL_DEFAULT_S + 0.1) is None
    names.append(ARRAY)  # it's back (winmm sees it before PortAudio restarts)
    assert poll(mic, 2 * POLL_DEFAULT_S + 0.2) == "Microphone Array is back"
    assert mic._refresh  # the reopen restarts PortAudio's device list


def test_a_mic_windows_lists_but_portaudio_cannot_open_is_not_retried_in_a_loop(monkeypatch):
    names = [USB, ARRAY]  # winmm lists it...
    mic, _ = open_mic(monkeypatch, "Microphone Array", names, {"now": USB})
    mic._resolve(FakeSd([USB]))  # ...but after the reopen PortAudio still doesn't: on the fallback again
    assert mic.fallback
    assert poll(mic, POLL_DEFAULT_S + 0.1) is None  # every reopen drops what he's saying: not every 2 s
    names.remove(ARRAY)
    assert poll(mic, 2 * POLL_DEFAULT_S + 0.2) is None
    names.append(ARRAY)  # unplugged and plugged in again: worth one more try
    assert poll(mic, 3 * POLL_DEFAULT_S + 0.3) == "Microphone Array is back"


def test_on_the_fallback_a_windows_default_change_still_reopens(monkeypatch):
    preferred = {"now": USB}
    mic, _ = open_mic(monkeypatch, "Microphone Array", [USB, "Headset"], preferred)
    preferred["now"] = "Headset"
    assert poll(mic, POLL_DEFAULT_S + 0.1) == "the Windows default mic changed"


def test_default_follows_the_windows_default(monkeypatch):
    preferred = {"now": ARRAY}
    mic, _ = open_mic(monkeypatch, "default", [ARRAY, USB], preferred)
    assert not mic.fallback
    preferred["now"] = USB
    assert poll(mic, POLL_DEFAULT_S + 0.1) == "the Windows default mic changed"
