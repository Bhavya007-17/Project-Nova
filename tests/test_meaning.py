"""Click by meaning's Tier 1 side (``nova.brain.meaning``) and the ``ui`` rows in the request — no model."""

import pytest

from nova.brain import meaning, prompt
from nova.brain.plan import PlanError, from_dict
from nova.brain.tier1 import Thought
from nova.governor import Choice


def act(step, confidence=0.85):
    return {"kind": "act", "steps": [step], "confidence": confidence}


def test_parse_takes_one_ui_click_with_a_number():
    assert meaning.parse(act({"action": "ui_click", "name": "x", "element": 3})) == (3, 0.85)
    assert meaning.parse(act({"action": "ui_click", "name": "x", "element": 2}, confidence=True)) == (2, 0.0)


def test_parse_refuses_everything_else():
    for data in (None, [], {"kind": "clarify", "steps": [], "confidence": 0.4},
                 act({"action": "ui_click", "name": "x"}),  # no number: it didn't find it in the rows
                 act({"action": "ui_click", "name": "x", "element": "3"}),
                 act({"action": "ui_click", "name": "x", "element": True}),
                 act({"action": "press", "keys": "ctrl+n"}),
                 {"kind": "act", "steps": [{"action": "ui_click", "name": "x", "element": 1}] * 2, "confidence": 0.9}):
        assert meaning.parse(data) is None


GPU = Choice("qwen3.5:4b", "gpu")


class FakeTier1:
    def __init__(self, thought, ready=GPU):
        self.thought, self.calls, self.choice = thought, [], ready
        self.kw: list[dict] = []

    def ready(self):
        return self.choice

    def think(self, text, seen, *, ui=None, page=None, choice=None, timeout=None):
        self.calls.append((text, seen, ui if page is None else page))
        self.kw.append({"choice": choice, "timeout": timeout})
        return self.thought


def test_asker_sends_the_rows_and_reads_the_pick():
    tier1 = FakeTier1(Thought(act({"action": "ui_click", "name": "the wrap thing", "element": 1}, 0.9)))
    ask = meaning.asker(tier1, front=lambda: "Notepad")
    assert ask("the wrap thing", ['1 menu item "Word wrap" off (View menu)']) == (1, 0.9)
    text, seen, ui = tier1.calls[0]
    assert text == "click the wrap thing" and seen.front == "Notepad"
    assert ui == ['1 menu item "Word wrap" off (View menu)']


def test_asker_gives_none_when_the_model_fails():
    assert meaning.asker(FakeTier1(Thought(error="timed out")))("x", ["1 button \"A\""]) is None


def test_request_carries_the_rows_and_the_schema_allows_element():
    data = prompt.request("click the wrap thing", front="Notepad", open_apps=["Notepad"], tab=None, apps=[],
                          ui=['1 menu item "Word wrap" off (View menu)'])
    assert data["ui"] == ['1 menu item "Word wrap" off (View menu)']
    assert "ui" not in prompt.request("hi", front=None, open_apps=[], tab=None, apps=[])
    steps = prompt.SCHEMA["properties"]["steps"]["items"]
    ui_click = next(s for s in steps["anyOf"] if s["properties"]["action"].get("const") == "ui_click")
    assert ui_click["properties"]["element"] == {"type": "integer"}


def test_plan_check_takes_an_element():
    plan = from_dict(act({"action": "ui_click", "name": "zoom", "element": 4}))
    assert plan.steps[0].get("element") == 4
    with pytest.raises(PlanError):
        from_dict(act({"action": "ui_click", "name": "zoom", "element": 0}))


def test_a_sure_row_that_shares_no_word_with_either_name_is_unsure():
    # "a new file" -> row 1 "Back", the model's own name for it "new file": nothing ties the number to the words
    lines = ['1 button "Back"', '2 button "New tab"']
    wrong = FakeTier1(Thought(act({"action": "ui_click", "name": "new file", "element": 1}, 0.9)))
    assert meaning.asker(wrong)("the button that makes a new file", lines) == (1, 0.0)
    # a synonym the model names: "loads a file" -> "Open", which it called "Open"
    synonym = FakeTier1(Thought(act({"action": "ui_click", "name": "Open", "element": 2}, 0.85)))
    assert meaning.asker(synonym)("the one that loads a file", ['1 button "Save"', '2 button "Open"']) == (2, 0.85)
    # his words name the row
    said = FakeTier1(Thought(act({"action": "ui_click", "name": "the one that loads", "element": 2}, 0.85)))
    assert meaning.asker(said)("new tab", lines) == (2, 0.85)


# --- fix F4: only a loaded model, only as long as the click has; page rows -----------------------------------------

def test_asker_never_waits_for_a_load_and_keeps_to_the_budget():
    cold = FakeTier1(Thought(act({"action": "ui_click", "name": "x", "element": 1})), ready=None)
    assert meaning.asker(cold)("x", ['1 button "X"']) is None and not cold.calls
    warm = FakeTier1(Thought(act({"action": "ui_click", "name": "x", "element": 1})))
    assert meaning.asker(warm)("x", ['1 button "X"'], 0.9) == (1, 0.85)
    assert warm.kw == [{"choice": Choice("qwen3.5:4b", "gpu"), "timeout": 0.9}]
    assert meaning.asker(warm)("x", ['1 button "X"'], 0.2) is None and len(warm.calls) == 1  # too little left


PAGE_ROWS = ["1 link: Rain sounds for sleep [Results] 40 hours", "2 link: Lofi beats [Results]",
             "3 button: Manage newsletter [Account]"]


def test_parse_takes_one_page_click_with_a_number():
    data = act({"action": "page_click", "description": "x", "element": 2})
    assert meaning.parse(data, "page_click") == (2, 0.85)
    assert meaning.parse(data) is None  # a ui_click is asked for
    assert meaning.parse(act({"action": "page_fill", "description": "x", "element": 2, "text": "y"}), "page_click") is None


def test_page_asker_sends_the_page_rows_and_reads_the_pick():
    tier1 = FakeTier1(Thought(act({"action": "page_click", "description": "the newsletter settings", "element": 3},
                                  0.9)))
    pick = meaning.page_asker(tier1)
    assert pick("the subscription settings for the newsletter", PAGE_ROWS, 1.2) == (3, 0.9)
    text, seen, rows = tier1.calls[0]
    assert text == "click the subscription settings for the newsletter" and rows == PAGE_ROWS
    assert seen.front == "Google Chrome" and tier1.kw[0]["timeout"] == 1.2


def test_page_asker_unsure_when_the_row_shares_no_word_and_none_without_a_pick():
    wrong = FakeTier1(Thought(act({"action": "page_click", "description": "sign up", "element": 2}, 0.95)))
    assert meaning.page_asker(wrong)("sign up", PAGE_ROWS, 1.2) == (2, 0.0)
    fill = FakeTier1(Thought(act({"action": "page_fill", "description": "search", "element": 1, "text": "x"})))
    assert meaning.page_asker(fill)("the search box", PAGE_ROWS, 1.2) is None  # not a click: no answer
    out_of_range = FakeTier1(Thought(act({"action": "page_click", "description": "x", "element": 9})))
    assert meaning.page_asker(out_of_range)("x", PAGE_ROWS, 1.2) is None
    cold = FakeTier1(Thought(act({"action": "page_click", "description": "x", "element": 1})), ready=None)
    assert meaning.page_asker(cold)("rain", PAGE_ROWS, 1.2) is None and not cold.calls


def test_shape_names_what_the_model_answered_without_its_words():
    data = act({"action": "page_fill", "description": "the secret words", "element": 1, "text": "more words"})
    assert meaning._shape(data) == "act: page_fill#1"
    assert meaning._shape({"kind": "clarify", "steps": [], "question": "which one?"}) == "clarify: "
    assert meaning._shape(None) == "no plan"


def test_page_asker_takes_a_ui_click_on_a_page_row():
    # Measured (selftest, qwen3.5:4b): with only page rows in front of it the model answered ui_click#21 for a
    # paraphrase. The rows it saw were the page's, so the number is a page row; its name counts as the description.
    tier1 = FakeTier1(Thought(act({"action": "ui_click", "name": "Manage newsletter", "element": 3}, 0.8)))
    assert meaning.page_asker(tier1)("the mailing list options", PAGE_ROWS, 1.2) == (3, 0.8)
    unnamed = FakeTier1(Thought(act({"action": "ui_click", "name": "subscriptions", "element": 3}, 0.8)))
    assert meaning.page_asker(unnamed)("the mailing list options", PAGE_ROWS, 1.2) == (3, 0.0)


# --- fix F6: vision's asker ------------------------------------------------------------------------------------------

class Looking:
    def __init__(self, text='{"point_2d": [120, 880]}', ready=GPU, vision=True, error=None):
        from nova.config import Llm

        self.text, self.choice, self.error, self.calls = text, ready, error, []
        self.llm = Llm(vision=vision)

    def ready(self):
        return self.choice

    def look(self, words, picture, choice, timeout):
        from nova.brain.llm import Reply

        self.calls.append((words, picture, choice, timeout))
        if self.error:
            raise self.error
        return Reply(self.text, 850.0, prompt_tokens=984)


def test_looker_answers_the_point_from_the_gpu_model():
    tier1 = Looking()
    look = meaning.looker(tier1)
    assert look.ready() and look("the gear", b"png") == (120, 880)
    assert tier1.calls == [("the gear", b"png", GPU, meaning.LOOK_S)]


@pytest.mark.parametrize("tier1", [Looking(ready=None), Looking(vision=False)])
def test_looker_is_not_ready_without_the_gpu_model_or_with_vision_off(tier1):
    from nova.actions.pointing import Blind

    look = meaning.looker(tier1)
    assert not look.ready() and look.on() is tier1.llm.vision
    with pytest.raises(Blind, match="show numbers"):
        look("the gear", b"png")
    assert tier1.calls == []


def test_a_model_that_cant_look_is_blind_and_a_bad_answer_is_none():
    from nova.actions.pointing import Blind
    from nova.brain.llm import LLMError

    with pytest.raises(Blind, match="took too long"):
        meaning.looker(Looking(error=LLMError("The local model took too long.")))("x", b"png")
    assert meaning.looker(Looking(text='{"point_2d": [2000, 5]}'))("x", b"png") is None
