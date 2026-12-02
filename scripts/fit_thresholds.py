"""Fit the thresholds in config/thresholds.yaml from data (rule 10: never typed in by hand).

    uv run python scripts/fit_thresholds.py compare-tier0 [--runs 5]

compare-tier0: the CI gate's allowed rise in the negatives' false actions. Runs this checkout's Tier 0 on the dev
split ``--runs`` times; the allowed rise is the largest run-to-run difference seen (run-to-run noise), so the gate
only fails on a real change. Writes the value with the date, split, run count and a hash of the data it came from.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nova import offwindows  # noqa: E402

offwindows.install()

import yaml  # noqa: E402

from nova import eval_compare, paths  # noqa: E402

FILE = paths.CONFIG / "thresholds.yaml"
_HEADER = """# Thresholds fitted from data (rule 10). Each value says how it was set; refit with scripts/fit_thresholds.py.
# Method parameters (bootstrap rounds, seed) are fixed choices, not fitted thresholds.
"""


def data_hash(*files: Path) -> str:
    digest = hashlib.sha1()
    for file in files:
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


def load() -> dict:
    return yaml.safe_load(FILE.read_text(encoding="utf-8")) if FILE.is_file() else {}


def save(data: dict) -> None:
    with FILE.open("w", encoding="utf-8") as out:
        out.write(_HEADER)
        yaml.safe_dump(data, out, sort_keys=False, allow_unicode=True, width=120)


def fit_compare_tier0(runs: int) -> int:
    ids = eval_compare.split_ids("dev")
    counts = []
    for _ in range(runs):
        rows = eval_compare.run_tree(paths.ROOT, tier0=True, ids=ids)
        counts.append(sum(not r["ok"] for r in rows.values() if r["group"] == "negative"))
    allowed = max(counts) - min(counts)
    data = load()
    compare = data.setdefault("compare", {"bootstrap_rounds": 2000, "seed": 20261129})
    compare["tier0"] = {
        "max_false_action_rise": allowed,
        "fitted": {
            "date": dt.date.today().isoformat(),
            "how": f"Tier 0 on the dev split, {runs} runs; allowed rise = largest run-to-run difference in "
                   f"negatives' false actions (counts seen: {counts})",
            "split": "dev",
            "data": data_hash(eval_compare.SPLITS, eval_compare.CATALOG, ROOT / "docs/eval/intents.yaml",
                              ROOT / "docs/eval/negatives.yaml"),
        },
    }
    save(data)
    print(f"compare.tier0.max_false_action_rise = {allowed} (false actions per run: {counts})")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=("compare-tier0",))
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args(argv)
    return fit_compare_tier0(args.runs)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
