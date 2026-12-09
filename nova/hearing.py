"""Which decodes run for speech nobody addressed (fix F2, SPEC §4). Pure.

"Claimed" speech: a key held, a session or dictation open, a question or confirm waiting, the follow-up window, a
command running, numbers or steady scrolling on screen, always-listening on, or the name heard in a partial. It gets
every partial and its final, exactly as before F2.

Everything else is room chatter or the speakers until the name shows up:
- partials decode only while the name can still come: up to ``window_s`` after speech start (the worker adds one
  last look that ends at the window, so a busy partial lane can't skip it);
- the final decodes only if the utterance was short (``short_s``), so "Nova?" and "Nova, open Chrome" never depend
  on a partial landing; long chatter costs a few partials and nothing else.

``window_s`` and ``short_s`` are settings (``audio.name_window_s``, ``audio.short_s``); their source is in
``config.py``. Times are seconds of audio from speech start, not wall time.
"""

from __future__ import annotations

from enum import Enum


class FinalVerdict(Enum):
    KEEP = "keep"  # decode it and hand it on
    DROP = "drop"  # nobody addressed it: no final
    WAIT = "wait"  # not yet: the last look at the window says whether the name was there (no decode meanwhile)


def wants_partial(*, claimed: bool, end_s: float, heard_s: float, window_s: float) -> bool:
    """Decode a partial whose audio ends ``end_s`` after speech start? ``heard_s``: how far partials already looked."""
    if claimed:
        return True
    return heard_s < window_s and end_s <= window_s


def final_verdict(*, claimed: bool, speech_s: float, heard_s: float, window_s: float, short_s: float) -> FinalVerdict:
    """The final of an utterance that lasted ``speech_s`` (speech start to speech end)."""
    if claimed or speech_s <= max(short_s, 0.0) or speech_s <= window_s:
        return FinalVerdict.KEEP
    return FinalVerdict.DROP if heard_s >= window_s else FinalVerdict.WAIT
