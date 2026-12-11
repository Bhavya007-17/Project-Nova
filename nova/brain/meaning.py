"""Click by meaning (SPEC §7.4, Stage 07d): when click-by-name finds nothing or a tie, Tier 1 reads the window's rows
and answers ``ui_click{element: N}`` with its confidence. ``nova.actions.pointing`` decides what to do with that
(sure → click after the risk check; unsure → numbers on at most 3 rows; nothing → the old way).

Same model, same static prefix as planning: only the request's own part differs ("said" + "ui"), so llama-server's
prompt cache keeps the ~4k-token prefix and the call reads only the rows.

Fix F4: a click's model rung asks only a model that is loaded on the GPU (``Tier1.ready``), and only for as long as
the click has left (``budget_s``); otherwise numbers come straight away. ``page_asker`` is the same for Chrome: the
page map's best rows when its own ranking missed ("page" in the request, ``page_click{element: N}`` back).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from ..actions import rows
from ..actions.pointing import BLIND, Blind
from ..config import Llm
from ..governor import Choice
from . import eyes
from .llm import LLMError, Reply
from .tier1 import Seen, Thought

_log = logging.getLogger(__name__)

LEAST_S = 0.4  # less left of a click's budget than this: no model (a warm pick is 0.45-0.8 s on the GPU)
CHROME = "Google Chrome"
LOOK_S = 3.0  # vision's hard cap on one look (a warm one is ~0.9 s on the GPU); numbers after it either way


class _Thinks(Protocol):
    def ready(self) -> Choice | None: ...

    def think(self, text: str, seen: Seen, *, ui: Sequence[str] | None = None, page: Sequence[str] | None = None,
              choice: Choice | None = None, timeout: float | None = None) -> Thought: ...


def _ready(tier1: _Thinks, budget_s: float | None) -> Choice | None:
    if budget_s is not None and budget_s < LEAST_S:
        _log.info("click by meaning: %.0f ms left, too little for the model", budget_s * 1000)
        return None
    choice = tier1.ready()
    if choice is None:
        _log.info("click by meaning: the model isn't loaded on the GPU")
    return choice


def parse(data: Any, action: str = "ui_click") -> tuple[int, float] | None:
    """The row number and confidence from the model's plan, or None when it didn't pick one row (one ``action``
    step with an element number)."""
    if not isinstance(data, dict) or data.get("kind") != "act":
        return None
    steps = data.get("steps")
    if not isinstance(steps, list) or len(steps) != 1 or not isinstance(steps[0], dict):
        return None
    step = steps[0]
    element = step.get("element")
    if step.get("action") != action or isinstance(element, bool) or not isinstance(element, int):
        return None
    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        confidence = 0.0
    return element, float(confidence)


Answer = tuple[int, float] | None


class _Looks(Protocol):
    @property
    def llm(self) -> Llm: ...

    def ready(self) -> Choice | None: ...

    def look(self, words: str, picture: bytes, choice: Choice, timeout: float) -> Reply: ...


class looker:  # lower case: used like the asker functions, meaning.looker(tier1)
    """``Pointer.sight`` from Tier 1 (fix F6): one point for what he said in the window's picture. ``ready``: vision
    is on and the model is loaded on the GPU (the CPU takes 8-20 s a look); only then does the click ladder look."""

    def __init__(self, tier1: _Looks) -> None:
        self._tier1 = tier1

    def on(self) -> bool:
        """``llm.vision``: off = no look and no word about the GPU (nothing has passed ``nova bench-vision``)."""
        return self._tier1.llm.vision

    def ready(self) -> bool:
        return self.on() and self._tier1.ready() is not None

    def __call__(self, words: str, picture: bytes) -> tuple[int, int] | None:
        choice = self._tier1.ready() if self._tier1.llm.vision else None
        if choice is None:
            raise Blind(BLIND)
        try:
            reply = self._tier1.look(words, picture, choice, LOOK_S)
        except LLMError as error:
            raise Blind(str(error)) from None
        point = eyes.parse(reply.text)
        _log.info("vision: %s in %.0f ms (%d picture tokens)", "a point" if point else "no point", reply.ms,
                  reply.prompt_tokens)
        return point


def asker(tier1: _Thinks, front: Callable[[], str | None] = lambda: None) -> Callable[..., Answer]:
    """``Pointer.meaning`` from Tier 1. ``front``: the app in front, as planning names it."""

    def meaning(name: str, lines: Sequence[str], budget_s: float | None = None) -> Answer:
        choice = _ready(tier1, budget_s)
        if choice is None:
            return None
        thought = tier1.think(f"click {name}", Seen(front=front()), ui=list(lines), choice=choice, timeout=budget_s)
        if thought.error:
            _log.info("click by meaning: no answer (%s)", thought.error)
            return None
        answer = parse(thought.data)
        if answer is not None and 1 <= answer[0] <= len(lines) and answer[1] > 0:
            row = rows.row_name(lines[answer[0] - 1])
            if not any(rows.shares_word(said, row) for said in (name, _named(thought.data))):
                answer = (answer[0], 0.0)  # its confidence is in the request, not the row: numbers, not a click
        _log.info("click by meaning: %r -> %s in %.0f ms (%s rows)", name, answer, thought.ms, len(lines))
        return answer

    return meaning


def page_asker(tier1: _Thinks) -> Callable[[str, Sequence[str], float], Answer]:
    """Chrome's model rung (fix F4): which of the page rows (``pagemap.llm_rows``) ``name`` means. (row, confidence);
    confidence 0 when the row shares no word with what he said or what the model called it; None: no answer."""

    def pick(name: str, lines: Sequence[str], budget_s: float) -> Answer:
        choice = _ready(tier1, budget_s)
        if choice is None:
            return None
        thought = tier1.think(f"click {name}", Seen(front=CHROME), page=list(lines), choice=choice, timeout=budget_s)
        if thought.error:
            _log.info("page pick: no answer (%s)", thought.error)
            return None
        # Only page rows were sent, so a ui_click's number is a page row too (qwen3.5:4b answered ui_click#21 for a
        # paraphrase in the selftest).
        answer = parse(thought.data, "page_click") or parse(thought.data, "ui_click")
        if answer is None or not 1 <= answer[0] <= len(lines):
            _log.info("page pick: %r -> no row in %.0f ms (%s)", name, thought.ms, _shape(thought.data))
            return None
        row = lines[answer[0] - 1].split(" ", 1)[-1]  # "3 button: Manage newsletter [Account]" without its number
        if not any(rows.shares_word(said, row) for said in (name, _described(thought.data), _named(thought.data))):
            answer = (answer[0], 0.0)
        _log.info("page pick: %r -> %s in %.0f ms (%s rows)", name, answer, thought.ms, len(lines))
        return answer

    return pick


def _shape(data: Any) -> str:
    """What the model answered, without its words: kind and each step's action / element ("act: ui_click#-")."""
    if not isinstance(data, dict):
        return "no plan"
    steps = data.get("steps") if isinstance(data.get("steps"), list) else []
    return f"{data.get('kind')}: " + ", ".join(
        f"{st.get('action')}#{st.get('element', '-')}" for st in steps if isinstance(st, dict))


def _described(data: Any) -> str:
    step = data["steps"][0] if isinstance(data, dict) and isinstance(data.get("steps"), list) and data["steps"] else None
    text = step.get("description") if isinstance(step, dict) else None
    return text if isinstance(text, str) else ""


def _named(data: Any) -> str:
    """What the model called the thing it clicks (its step's "name"): a synonym it saw ("Open" for "the one that
    loads a file") counts as evidence for the row only when that row carries the word."""
    step = data["steps"][0] if isinstance(data, dict) and isinstance(data.get("steps"), list) and data["steps"] else None
    name = step.get("name") if isinstance(step, dict) else None
    return name if isinstance(name, str) else ""
