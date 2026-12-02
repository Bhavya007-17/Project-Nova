import pytest

from nova import negatives_draft as nd


def test_the_planner_family_is_refused():
    with pytest.raises(ValueError):
        nd.refuse_planner_family("qwen3.5:2b-q4_K_M")
    nd.refuse_planner_family("llama3.2:3b")


def test_drafts_matching_eval_rows_the_prompt_or_each_other_are_dropped():
    drafts = [("small talk", "the pizza place closes early"), ("small talk", "The pizza place, closes early!"),
              ("acks", "open spotify for me"), ("tv", "previously on the show"), ("tv", "  wait   what  ")]
    kept = nd.dedupe(drafts, known=["Open Spotify for me"], prompt_text="… and then previously on the show …")
    assert kept == [("small talk", "the pizza place closes early"), ("tv", "wait what")]


def test_draft_spreads_the_request_over_the_seed_categories():
    calls = []

    def fake(url, model, prompt, *, seed):
        calls.append(prompt)
        return [f"line {len(calls)} a", f"line {len(calls)} b"]

    kept = nd.draft(5, "llama3.2:3b", url="http://x", known=[], prompt_text="", generate=fake)
    assert len(kept) == 5 and len(calls) >= 3
