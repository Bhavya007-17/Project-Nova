"""Bus events shared across Nova. Frozen dataclasses only."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

    from .config import Settings


@dataclass(frozen=True)
class ConfigChanged:
    """settings.yaml loaded with new values."""

    settings: Settings


@dataclass(frozen=True)
class ConfigInvalid:
    """settings.yaml could not be used; Nova keeps the last good settings (the defaults if none loaded yet)."""

    path: str
    error: str
    using_defaults: bool = False


@dataclass(frozen=True)
class PowerChanged:
    """Tray On/Off. Off closes the mic."""

    on: bool


# --- speech (Stage 01). Times are time.perf_counter() seconds; positions are sample indexes. ---


@dataclass(frozen=True)
class SpeechReady:
    """The speech models finished loading (ok) or could not load (detail says why)."""

    ok: bool
    detail: str
    load_ms: float = 0.0


@dataclass(frozen=True)
class MicChanged:
    """The mic opened or closed; ``why`` is plain words for the console / island."""

    open: bool
    device: str
    why: str
    fallback: str = ""  # open on the Windows default because this configured mic wasn't found (fix F2)


@dataclass(frozen=True)
class SpeechStarted:
    utterance: int
    at: float  # when the first speech frame was captured


@dataclass(frozen=True, eq=False)
class SpeechEnded:
    """Every SpeechStarted is followed by exactly one SpeechEnded.

    reason: "silence" (endpoint), "key" (key release / end_now), "cap" (30 s), "cancel" (mic closed; no text follows).
    """

    utterance: int
    reason: str
    pcm: np.ndarray  # 16 kHz mono float32: exactly what goes to speech-to-text
    start: int
    end: int
    speech_end: int
    speech_end_at: float  # when speech ended (key release counts as the end)


@dataclass(frozen=True)
class PartialTranscript:
    """Live words while talking. Display only: partials never execute."""

    utterance: int
    text: str
    windowed: bool = False  # only the last few seconds were decoded (show "…" in front)
    claimed: bool = True  # fix F2: a key, a session, the follow-up window... or the name: this may be for Nova


@dataclass(frozen=True)
class PauseCandidate:
    """Dictating: he has paused long enough that this may be the end of a segment, and this is the text it will
    have if he stays quiet (the decode the final will reuse). Lets cleanup start before the segment ends."""

    utterance: int
    text: str  # after vocab fix-up
    raw_text: str


@dataclass(frozen=True)
class FinalTranscript:
    utterance: int
    text: str  # after vocab fix-up
    raw_text: str  # straight from speech-to-text
    reason: str  # how the utterance ended (see SpeechEnded)
    stt_ms: float  # decode time
    final_ms: float  # speech end -> text ready
    audio_ms: float
    early: bool = False  # decoding started in the pause, before the endpoint fired


# --- triggers and states (Stage 02). ``at`` = time.perf_counter() seconds. ---


@dataclass(frozen=True)
class StateChanged:
    """Every state-machine transition (SPEC §5); drives the island."""

    old: str
    new: str
    why: str
    trigger: str | None  # copilot | chord | wake | named
    at: float


@dataclass(frozen=True)
class PreloadHint:
    """A command may be coming: warm the LLM (Stage 05).

    reason: key | wake | speech (inside a key session) | follow-up | always (always-listening chatter: ignored)."""

    reason: str
    at: float


@dataclass(frozen=True)
class Gated:
    """The gate's verdict on a final. Accepted (and not wake_only) = a command for the brain."""

    utterance: int
    accepted: bool
    via: str  # accepted: key | wake | follow-up | always; ignored: the reason
    text: str  # what to act on (wake name stripped)
    heard: str
    why: str
    safe_only: bool  # always-listening: only safe actions may run
    wake_only: bool  # only the name: Nova is listening for the command
    at: float
    # Talk sessions (Stage 07b). Defaulted so every positional constructor above keeps working.
    talk: bool = False  # a clause of a talk session: no name needed
    request: bool = True  # worded as a request (verb first or a polite frame); False: an unsure plan is dropped quietly
    clause: int = 0  # which clause of the final, 0-based
    waited: float | None = None  # seconds it waited in the queue behind earlier clauses


@dataclass(frozen=True)
class TalkChanged:
    """A talk session (SPEC §5) opened, closed, or its idle clock moved. The island shows listening between its clauses."""

    what: str  # opened | closed | paused | resumed | closing
    # opened: copilot | chord | wake | named · closed: phrase | tap | Esc | stop button | idle | off | asleep |
    # voice mode | teaching · paused: running | dictating · resumed: done | ignored | name · closing: idle
    why: str
    closes_at: float | None  # perf_counter time it closes if nothing happens; None = clock paused, or closed
    at: float


@dataclass(frozen=True)
class ClausesSkipped:
    """A talk session's queue stopped (failed step, declined / timed-out Confirm, stop, Esc, too old)."""

    texts: tuple[str, ...]  # the clause texts that won't run, in order
    why: str
    at: float


@dataclass(frozen=True)
class TalkEndRequested:
    """The brain ran the closing phrase (listening end_session): the controller closes the talk."""

    why: str = "phrase"


@dataclass(frozen=True)
class CommandFinished:
    """The brain / executor finished the last accepted command (Stage 02: a stub).

    detail = the island's short result ("Opened HW 5 – Thermo"); skill = a learned skill ran (⚡);
    hold = an answer to read ("Nothing due today — next: …"): Done stays up this long instead of 1.5 s.
    """

    ok: bool
    detail: str = ""
    skill: bool = False
    hold: float = 0.0


WARMING = "Warming up…"


@dataclass(frozen=True)
class BrainProgress:
    """The brain moved on: acting / confirm / clarify / passthrough / teaching / dictating / idle.

    The controller feeds it to the state machine, which ignores moves it doesn't allow.
    why = island text where a state has one (passthrough: "Claude voice").

    "warming" is not a state: still thinking, but the local model is cold and loading first (15 s+); the island says
    WARMING instead of his words, and the controller gives the thinking deadline room for the load. "thinking" once
    the load is done: the answer's own deadline starts then, and the island shows his words again.
    """

    state: str
    why: str = ""
    choices: tuple[str, ...] = ()  # clarify: the choices on screen (the state machine lets other words move on)


BRAIN_OFFLINE = "Brain offline: simple commands still work"
BRAIN_SHORT = "Brain offline"  # the island after it has said BRAIN_OFFLINE once since the last change


@dataclass(frozen=True)
class BrainStatus:
    """What the local model can do now (fix F1): ready | warming | offline. Published only when it changes.

    why = what answers ("llama-server from disk", "Ollama") or, offline, why it can't. A Tier 1 request while
    offline ends at once with BRAIN_OFFLINE; the island says it in full once per change, BRAIN_SHORT after.
    """

    state: str
    why: str = ""

    @property
    def line(self) -> str:
        """The tray tooltip's and `nova doctor`'s line."""
        if self.state == "offline":
            return f"{BRAIN_OFFLINE} ({self.why})" if self.why else BRAIN_OFFLINE
        head = "Brain warming up" if self.state == "warming" else "Brain ready"
        return f"{head} ({self.why})" if self.why else head


# --- the island (Stage 03): what the brain shows, and what he does in it. ---


@dataclass(frozen=True)
class MicLevel:
    """Mic loudness 0..1 for the island's waveform, ~30x a second while a session listens."""

    level: float


@dataclass(frozen=True)
class StepsChanged:
    """Acting: the plan's steps for the island's step line ("Chrome → Canvas → Today"); active = running step."""

    steps: tuple[str, ...]
    active: int = 0


@dataclass(frozen=True)
class Asking:
    """Published right before Confirm / Clarify: the exact action ("Submit 'HW 5' on Canvas?"),
    or a question with up to 4 choices ("the second one" / a click / a number key picks one)."""

    kind: str  # confirm | clarify
    question: str
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class JobChip:
    """A background job's chip beside the island (Stage 09). status: working | done | failed | gone (removes it)."""

    id: str
    text: str  # "Claude · HW 5"
    status: str = "working"


@dataclass(frozen=True)
class PinToggled:
    """Ctrl + Copilot: keep the island on screen as a small status pill, or stop."""

    at: float


@dataclass(frozen=True)
class IslandAction:
    """He answered in the island without speaking (the island never takes focus; keys come from the hook).

    what: yes | no | choice (index = 0-based) | retry | show-me | chip (chip = its id) | stop-session (closes the
    talk session like Esc) | stop / do-it (guide mode's buttons: end the guide, or
    let Nova do the rest). via: click | key.
    """

    what: str
    at: float
    index: int = -1
    chip: str = ""
    via: str = "click"


@dataclass(frozen=True)
class DictationChanged:
    """Locked dictation on (double-tap) or off (tap / Esc). Stage 07 types it."""

    on: bool
    why: str
    at: float


@dataclass(frozen=True)
class DictatedText:
    utterance: int
    text: str
    at: float


@dataclass(frozen=True)
class DictationTyped:
    """A dictated segment was typed (ok), or couldn't be and was saved (note says what to do)."""

    utterance: int | None
    text: str  # what was typed / saved, cleaned
    ok: bool = True
    note: str = ""


@dataclass(frozen=True)
class AnswerHeard:
    """What he said while Nova asked (Confirm / Clarify)."""

    utterance: int
    text: str
    at: float


@dataclass(frozen=True)
class SessionCancelled:
    why: str  # Esc | No (island button) | Stop (guide button) | superseded | no answer | timed out
    at: float


@dataclass(frozen=True)
class PassthroughStopped:
    why: str
    at: float


@dataclass(frozen=True)
class AlwaysListeningChanged:
    """Tray toggle (also saved to settings.yaml when possible)."""

    on: bool


@dataclass(frozen=True)
class SleepRequested:
    """ "stop listening" / "wake up": only the name or the key count while asleep (SPEC §5)."""

    on: bool


@dataclass(frozen=True)
class MarksShown:
    """Numbers (or a grid) to draw over a monitor (SPEC §8.1). Physical pixels; the overlay maps them to its screen."""

    device: str  # the monitor's device name, as Windows reports it
    monitor: tuple[int, int, int, int]
    tags: tuple[tuple[int, tuple[int, int, int, int]], ...]
    cells: tuple[tuple[int, tuple[int, int, int, int]], ...] = ()
    note: str = ""


@dataclass(frozen=True)
class MarksHidden:
    why: str  # acted | hide numbers | esc | timed out | ...


@dataclass(frozen=True)
class MarksHide:
    """Asked to hide the numbers (Esc while they show)."""

    why: str


@dataclass(frozen=True)
class GuideRing:
    """Ring one control for his own click (guide mode, Stage 07d). Physical pixels, like ``MarksShown``."""

    device: str
    monitor: tuple[int, int, int, int]
    box: tuple[int, int, int, int]
    caption: str = ""


@dataclass(frozen=True)
class GuideHidden:
    why: str  # guide | timed out | ...


@dataclass(frozen=True)
class Guiding:
    """Guide mode's island line (Stage 07d): ``on`` with a caption ("2 · Click “Word wrap”") for each ringed step, a
    ``note`` alone for a nudge or a wrong click (the caption stays), ``on=False`` when Nova acts or the guide ends."""

    on: bool
    caption: str = ""
    note: str = ""


@dataclass(frozen=True)
class TaskRunning:
    """A task (Stage 07d) runs in this mode (do | guide), or ended (""): while it runs, "just do it" / "next" /
    "where?" steer it instead of queueing or interrupting."""

    mode: str


@dataclass(frozen=True)
class TaskSteered:
    """He steered the running task by voice: do | guide | next | where."""

    what: str
    at: float


@dataclass(frozen=True)
class SteadyScroll:
    """Steady scrolling started / stopped (the gate lets a bare "stop" through while it runs)."""

    on: bool
