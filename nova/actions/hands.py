"""The hands: one plan step -> the Windows action that does it (SPEC §8).

Also what the executor's risk check needs to know about the screen (``scene``) and the
short label the island's step line shows (``label``). Runs on the brain thread.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import quote_plus, urlsplit

from ..brain import abilities
from ..brain import rewrite as rewrite_
from ..brain import task as task_
from ..brain.executor import Pick
from ..brain.llm import LOAD_TIMEOUT_S
from ..brain.plan import Step
from ..brain.risk import Scene, needs_focus
from ..dictation.rules import landed
from ..events import SteadyScroll
from . import apps, capture, native, places, system, windows
from .scrolling import Scroller
from . import input as keyboard
from .apps import Outcome
from .catalog import App, Catalog, short_name
from .chrome import ChromeHands, NotOnPage
from .ladder import APP_S, CHROME_S, Ladder, Rungs
from .native import ActionError, Win
from .pointing import SURE, Found, Pointer, verb_for
from .taskworld import Narrator, WindowWorld
from .uia import FocusReader

_log = logging.getLogger(__name__)

POINT_S = 5.0  # "where is X": the ring stays up this long (or until the next task)

ENGINES = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "github": "https://github.com/search?q={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}",
}
_TAB_KEYS = {"new": "ctrl+t", "close": "ctrl+w", "next": "ctrl+tab", "prev": "ctrl+shift+tab", "reopen": "ctrl+shift+t"}
# Windows Terminal: Ctrl+W / Ctrl+T would reach the shell (delete a word / nothing)
_TERMINAL_TAB_KEYS = {**_TAB_KEYS, "new": "ctrl+shift+t", "close": "ctrl+shift+w"}
_TAB_TEXT = {"new": "New tab", "close": "Closed the tab", "next": "Next tab", "prev": "Previous tab",
             "reopen": "Reopened the tab"}
_NAV_KEYS = {"back": "alt+left", "forward": "alt+right", "reload": "f5", "up": "alt+up"}
_NAV_TEXT = {"back": "Back", "forward": "Forward", "reload": "Reloaded", "up": "Up a folder"}
_EXPLORER = "CabinetWClass"
# what "undo that" undoes: the last of these, with Ctrl+Z in the window it happened in
_UNDOABLE = frozenset({"type_text", "press", "ui_click", "pick", "page_fill", "rewrite"})
_OP_LABEL = {"maximize": "Maximize", "minimize": "Minimize", "restore": "Restore", "close": "Close",
             "fullscreen": "Full screen", "snap_left": "← left", "snap_right": "→ right", "snap_top": "↑ top",
             "snap_bottom": "↓ bottom", "center": "Center", "move_monitor": "Other monitor"}
_VERB_LABEL = {"click": "Click", "right": "Right-click", "double": "Double-click", "middle": "Middle-click",
               "hover": "Point at"}
_NOT_WINDOWS = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})
_CONTAINERS = frozenset({50033, 50032})  # UIA pane / window: not a field, so the app didn't say what has focus
_TEXT_FIELDS = frozenset({50004, 50030})  # UIA edit / document
LAYOUT_WAIT_S = 20.0
CHARS_PER_WORD = 15  # a selection longer than limit words * this is too long, whatever its word count
UNDO_READ = 20000  # characters of the field read back after "undo that" to see whether his text is there again


@dataclass(frozen=True)
class _Selection:
    """The text he selected for a rewrite, and where it was read (``rewrite`` only; never logged)."""

    text: str
    editable: bool
    win: Win
    where: str  # "chrome" (the page told us) | "uia" | "copy" (Ctrl+C)
    focus: tuple[int, int, int] | None = None  # UI Automation (control type, hwnd, pid) of the field
    checkable: bool = False  # can the paste be checked by reading the text before the caret


@dataclass(frozen=True)
class _Rewritten:
    """The last rewrite, for "undo that" to read back: in memory only."""

    original: str
    rewritten: str
    hwnd: int
    chrome: bool


@dataclass(frozen=True)
class NovaControls:
    """What steps about Nova itself do (dictation / listening), wired by the brain."""

    dictation: Callable[..., str] = lambda op, text=None: "Dictation runs in the tray app"
    listening: Callable[[str], str] = lambda op: "OK"


class WindowsHands:
    def __init__(self, catalog: Callable[[], Catalog], focus: FocusReader | None = None,
                 nova: NovaControls | None = None, chrome: ChromeHands | None = None,
                 publish: Callable[[object], None] | None = None, pointer: Pointer | None = None) -> None:
        self._catalog = catalog
        self._focus = focus or FocusReader()
        self._nova = nova or NovaControls()
        self._chrome = chrome
        self._publish = publish or (lambda event: None)
        self.stop = threading.Event()
        self.scroller = Scroller(self._focus, lambda: self._chrome.chrome if self._chrome is not None else None,
                                 on_change=lambda on: self._publish(SteadyScroll(on)))
        self.pointer = pointer or Pointer(self._focus, self._publish)
        self._found: Found | None = None  # what the last ui_click resolved to (brain thread only)
        self._located = 0
        self._edited = 0  # the window the last undoable step ran in (brain thread only)
        self.picker: task_.Picker | None = None  # the planner model choosing a task's next step (Stage 07d)
        self._steer: task_.Steer | None = None  # the running task's, flipped from the bus thread (``steer_to``)
        self._pointed: threading.Timer | None = None  # takes a "where is X" ring down
        self.rewriter: rewrite_.Rewriter | None = None  # the local model rewriting a selection (Stage 07e)
        self._rewritten: _Rewritten | None = None  # the last rewrite, until another edit (brain thread only)
        # Chrome's model rung (fix F4): (what he said, the page rows, seconds left) -> (row, confidence) or None
        self.page_meaning: Callable[[str, Sequence[str], float], tuple[int, float] | None] | None = None
        self._rungs: Rungs | None = None  # the last click's ladder, for the trace (brain thread only)

    @property
    def chrome(self) -> ChromeHands | None:
        return self._chrome

    # --- for the executor -------------------------------------------------------------------------------------

    def resolve(self, s: Step, ctx: object) -> object:
        """Page / Canvas / named-tab steps are resolved in Chrome first (``nova.actions.chrome``); "click X" on the
        window in front (the page map when Chrome is in front, UI Automation otherwise); a number to its label."""
        if s.action == "ui_click":
            return self._laddered(s, ctx, self._resolve_click)
        if s.action == "page_click" and self._chrome is not None:
            return self._laddered(s, ctx, self._resolve_page_click)
        if s.action == "pick":
            return self._resolve_pick(s)
        if s.action == "open_path" and not s.get("path"):
            return self._resolve_path(s)
        if s.action == "nova" and s.get("op") == "help":
            return self._help(s.get("topic"))
        if self._chrome is not None and self._chrome.handles(s):
            return self._chrome.resolve(s, ctx)
        return s

    def _chrome_front(self) -> bool:
        return self._chrome is not None and self._chrome.chrome.connected and self._chrome.chrome.chrome_in_front()

    def button_named(self, text: str, ctx: object) -> str | None:
        """For the router: a bare button name of the window in front ("don't save" on a save dialog) is a click on
        it, no LLM. Not with Chrome in front (the page map has its own direct clicks), nor while numbers / the grid
        show (a new snapshot would stale their UIA refs)."""
        if self._chrome_front() or self.pointer.showing or self.pointer.grid_on:
            return None
        try:
            win = self._front()
        except ActionError:
            return None
        return self.pointer.button_named(win, text)

    def take_rungs(self) -> Rungs | None:
        """The last click's rungs (fix F4, trace ``click_rung``), once; None when no click resolved since."""
        rungs, self._rungs = self._rungs, None
        return rungs

    def _laddered(self, s: Step, ctx: object, climb: Callable[[Step, object, Ladder], object]) -> object:
        ladder = Ladder()
        try:
            return climb(s, ctx, ladder)
        finally:
            self._rungs = ladder.done()

    def _resolve_click(self, s: Step, ctx: object, ladder: Ladder) -> object:
        """Chrome in front: page map -> Chrome's own controls -> the model on the page rows -> vision -> numbers (fix F4,
        F6); an empty or unreadable page map -> the whole window through UI Automation. Any other window: ``locate``."""
        name, role, near = str(s.get("name") or ""), str(s.get("role") or ""), str(s.get("near") or "")
        if verb_for(s.get("button"), s.get("count")) != "click" or not self._chrome_front():
            return self._located_step(s, name, self.pointer.locate(self._front(), name, role, near, ladder=ladder,
                                                                   budget_s=APP_S))
        page = Step("page_click", {"description": name})
        try:
            with ladder.rung("page"):
                return ladder.answer("page", self._chrome.resolve(page, ctx))
        except NotOnPage as error:
            _log.info("page map: %s", error)
        except ActionError as error:
            _log.info("page map: %s; trying UI Automation", error)
            return self._located_step(s, name, self.pointer.locate(self._front(), name, role, near, ladder=ladder,
                                                                   budget_s=CHROME_S))
        win = self._front()
        with ladder.rung("chrome_ui"):
            found = self.pointer.chrome_ui(win, name, role)
        if found is not None:
            return ladder.answer("chrome_ui", self._located_step(s, name, found))
        return self._missed_on_page(page, name, ladder)

    def _resolve_page_click(self, s: Step, ctx: object, ladder: Ladder) -> object:
        """A page step that names its element ("the first video", Tier 0 / Tier 1): the page map, then the model and
        numbers when it misses (fix F4)."""
        try:
            with ladder.rung("page"):
                return ladder.answer("page", self._chrome.resolve(s, ctx))
        except NotOnPage as error:
            _log.info("page map: %s", error)
            missed = error
        description = str(s.get("description") or "")
        return self._missed_on_page(s, description, ladder, missed)

    def _missed_on_page(self, page: Step, name: str, ladder: Ladder, missed: NotOnPage | None = None) -> object:
        """The page map has elements, none named ``name``: vision looks at the page first (fix F6; right after the
        names since fix F7), else the model picks one of its rows within what is left of the click's 1.5 s, else
        numbers on it (vision and numbers only with Chrome in front: they would land on another window)."""
        front = missed is None or self._chrome_front()
        if front and self.pointer.can_see():
            with ladder.rung("vision"):
                seen = self.pointer.see(self._front(), name, page_only=True)  # fix F7: never Chrome's own controls
            if seen is not None:
                return ladder.answer("vision", self._located_step(Step("ui_click", {"name": name}), name, seen))
        picked = self._page_pick(page, name, ladder)
        if picked is not None:
            return ladder.answer("model", picked)
        if missed is not None and not front:
            raise missed
        win = self._front()
        with ladder.rung("numbers"):
            shown = self.pointer.miss(win, name)
        return ladder.answer(shown.method, shown)

    def _page_pick(self, page: Step, name: str, ladder: Ladder) -> Step | Pick | None:
        ask, chrome = self.page_meaning, self._chrome
        if ask is None or chrome is None:
            return None
        with ladder.rung("model"):
            rows = chrome.missed(name)
            lines = rows.rows() if rows is not None else []
            try:
                answer = ask(name, lines, ladder.left(CHROME_S)) if lines else None
            except Exception:  # noqa: BLE001 - a model failure is never worse than numbers
                _log.warning("page pick failed", exc_info=True)
                answer = None
        if rows is None or answer is None or not 1 <= answer[0] <= len(lines):
            return None
        return chrome.chosen(page, rows.scored[answer[0] - 1].element, sure=answer[1] >= SURE)

    def _located_step(self, s: Step, name: str, found: Found | Outcome) -> object:
        if isinstance(found, Outcome):
            return found  # numbers on the candidates: he answers with one
        self._located += 1
        self._found = found
        return Step("ui_click", {**s.args, "label": found.target.name or name, "dialog": found.dialog,
                                 "located": self._located})

    def _resolve_pick(self, s: Step) -> Step:
        number = s.get("n")
        if number is None or self.pointer.grid_on:
            return s
        target = self.pointer.target(int(number))
        if target is None:
            if self.pointer.showing:
                raise ActionError(f"There's no number {number}.")
            raise ActionError("No numbers are showing — say “show numbers” first.")
        return Step("pick", {**s.args, "label": target.name, "dialog": self.pointer.dialog_text()})

    @staticmethod
    def _resolve_path(s: Step) -> Step | Pick:
        name = str(s.get("name") or "")
        folder = s.get("folder")
        found = places.find(name, folder)
        if not found:
            where = places.folder_title(places.folder_key(folder) or "") if folder else "your usual folders"
            raise ActionError(f"I couldn't find “{_cut(name)}” in {where}.")
        steps = tuple(Step("open_path", {**s.args, "path": e.path, "label": e.name, "dir": e.is_dir}) for e in found)
        if len(steps) == 1:
            return steps[0]
        return Pick(f"Which “{_cut(name)}”?", tuple(e.where for e in found), steps)

    @staticmethod
    def _help(topic: object) -> Pick | Outcome:
        if topic:
            return Outcome(abilities.topic(str(topic)), "help", hold=abilities.HOLD_S)
        question, choices, topics = abilities.card()
        return Pick(question, choices, tuple(Step("nova", {"op": "help", "topic": t}) for t in topics),
                    optional=True, detail="Say “what can I say?” any time", hold=2.0)

    def task(self, goal: str, mode: str, *, kept: tuple[Step, ...] = (), point: bool = False,
             confirm: Callable[[str], bool | None], stopped: Callable[[], bool],
             progress: Callable[[str, int], None], ctx: object = None) -> task_.Result:
        """A job of several clicks in the window in front (``nova.brain.task``): look, pick, act, settle, check.

        ``mode`` "guide" rings each step for his own click; ``point`` ("where is X") rings the first one and leaves
        the ring up for ``POINT_S``. While it runs, ``steer_to`` flips the mode or pokes the guide."""
        if self.picker is None:
            raise ActionError("Tasks need the local model.")
        native.com_init()
        self._unpoint()
        steer = task_.Steer("guide" if point else mode)
        world = WindowWorld(self.pointer, self._front, lambda s: self.scene(s or Step("task", {}), ctx),
                            lambda s: self.run(s, ctx), publish=self._publish)
        narrator = Narrator(steer, self._publish, progress)
        loop = task_.Loop(world, self.picker, confirm, stopped=lambda: stopped() or self.stop.is_set(),
                          progress=narrator.step, note=narrator.note, steer=steer)
        narrator.begin()
        self._steer = steer
        try:
            return loop.run(goal, mode, point)
        finally:
            self._steer = None
            narrator.end()
            if point:
                timer = threading.Timer(POINT_S, world.hide)
                timer.daemon = True
                self._pointed = timer
                timer.start()
            else:
                world.hide()

    def steer_to(self, what: str) -> None:
        """He steered the running task (bus thread): do | guide switch the mode, next | where poke the guide."""
        steer = self._steer
        if steer is None:
            return
        if what in ("do", "guide"):
            steer.mode = what
        elif what in ("next", "where"):
            steer.poke = what

    def _unpoint(self) -> None:
        timer, self._pointed = self._pointed, None
        if timer is not None:
            timer.cancel()
            timer.function()

    # --- rewrite the selected text in place (Stage 07e) -----------------------------------------------------------

    def rewrite(self, instruction: str, *, choose: Callable[[str, Sequence[str]], int | None],
                stopped: Callable[[], bool], ctx: object = None) -> Outcome | None:
        """Read the selection (Chrome's page, UI Automation, Ctrl+C last), have the local model rewrite it, check
        the answer, check he is still in the same field, paste over the selection. None = cancelled (Esc / a tap /
        Cancel on the card). Never logs his text: counts, the kind of rewrite and timings only."""
        rewriter = self.rewriter
        if rewriter is None:
            raise ActionError("Rewriting needs the local model.")
        note = rewriter.gate()
        if note:  # no model can run: say so now, before reading his selection (fix F1b)
            raise ActionError(note)
        native.com_init()
        choice = rewriter.choice()
        rewriter.prime(choice)  # the rewrite prompt goes into the model's cache while the selection is read
        limit = rewriter.limit(instruction, choice)
        began = time.perf_counter()
        sel = self._selection(limit * CHARS_PER_WORD)
        read_ms = (time.perf_counter() - began) * 1000
        words = rewrite_.word_count(sel.text)
        _log.info("rewrite: %d words read (%s, %.0f ms, %s), limit %d on the %s", words, sel.where, read_ms,
                  "editable" if sel.editable else "read-only", limit, choice.device)
        if words > limit or len(sel.text) > limit * CHARS_PER_WORD:
            raise ActionError("That's too long to rewrite here.")
        job = rewriter.start(instruction, sel.text, choice)
        out = self._await(job, stopped)
        if out is None:
            return None
        verdict = rewrite_.guard(sel.text, out, job.kind)
        if verdict != "replace":
            _log.info("rewrite: %s", verdict)
        if verdict == "fail":
            raise ActionError("The rewrite came back empty — try again.")
        if verdict == "same":
            return Outcome("Already reads that way — nothing changed", "rewrite")
        if not sel.editable:  # the card shows the text anyway: no preview first
            return self._rewrite_readonly(out, choose)
        if verdict == "preview":  # an odd length: he sees it before it replaces his text
            answer = choose(f"“{_cut(out, 90)}” — replace?", ("Replace", "Copy", "Cancel"))
            if answer == 1:
                keyboard.copy_text(out)
                return Outcome("Copied — paste it with Ctrl+V", "rewrite")
            if answer != 0:
                return None
        if not self._still_there(sel):
            keyboard.copy_text(out)
            return Outcome("Copied — you moved, so I didn't paste", "rewrite")
        final = rewrite_.keep_edges(sel.text, out)
        ok, _ = keyboard.paste(_crlf(final), sel.win, landed=self._landed_check(sel, final))
        if ok is False:  # never pasted twice: it may still arrive in a busy app
            keyboard.copy_text(out)
            return Outcome("The paste didn't show up — the new text is on your clipboard", "rewrite", sel.win)
        self._edited = sel.win.hwnd
        self._rewritten = _Rewritten(sel.text, final, sel.win.hwnd, sel.where == "chrome")
        return Outcome(rewrite_.done_text(sel.text), "rewrite", sel.win, hold=2.0)

    def _selection(self, cap: int) -> _Selection:
        """What he selected in the window in front, cheapest way first; never a password field's."""
        front = self._front()
        if self._chrome_front():
            info = self._chrome.chrome.caret(300, selected=cap)
            if info.get("secret"):
                raise ActionError("That's a password field — I never read or type there.")
            if not info or info.get("frame"):  # no answer / a frame the extension can't see into (Canvas's editor)
                editable = True
            else:
                editable = bool(info.get("editable")) and not info.get("readonly")
            text = info.get("selected")
            checkable = isinstance(info.get("before"), str) and not info.get("docs")
            if isinstance(text, str) and text.strip():
                return _Selection(text, editable, front, "chrome", checkable=checkable)
            if text == "":  # the page says nothing is selected (its fields, the page itself)
                raise ActionError("Select the text first")
            # Google Docs (a canvas), a frame the extension can't see into, no answer: Ctrl+C
            return self._copied(front, editable, None, checkable=False)
        sel = self._focus.selection(cap)
        if sel is not None and sel.focus.control_type in _CONTAINERS:
            time.sleep(0.15)  # Chromium / Electron answer "pane" until their accessibility tree is built
            sel = self._focus.selection(cap)
        if sel is not None and sel.focus.password:
            raise ActionError("That's a password field — I never read or type there.")
        if sel is None:
            return self._copied(front, True, None, checkable=False)
        focus = (sel.focus.control_type, sel.focus.hwnd, sel.focus.pid)
        if sel.text and sel.text.strip():
            return _Selection(sel.text, sel.editable is not False, front, "uia", focus, checkable=True)
        if sel.text == "" and sel.focus.control_type not in _CONTAINERS:
            raise ActionError("Select the text first")  # the field says only the caret: no Ctrl+C (VS Code copies the line)
        return self._copied(front, sel.editable is not False, focus, checkable=False)

    @staticmethod
    def _copied(front: Win, editable: bool, focus: tuple[int, int, int] | None, *, checkable: bool) -> _Selection:
        text = keyboard.copy_selection(front)
        if not text or not text.strip():
            raise ActionError("Select the text first")
        return _Selection(text, editable, front, "copy", focus, checkable)

    def _await(self, job: rewrite_.Job, stopped: Callable[[], bool]) -> str | None:
        """The job's text; None = he stopped it. Raises if it failed or never came back."""
        deadline = time.monotonic() + job.timeout + LOAD_TIMEOUT_S + 5.0
        while not job.done:
            if stopped() or self.stop.is_set():
                job.cancel()
                return None
            if time.monotonic() > deadline:
                job.cancel()
                raise ActionError("The rewrite took too long — try again.")
            job.wait(0.05)
        out = job.wait(0)
        if out is None:
            if job.cancelled:
                return None
            raise ActionError("The rewrite didn't come back — try again.")
        return out

    def _still_there(self, sel: _Selection) -> bool:
        """Same window, same field, the same text still selected (what can be told: Ctrl+C can't be asked twice)."""
        if native.root(native.foreground()) != native.root(sel.win.hwnd):
            return False
        if sel.where == "chrome":
            now = self._chrome.chrome.caret(300, selected=len(sel.text) + 1).get("selected")
            return now is None or rewrite_.same_text(now, sel.text)
        if sel.focus is None:
            return True
        now_sel = self._focus.selection(len(sel.text) + 1)
        if now_sel is None:
            return True  # UI Automation didn't answer: the window is the same, go on
        if (now_sel.focus.control_type, now_sel.focus.hwnd, now_sel.focus.pid) != sel.focus:
            return False
        if sel.where == "uia" and now_sel.text is not None:
            return rewrite_.same_text(now_sel.text, sel.text)
        return True

    def _landed_check(self, sel: _Selection, final: str) -> Callable[[], bool] | None:
        """How the paste is seen to land: the text before the caret ends with the new text."""
        if not sel.checkable:
            return None
        if sel.where == "chrome":
            def read() -> str | None:
                return self._chrome.chrome.caret().get("before")
        else:
            def read() -> str | None:
                return getattr(self._focus.caret(0.2), "before", None)
        before = read()
        # nothing to read, or it ends that way already (a fix near the start): a check that passes before the paste
        # lands would put his clipboard back too early, and the app would paste that instead — the usual wait then
        if before is None or landed(before, final):
            return None
        return lambda: landed(read(), final)

    def _rewrite_readonly(self, out: str, choose: Callable[[str, Sequence[str]], int | None]) -> Outcome:
        """A page or a read-only field: the rewrite goes on the clipboard, and Notepad is one tap away."""
        keyboard.copy_text(out)
        answer = choose(f"“{_cut(out, 90)}” — copied", ("Copy", "Open in Notepad"))
        if answer != 1:
            return Outcome("Copied — paste it with Ctrl+V", "rewrite")
        catalog = self._catalog()
        app = catalog.app("Notepad")
        if app is None:
            return Outcome("Copied — Notepad isn't installed, paste it anywhere", "rewrite")
        opened = apps.open_app(catalog, app)
        win = opened.win
        if win is None or not self._empty_field(win):
            return Outcome("Copied — paste it into Notepad with Ctrl+V", "rewrite", win)
        ok, _ = keyboard.paste(_crlf(out), win)
        return Outcome("Opened it in Notepad" if ok is not False else "Copied — paste it with Ctrl+V", "rewrite", win)

    def _empty_field(self, win: Win, wait_s: float = 1.5) -> bool:
        """Is an empty text field focused in ``win`` (a fresh Notepad), so a paste can't land in his own text?"""
        deadline = time.perf_counter() + wait_s
        while time.perf_counter() < deadline:
            focus = self._focus.focused(0.3)
            if focus is not None and focus.control_type in _TEXT_FIELDS \
                    and native.root(native.foreground()) == native.root(win.hwnd):
                return self._focus.document_text(1) == ""
            time.sleep(0.1)
        return False

    def preview(self, s: Step, on: bool) -> None:
        if self._chrome is not None:
            self._chrome.preview(s, on)

    def label(self, s: Step) -> str:
        a = s.args
        if self._chrome is not None:
            text = self._chrome.label(s)
            if text:
                return text
        match s.action:
            case "open_app" | "switch_app":
                return short_name(a["app"])
            case "close_app":
                return f"Close {short_name(a['app'])}"
            case "window":
                target = a.get("target", "active")
                who = "" if target == "active" else short_name(target) + " "
                return f"{who}{_OP_LABEL.get(a['op'], a['op'])}".strip()
            case "layout":
                return " | ".join(short_name(slot["app"]) for slot in a["slots"])
            case "open_url":
                return _host(a["url"])
            case "web_search":
                return f"Search “{_cut(a['query'])}”"
            case "tab":
                return _TAB_TEXT.get(a["op"], "Switch tab")
            case "nav":
                return _NAV_TEXT[a["op"]]
            case "scroll":
                return f"Scroll {a['dir']}"
            case "autoscroll":
                return {"start": f"Keep scrolling {a.get('dir') or 'down'}", "faster": "Faster",
                        "slower": "Slower", "stop": "Stop scrolling"}.get(a["op"], "Scroll")
            case "doc":
                return f"Page {a.get('page')}" if a["op"] == "goto_page" else a["op"].replace("_", " ").capitalize()
            case "type_text":
                return f"Type “{_cut(a['text'])}”" + (" ⏎" if a.get("submit") else "")
            case "press":
                return a["keys"].replace("+", " + ").title()
            case "volume":
                return f"Volume {a.get('level', a['op'])}"
            case "media":
                return a["op"].replace("_", " / ").capitalize()
            case "dictation":
                return {"paste": "Paste last dictation", "stop": "Stop dictation"}.get(a["op"], "Dictation")
            case "ui_click":
                verb = verb_for(a.get("button"), a.get("count"))
                return f"{_VERB_LABEL[verb]} “{_cut(a.get('label') or a.get('name', ''), 24)}”"
            case "numbers":
                return {"hide": "Hide numbers", "more": "More numbers"}.get(a.get("op", "show"), "Numbers")
            case "grid":
                return "Grid"
            case "pick":
                verb = _VERB_LABEL[a.get("verb") or "click"]
                what = f"“{_cut(a['label'], 24)}”" if a.get("label") else str(a.get("n") or "")
                return f"Drag {what} to {a['to']}" if a.get("to") is not None else f"{verb} {what}".strip()
            case "screenshot":
                return "Window screenshot" if a.get("target") == "window" else "Screenshot"
            case "camera":
                return "Photo"
            case "system":
                return {"lock": "Lock", "sleep": "Sleep"}.get(a["op"], "System")
            case "open_path":
                return f"Open {_cut(a.get('label') or a.get('name') or '')}".strip()
            case "nova":
                return {"help": "What can I say", "again": "Again", "undo": "Undo"}.get(a.get("op"), "Nova")
            case "task":
                goal = _cut(a.get("goal") or "", 24)
                if a.get("mode") == "guide":
                    return f"Show me “{goal}”" if goal else "Show me"
                return f"Do “{goal}”" if goal else "Do it"
            case "rewrite":
                return f"Rewrite “{_cut(a.get('instruction') or '', 24)}”"
        return s.action.replace("_", " ").capitalize()

    def scene(self, s: Step, ctx: object) -> Scene:
        win = native.describe(native.foreground())
        catalog = self._catalog()
        app = catalog.app_for(win.exe, win.aumids) if win else None
        password, known, focus_name = False, True, ""
        if needs_focus(s):  # typing, a paste or a character key: never into a password field (SPEC §14)
            focus = self._focus.focused(0.4)
            if focus is not None and focus.control_type in _CONTAINERS:
                # Chrome / Electron build their accessibility tree on the first UI Automation question and answer
                # "pane" until then (a password field included): ask once more before trusting it.
                time.sleep(0.15)
                focus = self._focus.focused(0.4)
            known = focus is not None and focus.control_type not in _CONTAINERS
            password = bool(focus and focus.password)
            focus_name = focus.name if focus is not None else ""  # Enter / Space press a focused "Send" too
        count = 0
        if s.action == "close_app":
            target = catalog.app(s.get("app", ""))
            count = len(apps.windows_of(catalog, target)) if target else 0
        url = ""
        if self._chrome is not None and win is not None and win.exe_name.lower() == "chrome.exe":
            tab = self._chrome.chrome.active_tab()
            url = tab.url if tab is not None else ""
        if s.action == "canvas_open":
            url = str(s.get("url") or url)
        return Scene(
            app=app.name if app else "", exe=win.exe_name if win else "", window_class=win.cls if win else "",
            title=win.title if win else "", url=url, password=password, locked=native.workstation_locked(),
            windows=count, focus_known=known, focus_name=focus_name,
        )

    def run(self, s: Step, ctx: object) -> Outcome:
        native.com_init()
        outcome = self._do(s, self._catalog())
        if s.action in _UNDOABLE:
            self._edited = outcome.win.hwnd if outcome.win is not None else native.foreground()
            self._rewritten = None  # "undo that" now undoes this, not an older rewrite
        return outcome

    def _do(self, s: Step, catalog: Catalog) -> Outcome:
        a = s.args
        match s.action:
            case "open_app" | "switch_app":
                return apps.open_app(catalog, self._app(catalog, a["app"]))
            case "close_app":
                return apps.close_app(catalog, self._app(catalog, a["app"]))
            case "window":
                return self._window(catalog, a["op"], a.get("target", "active"), a.get("monitor"),
                                    tab=a.get("tab") is True)
            case "layout":
                return self._layout(catalog, a["slots"])
            case "open_url":
                tabbed = self._in_tab(a["url"], reuse=not a.get("new_tab"))
                return tabbed or apps.open_url(catalog, a["url"], _host(a["url"]))
            case "web_search":
                engine = a.get("engine") or "google"
                url = ENGINES[engine].format(q=quote_plus(a["query"]))
                outcome = self._in_tab(url, reuse=False) or apps.open_url(catalog, url, f"“{_cut(a['query'])}”")
                return Outcome(f"Searched {engine.capitalize()} for “{_cut(a['query'])}”", outcome.method, outcome.win)
            case "tab" if a["op"] == "goto":
                return self._chrome_run(s)
            case "tab":
                return self._tab_keys(catalog, a["op"])
            case "nav":
                return self._nav(catalog, a["op"])
            case "scroll":
                return self.scroller.scroll(self._front(), a["dir"], a.get("amount") or "page")
            case "autoscroll":
                return self._autoscroll(a["op"], a.get("dir") or "down", a.get("speed") or "keep")
            case "doc":
                return self.scroller.doc(self._front(), a["op"], a.get("page"))
            case "page_click" | "page_fill" | "page_read" | "scroll_to" | "canvas_due" | "canvas_open_item" \
                    | "canvas_item_text" | "canvas_open":
                return self._chrome_run(s)
            case "type_text":
                return Outcome(keyboard.type_text(a["text"], bool(a.get("submit")), self._front()))
            case "press":
                return Outcome(keyboard.press(a["keys"], self._front()))
            case "volume":
                return Outcome(system.volume(a["op"], step=a.get("step"), level=a.get("level")))
            case "media":
                return Outcome(system.media(a["op"]))
            case "dictation":
                return Outcome(self._nova.dictation(a["op"], a.get("text")))
            case "listening":
                return Outcome(self._nova.listening(a["op"]))
            case "ui_click":
                return self._click(s)
            case "numbers":
                op = a.get("op") or "show"
                if op == "hide":
                    return Outcome("Numbers hidden" if self.pointer.hide("hide numbers") else "No numbers are showing",
                                   "numbers")
                if op == "more":
                    return self.pointer.more()
                return self.pointer.show(self._front(), a.get("scope") or "here")
            case "grid":
                return self.pointer.grid(self._front(), a.get("scope") or "everywhere")
            case "pick":
                return self.pointer.pick(a.get("n"), a.get("verb"), a.get("to"))
            case "screenshot":
                front = native.describe(native.foreground())
                return capture.screenshot(a.get("target") or "screen",
                                          front if front is not None and front.cls not in _NOT_WINDOWS else None)
            case "camera":
                return capture.photo(catalog, self._focus, self.stop.is_set)
            case "system":
                return Outcome(system.lock() if a["op"] == "lock" else system.sleep(), "system")
            case "open_path":
                return Outcome(places.open_path(a["path"], a.get("label") or a.get("name") or "it"), "shell")
            case "nova":
                return self._nova_op(catalog, a.get("op"), a.get("topic"))
        raise ActionError(f"I can't do {s.action.replace('_', ' ')} yet.")

    def _click(self, s: Step) -> Outcome:
        if self._found is None or s.get("located") != self._located:
            raise ActionError("I lost track of that — say it again.")  # an older step: leave the newer one alone
        found, self._found = self._found, None
        return self.pointer.act(found.target, verb_for(s.get("button"), s.get("count")), hwnd=found.hwnd)

    # --- Chrome, through the extension when it's connected --------------------------------------------------------

    def _chrome_run(self, s: Step) -> Outcome:
        if self._chrome is None:
            raise ActionError("Page and Canvas steps need Nova's Chrome extension (nova chrome --install).")
        return self._chrome.run(s)

    def _in_tab(self, url: str, *, reuse: bool) -> Outcome | None:
        """Open ``url`` in a Chrome tab through the extension (a tab already on that site is reused). None = do it
        the old way (Chrome not running / extension not connected)."""
        if self._chrome is None or not self._chrome.chrome.connected:
            return None
        try:
            tab, reused = self._chrome.chrome.open(url, reuse=reuse)
        except ActionError as error:
            _log.info("extension couldn't open %s (%s); launching Chrome with it", url, error)
            return None
        host = _host(url)
        return Outcome(f"Switched to {host}" if reused else f"Opened {host}", "tab-reused" if reused else "tab")

    def _nova_op(self, catalog: Catalog, op: object, topic: object) -> Outcome:
        if op == "help":  # resolve() shows the card; this is a topic picked from it
            outcome = self._help(topic or "system")
            if isinstance(outcome, Outcome):
                return outcome
        if op == "undo":
            return self._undo(catalog)
        raise ActionError("Nothing to repeat yet.")  # "again" is the executor's (it remembers the last plan)

    def _undo(self, catalog: Catalog) -> Outcome:
        """Ctrl+Z in the window the last typing / click / key happened in (brought back first), else the front one.
        After a rewrite the field is read back: if his text isn't there again, it goes on the clipboard."""
        win = native.describe(self._edited) if native.is_window(self._edited) else None
        if win is None:
            win = self._front()
        method = native.activate(win.hwnd) if native.root(native.foreground()) != win.hwnd else "front"
        keyboard.press("ctrl+z", win)
        app = catalog.app_for(win.exe, win.aumids)
        where = short_name(app.name) if app else "that window"
        last, self._rewritten = self._rewritten, None
        if last is None or last.hwnd != win.hwnd:
            return Outcome(f"Undid the last change in {where}", method, win)
        outcome = self._undo_check(last)
        _log.info("rewrite undo: %s", outcome)
        if outcome == "not_back":
            keyboard.copy_text(last.original)
            return Outcome("Couldn't undo here — the original is on your clipboard", method, win)
        return Outcome(f"Undid the rewrite in {where}", method, win)

    def _undo_check(self, last: _Rewritten) -> str:
        """Read the field after Ctrl+Z until his text is back (the app may take a moment): back / not_back / unknown."""
        deadline = time.perf_counter() + 0.6
        outcome = "unknown"
        while time.perf_counter() < deadline:
            time.sleep(0.1)
            if last.chrome and self._chrome_front():
                after = self._chrome.chrome.caret(0, whole=UNDO_READ).get("whole")
            else:
                after = self._focus.document_text(UNDO_READ)
            outcome = rewrite_.undo_outcome(last.original, last.rewritten, after if isinstance(after, str) else None)
            if outcome == "back":
                break
        return outcome

    def _nav(self, catalog: Catalog, op: str) -> Outcome:
        """Back / forward / up in File Explorer when it's in front; back / forward / reload in the browser otherwise."""
        front = native.describe(native.foreground())
        if front is not None and front.cls == _EXPLORER and op != "reload":
            keyboard.press(_NAV_KEYS[op], front)
            return Outcome(_NAV_TEXT[op], "keys", front)
        if op == "up":
            raise ActionError("“Up a folder” works in File Explorer.")
        return self._browser_keys(catalog, _NAV_KEYS[op], _NAV_TEXT[op], op != "reload")

    def _autoscroll(self, op: str, direction: str, speed: str) -> Outcome:
        match op:
            case "start":
                return self.scroller.steady(self._front(), direction, speed)
            case "faster" | "slower":
                return self.scroller.change_speed(op == "faster")
            case "stop":
                return Outcome("Stopped" if self.scroller.stop() else "I wasn't scrolling", "steady")
        raise ActionError(f"I can't {op} scrolling.")

    # --- helpers ---------------------------------------------------------------------------------------------

    @staticmethod
    def _app(catalog: Catalog, name: str) -> App:
        app = catalog.app(name)
        if app is None:
            raise ActionError(f"{name} isn't installed (or the app list is still loading).")
        return app

    @staticmethod
    def _front() -> Win:
        win = native.describe(native.foreground())
        if win is None or win.cls in _NOT_WINDOWS:
            raise ActionError("No window is in front.")
        return win

    def _app_window(self, catalog: Catalog, name: str, wait: float) -> tuple[Win, str]:
        app = self._app(catalog, name)
        wins = apps.windows_of(catalog, app)
        if wins:
            return wins[0], short_name(app.name)
        apps.launch(app)
        win = native.wait_for(lambda: self.stop.is_set() or next(iter(apps.windows_of(catalog, app)), None), wait,
                              interval=0.05)
        if not isinstance(win, Win):
            raise ActionError(f"{short_name(app.name)} didn't open in time.")
        return win, short_name(app.name)

    def _window(self, catalog: Catalog, op: str, target: str, monitor: str | None, *, tab: bool = False) -> Outcome:
        if target == "active":
            win = self._front()
            if op == "close" and tab and (apps.is_browser(catalog, win) or self.pointer.has_tabs(win)):
                return self._own_tab(win, "close")  # "close this" in a tabbed app is its tab

            app = catalog.app_for(win.exe, win.aumids)
            name = short_name(app.name) if app else "the window"
        else:
            win, name = self._app_window(catalog, target, LAYOUT_WAIT_S)
        if op == "close":
            return apps.close_windows([win], name)
        detail = windows.window_op(win, op, name, monitor)
        method = ""
        if op not in ("minimize", "fullscreen"):
            try:
                method = native.activate(win.hwnd)
            except ActionError:
                method = "refused"
        return Outcome(detail, method, win)

    def _layout(self, catalog: Catalog, slots) -> Outcome:
        placed = []
        for slot in slots:
            if slot["app"] == "active":
                win = self._front()
                app = catalog.app_for(win.exe, win.aumids)
                placed.append((win, slot["area"], short_name(app.name) if app else "this window"))
            else:
                win, name = self._app_window(catalog, slot["app"], LAYOUT_WAIT_S)
                placed.append((win, slot["area"], name))
        handle = native.cursor_monitor() or native.monitor_of(placed[0][0].hwnd)  # where he's looking
        monitor = next((m for m in native.monitors() if m.handle == handle), None)
        if monitor is None:
            raise ActionError("Couldn't find the monitor to arrange on.")
        return Outcome(windows.arrange(placed, monitor))

    def _tab_keys(self, catalog: Catalog, op: str) -> Outcome:
        """Tab keys go to the app in front when it shows tabs of its own ("close the tab" in Notepad is Notepad's
        tab), else to the browser."""
        try:
            front = self._front()
        except ActionError:
            front = None
        if front is not None and not apps.is_browser(catalog, front) and self.pointer.has_tabs(front):
            return self._own_tab(front, op)
        return self._browser_keys(catalog, _TAB_KEYS[op], _TAB_TEXT[op], op != "close")

    @staticmethod
    def _own_tab(win: Win, op: str) -> Outcome:
        keys = _TERMINAL_TAB_KEYS if win.exe_name.lower() == "windowsterminal.exe" else _TAB_KEYS
        keyboard.press(keys[op], win)
        return Outcome(_TAB_TEXT[op], "front", win)

    def _browser_keys(self, catalog: Catalog, keys: str, text: str, check_title: bool) -> Outcome:
        win, method = apps.browser_window(catalog)
        before = win.title
        keyboard.press(keys, win)
        if check_title and keys in ("alt+left", "alt+right"):
            if not native.wait_for(lambda: native.window_title(win.hwnd) != before, 1.0, interval=0.02):
                where = "back" if keys == "alt+left" else "forward"
                return Outcome(f"Nothing to go {where} to in this tab", method, win)
        return Outcome(text, method, win)


def _host(url: str) -> str:
    host = urlsplit(url).hostname or url
    return host.removeprefix("www.")


def _cut(text: str, limit: int = 28) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _crlf(text: str) -> str:
    """Windows line breaks for a paste (a lone \\n is dropped by some Win32 edits)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
