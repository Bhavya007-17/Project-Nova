"""Fix F4: "click on X" with Chrome in front climbs page map -> Chrome's own controls -> the model (only when loaded,
only within the click's 1.5 s) -> numbers; an empty page map goes to the whole window through UI Automation. Fakes
only: no browser, no windows, no model. Made-up names."""

import pytest

from nova.actions.apps import Outcome
from nova.actions.chrome import ChromeHands, NotOnPage
from nova.actions.hands import WindowsHands
from nova.actions.marks import Box
from nova.actions.native import Monitor, Win
from nova.actions.pointing import Pointer
from nova.actions.uitree import Element
from nova.brain.executor import Pick
from nova.brain.plan import Step, step
from nova.chrome.pagemap import Element as PageElement
from nova.chrome.pagemap import PageView

CHROME_WIN = Win(hwnd=1, pid=2, tid=3, title="Rain - Google Chrome", cls="Chrome_WidgetWin_1", exe="chrome.exe",
                 aumids=())
NOTEPAD = Win(hwnd=5, pid=6, tid=7, title="notes - Notepad", cls="Notepad", exe="notepad.exe", aumids=())
MON = Monitor(handle=9, rect=(0, 0, 2000, 1200), work=(0, 0, 2000, 1150), primary=True, device="\\\\.\\DISPLAY1",
              dpi=96)
FRAME = (0, 0, 1000, 800)
BUTTON, DOCUMENT = 50000, 50030


def button(index, name, rect):
    return Element(index, name, BUTTON, rect, frozenset({"invoke"}))


UIA = [button(1, "Reload", (10, 50, 40, 80)), button(2, "New Tab", (50, 10, 80, 40)),
       Element(3, "", DOCUMENT, (0, 100, 1000, 800), frozenset()),
       button(4, "40 hours of rain sounds", (100, 200, 400, 230)), button(5, "Manage newsletter", (100, 300, 400, 330))]
PAGE = (PageElement("0:1", "link", "40 hours of rain sounds", section="Results"),
        PageElement("0:2", "link", "Lofi beats", section="Results"),
        PageElement("0:3", "button", "Manage newsletter", section="Account"))


class FakeFocus:
    def __init__(self, elements, at=None):
        self.elements, self.generation, self.at = list(elements), 0, at

    def element_at(self, x, y, timeout=0.4):
        return self.at

    def snapshot(self, hwnd):
        self.generation += 1
        return list(self.elements)

    def act(self, index, patterns):
        return "invoke"


class FakeChrome:
    def __init__(self, elements=PAGE, front=True):
        self.connected, self.front = True, front
        self.view = PageView("https://example.com/", "Example", tuple(elements))
        self.last_map = None
        self.maps = 0

    def chrome_in_front(self):
        return self.front

    def page_map(self, *, words=(), sections=False, tab=None):
        self.maps += 1
        self.last_map = self.view
        return self.view


class PageMeaning:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, name, lines, budget_s):
        self.calls.append((name, list(lines), budget_s))
        return self.answer


class Eyes:
    def __init__(self, point):
        self.point, self.calls = point, []

    def __call__(self, words, picture):
        self.calls.append(words)
        return self.point


def _grab(rect):
    from nova.actions.screen import Shot

    width, height = rect[2] - rect[0], rect[3] - rect[1]
    return Shot(rect[0], rect[1], width, height, bytes(width * height * 4))


def ladder(monkeypatch, *, page=PAGE, uia=UIA, win=CHROME_WIN, front=True, answer=None, at=None, point=None):
    """``point``: vision (fix F6) answers it, and UI Automation finds ``at`` there."""
    monkeypatch.setattr(WindowsHands, "_front", staticmethod(lambda: win))
    focus = FakeFocus(uia, at)
    pointer = Pointer(focus, ocr_lines=lambda rect: [], monitor_for=lambda hwnd: MON, frame=lambda hwnd: FRAME,
                      grab=_grab, sleep=lambda s: None)
    pointer.sight = Eyes(point) if point is not None else None
    chrome = FakeChrome(page, front)
    hands = WindowsHands(lambda: None, focus=focus, nova=object(), chrome=ChromeHands(chrome), pointer=pointer)
    hands.page_meaning = PageMeaning(answer)
    return hands, focus, chrome


def rungs(hands):
    done = hands.take_rungs()
    return done.answered, [name for name, _ in done.ms]


def test_a_name_on_the_page_is_clicked_from_the_page_map_alone(monkeypatch):
    hands, focus, _ = ladder(monkeypatch)
    resolved = hands.resolve(Step("ui_click", {"name": "forty hours"}), None)  # a number said as a word
    assert resolved.action == "page_click" and resolved.get("element") == "0:1"
    assert rungs(hands) == ("page", ["page"])
    assert focus.generation == 0 and not hands.page_meaning.calls  # no UI Automation, no model
    assert hands.take_rungs() is None  # once


def test_chromes_own_button_comes_from_ui_automation_outside_the_page(monkeypatch):
    hands, _, _ = ladder(monkeypatch)
    resolved = hands.resolve(Step("ui_click", {"name": "new tab"}), None)
    assert resolved.action == "ui_click" and resolved.get("label") == "New Tab"
    assert rungs(hands) == ("chrome_ui", ["page", "chrome_ui"])
    assert not hands.page_meaning.calls


def test_a_paraphrase_goes_to_the_model_with_the_page_rows_and_the_time_left(monkeypatch):
    hands, _, _ = ladder(monkeypatch, answer=(3, 0.9))
    resolved = hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
    assert resolved == step("page_click", description="the email preferences", element="0:3",
                            label="Manage newsletter")
    assert rungs(hands) == ("model", ["page", "chrome_ui", "model"])
    name, lines, budget = hands.page_meaning.calls[0]
    assert name == "the email preferences" and lines[2] == "3 button: Manage newsletter [Account]"
    assert 1.0 < budget <= 1.5


def test_with_a_look_to_come_the_page_pick_still_gets_its_time(monkeypatch):  # fix F7: no pick starved for a look
    import nova.actions.hands as hands_module
    from nova.actions.ladder import PICK_LEAST_S

    monkeypatch.setattr(hands_module, "CHROME_S", 0.0)  # the click's budget is spent before the model's rung
    hands, _, _ = ladder(monkeypatch, answer=(3, 0.9), at=PLAY, point=(500, 500))
    hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
    assert hands.page_meaning.calls[0][2] == PICK_LEAST_S and hands.pointer.sight.calls == []
    hands, _, _ = ladder(monkeypatch, answer=(3, 0.9))  # no look to come: what's left, as before
    hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
    assert hands.page_meaning.calls[0][2] <= 0.0


def test_an_unsure_pick_is_asked_first(monkeypatch):
    hands, _, _ = ladder(monkeypatch, answer=(3, 0.0))
    pick = hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
    assert isinstance(pick, Pick) and pick.question == "Click “Manage newsletter”?"
    assert rungs(hands)[0] == "model"


def test_no_answer_puts_numbers_up(monkeypatch):
    for answer in (None, (9, 0.99)):  # no model / no row like that
        hands, _, _ = ladder(monkeypatch, answer=answer)
        outcome = hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
        assert isinstance(outcome, Outcome) and outcome.method == "numbers" and "don't see" in outcome.detail
        assert rungs(hands) == ("numbers", ["page", "chrome_ui", "model", "numbers"])
        hands.pointer.hide()


def test_without_a_model_the_ladder_skips_its_rung(monkeypatch):
    hands, _, _ = ladder(monkeypatch)
    hands.page_meaning = None
    assert hands.resolve(Step("ui_click", {"name": "the email preferences"}), None).method == "numbers"
    assert rungs(hands) == ("numbers", ["page", "chrome_ui", "numbers"])
    hands.pointer.hide()


def test_an_empty_page_map_reads_the_whole_window(monkeypatch):
    hands, _, _ = ladder(monkeypatch, page=())
    resolved = hands.resolve(Step("ui_click", {"name": "manage newsletter"}), None)
    assert resolved.action == "ui_click" and resolved.get("label") == "Manage newsletter"
    assert rungs(hands) == ("uia", ["page", "uia"])


def test_other_windows_are_timed_too(monkeypatch):
    hands, _, chrome = ladder(monkeypatch, win=NOTEPAD, front=False,
                              uia=[button(1, "Save", (10, 10, 50, 40)), button(2, "Open", (60, 10, 100, 40))])
    assert hands.resolve(Step("ui_click", {"name": "open"}), None).get("label") == "Open"
    assert rungs(hands) == ("uia", ["uia"]) and chrome.maps == 0


def test_a_page_click_that_misses_asks_the_model_then_numbers(monkeypatch):  # Tier 0's "click the first video"
    hands, _, _ = ladder(monkeypatch, answer=(2, 0.9))
    resolved = hands.resolve(step("page_click", description="the chill music"), None)
    assert resolved.get("element") == "0:2" and rungs(hands) == ("model", ["page", "model"])

    hands, _, _ = ladder(monkeypatch)
    assert hands.resolve(step("page_click", description="the chill music"), None).method == "numbers"
    assert rungs(hands) == ("numbers", ["page", "model", "numbers"])
    hands.pointer.hide()


def test_a_page_click_found_or_behind_another_window_keeps_its_old_answers(monkeypatch):
    hands, _, _ = ladder(monkeypatch)
    assert hands.resolve(step("page_click", description="lofi beats"), None).get("element") == "0:2"
    assert rungs(hands) == ("page", ["page"])

    hands, _, _ = ladder(monkeypatch, front=False)  # numbers would land on another window
    with pytest.raises(NotOnPage):
        hands.resolve(step("page_click", description="the chill music"), None)
    assert rungs(hands) == ("", ["page", "model"])


def test_the_click_lands_on_what_chrome_ui_found(monkeypatch):
    hands, _, _ = ladder(monkeypatch)
    resolved = hands.resolve(Step("ui_click", {"name": "reload"}), None)
    assert hands._found.target.box == Box(10, 50, 40, 80) and resolved.get("located") == 1


# --- fix F6: vision is the last rung before numbers ---------------------------------------------------------------

PLAY = button(-1, "Play", (480, 380, 520, 420))


def test_vision_answers_after_the_model_found_no_row(monkeypatch):
    hands, _, _ = ladder(monkeypatch, at=PLAY, point=(500, 500))
    resolved = hands.resolve(Step("ui_click", {"name": "the round play icon"}), None)
    assert resolved.action == "ui_click" and resolved.get("label") == "Play"  # risk.py reads the control's own name
    assert rungs(hands) == ("vision", ["page", "chrome_ui", "model", "vision"])
    assert hands.pointer.sight.calls == ["the round play icon"]


def test_a_page_click_that_misses_reaches_vision_too(monkeypatch):
    hands, _, _ = ladder(monkeypatch, at=PLAY, point=(500, 500))
    resolved = hands.resolve(step("page_click", description="the chill music"), None)
    assert resolved.action == "ui_click" and rungs(hands) == ("vision", ["page", "model", "vision"])


def test_a_name_on_the_page_or_a_model_answer_never_looks(monkeypatch):
    hands, _, _ = ladder(monkeypatch, at=PLAY, point=(500, 500))
    hands.resolve(Step("ui_click", {"name": "forty hours"}), None)
    hands, _, _ = ladder(monkeypatch, at=PLAY, point=(500, 500), answer=(3, 0.9))
    hands.resolve(Step("ui_click", {"name": "the email preferences"}), None)
    assert hands.pointer.sight.calls == []


def test_vision_on_nothing_clickable_puts_numbers_up(monkeypatch):
    hands, _, _ = ladder(monkeypatch, at=None, point=(500, 500))
    assert hands.resolve(Step("ui_click", {"name": "the round play icon"}), None).method == "numbers"
    assert rungs(hands) == ("numbers", ["page", "chrome_ui", "model", "vision", "numbers"])
    hands.pointer.hide()


def test_vision_never_clicks_chromes_own_controls(monkeypatch):  # fix F7: a look clicked Chrome's Gemini button
    hands, _, _ = ladder(monkeypatch, at=UIA[1], point=(65, 31))  # (65, 25) px: New Tab, above the page
    assert hands.resolve(Step("ui_click", {"name": "the round play icon"}), None).method == "numbers"
    assert rungs(hands) == ("numbers", ["page", "chrome_ui", "model", "vision", "numbers"])
    hands.pointer.hide()
    hands, _, _ = ladder(monkeypatch, at=UIA[1], point=(65, 31))
    assert hands.resolve(step("page_click", description="the chill music"), None).method == "numbers"
    hands.pointer.hide()


def test_other_windows_reach_vision_after_meaning(monkeypatch):
    hands, _, _ = ladder(monkeypatch, win=NOTEPAD, front=False, at=PLAY, point=(500, 500),
                         uia=[button(1, "Save", (10, 10, 50, 40))])
    assert hands.resolve(Step("ui_click", {"name": "the round play icon"}), None).get("label") == "Play"
    assert rungs(hands) == ("vision", ["uia", "ocr", "vision"])
