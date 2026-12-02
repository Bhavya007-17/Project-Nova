"""`nova eval --compare REF` and `nova eval --tier0`: the same eval rows through two checkouts, paired.

REF is checked out into a temporary `git worktree`; each side runs ``nova/eval_child.py`` in its own process
(this checkout's Python and the eval catalog in docs/eval/catalog.yaml, so only the code differs). Rows are paired by
id, filtered to a split from docs/eval/splits.yaml, and reported as per-row diffs, an exact McNemar p-value and
bootstrap 95 % intervals. The exit code is 1 when the negatives' false actions rise by more than
``compare.max_false_action_rise`` in config/thresholds.yaml (the CI gate).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import paths
from .evalstats import interval, mcnemar_exact, paired_bootstrap

EVAL = paths.ROOT / "docs" / "eval"
CATALOG = EVAL / "catalog.yaml"
SPLITS = EVAL / "splits.yaml"
THRESHOLDS = paths.CONFIG / "thresholds.yaml"
CHILD = Path(__file__).with_name("eval_child.py")


def thresholds() -> dict:
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) or {}


def split_ids(split: str | None) -> set[str] | None:
    if not split or split == "all":
        return None
    data = yaml.safe_load(SPLITS.read_text(encoding="utf-8")) or {}
    if split not in data:
        raise ValueError(f"no split {split!r} in {SPLITS.name} (train, dev, test, all)")
    return {row["id"] for row in data[split] or []}


def run_tree(root: Path, *, tier0: bool, ids: set[str] | None, sessions: bool = False) -> dict[str, dict]:
    """One checkout's rows (id -> row), via the child process. ``sessions``: the talk sessions instead."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "rows.jsonl"
        command = [sys.executable, "-I", str(CHILD), str(root), str(CATALOG), str(paths.ALIASES), str(out)]
        if tier0:
            command.append("--tier0")
        if sessions:
            command.append("--sessions")
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"eval in {root} failed:\n{result.stderr[-2000:]}")
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen: dict[str, int] = {}
    by_id: dict[str, dict] = {}
    for row in rows:
        rid = row["id"]
        seen[rid] = seen.get(rid, 0) + 1
        if seen[rid] > 1:
            rid = f"{rid}#{seen[rid]}"
        if sessions or ids is None or row["id"] in ids:
            by_id[rid] = row
    return by_id


def checkout(ref: str, into: Path) -> Path:
    subprocess.run(["git", "-C", str(paths.ROOT), "worktree", "add", "--detach", str(into), ref],
                   capture_output=True, text=True, check=True)
    return into


def drop_checkout(path: Path) -> None:
    subprocess.run(["git", "-C", str(paths.ROOT), "worktree", "remove", "--force", str(path)],
                   capture_output=True, text=True, check=False)


@dataclass(frozen=True)
class Comparison:
    ref: str
    split: str
    report: str
    false_rise: int
    failed: bool


def compare_rows(base: Mapping[str, dict], head: Mapping[str, dict], *, ref: str, split: str,
                 limits: Mapping[str, object]) -> Comparison:
    rounds = int(limits.get("bootstrap_rounds", 2000))
    seed = int(limits.get("seed", 0))
    allowed = int(limits.get("max_false_action_rise", 0))
    shared = sorted(set(base) & set(head))
    lines = [f"eval --compare {ref} (split: {split}): {len(shared)} paired rows"
             + (f", {len(set(base) - set(head))} only in {ref}" if set(base) - set(head) else "")
             + (f", {len(set(head) - set(base))} only here" if set(head) - set(base) else "")]
    for group, label in (("positive", "plans correct"), ("negative", "no false action"),
                         ("session", "session lines fully right")):
        ids = [i for i in shared if base[i]["group"] == group]
        if not ids:
            continue
        a = [bool(base[i]["ok"]) for i in ids]
        b = [bool(head[i]["ok"]) for i in ids]
        only_a = sum(x and not y for x, y in zip(a, b, strict=True))
        only_b = sum(y and not x for x, y in zip(a, b, strict=True))
        ia, ib = interval(a, rounds=rounds, seed=seed), interval(b, rounds=rounds, seed=seed)
        diff = paired_bootstrap(a, b, rounds=rounds, seed=seed)
        lines.append(f"{group}s ({label}): {ref} {sum(a)}/{len(a)} = {ia.estimate:.1%} [{ia.low:.1%}, {ia.high:.1%}]"
                     f" -> here {sum(b)}/{len(b)} = {ib.estimate:.1%} [{ib.low:.1%}, {ib.high:.1%}]")
        lines.append(f"  change {diff.estimate:+.1%} (95 % CI {diff.low:+.1%} .. {diff.high:+.1%}); "
                     f"fixed {only_b}, broke {only_a}; McNemar p = {mcnemar_exact(only_a, only_b):.3f}")
    changed = [i for i in shared if bool(base[i]["ok"]) != bool(head[i]["ok"]) or base[i]["got"] != head[i]["got"]]
    if changed:
        lines.append(f"per-row diffs ({len(changed)}):")
        for i in changed:
            mark = "fixed" if head[i]["ok"] and not base[i]["ok"] else "BROKE" if base[i]["ok"] and not head[i]["ok"] else "changed"
            lines.append(f"  {mark:<7} {head[i]['text']!r}: {base[i]['got']} -> {head[i]['got']}")
    else:
        lines.append("per-row diffs: none")
    negatives = [i for i in shared if base[i]["group"] == "negative"]
    rise = sum(not head[i]["ok"] for i in negatives) - sum(not base[i]["ok"] for i in negatives)
    failed = rise > allowed
    lines.append(f"negatives' false actions {rise:+d} (allowed {allowed:+d}): {'FAIL' if failed else 'ok'}")
    return Comparison(ref, split, "\n".join(lines), rise, failed)


def run_compare(ref: str, *, split: str = "test", tier0: bool = False, sessions: bool = False, out=print) -> int:
    ids = split_ids(split)
    limits = (thresholds().get("compare") or {}).get("tier0" if tier0 else "tier1") or {}
    with tempfile.TemporaryDirectory(prefix="nova-compare-") as tmp:
        tree = checkout(ref, Path(tmp) / "ref")
        try:
            base = run_tree(tree, tier0=tier0, ids=ids, sessions=sessions)
        finally:
            drop_checkout(tree)
    head = run_tree(paths.ROOT, tier0=tier0, ids=ids, sessions=sessions)
    result = compare_rows(base, head, ref=ref, split="sessions" if sessions else split, limits={**(thresholds().get("compare") or {}), **limits})
    out(result.report)
    return 1 if result.failed else 0


def run_frozen(*, tier0: bool = True, split: str = "all", json_out: Path | None = None, out=print) -> int:
    """This checkout on the frozen eval catalog: Tier 0 only (what CI can run), or with the local LLM."""
    rows = run_tree(paths.ROOT, tier0=tier0, ids=split_ids(split))
    pos = [r for r in rows.values() if r["group"] == "positive"]
    neg = [r for r in rows.values() if r["group"] == "negative"]
    limits = thresholds().get("compare") or {}
    rounds, seed = int(limits.get("bootstrap_rounds", 2000)), int(limits.get("seed", 0))
    acc = interval([bool(r["ok"]) for r in pos], rounds=rounds, seed=seed)
    fa = interval([not r["ok"] for r in neg], rounds=rounds, seed=seed)
    out(f"{'Tier 0 only (no LLM)' if tier0 else 'Tier 0 -> Tier 1'}, frozen catalog, split {split}: "
        f"plans correct {sum(r['ok'] for r in pos)}/{len(pos)} = {acc.estimate:.1%} [{acc.low:.1%}, {acc.high:.1%}]; "
        f"false actions on negatives {sum(not r['ok'] for r in neg)}/{len(neg)} = {fa.estimate:.1%} "
        f"[{fa.low:.1%}, {fa.high:.1%}]")
    tier1 = sorted(r["ms"] for r in rows.values() if r.get("tier") == "1")
    if tier1:
        from .evals import percentile

        out(f"Tier 1: {len(tier1)} calls · p50 {percentile(tier1, 50):.0f} ms · p95 {percentile(tier1, 95):.0f} ms")
    if json_out is not None:
        write_json(json_out, rows.values())
    return 0


def write_json(path: Path, rows: Sequence[dict] | object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as sink:
        for row in rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
