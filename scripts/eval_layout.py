"""The frozen eval layout under docs/eval (Stage 01).

    uv run python scripts/eval_layout.py catalog   # regenerate docs/eval/catalog.yaml from the eval files
    uv run python scripts/eval_layout.py splits    # give new eval rows a split; existing rows never move
    uv run python scripts/eval_layout.py check     # exit 1 if a row has no split or a dev/test row leaks

Splits: rows are keyed by ``nova.eval_child.row_id`` (group + normalized words), so moving or reordering rows
keeps their split. The first assignment is stratified by action and seeded (``SEED``); later rows go to train or
dev only, so the test split stays frozen. Rows found verbatim in the Tier 1 static prefix (rule 5) are put in
train, never dev or test.
"""

from __future__ import annotations

import hashlib
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nova import offwindows  # noqa: E402

offwindows.install()

import yaml  # noqa: E402

from nova import evals  # noqa: E402
from nova.actions.catalog import Catalog, apps_from_rows, parse_aliases  # noqa: E402
from nova.eval_child import row_id  # noqa: E402

EVAL = ROOT / "docs" / "eval"
CATALOG = EVAL / "catalog.yaml"
SPLITS = EVAL / "splits.yaml"
SESSIONS = EVAL / "sessions.yaml"
ALIASES = ROOT / "config" / "aliases.yaml"
SEED = 20261129
SHARES = {"train": 0.4, "dev": 0.3, "test": 0.3}
_CATALOG_HEADER = """# The app catalog the evals run against (docs/eval): the Start-menu rows of a laptop like the reference one.
# Frozen so `nova eval --tier0` and `--compare` give the same answers on any machine (CI, a Mac) instead of
# depending on what this machine has installed. Rows: tests/catalog_fixture.py plus every app intents.yaml and sessions.yaml name.
# Regenerate after adding an eval row that names a new app: scripts/eval_layout.py catalog.
"""
_SPLITS_HEADER = """# Frozen train / dev / test splits for the intent eval (docs/eval/intents.yaml + negatives.yaml). Keyed by row id
# (group + normalized words; nova.eval_child.row_id), shown with the sentence for review. train: may feed prompt
# examples and training data later; dev: fitting thresholds; test: reported numbers only, never tuned on.
# Maintained by scripts/eval_layout.py: existing rows never move; new rows go to train or dev, never test.
"""


def norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", "")))


def load_catalog() -> Catalog:
    rows = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))["rows"]
    return Catalog(apps_from_rows(rows), parse_aliases(ALIASES.read_text(encoding="utf-8")))


def prompt_text(catalog: Catalog) -> str:
    """Everything Tier 1 is shown before the request, normalized (the leak check's haystack)."""
    from nova.brain import prompt

    return norm(" ".join(m["content"] for m in prompt.prefix(catalog.aliases)))


def leaks(cases, haystack: str) -> set[str]:
    """Row ids whose sentence (3+ words) appears verbatim in the Tier 1 prompt."""
    return {row_id(c.group, c.text) for c in cases if len(norm(c.text).split()) >= 3 and f" {norm(c.text)} " in f" {haystack} "}


def stratum(case) -> str:
    return case.wants[0].label if case.group == "positive" and case.wants else case.group


def _bucket(key: str, choices: tuple[str, ...]) -> str:
    digest = int(hashlib.sha1(f"{SEED}:{key}".encode()).hexdigest(), 16)
    return choices[digest % len(choices)]


def assign(cases, existing: dict[str, str], leaked: set[str]) -> dict[str, str]:
    """Split per row id. Existing ids keep theirs; leaked rows go to train; a first run stratifies by action."""
    out = dict(existing)
    fresh = [c for c in cases if row_id(c.group, c.text) not in out]
    if not existing:
        groups: dict[str, list] = defaultdict(list)
        for case in fresh:
            groups[stratum(case)].append(case)
        rng = random.Random(SEED)
        for key in sorted(groups):
            members = sorted(groups[key], key=lambda c: row_id(c.group, c.text))
            rng.shuffle(members)
            cut1 = round(len(members) * SHARES["train"])
            cut2 = cut1 + round(len(members) * SHARES["dev"])
            for i, case in enumerate(members):
                out[row_id(case.group, case.text)] = "train" if i < cut1 else "dev" if i < cut2 else "test"
    else:
        for case in fresh:
            out[row_id(case.group, case.text)] = _bucket(row_id(case.group, case.text), ("train", "dev"))
    for rid in leaked:
        if out.get(rid) in ("dev", "test"):
            out[rid] = "train"
    return out


def read_splits() -> dict[str, str]:
    if not SPLITS.is_file():
        return {}
    data = yaml.safe_load(SPLITS.read_text(encoding="utf-8")) or {}
    return {row["id"]: split for split in ("train", "dev", "test") for row in data.get(split) or []}


def write_splits(cases, split_of: dict[str, str]) -> None:
    by_split: dict[str, list[dict]] = {"train": [], "dev": [], "test": []}
    for case in cases:
        rid = row_id(case.group, case.text)
        by_split[split_of[rid]].append({"id": rid, "say": case.text})
    with SPLITS.open("w", encoding="utf-8") as out:
        out.write(_SPLITS_HEADER)
        yaml.safe_dump(by_split, out, sort_keys=False, allow_unicode=True, width=200)


def regenerate_catalog() -> int:
    """Fixture rows + every app name the intent and session evals' wants and screens mention (placeholder ids)."""
    sys.path.insert(0, str(ROOT / "tests"))
    import catalog_fixture as cf

    names: set[str] = set()
    real = evals._name

    def spy(text: str, catalog: Catalog) -> str:
        t = text.strip()
        if t != "active" and not ("." in t and " " not in t):
            names.add(t)
        return t

    evals._name = spy
    try:
        data = yaml.safe_load(evals.EVAL_FILE.read_text(encoding="utf-8"))
        for row in data.get("positives") or []:
            evals.parse_want(row["want"], cf.CATALOG)
            names.update(row.get("open") or [])
            if row.get("front"):
                names.add(row["front"])
        screens = [data.get("screen") or {}]
        sessions = yaml.safe_load(SESSIONS.read_text(encoding="utf-8")) if SESSIONS.is_file() else {}
        screens.append((sessions or {}).get("screen") or {})
        for session in (sessions or {}).get("sessions") or []:
            screens.append(session.get("screen") or {})
            for line in session.get("lines") or []:
                wants = line.get("want") or []
                for want in [wants] if isinstance(wants, str) else wants:
                    evals.parse_want(want, cf.CATALOG)
        for screen in screens:
            names.update(screen.get("open") or [])
            if screen.get("front"):
                names.add(screen["front"])
    finally:
        evals._name = real
    rows = [dict(r) for r in cf.ROWS]
    for name in sorted(n for n in names if cf.CATALOG.resolve(n).best is None):
        rows.append({"Name": name, "AppID": "eval." + re.sub(r"[^A-Za-z0-9]+", "", name), "Exe": "", "Args": ""})
    with CATALOG.open("w", encoding="utf-8") as out:
        out.write(_CATALOG_HEADER)
        yaml.safe_dump({"rows": rows}, out, sort_keys=False, allow_unicode=True, width=200)
    print(f"{CATALOG.relative_to(ROOT)}: {len(rows)} rows")
    return 0


def main(argv: list[str]) -> int:
    command = argv[0] if argv else "check"
    if command == "catalog":
        return regenerate_catalog()
    catalog = load_catalog()
    cases = evals.load_cases(catalog)
    leaked = leaks(cases, prompt_text(catalog))
    existing = read_splits()
    if command == "splits":
        split_of = assign(cases, existing, leaked)
        write_splits(cases, split_of)
        counts = {s: sum(v == s for v in split_of.values()) for s in ("train", "dev", "test")}
        print(f"{SPLITS.relative_to(ROOT)}: {counts}; leaked rows kept in train: {len(leaked)}")
        return 0
    missing = [c.text for c in cases if row_id(c.group, c.text) not in existing]
    bad = [rid for rid in leaked if existing.get(rid) in ("dev", "test")]
    for text in missing:
        print(f"no split: {text!r}")
    for rid in bad:
        print(f"leak in dev/test: {rid}")
    return 1 if missing or bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
