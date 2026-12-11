"""`nova bench-vision` (fix F6): local vision scored on his own screens (``nova record-screens``).

Candidate A: the planner's own model (``llm.gpu_model``) with its vision projector, on llama-server, on the GPU.
Each recorded picture is shrunk to each long side asked for, sent once, and the point it answers is scored:
- a hit lands inside the box of the control he clicked (UIA, at the click), or within 24 logical px of his click
  when there was no usable box (text, a pane, a box covering most of the window);
- time is what the click rung would pay: shrink + PNG, then the request (the picture read + ~17 tokens out).
The rule (F6): >= 85 % hits and p95 <= 1.5 s, else the next candidate (or no vision rung at all). None passed
(2026-12-11); he turned A on anyway, at 1024 px (docs/DEPS.md).

Results go to ``fixtures/screens/bench.json`` (ids, points, ms — no pictures, no words); nothing leaves the laptop.
"""

from __future__ import annotations

import json
import math
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .brain import eyes
from .brain.llm import LLMError, Reply
from .record_screens import MANIFEST, SCREENS, load_manifest

SIDES = (1024, 1280)
HIT_PCT = 85.0
P95_MS = 1500.0
BOX_SHARE_MAX = 0.25  # a "box" bigger than this share of the window says nothing about where the thing is
RESULTS = "bench.json"


@dataclass(frozen=True)
class Result:
    id: int
    app: str
    named: bool  # the clicked control had a name (click-by-name could have found it)
    side: int
    hit: bool
    point: tuple[int, int] | None  # units, None = no usable answer
    prep_ms: float  # shrink + PNG
    request_ms: float
    tokens: int  # prompt tokens (the picture's ~all of them)

    @property
    def ms(self) -> float:
        return self.prep_ms + self.request_ms


@dataclass(frozen=True)
class Summary:
    side: int
    n: int
    hits: int
    pct: float
    apps: Mapping[str, tuple[int, int]]  # app -> (hits, n)
    no_name: tuple[int, int]  # (hits, n) over controls without a name
    p50: float
    p95: float
    tokens: int  # median


def truth_box(entry: Mapping[str, Any]) -> tuple[int, int, int, int] | None:
    """The clicked control's box when it says where the thing is: clickable, holding the click, not most of the
    window. None = judge by distance from the click."""
    element = entry.get("element")
    if not element or not element.get("clickable"):
        return None
    left, top, right, bottom = element["rect"]
    x, y = entry["click"]
    fl, ft, fr, fb = entry["frame"]
    inside = left <= x <= right and top <= y <= bottom
    share = (right - left) * (bottom - top) / max(1, (fr - fl) * (fb - ft))
    return (left, top, right, bottom) if inside and share <= BOX_SHARE_MAX else None


def score(entry: Mapping[str, Any], point: tuple[int, int] | None) -> bool:
    if point is None:
        return False
    return eyes.hit(eyes.to_screen(point, entry["frame"]), truth_box(entry), tuple(entry["click"]), entry["scale"])


def run(entries: Sequence[Mapping[str, Any]], folder: Path, look: Callable[[str, bytes], Reply], *,
        sides: Sequence[int] = SIDES, clock: Callable[[], float] = time.perf_counter) -> list[Result]:
    """Every picture at every side, one look each (side by side, so a size's numbers come from one warm run)."""
    pictures = {entry["id"]: eyes.unpng((folder / entry["file"]).read_bytes()) for entry in entries}
    results: list[Result] = []
    for side in sides:
        for entry in entries:
            began = clock()
            picture = eyes.png(eyes.resize(pictures[entry["id"]], side))
            prep = (clock() - began) * 1000
            try:
                reply = look(entry["say"], picture)
            except LLMError:
                reply = Reply("", 0.0)
            point = eyes.parse(reply.text)
            element = entry.get("element") or {}
            results.append(Result(entry["id"], entry["app"], bool(element.get("named")), side, score(entry, point),
                                  point, round(prep, 1), reply.ms, reply.prompt_tokens))
    return results


def _pct(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def summarize(results: Sequence[Result]) -> list[Summary]:
    rows = []
    for side in sorted({r.side for r in results}):
        mine = [r for r in results if r.side == side]
        apps: dict[str, tuple[int, int]] = {}
        for r in mine:
            hits, n = apps.get(r.app, (0, 0))
            apps[r.app] = (hits + r.hit, n + 1)
        unnamed = [r for r in mine if not r.named]
        hits = sum(r.hit for r in mine)
        times = [r.ms for r in mine]
        rows.append(Summary(side, len(mine), hits, round(100 * hits / len(mine), 1), dict(sorted(apps.items())),
                            (sum(r.hit for r in unnamed), len(unnamed)), round(statistics.median(times), 1),
                            round(_pct(times, 0.95), 1), round(statistics.median(r.tokens for r in mine))))
    return rows


def passes(row: Summary) -> bool:
    return row.pct >= HIT_PCT and row.p95 <= P95_MS


def table(rows: Sequence[Summary]) -> str:
    lines = ["side   hits        no name   p50 ms  p95 ms  tokens  verdict"]
    for row in rows:
        no_name = f"{row.no_name[0]}/{row.no_name[1]}"
        lines.append(f"{row.side:<6} {row.hits:>2}/{row.n:<2} {row.pct:5.1f}%  {no_name:<8}  {row.p50:6.0f}  "
                     f"{row.p95:6.0f}  {row.tokens:6d}  {'PASS' if passes(row) else 'fail'}")
    return "\n".join(lines)


def apps_table(rows: Sequence[Summary]) -> str:
    names = sorted({app for row in rows for app in row.apps})
    lines = ["app".ljust(14) + "".join(f"{row.side:>9}" for row in rows)]
    for app in names:
        cells = "".join(f"{'/'.join(map(str, row.apps[app])):>9}" if app in row.apps else f"{'-':>9}" for row in rows)
        lines.append(app.ljust(14) + cells)
    return "\n".join(lines)


def results_json(results: Sequence[Result]) -> str:
    return json.dumps([{**asdict(r), "ms": round(r.ms, 1)} for r in results], indent=1)


def main(*, sides: Sequence[int] = SIDES, folder: Path = SCREENS, model: str | None = None) -> int:
    from .brain import (
        llama_server,  # here: the bench is the only thing in this module that runs a model
    )
    from .brain.llm import load_options
    from .config import settings_store
    from .governor import ALL_LAYERS, nvml_free_gb

    entries = load_manifest(folder)
    if not entries:
        print(f"No pictures in {folder} ({MANIFEST}): run `uv run nova record-screens` first.")
        return 1
    config = settings_store()
    config.load()
    model = model or config.settings.llm.gpu_model
    exe = llama_server.find_exe()
    if exe is None:
        print(f"{llama_server.EXE} isn't on this laptop.")
        return 1
    server = llama_server.LlamaServer(exe=exe)
    client = llama_server.LlamaClient(config.settings.ollama.url, server, lambda: "llama-server",
                                      vision=lambda: True, background=lambda job: None)
    options = load_options({"num_gpu": ALL_LAYERS})
    free_before = nvml_free_gb()
    print(f"{model} + its projector on the GPU · {len(entries)} pictures · sides {', '.join(map(str, sides))}")
    try:
        first = eyes.png(eyes.resize(eyes.unpng((folder / entries[0]["file"]).read_bytes()), sides[0]))
        began = time.perf_counter()
        reply = client.look(model, entries[0]["say"], first, options=options, keep_alive="10m", timeout=180.0)
        cold = (time.perf_counter() - began) * 1000
        free_after = nvml_free_gb()
        ready = server.rows()
        print(f"cold: ready + first look {cold:.0f} ms (the look itself {reply.ms - reply.load_ms:.0f} ms)")
        if free_before is not None and free_after is not None:
            print(f"VRAM: {free_before - free_after:.2f} GB taken ({free_after:.2f} GB left free)")
        if ready:
            print(f"the governor counts {ready[0].vram / 1024**3:.2f} GB")

        def look(words: str, picture: bytes) -> Reply:
            return client.look(model, words, picture, options=options, keep_alive="10m", timeout=30.0)

        results = run(entries, folder, look, sides=sides)
    except LLMError as error:
        print(f"The model couldn't look: {error}")
        return 1
    finally:
        server.stop()
    rows = summarize(results)
    print()
    print(table(rows))
    print()
    print(apps_table(rows))
    (folder / RESULTS).write_text(results_json(results), encoding="utf-8")
    print(f"\nper picture: {folder / RESULTS}")
    return 0 if any(passes(row) for row in rows) else 2
