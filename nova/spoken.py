"""Spoken numbers as written ones (fix F4): "forty hours" = "40 hours", "episode three" = "Episode 3", "first place" =
"1st place". One normalizer, run on both sides of every name match (the page map in nova/chrome/pagemap.py, UI
Automation names in nova/actions/marks.py, click by meaning's word check in nova/actions/rows.py).

The words are data (config/numbers.yaml). Only real number words: the sound-alikes a number tag answer accepts ("to",
"for", "ate") stay in marks.parse_number, never in a name ("back to top").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

import yaml

from . import paths


@dataclass(frozen=True)
class _Table:
    small: dict[str, int]  # zero .. nineteen
    tens: dict[str, int]  # twenty .. ninety
    scales: dict[str, int]  # hundred, thousand
    small_ordinals: dict[str, int]
    tens_ordinals: dict[str, int]
    scale_ordinals: dict[str, int]
    one_is_a_word_after: frozenset[str]  # "the blue one": a word, not 1
    unit_after_a_number: frozenset[str]  # "thirty second": 30 seconds, not 32nd


@cache
def _table() -> _Table:
    data = yaml.safe_load(paths.NUMBERS.read_text(encoding="utf-8"))
    return _Table(
        small=dict(data["small"]), tens=dict(data["tens"]), scales=dict(data["scales"]),
        small_ordinals=dict(data["small_ordinals"]), tens_ordinals=dict(data["tens_ordinals"]),
        scale_ordinals=dict(data["scale_ordinals"]),
        one_is_a_word_after=frozenset(data["one_is_a_word_after"]),
        unit_after_a_number=frozenset(data["unit_after_a_number"]),
    )


def number_words() -> frozenset[str]:
    t = _table()
    return frozenset({*t.small, *t.tens, *t.scales, *t.small_ordinals, *t.tens_ordinals, *t.scale_ordinals})


# A number read from words: (value, index after it, ordinal?)
_Read = tuple[int, int, bool]


def _unit(t: _Table, word: str, *, ordinal: bool) -> int | None:
    """1-9 as the last word of "forty four" / "twenty first" ("second" after a number is the time unit)."""
    if ordinal:
        value = t.small_ordinals.get(word)
        return value if value is not None and word not in t.unit_after_a_number and 1 <= value <= 9 else None
    value = t.small.get(word)
    return value if value is not None and 1 <= value <= 9 else None


def _below_100(ws: Sequence[str], i: int, t: _Table) -> _Read | None:
    if i >= len(ws):
        return None
    w = ws[i]
    if w in t.tens:
        if i + 1 < len(ws):
            nxt = ws[i + 1]
            if (unit := _unit(t, nxt, ordinal=False)) is not None:
                return t.tens[w] + unit, i + 2, False
            if (unit := _unit(t, nxt, ordinal=True)) is not None:
                return t.tens[w] + unit, i + 2, True
        return t.tens[w], i + 1, False
    if w in t.tens_ordinals:
        return t.tens_ordinals[w], i + 1, True
    if w in t.small:
        return t.small[w], i + 1, False
    if w in t.small_ordinals:
        return t.small_ordinals[w], i + 1, True
    return None


def _after_scale(ws: Sequence[str], j: int, t: _Table, below) -> _Read | None:
    """What follows "hundred" / "thousand": an optional "and", then a smaller number ("one hundred and five")."""
    k = j + 1 if j < len(ws) and ws[j] == "and" else j
    return below(ws, k, t)


def _scaled(ws: Sequence[str], i: int, t: _Table, below, scale: int, most: int) -> _Read | None:
    got = below(ws, i, t)
    if got is None:
        return None
    value, j, ordinal = got
    if ordinal or j >= len(ws) or not 1 <= value <= most:
        return got
    w = ws[j]
    if t.scale_ordinals.get(w) == scale:
        return value * scale, j + 1, True
    if t.scales.get(w) != scale:
        return got
    rest = _after_scale(ws, j + 1, t, below)
    if rest is None:
        return value * scale, j + 1, False
    return value * scale + rest[0], rest[1], rest[2]


def _below_1000(ws: Sequence[str], i: int, t: _Table) -> _Read | None:
    return _scaled(ws, i, t, _below_100, 100, 99)  # "nineteen hundred", "one hundred and five"


def _number(ws: Sequence[str], i: int, t: _Table) -> _Read | None:
    return _scaled(ws, i, t, _below_1000, 1000, 999)  # "two thousand twenty six"


def _suffix(n: int) -> str:
    if n % 100 in (11, 12, 13):
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _one_is_a_word(before: str, written: str, t: _Table) -> bool:
    """ "the blue one", "the first one", "the 2nd one": "one" names a thing, not the number 1."""
    return before in t.one_is_a_word_after or (written[:1].isdigit() and not written.isdigit())


def digits(words: Sequence[str]) -> list[str]:
    """``words`` (lower case, punctuation gone) with every spoken number as digits: ["forty", "four", "hours"] ->
    ["44", "hours"], ["first", "place"] -> ["1st", "place"]. Words that aren't numbers pass through unchanged."""
    t = _table()
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        after_number = bool(out) and out[-1].isdigit()
        got = None if (w in t.unit_after_a_number and after_number) else _number(words, i, t)
        if got is None or (w == "one" and got[1] == i + 1 and i and _one_is_a_word(words[i - 1], out[-1], t)):
            out.append(w)
            i += 1
            continue
        value, i, ordinal = got
        out.append(f"{value}{_suffix(value)}" if ordinal else str(value))
    return out


def key(text: str) -> str:
    """Space-separated, already normalized text with its spoken numbers as digits ("forty hours" -> "40 hours")."""
    return " ".join(digits(text.split()))
