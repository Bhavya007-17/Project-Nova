"""The speech worker (SPEC §3): mic -> energy gate -> Silero -> endpoints -> Parakeet -> vocab -> bus.

One thread owns the audio path and all utterance state, and never waits on
speech-to-text. Two lanes share the one loaded model:
- partial lane: live words every ~400 ms while talking; a partial is skipped
  while the previous one is still running;
- final lane: finals only, so a final never waits behind a partial.
At 160 ms into a pause the audio of the would-be final is already known, so the
final lane starts decoding it right then; if the pause turns into the endpoint
(300 ms) that decode *is* the final and most of it overlapped the wait. If he
keeps talking, the result just refreshes the live words.

Bus handlers run on this thread: keep them quick.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import numpy as np

from . import paths
from .audio import BLOCK, SAMPLE_RATE, Mic, MicError, Ring, level_of
from .bus import Bus
from .events import (
    FinalTranscript,
    MicChanged,
    MicLevel,
    PartialTranscript,
    PauseCandidate,
    SpeechEnded,
    SpeechReady,
    SpeechStarted,
)
from .health import Decodes
from .hearing import FinalVerdict, final_verdict, wants_partial
from .log import TraceLog
from .stt.base import Transcriber
from .vad import DICTATION_RULES, FRAME, TALK_RULES, EndpointRules, Endpointer, EnergyGate, Silero, unaddressed
from .vocab import VocabFile

_log = logging.getLogger(__name__)

PARTIAL_EVERY = int(0.4 * SAMPLE_RATE)
PARTIAL_WINDOW = 5 * SAMPLE_RATE  # long utterances: partials decode only the last 5 s (display only)
PARTIAL_SNAP_FRAMES = 20  # ...cut at the quietest frame in the window's first 640 ms
RETRY_S = (1.0, 2.0, 5.0, 10.0)  # reopen back-off after a failed open
SILENT_MIC_S = 3.0  # only digital zeros this long after opening: say so
IDLE_BATCH = 6  # nobody talking: wake for every 6th block (~192 ms); while talking: every block
CANDIDATE_SAMPLES = int(0.3 * SAMPLE_RATE)  # dictating: a pause this long may end the segment (PauseCandidate)
EXPECT_SLOP_S = 0.3  # speech that began this soon after Nova stopped expecting it still counts as expected (thread lag)

assert BLOCK == FRAME  # one mic block = one VAD frame


class Source(Protocol):
    """Where audio comes from: the Mic, or a WavFeed in tests and benchmarks."""

    name: str
    setting: str
    latency: float

    @property
    def is_open(self) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def check(self, now: float) -> str | None: ...


@dataclass(frozen=True, eq=False)
class _Job:
    kind: str  # "partial" | "final"
    utterance: int
    start: int
    end: int
    pcm: np.ndarray
    windowed: bool = False

    @property
    def key(self) -> tuple[int, int, int]:
        return self.utterance, self.start, self.end


@dataclass(frozen=True, eq=False)
class _Result:
    job: _Job
    text: str
    stt_ms: float
    error: str | None = None


@dataclass(eq=False)
class _Final:
    """A final-lane decode, started early in a pause or at the endpoint."""

    key: tuple[int, int, int]
    ended: SpeechEnded | None = None  # set when the utterance really ended with this audio
    endpoint_at: float = 0.0
    early: bool = False  # decoding started before the endpoint
    queued: bool = False  # its decode is on the final lane (fix F2: speech nobody addressed may wait for the last look)
    result: _Result | None = None
    announced: bool = False  # published as a PauseCandidate


@dataclass(eq=False)
class _Talk:
    """Per-utterance bookkeeping for traces."""

    started: SpeechStarted
    partials: int = 0
    shown_end: int = 0
    shown_text: str = ""
    next_partial: int = 0
    extra: dict = field(default_factory=dict)
    # Fix F2 (hearing.py): may this speech be for Nova, and how far have partials looked for the name?
    speech_start: int = 0  # sample of the first speech frame
    claimed: bool = True  # a key, a session, the follow-up window... or the name: every decode
    heard: int = 0  # samples after speech_start that a decoded partial covered
    looked: bool = False  # the last look at the name window is queued


class _Lane:
    """One speech-to-text thread with a small queue of waiting jobs."""

    def __init__(self, name: str, stt: Transcriber, deliver: Callable[[_Result], None]) -> None:
        self._stt = stt
        self._deliver = deliver
        self._cv = threading.Condition()
        self._queue: collections.deque[_Job] = collections.deque()
        self._running = False
        self._closed = False
        self.decoded = 0  # running totals for the health line (written on this lane's thread only)
        self.decode_s = 0.0
        self._thread = threading.Thread(target=self._loop, name=f"nova-stt-{name}", daemon=True)
        self._thread.start()

    def busy(self) -> bool:
        with self._cv:
            return self._running or bool(self._queue)

    def offer(self, job: _Job) -> bool:
        """Take the job only if idle (partials: skip rather than queue)."""
        with self._cv:
            if self._running or self._queue:
                return False
            self._queue.append(job)
            self._cv.notify()
            return True

    def put(self, job: _Job, keep: Callable[[_Job], bool]) -> None:
        """Queue the job; waiting jobs that ``keep`` rejects (stale early decodes) are dropped."""
        with self._cv:
            self._queue = collections.deque([waiting for waiting in self._queue if keep(waiting)])
            self._queue.append(job)
            self._cv.notify()

    def close(self, timeout: float = 5.0) -> None:
        with self._cv:
            self._closed = True
            self._queue.clear()
            self._cv.notify()
        self._thread.join(timeout)

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._closed:
                    self._cv.wait()
                if self._closed:
                    return
                job = self._queue.popleft()
                self._running = True
            began = time.perf_counter()
            error = None
            try:
                text = self._stt.transcribe(job.pcm, retry_empty=job.kind == "final")
            except Exception as exc:  # noqa: BLE001 - one bad decode must not kill the lane
                _log.exception("speech-to-text failed")
                text, error = "", f"{type(exc).__name__}: {exc}"
            stt_ms = (time.perf_counter() - began) * 1000
            self.decoded += 1
            self.decode_s += stt_ms / 1000
            with self._cv:
                self._running = False
            self._deliver(_Result(job, text, stt_ms, error))


def _wall(perf: float) -> str:
    """perf_counter seconds -> local ISO time."""
    stamp = time.time() - (time.perf_counter() - perf)
    return datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="milliseconds")


class SpeechWorker:
    def __init__(
        self,
        bus: Bus,
        *,
        load_stt: Callable[[], Transcriber],
        load_vad: Callable[[], Silero],
        vocab: VocabFile | None = None,
        trace: TraceLog | None = None,
        device: str = "default",
        rules: EndpointRules | None = None,
        source: Callable[[Ring, threading.Event], Source] | None = None,
        name_window_s: float = 1.25,
        short_s: float = 2.5,
        expecting: bool = True,
    ) -> None:
        self._bus = bus
        self._load_stt = load_stt
        self._load_vad = load_vad
        self._vocab = vocab
        self._trace = trace
        self._rules = rules or EndpointRules()
        self._idle_rules = unaddressed(self._rules)  # no key held, no session listening: capped at 10 s
        self._wake = threading.Event()
        self._ring = Ring(wake=self._wake)
        self._source: Source = (source or (lambda ring, wake: Mic(ring, wake, device)))(self._ring, self._wake)
        self._ep = Endpointer(self._rules, clock=self._time_of)
        self._gate = EnergyGate()
        self._vad: Silero | None = None
        self._stt: Transcriber | None = None
        self._partial_lane: _Lane | None = None
        self._final_lane: _Lane | None = None
        self._results: collections.deque[_Result] = collections.deque()
        self._finals: dict[tuple[int, int, int], _Final] = {}
        self._talks: dict[int, _Talk] = {}
        self._pos = 0
        # Requests from other threads: plain attribute writes, then a wake-up.
        self._enabled = True
        self._locked = False
        self._device = device
        self._device_changed = False
        self._end_requested = False
        self._cancel_requested = False
        self._held = False
        self._attentive = False
        self._dictating = False  # requested (any thread)
        self._talking = False  # a talk session listens (any thread)
        # Fix F2: is anyone expecting speech (Triggers pushes it), and does a partial start with the name? With
        # nothing pushed (`nova listen`, the bench) everything is expected, as before.
        self._expecting = expecting
        self._unexpected_at = float("-inf")  # when expecting last went off (perf_counter)
        self._named: Callable[[str], bool] | None = None
        self._window_s = name_window_s
        self._short_s = short_s
        self._dictation_rules = False  # in effect (worker thread)
        self._idle = True
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="nova-speech", daemon=True)
        # Mic state (worker thread only).
        self._retry_at = 0.0
        self._failures = 0
        self._last_error = ""
        self._opened_at = 0.0
        self._heard_sound = False
        self._warned_silent = False
        self._why_next = "listening"
        # Counters for `nova listen`, the bench and the health line.
        self._utterances = 0
        self._skipped = 0
        self.frames = 0
        self.vad_frames = 0
        self.ready = threading.Event()
        self.failed: str | None = None

    # --- control (any thread) ---------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def close(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        self._wake.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def set_enabled(self, on: bool) -> None:
        self._enabled = bool(on)
        self._wake.set()

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self._wake.set()

    def set_device(self, device: str) -> None:
        if device != self._device:
            self._device = device
            self._device_changed = True
            self._wake.set()

    def end_now(self) -> None:
        """Key release: finish the current utterance now (no-op if nobody is talking)."""
        self._end_requested = True
        self._wake.set()

    def cancel(self) -> None:
        """Esc / double-tap: drop the current utterance; no text follows (SpeechEnded reason "cancel")."""
        self._cancel_requested = True
        self._wake.set()

    def set_held(self, held: bool) -> None:
        """Push-to-talk key down: pauses don't end the utterance; ``end_now`` on release does."""
        self._held = bool(held)
        self._wake.set()

    def set_attentive(self, on: bool) -> None:
        """A session is waiting for speech: run Silero on every frame and wake per block."""
        self._attentive = bool(on)
        self._wake.set()

    def set_dictating(self, on: bool) -> None:
        """Dictation: segments end on 600 ms pauses with no cap (SPEC §11), and a pause that may end one is
        announced (PauseCandidate) so cleanup can start early."""
        self._dictating = bool(on)
        self._wake.set()

    def set_talking(self, on: bool) -> None:
        """A talk session: pieces of speech end on the talk endpoint (``vad.TALK_RULES``) so clauses act sooner."""
        self._talking = bool(on)
        self._wake.set()

    def set_expecting(self, on: bool) -> None:
        """May speech now be for Nova without the name (a key, a session, the follow-up window, a command running,
        always-listening...)? If not, speech gets partials only while the name can still come and a final only if
        short (hearing.py). Speech already claimed stays claimed."""
        if not on and self._expecting:
            self._unexpected_at = time.perf_counter()
        self._expecting = bool(on)
        self._wake.set()

    def set_named(self, named: Callable[[str], bool]) -> None:
        """Does a partial start with the wake name? (Called on the speech thread with corrected text.)"""
        self._named = named

    def set_hearing(self, name_window_s: float, short_s: float) -> None:
        self._window_s, self._short_s = name_window_s, short_s

    @property
    def idle(self) -> bool:
        """Nobody talking and no final pending (updated by the worker every loop)."""
        return self._idle

    @property
    def source(self) -> Source:
        return self._source

    @property
    def decodes(self) -> Decodes:
        """Running totals for the health line (any thread; each number is written by one thread)."""
        partial, final = self._partial_lane, self._final_lane
        return Decodes(
            utterances=self._utterances,
            partials=partial.decoded if partial else 0,
            finals=final.decoded if final else 0,
            partial_s=partial.decode_s if partial else 0.0,
            final_s=final.decode_s if final else 0.0,
            skipped=self._skipped,
        )

    # --- the worker thread ---------------------------------------------------------------

    def _run(self) -> None:
        try:
            began = time.perf_counter()
            self._vad = self._load_vad()
            self._stt = self._load_stt()
            load_ms = (time.perf_counter() - began) * 1000
        except Exception as error:  # noqa: BLE001 - reported on the bus
            _log.exception("speech models failed to load")
            self.failed = f"speech models failed to load: {error}"
            self._bus.publish(SpeechReady(False, self.failed))
            self.ready.set()
            return
        self._partial_lane = _Lane("partial", self._stt, self._deliver)
        self._final_lane = _Lane("final", self._stt, self._deliver)
        self._bus.publish(SpeechReady(True, self._stt.name, load_ms))
        self.ready.set()
        try:
            while not self._stopping.is_set():
                self._wake.wait(0.25)
                self._wake.clear()
                try:
                    self._step()
                except Exception:  # noqa: BLE001 - a bug must not leave Nova deaf: drop the utterance, keep going
                    _log.exception("speech worker error; dropping the current utterance")
                    self._recover()
        finally:
            self._shutdown()

    def _step(self) -> None:
        self._sync_source(time.perf_counter())
        self._dictation_rules = self._dictating
        addressed = self._held or self._attentive  # a key or a session: the full 30 s, also from mid-utterance on
        if self._dictating:
            wanted = DICTATION_RULES
        elif self._talking:
            wanted = TALK_RULES
        else:
            wanted = self._rules if addressed else self._idle_rules
        if wanted is not self._ep.rules:
            self._ep.set_rules(wanted)
        if self._held:
            if not self._ep.held:
                self._ep.listen_now()  # a new press: no quiet to wait for after the last release
            self._ep.held = True  # a press takes effect before this audio is read...
        if self._source.is_open:
            self._read_audio()
        if self._cancel_requested:
            self._cancel_requested = False
            self._end_requested = False
            self._cancel_utterance()
        if self._end_requested:
            self._end_requested = False
            ended = self._ep.end_now()
            if ended is not None:
                self._on_vad_event(ended)
        self._ep.held = self._held  # ...a release after it, so the release (not a pause) ends the utterance
        self._take_results()
        self._idle = (
            self._ep.active is None
            and not self._results
            and all(final.ended is None for final in self._finals.values())
        )

    def _recover(self) -> None:
        try:
            self._cancel_utterance()
        except Exception:  # noqa: BLE001
            _log.exception("could not cancel the utterance")
            self._ep = Endpointer(self._rules, clock=self._time_of)
        self._finals.clear()
        self._talks.clear()
        self._pos = self._ring.end
        self._stopping.wait(0.2)  # never spin on a repeating error

    def _shutdown(self) -> None:
        if self._source.is_open:
            self._close_source("Nova stopped listening")
        for lane in (self._partial_lane, self._final_lane):
            if lane is not None:
                lane.close()

    # mic open / close -------------------------------------------------------------------

    def _sync_source(self, now: float) -> None:
        source = self._source
        if self._device_changed:
            self._device_changed = False
            if isinstance(source, Mic):
                source.setting = self._device
                if source.is_open:
                    self._close_source("switching mic")
                    self._why_next = "mic setting changed"
                    self._retry_at = 0.0
        want_open = self._enabled and not self._locked
        if source.is_open and not want_open:
            self._close_source("Nova is off" if not self._enabled else "screen locked")
            self._why_next = "Nova is on" if not self._enabled else "screen unlocked"
            self._retry_at = 0.0
            return
        if not source.is_open:
            if want_open and now >= self._retry_at:
                self._open_source()
            return
        reason = source.check(now)
        if reason is not None:
            _log.warning("reopening the mic: %s", reason)
            self._close_source(reason)
            self._why_next = reason
            self._open_source()
            return
        if not self._heard_sound and not self._warned_silent and now - self._opened_at > SILENT_MIC_S:
            self._warned_silent = True
            self._bus.publish(MicChanged(True, source.name, "the mic sends only silence: muted, or blocked in Windows privacy settings?",
                                         self._fallback()))

    def _open_source(self) -> None:
        source = self._source
        try:
            source.open()
        except MicError as error:
            delay = RETRY_S[min(self._failures, len(RETRY_S) - 1)]
            self._failures += 1
            self._retry_at = time.perf_counter() + delay
            message = str(error)
            if message != self._last_error:
                self._last_error = message
                _log.warning("mic: %s (retrying)", message)
                self._bus.publish(MicChanged(False, source.setting, message))
            return
        self._failures = 0
        self._last_error = ""
        self._pos = self._ring.end
        self._opened_at = time.perf_counter()
        self._heard_sound = False
        self._warned_silent = False
        self._gate = EnergyGate()
        if self._vad is not None:
            self._vad.reset()
        self._bus.publish(MicChanged(True, source.name, self._why_next, self._fallback()))

    def _fallback(self) -> str:
        """The configured mic Windows doesn't have right now (the default stands in), or ""."""
        return self._source.setting if getattr(self._source, "fallback", False) else ""

    def _close_source(self, why: str) -> None:
        self._cancel_utterance()
        self._source.close()
        self._bus.publish(MicChanged(False, self._source.name, why))

    def _cancel_utterance(self) -> None:
        ended = self._ep.cancel()
        if ended is not None:
            self._on_vad_event(ended)

    # audio --------------------------------------------------------------------------------

    def _time_of(self, pos: int) -> float:
        end, at = self._ring.arrival
        return at - (end - pos) / SAMPLE_RATE - self._source.latency

    def _read_audio(self) -> None:
        ring = self._ring
        if ring.end - self._pos > ring.capacity - FRAME:
            _log.warning("speech worker fell %.1f s behind; skipping ahead", (ring.end - self._pos) / SAMPLE_RATE)
            self._cancel_utterance()
            self._pos = ring.end
        vad = self._vad
        assert vad is not None
        loudest = -1.0  # for the island's waveform, while a session listens
        while ring.end - self._pos >= FRAME:
            pos = self._pos
            frame = ring.read(pos, pos + FRAME)
            if frame is None:
                self._pos = ring.end
                return
            self._pos = pos + FRAME
            energy = float(np.dot(frame, frame)) / FRAME
            loudest = max(loudest, energy)
            if energy > 0.0:
                self._heard_sound = True
            self.frames += 1
            if self._gate.check(energy, busy=self._ep.listening or self._attentive):
                self.vad_frames += 1
                p = vad.probability(frame)
            else:
                vad.skip(frame)
                p = 0.0
            event = self._ep.push(pos, frame, p)
            if event is not None:
                self._on_vad_event(event)
            self._schedule()
        if self._attentive and loudest >= 0.0:
            self._bus.publish(MicLevel(level_of(loudest)))
        # Wake per block once speech may be starting (endpoints stay exact); in batches otherwise.
        ring.wake_at = self._pos + FRAME * (1 if self._ep.listening or self._attentive else IDLE_BATCH)

    def _on_vad_event(self, event: SpeechStarted | SpeechEnded) -> None:
        if isinstance(event, SpeechStarted):
            utt = self._ep.active
            assert utt is not None
            # Judged by when he began, like the gate: speech that began before expecting went off still counts.
            claimed = self._claimed_now() or event.at <= self._unexpected_at + EXPECT_SLOP_S
            self._talks[event.utterance] = _Talk(event, next_partial=utt.speech_start + PARTIAL_EVERY,
                                                 speech_start=utt.speech_start, claimed=claimed)
            self._utterances += 1
            self._bus.publish(event)
            return
        self._bus.publish(event)
        stale = [key for key, final in self._finals.items() if key[0] == event.utterance and final.ended is None]
        if event.reason == "cancel":
            for key in stale:
                del self._finals[key]
            self._talks.pop(event.utterance, None)
            return
        talk = self._talks.get(event.utterance)
        if talk is not None and (event.reason == "key" or self._claimed_now()):
            talk.claimed = True
        key = (event.utterance, event.start, event.end)
        final = self._finals.get(key)
        for other in stale:
            if other != key:
                del self._finals[other]
        if final is None:
            final = _Final(key)
            self._finals[key] = final
        else:
            final.early = True
        final.ended = event
        final.endpoint_at = time.perf_counter()
        self._settle(final)

    def _claimed_now(self) -> bool:
        return self._expecting or self._held or self._attentive or self._dictating or self._talking

    def _verdict(self, talk: _Talk, speech_end: int) -> FinalVerdict:
        return final_verdict(claimed=talk.claimed, speech_s=(speech_end - talk.speech_start) / SAMPLE_RATE,
                             heard_s=talk.heard / SAMPLE_RATE, window_s=self._window_s, short_s=self._short_s)

    def _schedule(self) -> None:
        utt = self._ep.active
        if utt is None:
            return
        talk = self._talks.get(utt.id)
        if talk is not None and not talk.claimed:
            if self._claimed_now():
                talk.claimed = True  # a key went down mid-sentence, a session opened...
            else:
                self._last_look(utt, talk)
        pause = self._ep.final_range()
        if pause is not None:
            key = (utt.id, *pause)
            if key not in self._finals:
                for other in [k for k, f in self._finals.items() if k[0] == utt.id and f.ended is None]:
                    del self._finals[other]
                if talk is not None and self._verdict(talk, utt.speech_end) is not FinalVerdict.KEEP:
                    return  # long, and nobody addressed it (yet): no early decode, the endpoint decides
                self._finals[key] = _Final(key, queued=True)
                assert self._final_lane is not None
                self._final_lane.put(_Job("final", *key, pcm=self._ep.audio(*pause)), self._wanted)
            self._candidate(self._finals[key])
            return  # nothing new to show during a pause
        lane = self._partial_lane
        # Partials only while words are coming: in a pause a new one would just compete with the early final.
        if talk is None or lane is None or utt.silence > 0 or utt.end < talk.next_partial or lane.busy():
            return
        if not wants_partial(claimed=talk.claimed, end_s=(utt.end - talk.speech_start) / SAMPLE_RATE,
                             heard_s=talk.heard / SAMPLE_RATE, window_s=self._window_s):
            return
        start, windowed = utt.start, False
        if utt.end - utt.start > PARTIAL_WINDOW:
            start, windowed = self._quiet_cut(utt.end - PARTIAL_WINDOW), True
        if lane.offer(_Job("partial", utt.id, start, utt.end, self._ep.audio(start, utt.end), windowed)):
            talk.next_partial = utt.end + PARTIAL_EVERY

    def _last_look(self, utt, talk: _Talk) -> None:
        """Speech nobody addressed reached the end of the name window: decode exactly up to it, queued (a busy lane
        must not skip it), so the final's verdict never depends on which partial happened to run."""
        window = int(self._window_s * SAMPLE_RATE)
        end = talk.speech_start + window
        if talk.looked or talk.heard >= window or utt.end < end or self._partial_lane is None:
            return
        talk.looked = True
        self._partial_lane.put(_Job("partial", utt.id, utt.start, end, self._ep.audio(utt.start, end)), _keep)

    def _wanted(self, job: _Job) -> bool:
        """Still worth decoding: a real final, or the early decode of the current pause."""
        return job.key in self._finals

    def _quiet_cut(self, target: int) -> int:
        """Window start for a long partial: the quietest frame near ``target`` (fewest cut words)."""
        utt = self._ep.active
        assert utt is not None
        probs = self._ep.probabilities
        first = max(0, (target - utt.start) // FRAME)
        last = min(len(probs), first + PARTIAL_SNAP_FRAMES)
        best = min(range(first, last), key=probs.__getitem__) if last > first else first
        return utt.start + best * FRAME

    # results ------------------------------------------------------------------------------

    def _deliver(self, result: _Result) -> None:  # lane threads
        self._results.append(result)
        self._wake.set()

    def _take_results(self) -> None:
        while self._results:
            result = self._results.popleft()
            job = result.job
            if job.kind == "partial":
                text = self._fixed(result.text)
                self._looked_at(job, text)
                self._show(job, text)
                continue
            final = self._finals.get(job.key)
            if final is None:
                continue  # speech resumed after that pause; a newer decode replaced it
            final.result = result
            if final.ended is not None:
                self._settle(final)
            else:
                self._show(job, self._fixed(result.text))  # an early decode in a pause: refresh the live words
                self._candidate(final)

    def _fixed(self, text: str) -> str:
        return self._vocab.current().correct(text).text if self._vocab is not None and text else text

    def _looked_at(self, job: _Job, text: str) -> None:
        """A partial came back: the name window is covered this far, and the name may be in it."""
        talk = self._talks.get(job.utterance)
        if talk is None or job.windowed:
            return
        talk.heard = max(talk.heard, job.end - talk.speech_start)
        if not talk.claimed and text and self._named is not None and self._named(text):
            talk.claimed = True
        for final in [f for k, f in self._finals.items() if k[0] == job.utterance]:
            if final.ended is not None:
                self._settle(final)  # a final waiting for this look

    def _settle(self, final: _Final) -> None:
        """The utterance ended: decode its final and hand it on, drop it, or wait for the last look at the name window
        (no decode meanwhile: a long utterance nobody addressed must not cost a final when the CPU is short)."""
        ended = final.ended
        assert ended is not None
        talk = self._talks.get(ended.utterance)
        verdict = FinalVerdict.KEEP if talk is None else self._verdict(talk, ended.speech_end)
        if verdict is FinalVerdict.DROP:
            self._finals.pop(final.key, None)  # a queued early decode goes too (``_wanted``)
            self._skip(ended, talk)
        elif verdict is FinalVerdict.KEEP:
            if final.result is not None:
                self._emit_final(final)
            elif not final.queued:
                final.queued = True
                assert self._final_lane is not None
                self._final_lane.put(_Job("final", *final.key, pcm=ended.pcm), self._wanted)

    def _skip(self, ended: SpeechEnded, talk: _Talk | None) -> None:
        """Nobody addressed it, it was long and the name window had no name: no final (fix F2). The trace gets a
        count, never words."""
        self._talks.pop(ended.utterance, None)
        self._skipped += 1
        if self._trace is None:
            return
        speech_ms = (ended.speech_end - talk.speech_start) * 1000 / SAMPLE_RATE if talk else None
        self._trace.write(kind="skipped", utterance=ended.utterance, reason=ended.reason,
                          speech_end=_wall(ended.speech_end_at),
                          speech_ms=round(speech_ms) if speech_ms is not None else None,
                          partials=talk.partials if talk else 0)

    def _candidate(self, final: _Final) -> None:
        """Dictating and the pause is long enough: say what this segment will be if he stays quiet."""
        if not self._dictation_rules or final.announced or final.result is None or final.ended is not None:
            return
        utt = self._ep.active
        if utt is None or utt.id != final.key[0] or utt.silence < CANDIDATE_SAMPLES:
            return
        final.announced = True
        raw = final.result.text
        text = self._vocab.current().correct(raw).text if self._vocab is not None and raw else raw
        if text:
            self._bus.publish(PauseCandidate(utt.id, text, raw))

    def _show(self, job: _Job, text: str) -> None:
        utt = self._ep.active
        talk = self._talks.get(job.utterance)
        if utt is None or utt.id != job.utterance or talk is None or job.end <= talk.shown_end:
            return
        talk.shown_end = job.end
        if text and text != talk.shown_text:
            talk.shown_text = text
            talk.partials += 1
            self._bus.publish(PartialTranscript(job.utterance, text, job.windowed, talk.claimed))

    def _emit_final(self, final: _Final) -> None:
        self._finals.pop(final.key, None)
        result, ended = final.result, final.ended
        assert result is not None and ended is not None
        raw = result.text
        began = time.perf_counter()
        changes: tuple[tuple[str, str], ...] = ()
        text = raw
        if self._vocab is not None and raw:
            corrected = self._vocab.current().correct(raw)
            text, changes = corrected.text, corrected.changes
        now = time.perf_counter()
        vocab_ms = (now - began) * 1000
        final_ms = (now - ended.speech_end_at) * 1000
        audio_ms = len(ended.pcm) * 1000 / SAMPLE_RATE
        self._bus.publish(
            FinalTranscript(ended.utterance, text, raw, ended.reason, result.stt_ms, final_ms, audio_ms, final.early)
        )
        talk = self._talks.pop(ended.utterance, None)
        if self._trace is None:
            return
        record = {
            "kind": "utterance",
            "utterance": ended.utterance,
            "source": "wav" if self._source.setting == "wav" else "mic",
            "device": self._source.name,
            "speech_end": _wall(ended.speech_end_at),
            "reason": ended.reason,
            "audio_ms": round(audio_ms),
            "speech_ms": round((ended.speech_end_at - talk.started.at) * 1000) if talk else None,
            "stt_ms": round(result.stt_ms, 1),
            "final_ms": round(final_ms, 1),
            "endpoint_ms": round((final.endpoint_at - ended.speech_end_at) * 1000, 1),
            "wait_ms": round((now - final.endpoint_at) * 1000, 1),
            "early_decode": final.early,
            "partials": talk.partials if talk else 0,
            "vocab_ms": round(vocab_ms, 2),
            "stt": self._stt.name if self._stt else "",
            "raw_text": raw,
            "text": text,
            "changes": [list(change) for change in changes],
        }
        if result.error:
            record["error"] = result.error
        self._trace.write(**record)


def _keep(_job: _Job) -> bool:
    return True


def standard_worker(
    bus: Bus,
    *,
    vocab: VocabFile | None,
    trace: TraceLog | None,
    device: str = "default",
    source: Callable[[Ring, threading.Event], Source] | None = None,
    name_window_s: float = 1.25,
    short_s: float = 2.5,
) -> SpeechWorker:
    """The worker with Nova's own models (Parakeet + Silero from models/)."""

    def load_stt() -> Transcriber:
        from .stt import parakeet

        return parakeet.load(paths.MODELS)

    return SpeechWorker(
        bus,
        load_stt=load_stt,
        load_vad=lambda: Silero(paths.MODELS / "silero" / "silero_vad.onnx"),
        vocab=vocab,
        trace=trace,
        device=device,
        source=source,
        name_window_s=name_window_s,
        short_s=short_s,
    )
