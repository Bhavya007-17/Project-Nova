"""The router (SPEC §7): Tier 0 -> skills (stub) -> Tier 1 -> checked plan; questions settled before acting."""

import pytest

from catalog_fixture import CATALOG

from nova.actions.context import Context
from nova.brain.plan import Plan, step
from nova.brain.router import Router, describe_handoff
from nova.brain.tier0 import Tier0Resolver
from nova.brain.tier1 import Thought
from nova.events import BRAIN_OFFLINE
from nova.gate import Addressing, Env, WakeName, decide

EMPTY = Context(None, (), (), None, False, 0.0)


class FakeTier1:
    """Answers from a script: each call pops the next plan JSON (or an error)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []
        self.aborted = False

    def think(self, text, seen, catalog=None, *, asked=None, answer=None, choice=None, **extra):
        self.calls.append((text, asked, answer))
        self.extras = getattr(self, "extras", []) + [extra]
        answer_ = self.answers.pop(0)
        if isinstance(answer_, Thought):
            return answer_
        return Thought(answer_, ms=500.0)

    def abort(self):
        self.aborted = True


class Asker:
    def __init__(self, confirm=True, choose=0, answer="Notepad"):
        self._confirm, self._choose, self._answer = confirm, choose, answer
        self.asked = []

    def confirm(self, question):
        self.asked.append(("confirm", question))
        return self._confirm

    def choose(self, question, choices):
        self.asked.append(("choose", question, tuple(choices)))
        return self._choose

    def answer(self, question):
        self.asked.append(("answer", question))
        return self._answer


def route(text, tier1=None, **kw):
    return Router(tier1).route(text, EMPTY, CATALOG, **kw)


def test_tier_0_first_and_no_llm_call():
    tier1 = FakeTier1()
    routed = route("open chrome", tier1)
    assert routed.tier == "0" and routed.plan.steps == (step("open_app", app="Google Chrome"),)
    assert tier1.calls == []


def test_what_tier_0_misses_goes_to_tier_1_and_is_checked():
    tier1 = FakeTier1({"kind": "act", "steps": [{"action": "open_app", "app": "Canvas"}], "confidence": 0.95})
    routed = route("can you get canvas up for me", tier1)
    assert routed.tier == "1" and routed.plan.steps == (step("open_url", url="https://canvas.vt.edu"),)
    assert routed.thought.ms == 500.0


def test_always_listening_never_asks_the_llm():
    tier1 = FakeTier1()
    routed = route("can you get canvas up for me", tier1, strict=True)
    assert routed.plan is None and routed.tier == "none" and tier1.calls == []


def test_tier_1_problems_and_kinds_become_island_words():
    assert route("x", FakeTier1(Thought(error="Ollama isn't answering"))).note == "Ollama isn't answering"
    teach = route("turn on dark mode in fusion", FakeTier1({"kind": "teach", "steps": [], "confidence": 0.7}))
    assert teach.plan is None and "show me" in teach.note
    ignored = route("my roommate keeps opening the window", FakeTier1({"kind": "ignore", "steps": [], "confidence": 1}),
                    via="follow-up")
    assert ignored.quiet and ignored.plan is None
    addressed = route("my roommate keeps opening the window", FakeTier1({"kind": "ignore", "steps": [],
                                                                         "confidence": 1}), via="key")
    assert not addressed.quiet


def test_without_tier_1_its_said_plainly():
    assert route("make me a sandwich").note == "Didn't get “make me a sandwich”"


def test_settle_runs_the_option_he_picks():
    router = Router(FakeTier1())
    routed = router.route("open the microsoft one", EMPTY, CATALOG)  # Tier 0: Teams / Edge / Store?
    asker = Asker(choose=1)
    settled = router.settle(routed, "open the microsoft one", EMPTY, CATALOG, asker)
    assert settled.asked == "clarify" and settled.plan.kind == "act"
    assert asker.asked[0][0] == "choose"


def test_settle_yes_no_and_no_means_cancelled():
    plan = {"kind": "act", "steps": [{"action": "open_app", "app": "Notepad"}], "confidence": 0.4}
    router = Router(FakeTier1(plan))
    routed = router.route("I kinda want notepad up", EMPTY, CATALOG)
    assert routed.tier == "1" and routed.plan.kind == "clarify"
    yes = router.settle(routed, "I kinda want notepad up", EMPTY, CATALOG, Asker(confirm=True))
    assert yes.plan.steps == (step("open_app", app="Notepad"),)
    no = router.settle(routed, "I kinda want notepad up", EMPTY, CATALOG, Asker(confirm=False))
    assert no.plan is None and no.cancelled
    # In a talk the same question is a Clarify with its one choice (fix F3): the next clause can move on from it.
    asker = Asker(choose=0)
    talked = router.settle(routed, "I kinda want notepad up", EMPTY, CATALOG, asker, via="talk")
    assert asker.asked == [("choose", routed.plan.question, routed.plan.choices)] and len(routed.plan.choices) == 1
    assert talked.plan.steps == (step("open_app", app="Notepad"),)


def test_the_models_question_goes_back_to_it_with_his_answer():
    tier1 = FakeTier1(
        {"kind": "clarify", "steps": [], "confidence": 0.3, "question": "Open which one?",
         "choices": ["Google Chrome", "Notepad"]},
        {"kind": "act", "steps": [{"action": "open_app", "app": "Notepad"}], "confidence": 0.9},
    )
    router = Router(tier1)
    routed = router.route("open the thing", EMPTY, CATALOG)
    moves = []
    settled = router.settle(routed, "open the thing", EMPTY, CATALOG, Asker(choose=1), progress=moves.append)
    assert settled.plan.steps == (step("open_app", app="Notepad"),) and len(settled.rounds) == 2
    assert tier1.calls[1] == ("open the thing", "Open which one?", "Notepad")
    assert moves == ["thinking"]


def test_an_open_question_takes_whatever_he_says():
    tier1 = FakeTier1(
        {"kind": "clarify", "steps": [], "confidence": 0.3, "question": "What should I open?"},
        {"kind": "act", "steps": [{"action": "open_app", "app": "Calculator"}], "confidence": 0.9},
    )
    router = Router(tier1)
    routed = router.route("open it", EMPTY, CATALOG)
    asker = Asker(answer="the calculator")
    settled = router.settle(routed, "open it", EMPTY, CATALOG, asker)
    assert asker.asked == [("answer", "What should I open?")]
    assert settled.plan.steps == (step("open_app", app="Calculator"),)


def test_questions_stop_after_two_replans():
    question = {"kind": "clarify", "steps": [], "confidence": 0.3, "question": "Which?", "choices": ["A", "B"]}
    router = Router(FakeTier1(question, question, question))
    routed = router.route("do the thing", EMPTY, CATALOG)
    settled = router.settle(routed, "do the thing", EMPTY, CATALOG, Asker())
    assert settled.plan is None and "another way" in settled.note and len(settled.rounds) == 3


def test_handoffs_say_what_they_would_do():
    plan = Plan("handoff", handoff={"to": "claude", "mode": "text", "prompt": "write a cover letter for bosch"})
    assert describe_handoff(plan) == "Would hand off to Claude: “write a cover letter for bosch”"
    voice = Plan("handoff", handoff={"to": "chatgpt", "mode": "voice", "prompt": "x" * 80})
    assert describe_handoff(voice).startswith("Would hand off to ChatGPT (voice): “xxx") and "…" in describe_handoff(voice)


def test_abort_reaches_tier_1():
    tier1 = FakeTier1()
    Router(tier1).abort()
    assert tier1.aborted


def test_tier_0_guesses_let_tier_1_try_first():
    tier1 = FakeTier1({"kind": "act", "steps": [{"action": "tab", "op": "new"}], "confidence": 0.9})
    routed = route("I need a new dab", tier1)
    assert routed.tier == "1" and routed.plan.steps == (step("tab", op="new"),)
    unsure = FakeTier1({"kind": "clarify", "steps": [], "confidence": 0.3, "question": "Open what?"})
    routed = route("I need a new dab", unsure)
    assert routed.tier == "0" and routed.plan.kind == "clarify" and routed.plan.choices == ("Youtube",)
    assert route("I need a new dab", FakeTier1(Thought(error="Ollama isn't answering"))).plan.kind == "clarify"
    sure = FakeTier1()
    assert route("open chrome", sure).tier == "0" and sure.calls == []  # a sure Tier 0 plan never asks the model


# --- Stage 06: the page in front -------------------------------------------------------------------------------------

from nova.actions.chrome import PageRows  # noqa: E402
from nova.chrome.pagemap import Element, Scored  # noqa: E402


class PageTier1(FakeTier1):
    def think(self, text, seen, catalog=None, *, asked=None, answer=None, choice=None, page=None):
        self.pages = getattr(self, "pages", []) + [page]
        return super().think(text, seen, catalog, asked=asked, answer=answer, choice=choice)


SIGN_IN = Element("0:3", "button", "Sign in")


def test_a_plain_click_on_the_page_needs_no_llm():
    direct = step("page_click", description="hit that sign in thing", element="0:3", label="Sign in")
    pages = []

    def page(text, ctx):
        pages.append(text)
        return PageRows((Scored(SIGN_IN, 100.0, 0),), 12.0, direct)

    tier1 = PageTier1()
    routed = Router(tier1, page=page).route("hit that sign in thing", EMPTY, CATALOG)
    assert routed.tier == "page" and routed.plan.steps == (direct,) and routed.page_ms == 12.0
    assert tier1.calls == [] and pages == ["hit that sign in thing"]


def test_a_bare_button_name_on_the_window_in_front_needs_no_llm():
    asked = []

    def buttons(text, ctx):
        asked.append(text)
        return "Don't save" if text == "don't save" else None

    tier1 = FakeTier1({"kind": "act", "steps": [{"action": "open_app", "app": "Canvas"}], "confidence": 0.95})
    router = Router(tier1, buttons=buttons)
    routed = router.route("don't save", EMPTY, CATALOG)
    assert routed.tier == "screen" and routed.plan.steps == (step("ui_click", name="Don't save"),)
    assert tier1.calls == []
    assert router.route("can you get canvas up for me", EMPTY, CATALOG).tier == "1"  # no such button: the model
    assert router.route("open chrome", EMPTY, CATALOG).tier == "0"  # Tier 0 first, no screen read
    assert router.route("don't save", EMPTY, CATALOG, strict=True).plan is None  # overheard: never clicks
    assert asked == ["don't save", "can you get canvas up for me"]


def test_otherwise_tier_1_sees_the_same_page_once():
    rows = PageRows((Scored(SIGN_IN, 60.0, 0), Scored(Element("0:4", "link", "Help"), 0.0, 1)), 9.0)
    fetched = []

    def page(text, ctx):
        fetched.append(text)
        return rows

    tier1 = PageTier1({"kind": "act", "steps": [{"action": "page_click", "description": "the blue one", "element": 2}],
                       "confidence": 0.9})
    routed = Router(tier1, page=page).route("press the blue one", EMPTY, CATALOG)
    assert routed.tier == "1" and routed.plan.steps == (
        step("page_click", description="the blue one", element="0:4", label="Help"),)
    assert fetched == ["press the blue one"] and tier1.pages == [["1 button: Sign in", "2 link: Help"]]
    assert routed.page_ms == 9.0


def test_always_listening_never_asks_the_llm_about_a_guess_or_an_unsafe_plan():
    for text in ("open foam", "close notepad", "type hello world", "click the first link"):
        tier1 = FakeTier1()
        routed = route(text, tier1, strict=True, via="always")
        assert tier1.calls == [] and routed.plan is None and routed.tier == "none", text


@pytest.mark.parametrize("speakers", [False, True])
@pytest.mark.parametrize(
    "heard",
    ["open spotify", "pause", "next", "stop", "new tab", "volume up", "open foam", "close notepad",
     "can you get canvas up for me", "open the zorblax", "type hello world", "um next please"],
)
def test_speech_nobody_addressed_to_nova_never_reaches_tier_1(heard, speakers):
    """SPEC §5: what the gate lets through un-addressed is safe-only, and safe-only routes stay on Tier 0."""
    env = Env(WakeName.of("Nova"), True, Tier0Resolver(CATALOG), speakers=speakers)
    decision = decide(heard, Addressing(), env)
    if not decision.accepted:
        return  # nothing reaches the brain at all
    assert decision.via == "always" and decision.safe_only
    tier1 = FakeTier1()
    routed = route(decision.text, tier1, strict=decision.safe_only, via=decision.via)
    assert tier1.calls == [] and routed.tier == "0" and routed.plan is not None and routed.plan.kind == "act"


def test_always_listening_never_reads_the_page():
    fetched = []
    Router(PageTier1(), page=lambda text, ctx: fetched.append(text)).route("press the blue one", EMPTY, CATALOG,
                                                                          strict=True)
    assert fetched == []


# --- Stage 07b: talk sessions ------------------------------------------------------------------------------------------

from nova.brain.router import MAX_BEFORE  # noqa: E402

IGNORE = {"kind": "ignore", "steps": [], "confidence": 0.9}
UNSURE = {"kind": "act", "steps": [{"action": "open_app", "app": "Notepad"}], "confidence": 0.4}
QUESTION = {"kind": "clarify", "steps": [], "confidence": 0.3, "question": "Open which one?",
            "choices": ["Google Chrome", "Notepad"]}


class ContextTier1(FakeTier1):
    """Records the ``before`` it was given (absent = not passed at all)."""

    def think(self, text, seen, catalog=None, *, asked=None, answer=None, choice=None, **extra):
        self.befores = getattr(self, "befores", []) + [extra.get("before", "absent")]
        return super().think(text, seen, catalog, asked=asked, answer=answer, choice=choice)


def test_talk_context_keeps_the_last_five_steps():
    router = Router()
    assert router.before == () and MAX_BEFORE == 5
    for i in range(7):
        router.remember(f"open app {i}", True, f"Opened {i}")
    assert len(router.before) == 5
    assert router.before[0] == "open app 2: Opened 2" and router.before[-1] == "open app 6: Opened 6"  # oldest first


def test_talk_context_entries_are_short_and_say_failed():
    router = Router()
    router.remember("open the notes app", False, "Couldn't find the notes app")
    router.remember("google search " + "very long words " * 10, True, "Searched Google")
    failed, long = router.before
    assert failed == "open the notes app: failed, Couldn't find the notes app"
    assert len(long) <= 60 and long.endswith("…")


def test_forget_talk_clears_it():
    router = Router()
    router.remember("open notepad", True, "Opened Notepad")
    router.forget_talk()
    assert router.before == ()


def test_ignore_inside_a_session_is_quiet():
    routed = route("the weather is nice today", FakeTier1(IGNORE), talk=True, via="talk", request=False)
    assert routed.plan is None and routed.quiet
    asked = route("can you believe it", FakeTier1(IGNORE), talk=True, via="talk", request=True)
    assert asked.plan is None and asked.quiet  # ignore is quiet in a talk however it was worded


def test_low_confidence_non_request_is_dropped_quietly():
    routed = route("notepad would be handy", FakeTier1(UNSURE), talk=True, via="talk", request=False)
    assert routed.plan is None and routed.quiet and not routed.cancelled


def test_low_confidence_request_still_asks():
    routed = route("can you put notepad up", FakeTier1(UNSURE), talk=True, via="talk", request=True)
    assert routed.plan.kind == "clarify" and not routed.quiet
    # addressed inside a talk (a held key, "Nova, ..."): an unsure plan asks, however it was worded
    keyed = route("notepad would be handy", FakeTier1(UNSURE), talk=True, via="key", request=False)
    assert keyed.plan.kind == "clarify" and not keyed.quiet


def test_model_question_for_a_non_request_is_dropped():
    routed = route("the other thing was weird", FakeTier1(QUESTION), talk=True, via="talk", request=False)
    assert routed.plan is None and routed.quiet
    sure = route("notepad would be handy",
                 FakeTier1({"kind": "act", "steps": [{"action": "open_app", "app": "Notepad"}], "confidence": 0.95}),
                 talk=True, via="talk", request=False)
    assert sure.plan.kind == "act"  # a sure plan runs: only unsure non-requests are dropped


def test_context_only_goes_to_talk_clauses():
    tier1 = ContextTier1(UNSURE, UNSURE, QUESTION, {"kind": "act", "steps": [{"action": "open_app",
                                                                               "app": "Notepad"}],
                                                    "confidence": 0.9})
    router = Router(tier1)
    router.remember("open notepad", True, "Opened Notepad")
    router.route("make a new one in there", EMPTY, CATALOG, via="key")
    router.route("make a new one in there", EMPTY, CATALOG, talk=True, via="talk")
    assert tier1.befores == ["absent", ("open notepad: Opened Notepad",)]
    # his answer to the model's question goes back with the same context
    routed = router.route("open the notepad thing i had", EMPTY, CATALOG, talk=True, via="talk")
    router.settle(routed, "open the notepad thing i had", EMPTY, CATALOG, Asker(choose=1), via="talk")
    assert tier1.befores[2:] == [("open notepad: Opened Notepad",)] * 2
    router.forget_talk()
    assert router.before == ()


# --- fix F3: what a talk clause shows -----------------------------------------------------------------------------

def talk(text, *answers, request=True, router=None):
    router = router or Router(FakeTier1(*answers))
    return router.route(text, EMPTY, CATALOG, talk=True, via="talk", request=request)


def test_a_talk_clause_with_no_plan_shows_nothing():
    unsaid = {"kind": "act", "steps": [{"action": "type_text", "text": "dear sir"}], "confidence": 0.9}
    routed = talk("can you look into it", unsaid)
    assert routed.plan is None and routed.quiet and not routed.cancelled
    teach = talk("can you reorganize the desktop icons", {"kind": "teach", "steps": [], "confidence": 0.8})
    assert teach.plan is None and teach.quiet
    keyed = Router(FakeTier1(unsaid)).route("can you look into it", EMPTY, CATALOG, talk=True, via="key")
    assert keyed.plan is None and not keyed.quiet and keyed.note  # a held key still hears why


def test_an_app_he_asked_for_that_isnt_here_is_still_said_in_a_talk():
    missing = {"kind": "act", "steps": [{"action": "open_app", "app": "Frobnicator"}], "confidence": 0.95}
    routed = talk("open frobnicator", missing)
    assert routed.plan is None and not routed.quiet and "Frobnicator" in routed.note
    aside = talk("frobnicator was a weird name", missing, request=False)
    assert aside.plan is None and aside.quiet  # said in passing: nothing


def test_the_model_failing_on_a_talk_request_is_said_but_not_on_chatter():
    timeout = Thought(error="The local model took too long.", ms=9000.0)
    asked = talk("can you look into it", timeout)
    assert asked.plan is None and not asked.quiet and asked.note == "The local model took too long."
    aside = talk("that was a long day", Thought(error="The local model took too long.", ms=9000.0), request=False)
    assert aside.plan is None and aside.quiet


def test_brain_offline_is_said_once_a_talk_session():
    router = Router(FakeTier1(*[Thought(error=BRAIN_OFFLINE) for _ in range(4)]))
    first = talk("that was a long day", request=False, router=router)
    assert first.plan is None and not first.quiet and first.note == BRAIN_OFFLINE
    again = talk("can you look into it", router=router)
    assert again.plan is None and again.quiet  # said once this session
    router.forget_talk()  # a new session
    assert not talk("that was a long day", request=False, router=router).quiet
    keyed = router.route("can you look into it", EMPTY, CATALOG, talk=True, via="key")
    assert not keyed.quiet  # a held key always hears it


END = {"kind": "act", "steps": [{"action": "listening", "op": "end_session"}], "confidence": 0.9}


def test_only_tier_0_closing_phrases_end_a_talk():
    tier1 = talk("well I should get going now", END)
    assert tier1.plan is None and tier1.quiet
    tier0 = talk("that's all")
    assert tier0.tier == "0" and tier0.plan.steps == (step("listening", op="end_session"),)
    keyed = Router(FakeTier1(END)).route("well I should get going now", EMPTY, CATALOG, talk=True, via="key")
    assert keyed.plan.steps == (step("listening", op="end_session"),)  # held key: the model's word counts


def typed(words):
    return {"kind": "act", "steps": [{"action": "type_text", "text": words}], "confidence": 0.9}


def test_a_talk_clause_is_never_typed_or_searched_back_as_it_was_said():
    assert talk("Hey there.", typed("Hey there"), request=False).quiet
    assert talk("um, chapter three", typed("chapter three"), request=False).quiet
    searched = {"kind": "act", "steps": [{"action": "web_search", "query": "piano covers"}], "confidence": 0.9}
    assert talk("piano covers", searched, request=False).quiet
    # a typing verb or words around the text: typed as asked
    titled = talk("make the title say hello", typed("hello"))
    assert titled.plan.steps == (step("type_text", text="hello", submit=False),)
    assert talk("type hey there", typed("hey there")).plan.kind == "act"
    keyed = Router(FakeTier1(typed("Hey there"))).route("Hey there.", EMPTY, CATALOG, talk=True, via="key")
    assert keyed.plan.kind == "act"  # held for it: typed


def test_a_statement_in_a_talk_is_flagged_to_the_model():
    tier1 = FakeTier1(IGNORE, IGNORE, IGNORE)
    router = Router(tier1)
    talk("the weather is nice today", request=False, router=router)
    talk("can you open the weather", request=True, router=router)
    router.route("the weather is nice today", EMPTY, CATALOG, talk=True, via="key", request=False)
    assert [e.get("statement") for e in tier1.extras] == [True, None, None]



def test_in_a_talk_the_model_never_asks_about_a_clause_that_names_nothing_it_knows():
    pass_which = {"kind": "clarify", "steps": [], "confidence": 0.3, "question": "Pass which one?",
                  "choices": ["Google Chrome", "Notepad"]}
    assert talk("can you pass me that", pass_which).quiet
    named = talk("can you put notepad up", QUESTION)
    assert named.plan.kind == "clarify" and not named.quiet  # he named an app: the question stands
    keyed = Router(FakeTier1(pass_which)).route("can you pass me that", EMPTY, CATALOG, talk=True, via="key")
    assert keyed.plan.kind == "clarify"  # held for it: asked


def test_in_a_talk_a_sound_alike_guess_about_nothing_named_is_dropped():
    guess = talk("can you sort these out", IGNORE)
    assert guess.plan is None and guess.quiet
    keyed = Router(FakeTier1(IGNORE)).route("can you sort these out", EMPTY, CATALOG, talk=True, via="key")
    assert keyed.plan.kind == "clarify" and keyed.plan.guess



def test_in_a_talk_type_alone_starts_dictation():
    for said in ("type", "Type.", "start typing", "dictation mode"):
        routed = talk(said)
        assert routed.tier == "0" and [s.action for s in routed.plan.steps] == ["dictation"] and not routed.quiet
