"""SpeechWorker scheduling with fakes: no mic, no models. Frames are fed faster than real time."""

import queue
import threading
import time

import numpy as np
import pytest

from nova.audio import SAMPLE_RATE
from nova.bus import Bus
from nova.events import FinalTranscript, MicChanged, MicLevel, PartialTranscript, SpeechEnded, SpeechReady, SpeechStarted
from nova.speech import SpeechWorker
from nova.vad import FRAME


class FakeSource:
    name = "fake mic"
    setting = "fake"
    latency = 0.0

    def __init__(self, ring, wake):
        self.ring, self.wake = ring, wake
        self.is_open = False
        self.opens = 0

    def open(self):
        self.is_open = True
        self.opens += 1

    def close(self):
        self.is_open = False

    def check(self, now):
        return None

    def feed(self, *, speech_ms=0, silence_ms=0):
        rng = np.random.default_rng(len(str(speech_ms)) + silence_ms)
        for ms, level in ((speech_ms, 0.3), (silence_ms, 0.001)):
            for _ in range(int(np.ceil(ms / 32))):
                self.ring.write((rng.standard_normal(FRAME) * level).astype(np.float32), time.perf_counter())
        self.wake.set()


class FakeVad:
    def probability(self, frame):
        return 0.9 if np.abs(frame).max() > 0.1 else 0.05

    def reset(self):
        pass

    def skip(self, frame):
        pass


class FakeStt:
    name = "fake"

    def __init__(self, partial_s=0.0, final_s=0.0):
        self.delays = {"nova-stt-partial": partial_s, "nova-stt-final": final_s}
        self.calls = []
        self.retries = []

    def transcribe(self, pcm, *, retry_empty=True):
        lane = threading.current_thread().name
        self.calls.append((lane, len(pcm)))
        self.retries.append((lane, retry_empty))
        time.sleep(self.delays.get(lane, 0.0))
        return f"{len(pcm) // FRAME} frames"


class Harness:
    def __init__(self, stt, **worker_kw):
        self.bus = Bus()
        self.events = queue.Queue()
        self.bus.subscribe(object, self.events.put)
        self.sources = []

        def make_source(ring, wake):
            source = FakeSource(ring, wake)
            self.sources.append(source)
            return source

        self.worker = SpeechWorker(self.bus, load_stt=lambda: stt, load_vad=FakeVad, source=make_source, **worker_kw)
        self.worker.start()
        assert isinstance(self.next(SpeechReady), SpeechReady)
        assert self.next(MicChanged).open

    @property
    def source(self):
        return self.sources[0]

    def next(self, kind, timeout=3.0):
        deadline = time.monotonic() + timeout
        while True:
            event = self.events.get(timeout=max(0.01, deadline - time.monotonic()))
            if isinstance(event, kind):
                return event

    def collect(self, seconds):
        out, deadline = [], time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                out.append(self.events.get(timeout=0.02))
            except queue.Empty:
                pass
        return out

    def close(self):
        self.worker.close()


@pytest.fixture
def make():
    made = []

    def factory(stt, **worker_kw):
        harness = Harness(stt, **worker_kw)
        made.append(harness)
        return harness

    yield factory
    for harness in made:
        harness.close()


def test_started_partial_ended_final_in_order(make):
    stt = FakeStt()
    h = make(stt)
    h.source.feed(silence_ms=500)
    h.source.feed(speech_ms=1200, silence_ms=600)
    events = [e for e in h.collect(0.6) if not isinstance(e, MicChanged)]
    kinds = [type(e) for e in events]
    assert kinds[0] is SpeechStarted
    ended_at = kinds.index(SpeechEnded)
    assert kinds[-1] is FinalTranscript
    assert all(k is PartialTranscript for k in kinds[1:ended_at])
    ended, final = events[ended_at], events[-1]
    assert final.utterance == ended.utterance == events[0].utterance
    assert final.raw_text == f"{len(ended.pcm) // FRAME} frames"  # decoded exactly the final audio
    assert final.reason == "silence"


def test_final_reuses_the_early_decode_from_the_pause(make):
    stt = FakeStt()
    h = make(stt)
    h.source.feed(silence_ms=500)
    h.source.feed(speech_ms=900, silence_ms=600)
    h.next(FinalTranscript)
    finals = [n for lane, n in stt.calls if lane == "nova-stt-final"]
    assert len(finals) == 1  # one decode, started at 160 ms into the pause, became the final


def test_final_never_waits_behind_a_slow_partial(make):
    stt = FakeStt(partial_s=0.8, final_s=0.01)
    h = make(stt)
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=1500, silence_ms=500)
    ended = h.next(SpeechEnded)
    t_end = time.monotonic()
    final = h.next(FinalTranscript)
    assert time.monotonic() - t_end < 0.4
    assert final.utterance == ended.utterance
    partial_calls = [c for c in stt.calls if c[0] == "nova-stt-partial"]
    assert len(partial_calls) == 1  # later partials were skipped while it ran


def test_off_cancels_the_utterance_and_closes_the_mic(make):
    h = make(FakeStt())
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=600)
    h.next(SpeechStarted)
    h.worker.set_enabled(False)
    ended = h.next(SpeechEnded)
    assert ended.reason == "cancel"
    closed = h.next(MicChanged)
    assert not closed.open and "off" in closed.why
    assert not [e for e in h.collect(0.3) if isinstance(e, FinalTranscript)]
    h.worker.set_enabled(True)
    reopened = h.next(MicChanged)
    assert reopened.open and h.source.opens == 2


def test_lock_closes_and_unlock_reopens(make):
    h = make(FakeStt())
    h.worker.set_locked(True)
    assert "locked" in h.next(MicChanged).why
    h.worker.set_locked(False)
    event = h.next(MicChanged)
    assert event.open and "unlocked" in event.why


def test_key_release_ends_at_once(make):
    h = make(FakeStt())
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=800)
    h.next(SpeechStarted)
    h.worker.end_now()
    ended = h.next(SpeechEnded)
    assert ended.reason == "key"
    final = h.next(FinalTranscript)
    assert final.reason == "key"


def test_words_trailing_after_a_key_release_start_nothing(make):
    h = make(FakeStt())
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=800)
    h.next(SpeechStarted)
    h.worker.end_now()
    assert h.next(SpeechEnded).reason == "key"
    h.source.feed(speech_ms=200, silence_ms=400)  # he let go mid-word
    assert not [e for e in h.collect(0.4) if isinstance(e, SpeechStarted)]
    h.source.feed(speech_ms=500, silence_ms=400)  # after the quiet, speech counts again
    assert h.next(SpeechStarted).utterance == 2


def test_a_second_press_right_after_a_release_is_heard(make):
    h = make(FakeStt())
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=800)
    h.next(SpeechStarted)
    h.worker.end_now()
    assert h.next(SpeechEnded).reason == "key"
    h.worker.set_held(True)
    time.sleep(0.05)
    h.source.feed(speech_ms=400)
    assert h.next(SpeechStarted).utterance == 2


def test_worker_survives_an_internal_error(make, monkeypatch):
    h = make(FakeStt())
    calls = {"n": 0}
    real = FakeVad.probability

    def flaky(self, frame):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("boom")
        return real(self, frame)

    monkeypatch.setattr(FakeVad, "probability", flaky)
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=600, silence_ms=400)
    time.sleep(0.5)  # the audio pending at the error is dropped; the worker carries on
    h.source.feed(speech_ms=600, silence_ms=400)
    final = h.next(FinalTranscript)
    assert final.text


def test_back_to_back_utterances_each_get_a_final(make):
    stt = FakeStt(final_s=0.05)
    h = make(stt)
    h.source.feed(silence_ms=300)
    for _ in range(3):
        h.source.feed(speech_ms=500, silence_ms=350)
    finals = [h.next(FinalTranscript) for _ in range(3)]
    assert [f.utterance for f in finals] == [1, 2, 3]


def test_held_key_bridges_pauses_until_release(make):
    h = make(FakeStt())
    h.worker.set_held(True)
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=500, silence_ms=900)  # a pause that would end an utterance
    h.source.feed(speech_ms=500)
    h.next(SpeechStarted)
    assert not [e for e in h.collect(0.3) if isinstance(e, SpeechEnded)]
    h.worker.set_held(False)
    h.worker.end_now()
    ended = h.next(SpeechEnded)
    assert ended.reason == "key" and len(ended.pcm) >= 1900 * 16  # both halves, one utterance
    assert h.next(FinalTranscript).reason == "key"


def test_cancel_drops_the_utterance_without_text(make):
    h = make(FakeStt())
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=700)
    h.next(SpeechStarted)
    h.worker.cancel()
    assert h.next(SpeechEnded).reason == "cancel"
    assert not [e for e in h.collect(0.4) if isinstance(e, FinalTranscript)]
    h.source.feed(speech_ms=500, silence_ms=400)  # listening goes on
    assert h.next(FinalTranscript).text


def test_attentive_runs_vad_on_every_frame(make):
    h = make(FakeStt())
    h.worker.set_attentive(True)
    h.source.feed(silence_ms=1000)
    time.sleep(0.3)
    assert h.worker.vad_frames == h.worker.frames  # the energy gate never skips while a session waits for speech


def test_mic_level_flows_only_while_a_session_listens(make):
    h = make(FakeStt())
    h.source.feed(speech_ms=300, silence_ms=100)
    assert not [e for e in h.collect(0.3) if isinstance(e, MicLevel)]  # nobody asked: the island is hidden
    h.worker.set_attentive(True)
    time.sleep(0.05)
    h.source.feed(speech_ms=300)
    levels = [e.level for e in h.collect(0.3) if isinstance(e, MicLevel)]
    assert levels and max(levels) > 0.9  # loud fake speech: a full waveform
    h.worker.set_attentive(False)
    time.sleep(0.05)
    h.collect(0.1)
    h.source.feed(speech_ms=300)
    assert not [e for e in h.collect(0.3) if isinstance(e, MicLevel)]


def test_talking_selects_talk_rules(make):
    h = make(FakeStt())
    h.worker.set_attentive(True)
    h.source.feed(silence_ms=300)
    h.source.feed(speech_ms=3000, silence_ms=550)  # 550 ms: not the end of a long piece under the 700 ms rule
    h.next(SpeechStarted)
    assert not [e for e in h.collect(0.4) if isinstance(e, SpeechEnded)]
    h.worker.end_now()
    h.next(SpeechEnded)
    h.worker.set_talking(True)
    time.sleep(0.05)
    h.source.feed(silence_ms=400)
    h.source.feed(speech_ms=3000, silence_ms=550)  # inside a talk: 450 ms ends it
    ended = h.next(SpeechEnded)
    assert ended.reason == "silence"
    h.worker.set_dictating(True)  # dictation wins over a talk (its own 600 ms segments)
    time.sleep(0.05)
    from nova.vad import DICTATION_RULES

    assert h.worker._ep.rules is DICTATION_RULES


# --- dictation (Stage 07) ---------------------------------------------------------------------------


def test_dictation_announces_a_pause_that_may_end_the_segment(make):
    from nova.events import PauseCandidate

    h = make(FakeStt())
    h.worker.set_dictating(True)
    h.source.feed(speech_ms=1000, silence_ms=400)
    candidate = h.next(PauseCandidate)
    assert not [e for e in h.collect(0.2) if isinstance(e, SpeechEnded)]  # 400 ms isn't the end of a segment
    h.source.feed(silence_ms=400)
    final = h.next(FinalTranscript)
    assert final.text == candidate.text and final.early


def test_no_pause_candidates_for_commands(make):
    from nova.events import PauseCandidate

    h = make(FakeStt())
    h.source.feed(speech_ms=1000, silence_ms=900)
    events = [*h.collect(0.5)]
    assert any(isinstance(e, FinalTranscript) for e in events)
    assert not any(isinstance(e, PauseCandidate) for e in events)


def test_the_padded_retry_is_for_finals_only(make):
    """A live-word decode that comes back empty is not worth a second, padded decode (it doubled p95: 800 ms live vs
    339 ms in the bench); the final is."""
    stt = FakeStt()
    h = make(stt)
    h.source.feed(silence_ms=500)
    h.source.feed(speech_ms=1500, silence_ms=600)
    h.next(FinalTranscript)
    assert {lane for lane, _ in stt.retries} == {"nova-stt-partial", "nova-stt-final"}
    assert all(retry == (lane == "nova-stt-final") for lane, retry in stt.retries)


def test_decodes_count_utterances_and_both_lanes(make):
    harness = make(FakeStt())
    harness.source.feed(speech_ms=1200, silence_ms=800)
    harness.next(FinalTranscript)
    decodes = harness.worker.decodes
    assert decodes.utterances == 1
    assert decodes.partials >= 1 and decodes.finals >= 1
    assert decodes.partial_s >= 0.0 and decodes.final_s >= 0.0
    assert decodes.skipped == 0


# --- fix F2: speech nobody addressed decodes only while the name can still come ---------------------------------

WINDOW_SAMPLES = int(1.25 * SAMPLE_RATE)
PRE_ROLL_BOUND = int(0.5 * SAMPLE_RATE)


class NamedStt(FakeStt):
    """Partials hear the name; finals are plain."""

    def transcribe(self, pcm, *, retry_empty=True):
        text = super().transcribe(pcm, retry_empty=retry_empty)
        return "nova open it" if threading.current_thread().name == "nova-stt-partial" else text


class FakeTrace:
    def __init__(self):
        self.records = []

    def write(self, **record):
        self.records.append(record)


def unaddressed(make, stt, **kw):
    harness = make(stt, expecting=False, **kw)
    harness.worker.set_named(lambda text: text.startswith("nova"))
    return harness


def partial_lengths(stt):
    return [n for lane, n in stt.calls if lane == "nova-stt-partial"]


def test_unaddressed_long_speech_gets_no_final_and_no_partials_past_the_window(make):
    stt, trace = FakeStt(), FakeTrace()
    harness = unaddressed(make, stt, trace=trace)
    harness.source.feed(speech_ms=4000, silence_ms=800)
    assert harness.next(SpeechEnded).reason == "silence"
    assert not [e for e in harness.collect(0.4) if isinstance(e, FinalTranscript)]
    assert all(n <= WINDOW_SAMPLES + PRE_ROLL_BOUND for n in partial_lengths(stt))
    assert not [lane for lane, _ in stt.calls if lane == "nova-stt-final"]
    decodes = harness.worker.decodes
    assert decodes.skipped == 1 and decodes.finals == 0
    (record,) = [r for r in trace.records if r["kind"] == "skipped"]
    assert record["utterance"] == 1 and record["speech_ms"] >= 3500
    assert not {"text", "raw_text"} & set(record)  # a count, never what was said


def test_the_last_look_reaches_the_window_even_when_partials_were_skipped(make):
    stt = FakeStt(partial_s=0.3)  # the lane is busy past the window: regular partials can't cover it
    harness = unaddressed(make, stt)
    harness.source.feed(speech_ms=4000, silence_ms=800)
    harness.next(SpeechEnded)
    harness.collect(1.0)
    lengths = partial_lengths(stt)
    assert max(lengths) >= WINDOW_SAMPLES and max(lengths) <= WINDOW_SAMPLES + PRE_ROLL_BOUND


def test_unaddressed_short_speech_keeps_its_final(make):
    harness = unaddressed(make, FakeStt())
    harness.source.feed(speech_ms=2000, silence_ms=800)
    assert harness.next(FinalTranscript).text
    assert harness.worker.decodes.skipped == 0


def test_the_name_in_the_window_keeps_a_long_utterance(make):
    stt = NamedStt()
    harness = unaddressed(make, stt)
    harness.source.feed(speech_ms=4000, silence_ms=800)
    assert harness.next(FinalTranscript).text
    assert harness.worker.decodes.skipped == 0


def test_a_slow_last_look_holds_the_final_until_it_says(make):
    stt = FakeStt(partial_s=0.4)  # speech ends before the last look is back
    harness = unaddressed(make, stt)
    harness.source.feed(speech_ms=3000, silence_ms=800)
    harness.next(SpeechEnded)
    assert not [e for e in harness.collect(1.5) if isinstance(e, FinalTranscript)]
    assert harness.worker.decodes.skipped == 1


def test_a_slow_last_look_that_hears_the_name_releases_the_final(make):
    harness = unaddressed(make, NamedStt(partial_s=0.4))
    harness.source.feed(speech_ms=3000, silence_ms=800)
    harness.next(SpeechEnded)
    assert harness.next(FinalTranscript, timeout=2.0).text
    assert harness.worker.decodes.skipped == 0


def test_expecting_speech_mid_utterance_claims_it(make):
    stt = FakeStt()
    harness = unaddressed(make, stt)
    harness.source.feed(speech_ms=2000)
    harness.next(SpeechStarted)
    time.sleep(0.2)
    harness.worker.set_expecting(True)  # a key went down, or the follow-up window opened
    harness.source.feed(speech_ms=2000, silence_ms=800)
    assert harness.next(FinalTranscript).text
    assert max(partial_lengths(stt)) > WINDOW_SAMPLES + PRE_ROLL_BOUND  # partials came back too


def test_speech_that_began_while_expected_keeps_its_final(make):
    """The follow-up window shut a beat after he started: the gate judges by when he began, so does speech."""
    harness = make(FakeStt())
    harness.worker.set_expecting(False)
    harness.source.feed(speech_ms=4000, silence_ms=800)  # back-dated: it began before the window shut
    assert harness.next(FinalTranscript).text


def test_by_default_everything_is_expected(make):
    harness = make(FakeStt())
    harness.source.feed(speech_ms=4000, silence_ms=800)
    assert harness.next(FinalTranscript).text


def test_partials_say_whether_the_speech_is_claimed(make):
    harness = unaddressed(make, FakeStt())
    harness.source.feed(speech_ms=1000)  # still talking: a partial that lands after the end isn't shown
    assert harness.next(PartialTranscript).claimed is False
    named = unaddressed(make, NamedStt())
    named.source.feed(speech_ms=1000)
    assert named.next(PartialTranscript).claimed is True  # the partial that shows the name already counts


def test_mic_changed_says_when_the_configured_mic_is_missing():
    bus, events = Bus(), queue.Queue()
    bus.subscribe(MicChanged, events.put)

    class Fallback(FakeSource):
        setting = "Microphone Array"
        fallback = True  # nothing matched: the Windows default stands in

    worker = SpeechWorker(bus, load_stt=FakeStt, load_vad=FakeVad, source=Fallback)
    worker.start()
    try:
        opened = events.get(timeout=3.0)
        assert opened.open and opened.fallback == "Microphone Array"
    finally:
        worker.close()
