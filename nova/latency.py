"""`nova latency`: p50 / p95 per path from logs/traces.jsonl (SPEC §16).

"start" = end of speech (key release counts) -> the first action began; "total" = end of
speech -> done (app start-up and the like included). Typed `nova say` commands have no
speech, so they're listed apart. Path rows (SPEC §16 budgets): tier 0, tier 1 GPU / CPU; talk-session clauses
(07b) have their own "session tier …" rows without the time they waited behind earlier clauses, which is
the "session queue wait" row. Click commands have click rows instead of tier rows (fix F5).
`--since` keeps the traces from a time on; `--check` compares each row's p95 with config/latency_budgets.yaml.
Dictation rows (SPEC §11: a segment lands <= 1 s after the pause): p50 / p95 from the moment
the pause ended the segment to the text landing; "done" = from the end of his speech. A misheard
word the local model found is fixed in place later: its row says when the fix landed.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from . import paths
from .log import TRACE_FILE


TASK_PICK = "task pick (by meaning)"  # rows → the model's next step (SPEC §16: <= 1.5 s GPU, 3 s CPU)
TASK_STEP = "task step → next pick"  # acted (or his click seen) → settled → next pick answered (<= 2 s GPU)
GUIDE_RING = "guide click → next ring"  # his click seen → the next ring up (<= 0.8 s)
_HOPS = {"pick_ms": TASK_PICK, "step_ms": TASK_STEP, "ring_ms": GUIDE_RING}
RUNG = "click rung "  # + a rung of a click's ladder (fix F4): what that rung cost each time it ran
CLICK_BY = "click by "  # + the rung that answered ("nothing": the click failed): the whole ladder's ms
# A click command's path row from the end of speech (fix F5): its budget is a click's, not its tier's. "click" = Chrome's
# ladder (or a click from before F4), "native click" = UI Automation / OCR answered, "click → numbers" = no rung found
# it and the numbers wait for him (no budget, like "asked first"), "click → vision" = vision found it (fix F6: every other
# rung ran first, so no click budget; its own rung row "click rung vision" has one).
CLICK, NATIVE_CLICK, NUMBERS_CLICK, VISION_CLICK = "click", "native click", "click → numbers", "click → vision"
_CLICK_TYPES = frozenset({"ui_click", "page_click"})
BUDGETS_FILE = paths.CONFIG / "latency_budgets.yaml"  # SPEC §16 as p95 per row (fix F5)
_AGO = re.compile(r"(\d+)\s*([mhd])", re.IGNORECASE)


@dataclass(frozen=True)
class Budgets:
    p95: dict[str, float]  # row name -> p95 budget, ms
    min_samples: int = 5  # a row with fewer samples isn't checked


@dataclass(frozen=True)
class Row:
    name: str
    count: int
    p50: float
    p95: float
    total_p50: float | None = None
    ok: int = 0


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return math.nan
    rank = (len(ordered) - 1) * q / 100
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def read_records(path: Path) -> list[dict]:
    """The trace file and its rotated copies (oldest first)."""
    files = sorted(path.parent.glob(path.name + ".*"), key=lambda p: -int(p.suffix[1:]) if p.suffix[1:].isdigit() else 0)
    records = []
    for file in [*files, path]:
        try:
            lines = file.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def summarize(records: Iterable[dict]) -> list[Row]:
    starts: dict[str, list[float]] = {}
    totals: dict[str, list[float]] = {}
    oks: dict[str, int] = {}
    finals: list[float] = []
    dictated: dict[str, tuple[list[float], list[float], list[int]]] = {}
    hops: dict[str, list[float]] = {}
    clicks: dict[str, tuple[list[float], list[int]]] = {}
    for record in records:
        steps = record.get("steps") if record.get("kind") == "command" else None
        for step in steps if isinstance(steps, list) else ():
            for key, name in _HOPS.items():
                values = step.get(key) if isinstance(step, dict) else None
                if isinstance(values, list):
                    hops.setdefault(name, []).extend(
                        float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool))
            _ladder(step.get("click_rung") if isinstance(step, dict) else None, bool(step.get("ok")) if
                    isinstance(step, dict) else False, hops, clicks)
        if record.get("kind") == "utterance" and isinstance(record.get("final_ms"), (int, float)):
            finals.append(float(record["final_ms"]))
        kind = record.get("kind")
        if kind in ("dictation", "dictation_fix") and not record.get("initial")                 and isinstance(record.get("after_pause_ms"), (int, float)):
            key = "dictation segment" if kind == "dictation" else "  misheard word fixed"
            after, total, landed = dictated.setdefault(key, ([], [], []))
            after.append(float(record["after_pause_ms"]))
            if isinstance(record.get("total_ms"), (int, float)):
                total.append(float(record["total_ms"]))
            landed.append(0 if record.get("landed") is False or record.get("fix_landed") is False else 1)
        if record.get("kind") != "command" or not isinstance(record.get("start_ms"), (int, float)):
            continue
        name = str(record.get("type") or "?")
        if record.get("asked"):
            name += " (asked first)"  # includes the time he took to answer
        if record.get("via") == "say":
            name = f"(typed) {name}"
        overall = "all typed" if record.get("via") == "say" else "all commands"
        tier = record.get("tier")
        path = "tier 0" if tier == "0" else (f"tier 1 {str(record.get('device') or '?').upper()}" if tier == "1" else "")
        click = _click_path(record) if path else ""
        if click:  # in or out of a session: a click's budget is the same
            path = click if tier == "0" else f"{click} {path}"
        if path and record.get("via") == "say":
            path = f"(typed) {path}"
        # A talk-session clause (07b) may wait behind earlier ones: its path row takes that wait out, and the wait
        # gets a row of its own.
        waited = record.get("queue_ms") if record.get("talk") else None
        waited = float(waited) if isinstance(waited, (int, float)) else 0.0
        if path and record.get("talk"):
            path = path if click else f"session {path}"
            if waited:
                starts.setdefault("session queue wait", []).append(waited)
        for key in (name,) if record.get("asked") else tuple(k for k in (name, overall, path) if k):
            starts.setdefault(key, []).append(float(record["start_ms"]) - (waited if key == path else 0.0))
            if isinstance(record.get("total_ms"), (int, float)):
                totals.setdefault(key, []).append(float(record["total_ms"]))
            oks[key] = oks.get(key, 0) + (1 if record.get("ok") else 0)
    rows = []
    if finals:
        rows.append(Row("speech → text", len(finals), percentile(finals, 50), percentile(finals, 95)))
    for key in ("dictation segment", "  misheard word fixed"):
        if key in dictated:
            after, total, landed = dictated[key]
            rows.append(Row(key, len(after), percentile(after, 50), percentile(after, 95),
                            percentile(total, 50) if total else None, sum(landed)))
    for name in sorted(starts, key=lambda n: (n.startswith(("all", "(typed)", "tier", "session", CLICK, NATIVE_CLICK)),
                                              n)):
        values = starts[name]
        total = totals.get(name)
        rows.append(Row(name, len(values), percentile(values, 50), percentile(values, 95),
                        percentile(total, 50) if total else None, oks.get(name, 0)))
    rows.extend(Row(name, len(hops[name]), percentile(hops[name], 50), percentile(hops[name], 95))
                for name in _HOPS.values() if hops.get(name))
    rows.extend(Row(name, len(hops[name]), percentile(hops[name], 50), percentile(hops[name], 95))
                for name in sorted(hops) if name.startswith(RUNG))
    rows.extend(Row(name, len(ms), percentile(ms, 50), percentile(ms, 95), None, sum(ok))
                for name, (ms, ok) in sorted(clicks.items()))
    return rows


def _ladder(rung: object, ok: bool, hops: dict[str, list[float]], clicks: dict[str, tuple[list[float], list[int]]]) \
        -> None:
    """One click's ladder (``{"answered": "page", "page": 41.3, ...}``): each rung's ms, and the whole ladder under the
    rung that answered."""
    if not isinstance(rung, dict):
        return
    times = {k: v for k, v in rung.items() if k != "answered"}
    sound = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in times.values())
    for name, ms in times.items():
        if isinstance(ms, (int, float)) and not isinstance(ms, bool):
            hops.setdefault(RUNG + name, []).append(float(ms))
    if sound and times:
        ms, oks = clicks.setdefault(CLICK_BY + (str(rung.get("answered") or "") or "nothing"), ([], []))
        ms.append(float(sum(times.values())))
        oks.append(1 if ok else 0)


def _click_path(record: dict) -> str:
    """A click command's path row (fix F5), by the rung of its ladder that answered; "" when it isn't a click."""
    if record.get("type") not in _CLICK_TYPES:
        return ""
    steps = record.get("steps")
    answered = next((step["click_rung"].get("answered") for step in steps if isinstance(step, dict)
                     and isinstance(step.get("click_rung"), dict)), None) if isinstance(steps, list) else None
    if answered == "numbers":
        return NUMBERS_CLICK
    if answered == "vision":
        return VISION_CLICK
    return NATIVE_CLICK if answered in ("uia", "ocr") else CLICK


def load_budgets(path: Path) -> Budgets:
    """``config/latency_budgets.yaml``: ``budgets:`` row name -> p95 ms, ``min_samples:`` (default 5). ValueError
    names what is wrong; OSError when the file can't be read."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"{path.name} isn't YAML: {error}") from None
    table = data.get("budgets") if isinstance(data, dict) else None
    entries = table.items() if isinstance(table, dict) else None
    if entries is None:  # a file of the wrong shape: ValueError like every other mistake in it
        raise ValueError(f"{path.name} needs a 'budgets:' map of row name -> p95 ms")
    p95 = {}
    for name, ms in entries:
        if isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
            raise ValueError(f"{path.name}: the budget for {name!r} must be a positive number of ms, not {ms!r}")
        p95[str(name)] = float(ms)
    least = data.get("min_samples", 5)
    if isinstance(least, bool) or not isinstance(least, int) or least < 1:
        raise ValueError(f"{path.name}: min_samples must be a whole number >= 1, not {least!r}")
    return Budgets(p95, least)


def parse_since(text: str, now: datetime | None = None) -> datetime:
    """``--since``: an ISO date / time (no zone = this laptop's) or how long ago: ``30m``, ``2h``, ``1d``."""
    stripped = text.strip()
    ago = _AGO.fullmatch(stripped)
    if ago:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[ago.group(2).lower()]
        return (now or datetime.now().astimezone()) - timedelta(**{unit: int(ago.group(1))})
    try:
        moment = datetime.fromisoformat(stripped)
    except ValueError:
        raise ValueError(f"--since {text!r}: give a time like 2026-12-10T14:00 or how long ago: 30m, 2h, 1d") \
            from None
    return moment if moment.tzinfo else moment.astimezone()


def records_since(records: Iterable[dict], moment: datetime) -> list[dict]:
    """The records stamped (``ts``) at or after ``moment``; a record with no readable stamp is left out."""
    kept = []
    for record in records:
        stamp = record.get("ts")
        try:
            when = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
        except ValueError:
            when = None
        if when is not None and (when if when.tzinfo else when.astimezone()) >= moment:
            kept.append(record)
    return kept


def over_budget(rows: Sequence[Row], budgets: Budgets) -> list[Row]:
    return [row for row in rows if row.name in budgets.p95 and row.count >= budgets.min_samples
            and row.p95 > budgets.p95[row.name]]


def render(rows: Sequence[Row], budgets: Budgets | None = None) -> str:
    if not rows:
        return "No commands in the log yet."
    over = {row.name for row in over_budget(rows, budgets)} if budgets else set()
    lines = [f"{'path':<26} {'n':>4} {'start p50':>10} {'start p95':>10} {'done p50':>9} {'ok':>5}"
             + (f" {'p95 budget':>10}" if budgets else "")]
    for row in rows:
        done = f"{row.total_p50:.0f}" if row.total_p50 is not None else ""
        ok = f"{row.ok}/{row.count}" if row.name != "speech → text" and row.name not in _HOPS.values() \
            and not row.name.startswith(RUNG) else ""
        line = f"{row.name:<26} {row.count:>4} {row.p50:>10.0f} {row.p95:>10.0f} {done:>9} {ok:>5}"
        if budgets and row.name in budgets.p95:
            line += f" {budgets.p95[row.name]:>10.0f}" + ("  OVER" if row.name in over else "")
        lines.append(line)
    lines.append("ms from the end of speech (key release counts): start = first action began, done = finished.")
    if any(row.name in _HOPS.values() for row in rows):
        lines.append("task / guide rows: ms per step, not from speech — p50 / p95 in the start columns.")
    if any(row.name.startswith((CLICK, NATIVE_CLICK)) and not row.name.startswith((RUNG, CLICK_BY)) for row in rows):
        lines.append("click / native click: click commands from the end of speech, left out of the tier rows (fix F5).")
    if any(row.name.startswith((RUNG, CLICK_BY)) for row in rows):
        lines.append("click rows: ms finding what to click (fix F4), not from speech — 'by' = the rung that answered.")
    return "\n".join(lines)


def main(path: Path | None = None, *, since: str | None = None, check: bool = False,
         budgets_path: Path | None = None) -> int:
    """Print the table. ``check``: also each budgeted row's p95 budget; 1 when a row with enough samples is over it.
    2 when ``since`` or the budgets file can't be read."""
    try:
        moment = parse_since(since) if since else None
        budgets = load_budgets(budgets_path or BUDGETS_FILE) if check else None
    except (ValueError, OSError) as error:
        print(f"nova latency: {error}", file=sys.stderr)
        return 2
    records = read_records(path or paths.LOGS / TRACE_FILE)
    rows = summarize(records_since(records, moment) if moment else records)
    print(render(rows, budgets))
    if budgets is None:
        return 0
    few = [row.name for row in rows if row.name in budgets.p95 and row.count < budgets.min_samples]
    if few:
        print(f"fewer than {budgets.min_samples} samples, not checked: {', '.join(few)}")
    over = over_budget(rows, budgets)
    if over:
        print("over budget: " + "; ".join(f"{row.name} (p95 {row.p95:.0f} > {budgets.p95[row.name]:.0f} ms)"
                                          for row in over))
        return 1
    checked = sum(1 for row in rows if row.name in budgets.p95 and row.count >= budgets.min_samples)
    print(f"within budget: {checked} row(s) with {budgets.min_samples}+ samples checked" if checked
          else f"nothing checked: no budgeted row has {budgets.min_samples} samples yet")
    return 0
