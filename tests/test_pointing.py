"""Numbers, the grid and click-by-name (``nova.actions.pointing``) with a fake UI Automation reader — no windows,
no mouse: ``native.click_at`` / ``hover_at`` / ``drag`` and the click receipt are replaced."""

import threading

import pytest

from nova.actions import native
from nova.actions.hands import WindowsHands
from nova.actions.marks import Box, Target, grid_cells, grid_zoom
from nova.actions.native import ActionError, Monitor, Win
from nova.actions.pointing import Blind, Pointer, clip, verb_for
from nova.actions.uitree import Element
from nova.brain.plan import Step
from nova.events import MarksHidden, MarksShown

WIN = Win(hwnd=1, pid=2, tid=3, title="t", cls="c", exe="x.exe", aumids=())
MON = Monitor(handle=9, rect=(0, 0, 2000, 1200), work=(0, 0, 2000, 1150), primary=True, device="\\\\.\\DISPLAY1",
              dpi=96)
FRAME = (100, 100, 900, 700)
BUTTON, TEXT = 50000, 50020


def button(index: int, name: str, rect: tuple[int, int, int, int]) -> Element:
    return Element(index, name, BUTTON, rect, frozenset({"invoke"}))


def text(index: int, name: str, rect: tuple[int, int, int, int] = (120, 120, 400, 140)) -> Element:
    return Element(index, name, TEXT, rect, frozenset())


class FakeFocus:
    def __init__(self, elements=(), result="invoke"):
        self.elements = list(elements)
        self.result = result
        self.generation = 0
        self.acted: list[int] = []

    def snapshot(self, hwnd):
        self.generation += 1
        return list(self.elements)

    def act(self, index, patterns):
        self.acted.append(index)
        return self.result


@pytest.fixture
def mouse(monkeypatch):
    """Records real clicks / hovers / drags; every click 'changes the screen' unless ``moved`` is set False."""
    log: dict = {"clicks": [], "hovers": [], "drags": [], "moved": True}
    monkeypatch.setattr(native, "click_at", lambda x, y, button="left", count=1: log["clicks"].append((x, y, button,
                                                                                                         count)))
    monkeypatch.setattr(native, "hover_at", lambda x, y: log["hovers"].append((x, y)))
    monkeypatch.setattr(native, "drag", lambda start, end, button="left", steps=12: log["drags"].append((start, end)))

    def watch(rect, act):
        act()
        return log["moved"]

    monkeypatch.setattr(Pointer, "_watch", staticmethod(watch))
    return log


def make(elements=(), lines=(), result="invoke", hide_after=60.0):
    events: list = []
    focus = FakeFocus(elements, result)
    pointer = Pointer(focus, events.append, ocr_lines=lambda rect: list(lines), monitor_for=lambda hwnd: MON,
                      frame=lambda hwnd: FRAME, hide_after=hide_after)
    return pointer, focus, events


def shown(events) -> list[MarksShown]:
    return [e for e in events if isinstance(e, MarksShown)]


def hidden(events) -> list[str]:
    return [e.why for e in events if isinstance(e, MarksHidden)]


ROW = [button(0, "Save", (200, 200, 260, 230)), button(1, "Open", (100 + 200, 200, 360, 230)),
       button(2, "Close", (400, 200, 460, 230))]


# --- small helpers ----------------------------------------------------------------------------------------------

def test_verb_for():
    assert verb_for(None, None) == "click"
    assert verb_for("left", 1) == "click"
    assert verb_for("left", 2) == "double"
    assert verb_for(None, 3) == "double"
    assert verb_for("right", 1) == "right"
    assert verb_for("middle", None) == "middle"
    assert verb_for("hover", 2) == "hover"


def test_clip():
    assert clip((50, 50, 500, 500), (0, 0, 300, 300)) == (50, 50, 300, 300)
    assert clip((10, 10, 20, 20), (0, 0, 300, 300)) == (10, 10, 20, 20)
    assert clip((400, 400, 500, 500), (0, 0, 300, 300)) == (0, 0, 300, 300)  # off the monitor: the whole monitor


# --- numbers ----------------------------------------------------------------------------------------------------

def test_show_numbers_in_reading_order_and_publishes_them():
    pointer, _, events = make(ROW)
    outcome = pointer.show(WIN)
    assert pointer.showing and not pointer.grid_on
    assert [pointer.target(n).name for n in (1, 2, 3)] == ["Save", "Open", "Close"]
    event = shown(events)[-1]
    assert event.device == MON.device and event.monitor == MON.rect
    assert [n for n, _ in event.tags] == [1, 2, 3] and event.cells == ()
    assert outcome.method == "numbers" and outcome.hold > 0 and "3 numbers" in outcome.detail
    pointer.hide()


CAPTION = [button(1, "Minimize", (700, 0, 740, 30)), button(2, "Maximize", (740, 0, 780, 30)),
           button(3, "Close", (780, 0, 820, 30))]
PAGE = CAPTION + [button(4, "Send", (100, 100, 200, 140)), button(5, "New chat", (100, 200, 200, 240))]


class ColdFocus(FakeFocus):
    """Chromium's tree arrives only after the first ask."""

    def snapshot(self, hwnd):
        self.generation += 1
        return list(CAPTION if self.generation == 1 else PAGE)


def test_a_cold_chromium_window_is_asked_again():
    focus = ColdFocus()
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME)
    chromium = Win(hwnd=1, pid=2, tid=3, title="Claude", cls="Chrome_WidgetWin_1", exe="claude.exe", aumids=())
    names = {t.name for t in pointer.gather(chromium)}
    assert {"Send", "New chat"} <= names and focus.generation == 2


def test_other_windows_are_asked_once():
    focus = ColdFocus()
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME)
    assert {t.name for t in pointer.gather(WIN)} == {"Minimize", "Maximize", "Close"} and focus.generation == 1


def test_a_chromium_window_with_few_buttons_waits_at_most_cold_wait():
    focus = FakeFocus(CAPTION)
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME,
                      cold_wait=0.2)
    chromium = Win(hwnd=1, pid=2, tid=3, title="x", cls="Chrome_WidgetWin_1", exe="x.exe", aumids=())
    assert len(pointer.gather(chromium)) == 3 and 2 <= focus.generation <= 4


def test_rows_read_uia_and_ocr_only_when_it_names_few():
    ocr_asked: list = []
    focus = FakeFocus([button(i, f"B{i}", (110, 110 + i * 30, 200, 130 + i * 30)) for i in range(12)])
    pointer = Pointer(focus, ocr_lines=lambda rect: ocr_asked.append(rect) or [], monitor_for=lambda hwnd: MON,
                      frame=lambda hwnd: FRAME)
    out = pointer.rows(WIN)
    assert len(out) == 12 and not ocr_asked and out[0].target.ref[0] == focus.generation
    few = Pointer(FakeFocus([button(0, "OK", (110, 110, 150, 130))]),
                  ocr_lines=lambda rect: [Target(Box(300, 300, 400, 320), "Export", "text", "ocr")],
                  monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME)
    assert [r.text for r in few.rows(WIN)] == ['1 button "OK"', '2 text "Export"']


def test_ocr_lines_get_numbers_too():
    pointer, _, _ = make(ROW, lines=[Target(Box(600, 300, 700, 320), "Fit to width", "text", "ocr")])
    pointer.show(WIN)
    assert pointer.target(4).name == "Fit to width"
    pointer.hide()


def test_nothing_to_number_shows_the_grid():
    pointer, _, events = make()
    outcome = pointer.show(WIN)
    assert pointer.grid_on and outcome.method == "grid"
    assert len(shown(events)[-1].cells) == 9
    assert shown(events)[-1].cells[0][1][:2] == FRAME[:2]  # "here": the window, clipped to its monitor
    pointer.hide()


def test_more_pages_through_and_one_page_says_so():
    many = [Target(Box(10 + 30 * (i % 50), 10 + 30 * (i // 50), 30 + 30 * (i % 50), 30 + 30 * (i // 50)), f"t{i}")
            for i in range(120)]
    pointer, _, events = make()
    pointer.show(WIN, targets=many)
    assert len(shown(events)[-1].tags) == 99
    outcome = pointer.more()
    assert len(shown(events)[-1].tags) == 21 and "Page 2 of 2" in outcome.detail
    pointer.more()
    assert len(shown(events)[-1].tags) == 99  # back to the first page

    pointer.show(WIN, targets=many[:5])
    assert pointer.more().detail == "That's all of them"
    pointer.hide()


def test_more_with_nothing_showing_fails():
    pointer, _, _ = make()
    with pytest.raises(ActionError):
        pointer.more()


def test_hide_publishes_once():
    pointer, _, events = make(ROW)
    pointer.show(WIN)
    assert pointer.hide("hide numbers") is True
    assert pointer.hide("hide numbers") is False
    assert hidden(events) == ["hide numbers"]
    assert not pointer.showing and pointer.target(1) is None


def test_numbers_hide_by_themselves():
    pointer, _, events = make(ROW, hide_after=0.05)
    gone = threading.Event()
    pointer._publish = lambda e: (events.append(e), isinstance(e, MarksHidden) and gone.set())
    pointer.show(WIN)
    assert gone.wait(2.0)
    assert hidden(events) == ["timed out"] and not pointer.showing


def test_an_old_timer_never_hides_a_newer_showing():
    pointer, _, events = make(ROW)
    pointer.show(WIN)
    old = pointer._showing
    pointer.show(WIN)
    pointer._expire(old)
    assert pointer.showing and hidden(events) == []
    pointer.hide()


# --- picking a number ---------------------------------------------------------------------------------------------

def test_a_number_invokes_its_element_and_hides_the_tags(mouse):
    pointer, focus, events = make(ROW)
    pointer.show(WIN)
    outcome = pointer.pick(2)
    assert focus.acted == [1] and mouse["clicks"] == []
    assert outcome.method == "invoke" and "Open" in outcome.detail
    assert hidden(events) == ["acted"] and not pointer.showing


def test_right_click_a_number_is_a_real_click(mouse):
    pointer, focus, _ = make(ROW)
    pointer.show(WIN)
    outcome = pointer.pick(1, "right")
    assert focus.acted == [] and mouse["clicks"] == [(230, 215, "right", 1)]
    assert outcome.detail.startswith("Right-clicked")


def test_double_click_and_hover(mouse):
    pointer, _, _ = make(ROW)
    pointer.show(WIN)
    pointer.pick(3, "double")
    assert mouse["clicks"] == [(430, 215, "left", 2)]
    pointer.show(WIN)
    assert pointer.pick(3, "hover").method == "hover" and mouse["hovers"] == [(430, 215)]


def test_drag_one_number_to_another(mouse):
    pointer, _, _ = make(ROW)
    pointer.show(WIN)
    outcome = pointer.pick(1, to=3)
    assert mouse["drags"] == [((230, 215), (430, 215))] and outcome.method == "drag"


def test_bad_numbers(mouse):
    pointer, _, _ = make(ROW)
    with pytest.raises(ActionError, match="show numbers"):
        pointer.pick(1)
    pointer.show(WIN)
    with pytest.raises(ActionError, match="no number 42"):
        pointer.pick(42)
    with pytest.raises(ActionError):
        pointer.pick(1, "lick")
    assert pointer.showing  # a miss leaves the tags up
    pointer.hide()


def test_invoke_that_needs_a_real_click_falls_back(mouse):
    pointer, focus, _ = make(ROW, result="")
    pointer.show(WIN)
    outcome = pointer.pick(1)
    assert focus.acted == [0] and mouse["clicks"] == [(230, 215, "left", 1)] and outcome.method == "click-click"


def test_invoke_still_running_counts_as_clicked(mouse):
    pointer, _, _ = make(ROW, result=None)
    pointer.show(WIN)
    assert pointer.pick(1).method == "invoke" and mouse["clicks"] == []


def test_a_stale_snapshot_never_reaches_invoke(mouse):
    pointer, focus, _ = make(ROW)
    pointer.show(WIN)
    focus.generation += 1  # another snapshot happened since: index 0 may be something else now
    pointer.pick(1)
    assert focus.acted == [] and mouse["clicks"] == [(230, 215, "left", 1)]


def test_a_click_that_changes_nothing_fails(mouse):
    mouse["moved"] = False
    pointer, _, _ = make(ROW)
    pointer.show(WIN)
    with pytest.raises(ActionError, match="nothing changed"):
        pointer.pick(1, "right")


# --- the grid -----------------------------------------------------------------------------------------------------

def test_grid_zooms_three_levels_then_clicks(mouse):
    pointer, _, events = make()
    pointer.grid(WIN)  # "show grid": the whole monitor
    assert pointer.pick(5).method == "grid"
    assert pointer.pick(5).method == "grid"
    assert "click it" in shown(events)[-1].note
    pointer.pick(1)
    expected = grid_cells(grid_zoom(grid_zoom(Box(*MON.rect), 5), 5))[0].centre
    assert mouse["clicks"] == [(*expected, "left", 1)]
    assert hidden(events) == ["acted"] and not pointer.showing


def test_grid_verbs_act_at_once(mouse):
    pointer, _, _ = make()
    pointer.grid(WIN)
    pointer.pick(3, "right")
    assert mouse["clicks"] == [(*grid_cells(Box(*MON.rect))[2].centre, "right", 1)]
    pointer.grid(WIN)
    pointer.pick(1, to=9)
    cells = grid_cells(Box(*MON.rect))
    assert mouse["drags"] == [(cells[0].centre, cells[8].centre)]


def test_grid_click_with_no_square_clicks_its_centre(mouse):
    pointer, _, _ = make()
    pointer.grid(WIN)
    pointer.pick(None, "click")
    assert mouse["clicks"] == [(*Box(*MON.rect).centre, "left", 1)]


def test_grid_square_out_of_range(mouse):
    pointer, _, _ = make()
    pointer.grid(WIN)
    with pytest.raises(ActionError, match="1 to 9"):
        pointer.pick(10)
    with pytest.raises(ActionError, match="1 to 9"):
        pointer.pick(1, to=12)
    pointer.hide()


# --- click by name ------------------------------------------------------------------------------------------------

def test_one_match_is_found_with_the_dialogs_text():
    pointer, _, events = make([text(0, "Delete this file?"), button(1, "OK", (300, 600, 380, 630)),
                               button(2, "Cancel", (400, 600, 480, 630))])
    found = pointer.locate(WIN, "ok")
    assert found.target.name == "OK" and found.hwnd == WIN.hwnd
    assert found.dialog == "Delete this file?"
    assert events == []  # nothing shown


def test_several_matches_put_numbers_on_them():
    pointer, _, events = make([button(0, "Save", (200, 200, 260, 230)), button(1, "Save", (200, 400, 260, 430)),
                               button(2, "Open", (300, 200, 360, 230))])
    outcome = pointer.locate(WIN, "save")
    assert outcome.method == "numbers" and "Which one" in outcome.detail
    assert len(shown(events)[-1].tags) == 2
    pointer.hide()


def test_text_only_on_screen_is_found_through_ocr():
    pointer, _, _ = make(ROW, lines=[Target(Box(600, 300, 700, 320), "Fit to width", "text", "ocr")])
    found = pointer.locate(WIN, "fit to width")
    assert found.target.source == "ocr"


def test_no_match_numbers_everything_or_shows_the_grid():
    pointer, _, events = make(ROW)
    outcome = pointer.locate(WIN, "frobnicate")
    assert outcome.method == "numbers" and "don't see" in outcome.detail
    assert len(shown(events)[-1].tags) == 3

    empty, _, _ = make()
    assert empty.locate(WIN, "frobnicate").method == "grid"
    pointer.hide()
    empty.hide()


# --- click by meaning (Stage 07d): the model reads the rows only when the name misses or ties ---------------------

class Meaning:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def __call__(self, name, lines, budget_s=None):
        self.calls.append((name, list(lines)))
        self.budgets = [*getattr(self, "budgets", []), budget_s]
        if self.error:
            raise self.error
        return self.answer


def test_a_name_that_matches_never_asks_the_model():
    pointer, _, _ = make(ROW)
    pointer.meaning = Meaning((3, 0.9))
    assert pointer.locate(WIN, "open").target.name == "Open"
    assert pointer.meaning.calls == []


def test_no_match_asks_the_model_and_a_sure_row_is_found():
    pointer, _, events = make([text(9, "Delete this file?")] + ROW)
    pointer.meaning = Meaning((2, 0.85))
    found = pointer.locate(WIN, "the one that loads a file")
    assert found.target.name == "Open" and found.target.source == "uia"
    assert found.dialog == "Delete this file?"  # the risk check still reads the window
    name, lines = pointer.meaning.calls[0]
    assert name == "the one that loads a file" and lines[:2] == ['1 button "Save"', '2 button "Open"']
    assert shown(events) == []


def test_a_tie_asks_the_model_and_takes_only_one_of_the_tied():
    two = [button(0, "Save", (200, 200, 260, 230)), button(1, "Save", (200, 400, 260, 430)),
           button(2, "Open", (300, 200, 360, 230))]
    pointer, _, events = make(two)
    pointer.meaning = Meaning((3, 0.9))  # row 3 is the lower Save
    assert pointer.locate(WIN, "save").target.box == Box(200, 400, 260, 430)

    pointer.meaning = Meaning((2, 0.95))  # Open: not one of the tied, so ask
    outcome = pointer.locate(WIN, "save")
    assert outcome.method == "numbers" and len(shown(events)[-1].tags) == 2
    pointer.hide()


def test_an_unsure_pick_puts_at_most_three_numbers_up():
    pointer, _, events = make(ROW)
    pointer.meaning = Meaning((3, 0.5))
    outcome = pointer.locate(WIN, "the one that quits")
    assert outcome.method == "numbers" and "Close" in outcome.detail
    assert [box for _, box in shown(events)[-1].tags] == [(400, 200, 460, 230)]
    pointer.hide()


def test_no_answer_a_failure_or_a_bad_number_keeps_the_old_way():
    for meaning in (Meaning(None), Meaning(error=RuntimeError("model gone")), Meaning((7, 0.99))):
        pointer, _, events = make(ROW)
        pointer.meaning = meaning
        outcome = pointer.locate(WIN, "frobnicate")
        assert outcome.method == "numbers" and "don't see" in outcome.detail
        assert len(shown(events)[-1].tags) == 3
        pointer.hide()


# --- fix F4: each rung timed; the model gets only what is left of the click's second -----------------------------

class Ticks:
    """A clock that moves ``step`` s every time it is read."""

    def __init__(self, step=0.0):
        self.now, self.step = 100.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def timed(elements, step=0.0, lines=()):
    focus = FakeFocus(elements)
    pointer = Pointer(focus, ocr_lines=lambda rect: list(lines), monitor_for=lambda hwnd: MON,
                      frame=lambda hwnd: FRAME, clock=Ticks(step))
    return pointer, focus


def test_locate_names_the_rung_that_answered():
    from nova.actions.ladder import Ladder

    pointer, _ = timed(ROW)
    ladder = Ladder()
    assert pointer.locate(WIN, "open", ladder=ladder).target.name == "Open"
    assert ladder.done().answered == "uia" and [n for n, _ in ladder.done().ms] == ["uia"]

    pointer, _ = timed(ROW)
    pointer.meaning = Meaning((2, 0.9))
    ladder = Ladder()
    assert pointer.locate(WIN, "the one that loads a file", ladder=ladder).target.name == "Open"
    assert ladder.done().answered == "meaning" and [n for n, _ in ladder.done().ms] == ["uia", "ocr", "meaning"]

    pointer, _ = timed(ROW)  # no model: numbers, no meaning rung
    ladder = Ladder()
    assert pointer.locate(WIN, "frobnicate", ladder=ladder).method == "numbers"
    assert ladder.done().answered == "numbers" and [n for n, _ in ladder.done().ms] == ["uia", "ocr", "numbers"]
    pointer.hide()


def test_the_model_gets_what_is_left_of_the_budget():
    from nova.actions.ladder import Ladder

    clock = Ticks(0.1)  # every reading costs 0.1 s
    pointer, _ = timed(ROW)
    pointer.meaning = Meaning((2, 0.9))
    pointer.locate(WIN, "the one that loads a file", ladder=Ladder(clock), budget_s=1.0)
    (budget,) = pointer.meaning.budgets
    assert 0.0 < budget < 1.0


# --- fix F4 rung 2: Chrome's own controls, never the page ---------------------------------------------------------

DOCUMENT = 50030
CHROME = Win(hwnd=1, pid=2, tid=3, title="Rain - Google Chrome", cls="Chrome_WidgetWin_1", exe="chrome.exe",
             aumids=())
BROWSER = [button(1, "Reload", (100, 100, 130, 130)), button(2, "Bookmarks", (140, 100, 170, 130)),
           Element(3, "", DOCUMENT, (100, 150, 900, 700), frozenset()),
           button(4, "Bookmarks", (200, 300, 300, 330)), button(5, "Subscribe", (200, 400, 300, 430))]


def test_chrome_ui_finds_the_browsers_own_button_and_never_one_on_the_page():
    pointer, _ = timed(BROWSER)
    found = pointer.chrome_ui(CHROME, "bookmarks")
    assert found.target.name == "Bookmarks" and found.target.box == Box(140, 100, 170, 130) and found.hwnd == 1
    assert pointer.chrome_ui(CHROME, "subscribe") is None  # only on the page: the page's rungs handle it
    assert pointer.chrome_ui(CHROME, "load") is None  # inside a word ("Reload") is no answer


def test_chrome_ui_reuses_the_snapshot_taken_while_he_talked():
    pointer, focus = timed(BROWSER)
    pointer.prefetch(CHROME)
    assert pointer.chrome_ui(CHROME, "reload").target.name == "Reload"
    assert focus.generation == 1


def test_miss_puts_numbers_on_everything_or_the_grid():
    pointer, _ = timed(ROW)
    outcome = pointer.miss(WIN, "frobnicate")
    assert outcome.method == "numbers" and "don't see" in outcome.detail
    pointer.hide()
    empty, _ = timed(())
    assert empty.miss(WIN, "frobnicate").method == "grid"
    empty.hide()


# --- through the hands --------------------------------------------------------------------------------------------

def hands_with(pointer, focus, monkeypatch, win=WIN, catalog=None):
    monkeypatch.setattr(WindowsHands, "_front", staticmethod(lambda: win))
    return WindowsHands(lambda: catalog, focus=focus, nova=object(), pointer=pointer)


def test_hands_click_by_name_runs_only_the_step_it_resolved(mouse, monkeypatch):
    pointer, focus, _ = make([text(0, "Delete this file?"), button(1, "OK", (300, 600, 380, 630))])
    hands = hands_with(pointer, focus, monkeypatch)
    first = hands.resolve(Step("ui_click", {"name": "ok"}), None)
    assert first.get("label") == "OK" and first.get("dialog") == "Delete this file?"
    second = hands.resolve(Step("ui_click", {"name": "ok"}), None)
    with pytest.raises(ActionError, match="lost track"):
        hands.run(first, None)  # a newer resolve replaced what it found
    assert hands.run(second, None).method == "invoke"


def test_hands_label_a_number_and_refuse_a_missing_one(mouse, monkeypatch):
    pointer, focus, _ = make(ROW)
    hands = hands_with(pointer, focus, monkeypatch)
    with pytest.raises(ActionError, match="show numbers"):
        hands.resolve(Step("pick", {"n": 2}), None)
    hands.run(Step("numbers", {"op": "show"}), None)
    step = hands.resolve(Step("pick", {"n": 2}), None)
    assert step.get("label") == "Open"
    with pytest.raises(ActionError, match="no number 7"):
        hands.resolve(Step("pick", {"n": 7}), None)
    assert hands.run(step, None).method == "invoke"
    assert hands.run(Step("numbers", {"op": "hide"}), None).detail == "No numbers are showing"


TAB_ITEM = 50019


def tab(index: int, name: str) -> Element:
    return Element(index, name, TAB_ITEM, (120 + 100 * index, 105, 210 + 100 * index, 125), frozenset({"select"}))


@pytest.fixture
def keys(monkeypatch):
    """Records key presses and which window got them; the browser is a separate window."""
    pressed: list[tuple[str, int]] = []
    browser = Win(hwnd=77, pid=8, tid=9, title="Chrome", cls="Chrome_WidgetWin_1", exe="chrome.exe", aumids=())
    monkeypatch.setattr("nova.actions.hands.keyboard.press", lambda combo, win: pressed.append((combo, win.hwnd)))
    monkeypatch.setattr("nova.actions.hands.apps.is_browser", lambda catalog, win: win.hwnd == browser.hwnd)
    monkeypatch.setattr("nova.actions.hands.apps.browser_window", lambda catalog: (browser, "activate"))
    return pressed


NOTEPAD = Win(hwnd=6, pid=2, tid=3, title="notes.txt - Notepad", cls="Notepad", exe="notepad.exe", aumids=())
WORD = Win(hwnd=7, pid=2, tid=3, title="Budget - Word", cls="OpusApp", exe="winword.exe", aumids=())
NOTEPAD_TABS = [tab(0, "notes.txt"), tab(1, "todo.txt"), text(2, "hello")]
RIBBON = [tab(0, "File"), tab(1, "Home"), tab(2, "Insert")]


def test_tab_keys_go_to_a_tabbed_app_in_front_not_the_browser(keys, monkeypatch):
    pointer, focus, _ = make(NOTEPAD_TABS)
    hands = hands_with(pointer, focus, monkeypatch, NOTEPAD)
    out = hands.run(Step("tab", {"op": "close"}), None)
    assert keys == [("ctrl+w", NOTEPAD.hwnd)] and out.detail == "Closed the tab" and out.win == NOTEPAD
    hands.run(Step("tab", {"op": "next"}), None)
    assert keys[-1] == ("ctrl+tab", NOTEPAD.hwnd)


def test_ribbon_tabs_are_not_the_apps_own_tabs(keys, monkeypatch):
    pointer, focus, _ = make(RIBBON)
    hands = hands_with(pointer, focus, monkeypatch, WORD)
    hands.run(Step("tab", {"op": "close"}), None)
    assert keys == [("ctrl+w", 77)]  # Ctrl+W in Word would close the document


@pytest.fixture
def closed(monkeypatch):
    shut: list[int] = []

    def close_windows(wins, name):
        shut.extend(w.hwnd for w in wins)
        return f"Closed {name}"

    monkeypatch.setattr("nova.actions.hands.apps.close_windows", close_windows)
    return shut


def close_this(**args):
    return Step("window", {"op": "close", "target": "active", **args})


class NoApps:
    """A catalog that knows no app (the window's name is "the window")."""

    @staticmethod
    def app_for(exe, aumids):
        return None


def test_close_this_closes_the_tab_in_a_tabbed_app(keys, closed, monkeypatch):
    pointer, focus, _ = make(NOTEPAD_TABS)
    hands = hands_with(pointer, focus, monkeypatch, NOTEPAD)
    out = hands.run(close_this(tab=True), None)
    assert keys == [("ctrl+w", NOTEPAD.hwnd)] and not closed and out.detail == "Closed the tab"


def test_close_this_closes_the_browser_tab_not_the_browser(keys, closed, monkeypatch):
    browser = Win(hwnd=77, pid=8, tid=9, title="Chrome", cls="Chrome_WidgetWin_1", exe="chrome.exe", aumids=())
    pointer, focus, _ = make(ROW)
    hands = hands_with(pointer, focus, monkeypatch, browser)
    hands.run(close_this(tab=True), None)
    assert keys == [("ctrl+w", 77)] and not closed


def test_close_this_closes_the_window_without_document_tabs(keys, closed, monkeypatch):
    pointer, focus, _ = make(RIBBON)
    hands = hands_with(pointer, focus, monkeypatch, WORD, NoApps())
    hands.run(close_this(tab=True), None)
    assert closed == [WORD.hwnd] and not keys


def test_close_this_window_closes_the_window_even_with_tabs(keys, closed, monkeypatch):
    pointer, focus, _ = make(NOTEPAD_TABS)
    hands = hands_with(pointer, focus, monkeypatch, NOTEPAD, NoApps())
    hands.run(close_this(), None)
    assert closed == [NOTEPAD.hwnd] and not keys


def test_tab_keys_go_to_the_browser_when_the_front_app_has_no_tabs(keys, monkeypatch):
    pointer, focus, _ = make(ROW)
    hands = hands_with(pointer, focus, monkeypatch)
    hands.run(Step("tab", {"op": "close"}), None)
    assert keys == [("ctrl+w", 77)]


def test_windows_terminal_gets_its_own_tab_keys(keys, monkeypatch):
    term = Win(hwnd=5, pid=2, tid=3, title="PowerShell", cls="CASCADIA_HOSTING_WINDOW_CLASS",
               exe=r"C:\Program Files\WindowsApps\WindowsTerminal.exe", aumids=())
    pointer, focus, _ = make([tab(0, "PowerShell"), tab(1, "cmd")])
    monkeypatch.setattr(WindowsHands, "_front", staticmethod(lambda: term))
    hands = WindowsHands(lambda: None, focus=focus, nova=object(), pointer=pointer)
    hands.run(Step("tab", {"op": "close"}), None)
    hands.run(Step("tab", {"op": "new"}), None)
    assert keys == [("ctrl+shift+w", 5), ("ctrl+shift+t", 5)]  # ctrl+w would delete a word in the shell


def test_windows_terminal_tabs_count_when_a_program_retitles_the_window(keys, monkeypatch):
    term = Win(hwnd=5, pid=2, tid=3, title="\u2733 fixing the build", cls="CASCADIA_HOSTING_WINDOW_CLASS",
               exe=r"C:\Program Files\WindowsApps\WindowsTerminal.exe", aumids=())
    pointer, focus, _ = make([tab(0, "\u2810 Claude Code")])
    hands = hands_with(pointer, focus, monkeypatch, term)
    hands.run(close_this(tab=True), None)
    assert keys == [("ctrl+shift+w", 5)]


# --- prefetch (Stage 07d): the early snapshot serves the command's first look once ----------------------------------


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def early(frames=None):
    focus = FakeFocus([button(0, "Save", (110, 110, 150, 130)), button(1, "Open", (160, 110, 200, 130))])
    clock = Clock()
    frame = frames if frames is not None else (lambda hwnd: FRAME)
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=frame, clock=clock)
    return pointer, focus, clock


def test_the_first_look_reuses_the_prefetched_snapshot_once():
    pointer, focus, clock = early()
    assert pointer.prefetch(WIN) is True
    assert focus.generation == 1
    clock.now += 2.0
    rows = pointer.rows(WIN)
    assert focus.generation == 1  # no new snapshot
    assert [r.target.name for r in rows][:2] == ["Save", "Open"]
    assert all(r.target.ref[0] == 1 for r in rows if r.target.ref is not None)
    pointer.rows(WIN)
    assert focus.generation == 2  # once only: the next look is a new snapshot


def test_a_stale_prefetch_is_not_reused():
    pointer, focus, clock = early()
    pointer.prefetch(WIN)
    clock.now += 3.5  # older than EARLY_KEEP_S
    pointer.rows(WIN)
    assert focus.generation == 2


def test_another_window_or_a_newer_snapshot_takes_a_new_one():
    pointer, focus, _ = early()
    pointer.prefetch(WIN)
    other = Win(hwnd=7, pid=2, tid=3, title="o", cls="c", exe="o.exe", aumids=())
    pointer.rows(other)
    assert focus.generation == 2
    pointer.prefetch(WIN)
    focus.snapshot(WIN.hwnd)  # someone else read the window since: the early refs are not the current ones
    pointer.rows(WIN)
    assert focus.generation == 5


def test_a_moved_window_takes_a_new_one():
    frames = iter([FRAME, (0, 0, 800, 600), (0, 0, 800, 600)])
    pointer, focus, _ = early(frames=lambda hwnd: next(frames))
    pointer.prefetch(WIN)
    pointer.rows(WIN)
    assert focus.generation == 2


def test_no_prefetch_once_a_command_runs():
    pointer, focus, _ = early()
    assert pointer.prefetch(WIN, idle=lambda: False) is False
    assert focus.generation == 0


# --- fix F6: vision, the last rung before numbers ------------------------------------------------------------------

EDIT = 50004


class Eyes:
    """A fake model: ``point`` in 0..1000 units of the picture it was shown, or ``error``."""

    def __init__(self, point=(500, 500), error=None):
        self.point, self.error, self.calls = point, error, []

    def __call__(self, words, picture):
        self.calls.append((words, picture[:8]))
        if self.error:
            raise self.error
        return self.point


class AtFocus(FakeFocus):
    def __init__(self, elements=(), at=None):
        super().__init__(elements)
        self.at, self.asked = at, []

    def element_at(self, x, y, timeout=0.4):
        self.asked.append((x, y))
        return self.at


SHUFFLE = Element(-1, "Shuffle", BUTTON, (480, 380, 520, 420), frozenset({"toggle"}))


def seeing(at=SHUFFLE, point=(500, 500), elements=ROW, frame=FRAME, error=None):
    """FRAME is 800 x 600 at (100, 100): (500, 500) units is the pixel (500, 400)."""
    events, grabbed = [], []

    def grab(rect):
        from nova.actions.screen import Shot

        grabbed.append(rect)
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        return Shot(rect[0], rect[1], width, height, bytes(width * height * 4))

    focus = AtFocus(elements, at)
    pointer = Pointer(focus, events.append, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON,
                      frame=lambda hwnd: frame, grab=grab, sleep=lambda s: events.append(("slept", s)))
    pointer.sight = Eyes(point, error)
    return pointer, focus, events, grabbed


def test_vision_runs_right_after_a_name_misses_and_finds_the_control_at_its_point():  # fix F7: first, not last
    from nova.actions.ladder import Ladder

    pointer, focus, events, grabbed = seeing()
    ladder = Ladder()
    found = pointer.locate(WIN, "shuffle", "button", ladder=ladder)
    assert found.target.source == "vision" and found.target.name == "Shuffle"  # its own name: risk.py reads it
    assert found.target.box.centre == (500, 400) and found.hwnd == WIN.hwnd
    assert grabbed == [FRAME] and focus.asked == [(500, 400)]
    assert pointer.sight.calls[0] == ("shuffle button", b"\x89PNG\r\n\x1a\n")
    assert ladder.done().answered == "vision" and [n for n, _ in ladder.done().ms] == ["uia", "vision"]
    assert shown(events) == []


def test_vision_never_looks_when_a_name_matched_and_the_old_rungs_follow_a_look_that_found_nothing():
    from nova.actions.ladder import Ladder

    pointer, _, _, _ = seeing()
    assert pointer.locate(WIN, "open").target.source == "uia"  # a name matched: no picture taken
    assert pointer.sight.calls == []
    pointer, _, _, _ = seeing(point=None)  # the look had no answer: OCR, then the model reads the names
    pointer.meaning = Meaning((2, 0.9))
    ladder = Ladder()
    assert pointer.locate(WIN, "the one that loads a file", ladder=ladder).target.name == "Open"
    assert [n for n, _ in ladder.done().ms] == ["uia", "vision", "ocr", "meaning"]


def test_several_matches_ask_which_one_without_vision():
    two = [button(0, "Save", (200, 200, 260, 230)), button(1, "Save", (200, 400, 260, 430))]
    pointer, _, _, _ = seeing(elements=two)
    assert pointer.locate(WIN, "save").method == "numbers" and pointer.sight.calls == []
    pointer.hide()


@pytest.mark.parametrize("at", [
    None,  # nothing there
    text(-1, "Now playing"),  # text: not a control
    Element(-1, "", EDIT, (480, 380, 520, 420), frozenset({"focusable"}), secret=True),  # a password field
])
def test_a_point_on_nothing_clickable_or_a_password_field_shows_numbers(at):
    from nova.actions.ladder import Ladder

    pointer, _, events, _ = seeing(at=at)
    ladder = Ladder()
    assert pointer.locate(WIN, "shuffle", ladder=ladder).method == "numbers"
    assert [n for n, _ in ladder.done().ms] == ["uia", "vision", "ocr", "numbers"]
    assert len(shown(events)[-1].tags) == 3
    pointer.hide()


@pytest.mark.parametrize("point, error", [(None, None), ((1, 1), RuntimeError("model gone")),
                                          ((1, 1), Blind("Vision needs the GPU"))])
def test_no_answer_or_no_model_shows_numbers(point, error):
    pointer, focus, _, _ = seeing(point=point, error=error)
    assert pointer.locate(WIN, "shuffle").method == "numbers" and focus.asked == []
    pointer.hide()


def test_only_the_window_is_seen_clipped_to_its_monitor():
    pointer, focus, _, grabbed = seeing(frame=(-200, 100, 600, 700))  # hanging off the left edge
    pointer.locate(WIN, "shuffle")
    assert grabbed == [(0, 100, 600, 700)]
    assert focus.asked == [(300, 400)]  # (500, 500) units of what was seen


def test_a_vision_click_rings_the_spot_first_then_clicks_it(mouse):
    from nova.events import GuideHidden, GuideRing

    pointer, _, events, _ = seeing()
    found = pointer.locate(WIN, "shuffle")
    outcome = pointer.act(found.target, hwnd=WIN.hwnd)
    ring = next(e for e in events if isinstance(e, GuideRing))
    assert events.index(ring) < events.index(("slept", 0.3))
    assert ring.box == (476, 376, 524, 424) and ring.monitor == MON.rect
    assert mouse["clicks"] == [(500, 400, "left", 1)] and outcome.method == "click-click"
    assert isinstance(events[-1], GuideHidden)


def test_a_vision_click_that_changes_nothing_fails(mouse):
    pointer, _, _, _ = seeing()
    mouse["moved"] = False
    found = pointer.locate(WIN, "shuffle")
    with pytest.raises(ActionError, match="nothing changed"):
        pointer.act(found.target, hwnd=WIN.hwnd)


def test_a_model_that_isnt_ready_adds_no_vision_rung():
    from nova.actions.ladder import Ladder

    pointer, _, _, grabbed = seeing()
    pointer.sight.ready = lambda: False  # on the CPU, or vision off
    ladder = Ladder()
    assert pointer.locate(WIN, "shuffle", ladder=ladder).method == "numbers"
    assert [n for n, _ in ladder.done().ms] == ["uia", "ocr", "numbers"] and grabbed == []
    pointer.hide()


def test_vision_is_on_only_with_a_sight_that_says_so():
    pointer, _, _, _ = seeing()
    assert pointer.vision_on()  # a sight with no on(): on
    pointer.sight.on = lambda: False
    assert not pointer.vision_on()
    pointer.sight = None
    assert not pointer.vision_on() and not pointer.can_see()


# --- fix F7: a Chromium tree still being built (Spotify, Electron) is asked again while it grows ---------------------

SPOTIFY = Win(hwnd=7, pid=8, tid=9, title="Spotify Premium", cls="Chrome_WidgetWin_1", exe="Spotify.exe", aumids=())
HALF = ROW + [button(3, "Home", (500, 200, 560, 230))]  # past the cold test (> 3 controls); shuffle not built yet
ENABLE_SHUFFLE = Element(4, "Enable Shuffle for Rain Radio", BUTTON, (600, 200, 640, 230), frozenset({"invoke"}))


class GrowingFocus(FakeFocus):
    """Each snapshot shows the next tree; the last one stays."""

    def __init__(self, *trees):
        super().__init__(trees[0])
        self.trees, self.asked = list(trees), 0

    def snapshot(self, hwnd):
        self.asked += 1
        self.generation += 1
        return list(self.trees[min(self.asked, len(self.trees)) - 1])


def growing(*trees):
    focus = GrowingFocus(*trees)
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME,
                      cold_wait=0.0, sleep=lambda s: None)
    return pointer, focus


def test_a_half_built_chromium_tree_is_asked_again_before_the_next_rungs():
    from nova.actions.ladder import Ladder

    pointer, focus = growing(HALF, HALF + [ENABLE_SHUFFLE])
    pointer.sight = Eyes()
    ladder = Ladder()
    found = pointer.locate(SPOTIFY, "shuffle", "button", ladder=ladder)
    assert found.target.source == "uia" and found.target.name == ENABLE_SHUFFLE.name
    assert ladder.done().answered == "uia" and [n for n, _ in ladder.done().ms] == ["uia"]
    assert focus.asked == 2 and pointer.sight.calls == []  # no OCR, no model, no look


def test_a_chromium_tree_that_stopped_growing_is_trusted_after_one_more_ask():
    pointer, focus = growing(HALF)
    assert pointer.locate(SPOTIFY, "shuffle").method == "numbers"  # asked again once: it didn't grow
    pointer.hide()
    assert focus.asked == 2
    pointer.locate(SPOTIFY, "shuffle")
    pointer.hide()
    assert focus.asked == 3  # settled: the next miss isn't asked twice


def test_other_windows_are_never_asked_twice():
    pointer, focus = growing(HALF, HALF + [ENABLE_SHUFFLE])
    assert pointer.locate(WIN, "shuffle").method == "numbers"
    pointer.hide()
    assert focus.asked == 1


# --- fix F7: what is under the look's point, when UI Automation's answer is the whole window ----------------------

PANE = 50033
WHOLE = Element(-1, "", PANE, (0, 0, 2000, 1200), frozenset())  # Chromium / Electron: every point is the window


def test_a_pane_under_the_point_is_read_from_the_tree_already_taken():
    repeat = button(3, "Enable repeat", (480, 380, 520, 420))
    pointer, focus, _, _ = seeing(at=WHOLE, elements=ROW + [repeat])
    found = pointer.locate(WIN, "the repeat song button")
    assert found.target.source == "vision" and found.target.name == "Enable repeat"
    assert found.target.box.centre == (500, 400) and focus.asked == [(500, 400)]


def test_a_password_field_in_the_tree_under_the_point_is_never_clicked():
    secret = Element(3, "", EDIT, (480, 380, 520, 420), frozenset({"focusable"}), secret=True)
    pointer, _, _, _ = seeing(at=WHOLE, elements=ROW + [secret])
    assert pointer.locate(WIN, "shuffle").method == "numbers"
    pointer.hide()


def test_a_window_ui_automation_cant_read_is_clicked_where_the_look_points():
    # WhatsApp's tree is empty: numbers there are only a grid, so the point is the answer, named with his words
    for at in (None, WHOLE):
        pointer, _, _, _ = seeing(at=at, elements=[])
        found = pointer.locate(WIN, "the settings gear")
        assert found.target.source == "vision" and found.target.box.centre == (500, 400)
        assert found.target.name == pointer.sight.calls[0][0] == "the settings gear"
    secret = Element(-1, "", EDIT, (480, 380, 520, 420), frozenset({"focusable"}), secret=True)
    pointer, _, _, _ = seeing(at=secret, elements=[])  # a password field it can tell: never
    assert getattr(pointer.locate(WIN, "the settings gear"), "target", None) is None
    pointer.hide()
