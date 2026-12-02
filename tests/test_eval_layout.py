"""The frozen eval layout (docs/eval): splits cover every row, dev/test never leak into the Tier 1 prompt (rule 5),
and the frozen catalog knows every app the evals name."""

import importlib.util
from pathlib import Path

import yaml

from nova.eval_child import row_id

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_layout", ROOT / "scripts" / "eval_layout.py")
layout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(layout)


def _cases():
    from nova import evals

    return evals.load_cases(layout.load_catalog())


def test_every_eval_row_has_exactly_one_split():
    data = yaml.safe_load(layout.SPLITS.read_text(encoding="utf-8"))
    ids = [row["id"] for split in ("train", "dev", "test") for row in data[split]]
    assert len(ids) == len(set(ids))
    assert {row_id(c.group, c.text) for c in _cases()} <= set(ids)


def test_no_dev_or_test_row_appears_in_the_tier1_prompt():
    catalog = layout.load_catalog()
    cases = _cases()
    split_of = layout.read_splits()
    leaked = layout.leaks(cases, layout.prompt_text(catalog))
    assert all(split_of[rid] == "train" for rid in leaked)


def test_no_duplicate_eval_rows():
    ids = [row_id(c.group, c.text) for c in _cases()]
    assert len(ids) == len(set(ids))


def test_the_frozen_catalog_resolves_every_want_and_session():
    from nova.session_eval import load_sessions

    catalog = layout.load_catalog()
    assert _cases()  # parse_want raises on an app the catalog doesn't know
    assert load_sessions(catalog)


def test_new_rows_never_land_in_test():
    class Case:
        def __init__(self, text):
            self.group, self.text, self.wants = "negative", text, ()

    existing = {row_id("negative", "old line"): "test"}
    out = layout.assign([Case("old line"), *(Case(f"brand new line {i}") for i in range(40))], existing, set())
    assert out[row_id("negative", "old line")] == "test"
    assert {v for k, v in out.items() if k != row_id("negative", "old line")} <= {"train", "dev"}


def test_leaked_rows_are_moved_to_train():
    class Case:
        group, text, wants = "negative", "take a note now", ()

    rid = row_id("negative", "take a note now")
    assert layout.assign([Case()], {rid: "test"}, {rid})[rid] == "train"
