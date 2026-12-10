"""The executor (SPEC §8, §14): steps in order, risk check first, confirm / clarify through an asker, stop on failure."""

from nova.actions.apps import Outcome
from nova.actions.native import ActionError
from nova.brain.executor import Executor
from nova.brain.plan import Plan, act, step
from nova.brain.risk import Scene


class FakeHands:
    def __init__(self, scene=None, fail=None):
        self.ran = []
        self._scene = scene or Scene()
        self._fail = fail

    def scene(self, s, ctx):
        return self._scene

    def label(self, s):
        return s.action

    def run(self, s, ctx):
        if s.action == self._fail:
            raise ActionError(f"{s.action} broke")
        self.ran.append(s)
        return Outcome(f"did {s.action}", "plain")


class FakeAsker:
    def __init__(self, confirm=True, choose=0):
        self.questions = []
        self._confirm = confirm
        self._choose = choose

    def confirm(self, question):
        self.questions.append(question)
        return self._confirm

    def choose(self, question, choices):
        self.questions.append((question, tuple(choices)))
        return self._choose


def run(plan, hands=None, asker=None, progress=None):
    hands = hands or FakeHands()
    asker = asker or FakeAsker()
    seen = []
    executor = Executor(hands, asker, progress=lambda labels, i: seen.append((labels, i)))
    result = executor.run(plan, ctx=None)
    if progress is not None:
        progress.extend(seen)
    return result, hands, asker


def test_steps_run_in_order_and_report_progress():
    seen = []
    result, hands, _ = run(act(step("open_app", app="Notepad"), step("type_text", text="hi", submit=True)), progress=seen)
    assert result.ok and [s.action for s in hands.ran] == ["open_app", "type_text"]
    assert result.detail == "did open_app · did type_text"
    assert seen == [(("open_app", "type_text"), 0), (("open_app", "type_text"), 1)]
    assert all(r.ok and r.ms >= 0 for r in result.steps) and result.started_at is not None


def test_refused_steps_never_run():
    hands = FakeHands(scene=Scene(password=True))
    result, hands, asker = run(act(step("type_text", text="hunter2")), hands=hands)
    assert not result.ok and "password" in result.detail and hands.ran == [] and asker.questions == []


def test_risky_steps_wait_for_yes():
    teams = Scene(app="Microsoft Teams", exe="ms-teams.exe")
    result, hands, asker = run(act(step("type_text", text="late", submit=True)), hands=FakeHands(teams))
    assert result.ok and asker.questions == ["Send “late”?"] and len(hands.ran) == 1
    for answer in (False, None):
        result, hands, _ = run(act(step("type_text", text="late", submit=True)), hands=FakeHands(teams),
                               asker=FakeAsker(confirm=answer))
        assert not result.ok and result.cancelled and hands.ran == []


def test_a_failing_step_stops_the_rest():
    hands = FakeHands(fail="window")
    plan = act(step("open_app", app="Claude"), step("window", op="maximize", target="active"), step("tab", op="new"))
    result, hands, _ = run(plan, hands=hands)
    assert not result.ok and result.detail == "window broke" and [s.action for s in hands.ran] == ["open_app"]
    assert [r.ok for r in result.steps] == [True, False]


def test_clarify_asks_then_runs_the_chosen_option():
    options = (act(step("open_app", app="Google Chrome")), act(step("open_app", app="Calculator")))
    plan = Plan("clarify", question="Open which one?", choices=("Google Chrome", "Calculator"), options=options)
    result, hands, asker = run(plan, asker=FakeAsker(choose=1))
    assert result.ok and hands.ran == [step("open_app", app="Calculator")]
    assert asker.questions == [("Open which one?", ("Google Chrome", "Calculator"))]
    result, hands, _ = run(plan, asker=FakeAsker(choose=None))
    assert result.cancelled and hands.ran == []


def test_cancel_stops_before_the_next_step():
    class Cancelling(FakeHands):
        def run(self, s, ctx):
            outcome = super().run(s, ctx)
            executor.cancel()
            return outcome

    hands = Cancelling()
    executor = Executor(hands, FakeAsker())
    result = executor.run(act(step("open_app", app="Notepad"), step("tab", op="new")), ctx=None)
    assert result.cancelled and [s.action for s in hands.ran] == ["open_app"]


def test_other_plan_kinds_wait_for_later_stages():
    result, hands, _ = run(Plan("handoff", handoff={"to": "claude"}))
    assert not result.ok and hands.ran == []


def test_a_single_choice_is_a_yes_no_question():
    plan = Plan("clarify", question="Close Notepad?", choices=("Notepad",), options=(act(step("close_app", app="Notepad")),))
    result, hands, asker = run(plan, asker=FakeAsker(confirm=True))
    assert result.ok and asker.questions == ["Close Notepad?"] and hands.ran == [step("close_app", app="Notepad")]
    result, hands, _ = run(plan, asker=FakeAsker(confirm=False))
    assert result.cancelled and hands.ran == []


# --- Stage 06: steps resolved against the page / Canvas before they run ----------------------------------------------

from nova.brain.executor import Pick  # noqa: E402


class ResolvingHands(FakeHands):
    """page_click "the blue button" resolves to an element; canvas_open_item may need a choice; canvas_due answers."""

    def __init__(self, resolutions, scene=None):
        super().__init__(scene=scene)
        self.resolutions = resolutions
        self.previews = []

    def resolve(self, s, ctx):
        found = self.resolutions.get(s.action)
        return found(s) if callable(found) else (found if found is not None else s)

    def preview(self, s, on):
        self.previews.append((s.get("label"), on))


def test_a_resolved_click_is_risk_checked_on_its_real_label():
    resolved = step("page_click", description="the blue button", element="0:4", label="Submit Assignment")
    hands = ResolvingHands({"page_click": resolved})
    result, hands, asker = run(act(step("page_click", description="the blue button")), hands=hands)
    assert result.ok and asker.questions == ["Click “Submit Assignment”?"] and hands.ran == [resolved]
    assert hands.previews == [("Submit Assignment", True)]  # highlighted while asking; the click itself flashes it
    result, hands, _ = run(act(step("page_click", description="the blue button")),
                           hands=ResolvingHands({"page_click": resolved}), asker=FakeAsker(confirm=False))
    assert result.cancelled and hands.ran == [] and hands.previews == [("Submit Assignment", True), ("Submit Assignment", False)]


def test_several_matches_are_a_numbered_choice():
    options = (step("canvas_open", url="https://canvas.vt.edu/a/1", title="HW 5"),
               step("canvas_open", url="https://canvas.vt.edu/a/2", title="Pre-lab"))
    pick = Pick("2 due today — which one?", ("HW 5 · today", "Pre-lab · today"), options)
    hands = ResolvingHands({"canvas_open_item": pick})
    result, hands, asker = run(act(step("canvas_open_item", item="my assignment for today")), hands=hands,
                               asker=FakeAsker(choose=1))
    assert result.ok and hands.ran == [options[1]] and result.asked == "clarify"
    assert asker.questions == [("2 due today — which one?", ("HW 5 · today", "Pre-lab · today"))]
    result, hands, _ = run(act(step("canvas_open_item", item="x")), hands=ResolvingHands({"canvas_open_item": pick}),
                           asker=FakeAsker(choose=None))
    assert result.cancelled and hands.ran == []


def test_one_match_in_a_pick_is_yes_no():
    pick = Pick("Open HW 5?", ("HW 5",), (step("canvas_open", url="https://canvas.vt.edu/a/1", title="HW 5"),))
    result, hands, asker = run(act(step("canvas_open_item", item="x")), hands=ResolvingHands({"canvas_open_item": pick}))
    assert result.ok and asker.questions == ["Open HW 5?"] and len(hands.ran) == 1


def test_an_optional_list_needs_no_answer():
    pick = Pick("3 due this week", ("HW 5 · today", "Lab 3 · Fri", "Quiz 2 · Nov 10"),
                tuple(step("canvas_open", url=f"https://canvas.vt.edu/a/{i}", title=str(i)) for i in range(3)),
                optional=True, detail="3 due this week", hold=6.0)
    result, hands, _ = run(act(step("canvas_due", range="week")), hands=ResolvingHands({"canvas_due": pick}),
                           asker=FakeAsker(choose=None))
    assert result.ok and not result.cancelled and result.detail == "3 due this week" and hands.ran == []
    result, hands, _ = run(act(step("canvas_due", range="week")), hands=ResolvingHands({"canvas_due": pick}),
                           asker=FakeAsker(choose=2))
    assert result.ok and hands.ran == [pick.steps[2]]


def test_a_resolution_can_be_the_answer_itself():
    answer = Outcome("Nothing due today — next: HW 6 (Thermodynamics), Nov 12", hold=6.0)
    result, hands, _ = run(act(step("canvas_open_item", item="today")), hands=ResolvingHands({"canvas_open_item": answer}))
    assert result.ok and result.detail.startswith("Nothing due today") and result.hold == 6.0 and hands.ran == []


def test_resolution_failures_stop_the_plan():
    def broken(s):
        raise ActionError("Couldn't find “purple” on this page.")

    result, hands, _ = run(act(step("page_click", description="purple"), step("tab", op="new")),
                           hands=ResolvingHands({"page_click": broken}))
    assert not result.ok and result.detail == "Couldn't find “purple” on this page." and hands.ran == []


def test_a_list_or_an_answer_counts_as_the_start():
    pick = Pick("3 due this week", ("a", "b", "c"),
                tuple(step("canvas_open", url=f"https://canvas.vt.edu/a/{i}", title=str(i)) for i in range(3)),
                optional=True, detail="3 due this week")
    result, _, _ = run(act(step("canvas_due", range="week")), hands=ResolvingHands({"canvas_due": pick}),
                       asker=FakeAsker(choose=None))
    assert result.started_at is not None
    result, _, _ = run(act(step("canvas_due", range="today")),
                       hands=ResolvingHands({"canvas_due": Outcome("Nothing due today", hold=6.0)}))
    assert result.started_at is not None


def test_do_that_again_repeats_the_last_plan():
    hands, asker = FakeHands(), FakeAsker()
    executor = Executor(hands, asker)
    again = act(step("nova", op="again"))
    first = executor.run(again, ctx=None)
    assert not first.ok and first.detail == "Nothing to repeat yet." and hands.ran == []
    executor.run(act(step("scroll", dir="down")), ctx=None)
    result = executor.run(again, ctx=None)
    assert result.ok and [s.action for s in hands.ran] == ["scroll", "scroll"]
    executor.run(act(step("nova", op="help")), ctx=None)  # help is never what "again" repeats
    executor.run(again, ctx=None)
    assert [s.action for s in hands.ran][-1] == "scroll"


def test_again_skips_failed_and_cancelled_plans():
    hands = FakeHands(fail="close_app")
    executor = Executor(hands, FakeAsker())
    executor.run(act(step("volume", op="up")), ctx=None)
    executor.run(act(step("close_app", app="Notepad")), ctx=None)
    executor.run(act(step("nova", op="again")), ctx=None)
    assert [s.action for s in hands.ran] == ["volume", "volume"]


def test_again_after_a_clarify_repeats_the_chosen_option():
    hands = FakeHands()
    executor = Executor(hands, FakeAsker(choose=1))
    options = (act(step("open_app", app="Notepad")), act(step("open_app", app="Notion")))
    executor.run(Plan("clarify", question="Which?", choices=("Notepad", "Notion"), options=options), ctx=None)
    executor.run(act(step("nova", op="again")), ctx=None)
    assert [s.get("app") for s in hands.ran] == ["Notion", "Notion"]


# --- Stage 07d: a task is one step; the hands run the look → pick → act loop -----------------------------------------

from nova.brain.task import Result as TaskResult  # noqa: E402


class TaskHands(FakeHands):
    def __init__(self, result, asks=()):
        super().__init__()
        self.tasks = []
        self._result = result
        self._asks = asks

    def task(self, goal, mode, *, kept=(), point=False, confirm, stopped, progress, ctx=None):
        self.tasks.append((goal, mode, kept, point))
        progress("Click “View”", 1)
        for question in self._asks:
            if not confirm(question):
                return TaskResult("declined", "Cancelled")
        return self._result


WRAPPED = TaskResult("done", "Done — Word wrap is on", ("Click “View”", "Click “Word wrap”"),
                     (step("ui_click", name="View", role="menu item"), step("ui_click", name="Word wrap", role="menu item")))


def test_a_task_runs_through_the_hands():
    seen = []
    result, hands, _ = run(act(step("task", goal="turn on word wrap", mode="do")), hands=TaskHands(WRAPPED), progress=seen)
    assert result.ok and result.detail == "Done — Word wrap is on"
    assert hands.tasks == [("turn on word wrap", "do", (), False)]
    assert seen[-1] == (("Click “View”",), 0)


def test_a_task_keeps_its_hop_times_for_the_trace():
    timed = TaskResult("done", "Done", pick_ms=(600.0, 700.0), step_ms=(1500.0,), ring_ms=(400.0,))
    result, _, _ = run(act(step("task", goal="turn on word wrap")), hands=TaskHands(timed))
    last = result.steps[-1]
    assert (last.pick_ms, last.step_ms, last.ring_ms) == ((600.0, 700.0), (1500.0,), (400.0,))
    stuck = TaskResult("stuck", "Stuck", pick_ms=(900.0,))
    result, _, _ = run(act(step("task", goal="turn on word wrap")), hands=TaskHands(stuck))
    assert result.steps[-1].pick_ms == (900.0,)  # a failed task's picks count too


def test_a_task_that_gets_stuck_fails_and_says_why():
    stuck = TaskResult("stuck", "I couldn't find how to do that — say 'show me' and I'll learn.")
    result, _, _ = run(act(step("task", goal="turn on word wrap")), hands=TaskHands(stuck))
    assert not result.ok and not result.cancelled and "couldn't find" in result.detail
    assert result.steps[-1].action == "task" and result.steps[-1].method == "stuck"


def test_a_task_asks_through_the_same_asker():
    result, _, asker = run(act(step("task", goal="empty the bin")), hands=TaskHands(WRAPPED, asks=("Click “Empty”?",)),
                           asker=FakeAsker(confirm=False))
    assert not result.ok and result.cancelled and asker.questions == ["Click “Empty”?"]


def test_no_task_hands_and_no_last_task():
    result, _, _ = run(act(step("task", goal="turn on word wrap")))
    assert not result.ok and "can't do tasks" in result.detail
    result, _, _ = run(act(step("task", mode="do")), hands=TaskHands(WRAPPED))
    assert not result.ok and "No task yet" in result.detail


def test_just_do_it_reruns_the_last_task_with_what_it_kept():
    hands = TaskHands(WRAPPED)
    executor = Executor(hands, FakeAsker())
    executor.run(act(step("task", goal="turn on word wrap", mode="guide")), ctx=None)
    executor.run(act(step("task", mode="do")), ctx=None)
    assert hands.tasks[1][:2] == ("turn on word wrap", "do") and len(hands.tasks[1][2]) == 2


def test_just_do_it_after_a_failed_task_starts_fresh():
    # the steps a failed task kept are the wrong ones ("What's new" for word wrap): rerun the goal, not them
    wrong = TaskResult("failed", "I couldn't finish — show me?", ("Click “What's new”",),
                       (step("ui_click", name="What's new", role="button"),))
    hands = TaskHands(wrong)
    executor = Executor(hands, FakeAsker())
    executor.run(act(step("task", goal="turn on word wrap", mode="do")), ctx=None)
    executor.run(act(step("task", mode="do")), ctx=None)
    assert hands.tasks[1][:3] == ("turn on word wrap", "do", ())


def test_an_unsure_task_reports_its_doubt_and_keeps_no_steps():
    # the demo: "Close Tab" right-clicked for "turn off word wrap", then done — say so, and never replay it
    unsure = TaskResult("unsure", "Not sure that did it — last step: Right-click “Close Tab”",
                        ("Right-click “Close Tab”",), (step("ui_click", name="Close Tab", role="button", button="right"),))
    hands = TaskHands(unsure)
    executor = Executor(hands, FakeAsker())
    result = executor.run(act(step("task", goal="turn off word wrap", mode="do")), ctx=None)
    assert result.ok and result.detail == "Not sure that did it — last step: Right-click “Close Tab”"
    executor.run(act(step("nova", op="again")), ctx=None)
    assert len(hands.tasks) == 2 and hands.ran == []


def test_do_that_again_replays_a_tasks_clicks():
    hands = TaskHands(WRAPPED)
    executor = Executor(hands, FakeAsker())
    executor.run(act(step("task", goal="turn on word wrap")), ctx=None)
    result = executor.run(act(step("nova", op="again")), ctx=None)
    assert result.ok and [s.get("name") for s in hands.ran] == ["View", "Word wrap"] and len(hands.tasks) == 1


def test_do_that_again_asks_again_when_the_task_kept_nothing():
    hands = TaskHands(TaskResult("done", "Done", (), ()))
    executor = Executor(hands, FakeAsker())
    executor.run(act(step("task", goal="turn on word wrap")), ctx=None)
    executor.run(act(step("nova", op="again")), ctx=None)
    assert len(hands.tasks) == 2 and hands.ran == []


# --- rewrite (Stage 07e): the hands do the work; the executor checks the risk, asks through the asker, stops ----------


class RewriteHands(FakeHands):
    def __init__(self, answer="card", scene=None, fail=False, cancelled=False):
        super().__init__(scene=scene)
        self.calls = []
        self._answer = answer
        self._fail = fail
        self._cancelled = cancelled

    def rewrite(self, instruction, *, choose, stopped, ctx=None):
        self.calls.append((instruction, stopped()))
        if self._fail:
            raise ActionError("Select the text first")
        if self._cancelled:
            return None
        if self._answer == "card" and choose("“Dear Sir” — replace?", ("Replace", "Copy", "Cancel")) != 0:
            return None
        return Outcome("Rewrote 4 words · undo", "rewrite", hold=2.0)


def test_rewrite_runs_through_the_hands_and_keeps_the_result_up():
    hands = RewriteHands()
    result, _, asker = run(act(step("rewrite", instruction="more formal")), hands=hands)
    assert result.ok and result.detail == "Rewrote 4 words · undo" and result.hold == 2.0
    assert hands.calls == [("more formal", False)] and hands.ran == []
    assert asker.questions == [("“Dear Sir” — replace?", ("Replace", "Copy", "Cancel"))] and result.asked == "clarify"
    assert result.steps[0].method == "rewrite"


def test_rewrite_cancelled_on_the_card_or_by_esc():
    result, _, _ = run(act(step("rewrite", instruction="shorter")), hands=RewriteHands(), asker=FakeAsker(choose=2))
    assert not result.ok and result.cancelled
    result, _, _ = run(act(step("rewrite", instruction="shorter")), hands=RewriteHands(cancelled=True))
    assert not result.ok and result.cancelled


def test_rewrite_refused_in_a_password_field_never_reads_it():
    hands = RewriteHands(scene=Scene(password=True))
    result, _, _ = run(act(step("rewrite", instruction="shorter")), hands=hands)
    assert not result.ok and "password" in result.detail and hands.calls == []


def test_rewrite_failure_is_said():
    result, _, _ = run(act(step("rewrite", instruction="shorter")), hands=RewriteHands(fail=True))
    assert not result.ok and not result.cancelled and result.detail == "Select the text first"
    assert result.steps[0].ok is False


def test_rewrite_without_rewrite_hands():
    result, _, _ = run(act(step("rewrite", instruction="shorter")))
    assert not result.ok and "rewrite" in result.detail


# --- fix F4: a click's ladder rides on its step result (trace ``click_rung``) -----------------------------------------

from nova.actions.ladder import Rungs


class LadderHands(FakeHands):
    """Resolves ``ui_click`` like the real hands: a ladder each time, a question first when the model was unsure."""

    def __init__(self, unsure=False, fail=None):
        super().__init__(fail=fail)
        self._unsure, self._rungs, self.resolved = unsure, None, 0

    def take_rungs(self):
        rungs, self._rungs = self._rungs, None
        return rungs

    def resolve(self, s, ctx):
        if s.action != "ui_click":
            return s
        self.resolved += 1
        if s.get("element"):  # the option he chose: the page rung settles it
            self._rungs = Rungs("page", (("page", 3.0),))
            return s
        if self._unsure:
            self._rungs = Rungs("model", (("page", 3.0), ("chrome_ui", 40.0), ("model", 600.0)))
            return Pick("Click “Lofi beats”?", ("Lofi beats",), (step("ui_click", name="x", element="0:2"),))
        if s.get("name") == "nowhere":
            self._rungs = Rungs("", (("page", 3.0),))
            raise ActionError("Nova's Chrome extension isn't connected")
        self._rungs = Rungs("page", (("page", 3.0),))
        return s


def test_each_click_carries_its_rungs_and_other_steps_none():
    hands = LadderHands()
    result = Executor(hands, FakeAsker()).run(act(step("ui_click", name="rain"), step("volume", op="up")), ctx=None)
    click, volume = result.steps
    assert (click.rung, click.rungs) == ("page", (("page", 3.0),))
    assert (volume.rung, volume.rungs) == ("", ())


def test_the_first_ladder_counts_when_a_question_came_between():
    hands = LadderHands(unsure=True)
    result = Executor(hands, FakeAsker(choose=0)).run(act(step("ui_click", name="the chill one")), ctx=None)
    (click,) = result.steps
    assert click.rung == "model" and [name for name, _ in click.rungs] == ["page", "chrome_ui", "model"]
    assert hands.resolved == 2


def test_a_click_that_failed_still_carries_its_rungs():
    result = Executor(LadderHands(), FakeAsker()).run(act(step("ui_click", name="nowhere")), ctx=None)
    (click,) = result.steps
    assert not click.ok and (click.rung, click.rungs) == ("", (("page", 3.0),))
