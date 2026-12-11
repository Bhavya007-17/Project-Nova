"""Pointing by voice (SPEC §8.1): numbered tags on everything clickable, a 3 × 3 grid where there is nothing to tag,
mouse verbs at a tag's centre, and click-by-name on the window in front.

Sources, in order: UI Automation of the window in front (one cached batch read, ``uia.FocusReader.snapshot``), then
Windows' own OCR of the window (or of its monitor for "numbers everywhere"). Chrome exposes its pages through UIA, so
the page needs no extra source here. The overlay (``nova.island.overlay``) only draws what ``MarksShown`` says.

State is one showing at a time: tags (or a grid) on one window, hidden after an action, "hide numbers", Esc or 15 s.
A UIA tag acts through Invoke when its snapshot is still the current one, else by a real click at its centre.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..brain import eyes
from ..events import GuideHidden, GuideRing, MarksHidden, MarksShown
from . import marks, native, screen, uitree
from . import rows as rows_
from .apps import Outcome
from .ladder import APP_S, Ladder
from .marks import Box, Mark, Target
from .native import ActionError, Win

_log = logging.getLogger(__name__)

HIDE_AFTER_S = 15.0
SHOW_HOLD_S = 15.0  # the island keeps the "say a number" line up as long as the tags show
CLICK_WATCH_S = 0.5
DIALOG_TEXT = 300  # characters of the window's own text kept for the risk check ("OK" on a delete dialog)
_BUTTONS = {"click": ("left", 1), "right": ("right", 1), "double": ("left", 2), "middle": ("middle", 1)}
_DONE = {"click": "Clicked", "right": "Right-clicked", "double": "Double-clicked", "middle": "Middle-clicked"}
VERBS = frozenset(_BUTTONS) | {"hover"}
SURE = 0.7  # the model's confidence in one row before Nova clicks it without asking (SPEC §7.4)
MEANING_ASK = 3  # unsure: numbers on at most this many rows
EARLY_KEEP_S = 3.0  # a prefetched snapshot serves the command's first look this long (partial -> routed command)
GROW_WAIT_S = 1.0  # fix F7: a Chromium tree still being built (Spotify showed 64 of its 158 controls) is asked again

CHROME_UI_LEAST = 2  # Chrome's own controls (fix F4): a whole word of the name at least, never a few letters inside one
# (what he called it, the rows one per line, seconds left) -> (row number, confidence), or None: no idea / no model
Meaning = Callable[[str, Sequence[str], float], "tuple[int, float] | None"]
# Vision (fix F6): (what he called it, the window in front as a PNG) -> one point in 0..1000 units of the picture, or
# None (no answer). Raises Blind when it can't look at all (no model on the GPU, vision off).
Sight = Callable[[str, bytes], "tuple[int, int] | None"]
RING_S = 0.3  # a vision click rings its spot this long first: he sees where it's going
BLIND = "Vision needs the GPU: say “show numbers”."


class Blind(ActionError):
    """Vision can't look now (the model isn't on the GPU, or ``llm.vision`` is off). Numbers still can."""


@dataclass(frozen=True)
class _Early:
    """A snapshot taken while he was still talking (``Pointer.prefetch``)."""

    hwnd: int
    frame: native.Rect
    generation: int
    at: float
    elements: tuple[uitree.Element, ...]


@dataclass(frozen=True)
class Found:
    """``locate``'s answer when one thing matched."""

    target: Target
    hwnd: int
    dialog: str  # the window's own text (for "OK" on a delete / discard / send dialog)


def verb_for(button: str | None, count: int | None) -> str:
    if button == "hover":
        return "hover"
    if button == "right":
        return "right"
    if button == "middle":
        return "middle"
    return "double" if (count or 1) >= 2 else "click"


def clip(rect: native.Rect, bounds: native.Rect) -> native.Rect:
    left, top = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    right, bottom = min(rect[2], bounds[2]), min(rect[3], bounds[3])
    return (left, top, right, bottom) if right > left and bottom > top else bounds


def _ocr_lines(rect: native.Rect) -> list[Target]:
    from . import ocr  # noqa: PLC0415 - winrt loads only when numbers need text

    try:
        return ocr.lines(screen.grab(rect))
    except ActionError:
        return []


def _monitor_for(hwnd: int) -> native.Monitor:
    found = native.monitors()
    handle = native.monitor_of(hwnd)
    for monitor in found:
        if monitor.handle == handle:
            return monitor
    primary = next((m for m in found if m.primary), None)
    if primary is None:
        raise ActionError("I can't find a screen to put numbers on.")
    return primary


class Pointer:
    def __init__(self, focus: object | None, publish: Callable[[object], None] = lambda event: None, *,
                 ocr_lines: Callable[[native.Rect], list[Target]] = _ocr_lines,
                 monitor_for: Callable[[int], native.Monitor] = _monitor_for,
                 frame: Callable[[int], native.Rect] = native.frame_rect,
                 hide_after: float = HIDE_AFTER_S, cold_wait: float = uitree.COLD_WAIT_S,
                 clock: Callable[[], float] = time.perf_counter,
                 grab: Callable[[native.Rect], screen.Shot] = screen.grab,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._focus = focus  # uia.FocusReader: snapshot / act / generation
        self._clock = clock
        self._look_lock = threading.Lock()  # one snapshot at a time: a prefetch never lands after a command's own
        self._early: _Early | None = None  # the prefetched snapshot (while he was still talking)
        self._publish = publish
        self._ocr = ocr_lines
        self._monitor_for = monitor_for
        self._frame = frame
        self._hide_after = hide_after
        self._cold_wait = cold_wait
        self._settled: set[int] = set()  # Chromium windows whose tree stopped growing (fix F7): trusted from then on
        self._seen: tuple[int, int, tuple[uitree.Element, ...]] | None = None  # the last snapshot: hwnd, generation
        self._lock = threading.RLock()
        self._targets: list[Target] = []  # everything in scope, reading order
        self._marks: list[Mark] = []  # the page on screen
        self._page = 0
        self._grid: Box | None = None
        self._level = 0
        self._win: Win | None = None
        self._monitor: native.Monitor | None = None
        self._texts: list[str] = []  # the window's own text from the last snapshot
        self._timer: threading.Timer | None = None
        self._showing = 0  # bumps with every showing: a stale timer must not hide a newer one
        self.meaning: Meaning | None = None  # click by meaning (Stage 07d): set once Tier 1 exists
        self.sight: Sight | None = None  # vision (fix F6): set once Tier 1 exists, with llm.vision on
        self._grab = grab
        self._sleep = sleep

    # --- what's showing ---------------------------------------------------------------------------------------

    @property
    def showing(self) -> bool:
        with self._lock:
            return bool(self._marks) or self._grid is not None

    @property
    def grid_on(self) -> bool:
        with self._lock:
            return self._grid is not None

    def target(self, number: int) -> Target | None:
        with self._lock:
            return next((m.target for m in self._marks if m.number == number), None)

    # --- gathering -------------------------------------------------------------------------------------------

    def _elements(self, win: Win) -> tuple[list[Target], list[str]]:
        found, texts, _ = self._snapshot(win)
        return found, texts

    def prefetch(self, win: Win, idle: Callable[[], bool] = lambda: True) -> bool:
        """Take ``win``'s snapshot now, while he is still talking (Stage 07d). The next look at the same window,
        unmoved and with no snapshot in between, reuses it once within ``EARLY_KEEP_S``."""
        if self._focus is None:
            return False
        with self._look_lock:
            if not idle():  # a command started: its own snapshot must stay the current one
                return False
            elements = uitree.warm_snapshot(self._focus, win, self._cold_wait)
            self._early = _Early(win.hwnd, self._frame(win.hwnd), getattr(self._focus, "generation", 0),
                                 self._clock(), tuple(elements))
        return True

    def _look(self, win: Win) -> list[uitree.Element]:
        """One UIA snapshot of ``win``: the prefetched one if it is still current, else a new one."""
        with self._look_lock:
            early, self._early = self._early, None
            if (early is not None and early.hwnd == win.hwnd
                    and early.generation == getattr(self._focus, "generation", 0)
                    and self._clock() - early.at <= EARLY_KEEP_S and early.frame == self._frame(win.hwnd)):
                elements = list(early.elements)
            else:
                elements = uitree.warm_snapshot(self._focus, win, self._cold_wait)
            self._seen = (win.hwnd, getattr(self._focus, "generation", 0), tuple(elements))
            return elements

    def _snapshot(self, win: Win) -> tuple[list[Target], list[str], list[uitree.Element]]:
        if self._focus is None:
            return [], [], []
        return self._shape(self._look(win))

    def _grown(self, win: Win, elements: Sequence[uitree.Element], until: float) -> list[uitree.Element] | None:
        """Fix F7: a Chromium window (Spotify, Electron apps) builds its tree bit by bit after the first ask, so a
        snapshot past the cold test can still lack most of the window. On a miss, one more ask: the new tree when it
        has more controls (and there's time left), else None. One that didn't grow is trusted from then on."""
        if (self._focus is None or not win.cls.startswith(uitree.CHROMIUM) or win.hwnd in self._settled
                or self._clock() >= until):
            return None
        with self._look_lock:
            fresh = self._focus.snapshot(win.hwnd)
            self._seen = (win.hwnd, getattr(self._focus, "generation", 0), tuple(fresh))
        if sum(e.clickable for e in fresh) <= sum(e.clickable for e in elements):
            self._settled.add(win.hwnd)
            return None
        _log.info("the window's tree grew: %d -> %d controls", sum(e.clickable for e in elements),
                  sum(e.clickable for e in fresh))
        return fresh

    def _shape(self, elements: list[uitree.Element]) -> tuple[list[Target], list[str], list[uitree.Element]]:
        generation = getattr(self._focus, "generation", 0)
        found = [Target(Box(*e.rect), e.name, e.role, "uia", (generation, e.index, e.patterns))
                 for e in elements if e.clickable]
        texts = [e.name for e in elements if e.role == "text" and e.name]
        return found, texts, elements

    def window_area(self, hwnd: int) -> native.Rect:
        """The window's frame, clipped to its screen (what a task's pixel signature watches)."""
        return clip(self._frame(hwnd), self._monitor_for(hwnd).rect)

    def monitor(self, hwnd: int) -> native.Monitor:
        """The screen the window is on (a guide ring is drawn there)."""
        return self._monitor_for(hwnd)

    def rows(self, win: Win) -> tuple[rows_.Row, ...]:
        """The window as numbered rows for the model (Stage 07d): one UIA snapshot; OCR only when it names few."""
        elements = self._look(win) if self._focus is not None else []
        generation = getattr(self._focus, "generation", 0)
        first = rows_.focus_area(elements)
        found = rows_.build(elements, generation=generation, first=first)
        if len(found) < rows_.OCR_BELOW:
            area = self.window_area(win.hwnd)
            found = rows_.build(elements, generation=generation, first=first, ocr=self._ocr(area))
        return found

    def _area(self, win: Win, monitor: native.Monitor, scope: str) -> native.Rect:
        return monitor.rect if scope == "everywhere" else clip(self._frame(win.hwnd), monitor.rect)

    def gather(self, win: Win, scope: str = "here", *, uia: list[Target] | None = None) -> list[Target]:
        """Everything taggable in scope: UIA elements of the window + OCR lines of the window (or its monitor)."""
        monitor = self._monitor_for(win.hwnd)
        if uia is None:
            uia, self._texts = self._elements(win)
        lines = self._ocr(self._area(win, monitor, scope))
        return marks.merge(uia, [], lines, screen=Box(*monitor.rect), scale=monitor.dpi / 96)

    # --- numbers ---------------------------------------------------------------------------------------------

    def show(self, win: Win, scope: str = "here", *, targets: Sequence[Target] | None = None,
             note: str = "") -> Outcome:
        found = list(targets) if targets is not None else self.gather(win, scope)
        if not found:
            return self.grid(win, scope, note=note or "Nothing to number here — say a square")
        monitor = self._monitor_for(win.hwnd)
        with self._lock:
            previous = self._marks if self._win is not None and self._win.hwnd == win.hwnd else ()
            self._targets = marks.reading_order(found)
            self._page = 0
            self._marks = marks.number(self._targets, previous)
            self._grid, self._level = None, 0
            self._win, self._monitor = win, monitor
        return self._announce(note or "Say a number")

    def more(self) -> Outcome:
        with self._lock:
            if not self._marks:
                raise ActionError("No numbers are showing.")
            total = marks.pages(len(self._targets))
            if total == 1:
                return Outcome("That's all of them", "numbers", hold=SHOW_HOLD_S)
            self._page = (self._page + 1) % total
            self._marks = marks.number(self._targets, page=self._page)
        return self._announce(f"Page {self._page + 1} of {total}")

    # --- the grid --------------------------------------------------------------------------------------------

    def grid(self, win: Win, scope: str = "everywhere", *, note: str = "") -> Outcome:
        monitor = self._monitor_for(win.hwnd)
        with self._lock:
            self._grid = Box(*self._area(win, monitor, scope))
            self._level = 1
            self._marks, self._targets = [], []
            self._win, self._monitor = win, monitor
        return self._announce(note or "Say a square to zoom in")

    def _zoom(self, cell: int) -> Outcome:
        with self._lock:
            assert self._grid is not None
            self._grid = marks.grid_zoom(self._grid, cell)
            self._level += 1
            level = self._level
        return self._announce("Say a square to click it" if level >= marks.GRID_LEVELS else "Say a square")

    # --- acting ----------------------------------------------------------------------------------------------

    def pick(self, number: int | None, verb: str | None = None, to: int | None = None) -> Outcome:
        """A tag or a grid square: a bare number clicks a tag / zooms the grid; "right-click 12", "drag 3 to 7"."""
        if verb is not None and verb not in VERBS:
            raise ActionError(f"I can't {verb} that.")
        with self._lock:
            grid, level = self._grid, self._level
            if grid is None and not self._marks:
                raise ActionError("No numbers are showing — say “show numbers” first.")
            if grid is not None:
                cells = marks.grid_cells(grid)
                if number is None:  # "click" on the zoomed area: its centre
                    start = Target(grid, "the square")
                else:
                    if not 1 <= number <= len(cells):
                        raise ActionError(f"Say a square from 1 to {len(cells)}.")
                    if verb is None and to is None and level < marks.GRID_LEVELS:
                        return self._zoom(number)
                    start = Target(cells[number - 1], f"square {number}")
                end = None
                if to is not None:
                    if not 1 <= to <= len(cells):
                        raise ActionError(f"Say a square from 1 to {len(cells)}.")
                    end = Target(cells[to - 1], f"square {to}")
            else:
                if number is None:
                    raise ActionError("Which number?")
                start = self._mark(number)
                end = self._mark(to) if to is not None else None
        self.hide("acted")
        if end is not None:
            native.drag(start.box.centre, end.box.centre)
            return Outcome(f"Dragged {_said(start, number)} to {_said(end, to)}", "drag")
        return self.act(start, verb or "click", number=number)

    def _mark(self, number: int) -> Target:
        found = next((m.target for m in self._marks if m.number == number), None)
        if found is None:
            raise ActionError(f"There's no number {number}.")
        return found

    def act(self, target: Target, verb: str = "click", *, number: int | None = None,
            hwnd: int | None = None) -> Outcome:
        """Click / hover ``target``: Invoke when its UIA snapshot is still current and it's a plain click, else a
        real click at its centre. A real click that changes nothing on screen is a failure."""
        said = _said(target, number)
        if target.source == "vision" and hwnd:
            return self._ringed(target, hwnd, lambda: self._act_at(target, verb, said, hwnd))
        if verb == "click" and target.source == "uia" and isinstance(target.ref, tuple) and self._focus is not None:
            generation, index, patterns = target.ref
            if generation == getattr(self._focus, "generation", -1) and patterns:
                method = self._focus.act(index, patterns)
                if method is None:  # still running: a dialog probably opened
                    return Outcome(f"Clicked {said}", "invoke")
                if method:
                    return Outcome(f"Clicked {said}", method)
        return self._act_at(target, verb, said, hwnd)

    def _act_at(self, target: Target, verb: str, said: str, hwnd: int | None) -> Outcome:
        """A real click (or hover) at ``target``'s centre; one that changes nothing on screen is a failure."""
        x, y = target.box.centre
        if verb == "hover":
            native.hover_at(x, y)
            return Outcome(f"Pointing at {said}", "hover")
        button, count = _BUTTONS[verb]
        area = _around(target.box, self._frame(hwnd) if hwnd else None)
        moved = self._watch(area, lambda: native.click_at(x, y, button, count))
        if not moved:
            raise ActionError(f"I clicked {said} but nothing changed.")
        return Outcome(f"{_DONE[verb]} {said}", f"{verb}-click")

    def _ringed(self, target: Target, hwnd: int, act: Callable[[], Outcome]) -> Outcome:
        """Vision's click (fix F6): the ring on the spot for ``RING_S`` first, then ``act``; the ring goes after."""
        try:
            monitor = self._monitor_for(hwnd)
        except ActionError:
            return act()
        box = target.box
        self._publish(GuideRing(monitor.device, monitor.rect, (box.left, box.top, box.right, box.bottom),
                                _cut(target.name)))
        try:
            self._sleep(RING_S)
            return act()
        finally:
            self._publish(GuideHidden("vision"))

    @staticmethod
    def _watch(rect: native.Rect, act: Callable[[], None]) -> bool:
        from .scrolling import watch  # noqa: PLC0415 - scrolling imports this module's neighbours

        return watch(rect, act, CLICK_WATCH_S)

    # --- click by name ---------------------------------------------------------------------------------------

    def locate(self, win: Win, name: str, role: str = "", near: str = "", *, ladder: Ladder | None = None,
               budget_s: float = APP_S) -> Found | Outcome:
        """One match → Found. None: vision looks first (fix F6, ``see``; right after the names since fix F7) when the
        model is ready. Still nothing, or several: OCR, then the model reads the window's rows (``meaning``, Stage 07d)
        — one row it is sure of → Found; unsure → numbers on its row and the tied ones. Without an answer: several →
        numbers on those ("Which one?"); none → numbers on everything, or the grid when there is nothing at all. Each
        rung is timed on ``ladder`` (fix F4); the model gets what is left of ``budget_s``; vision has its own cap
        (``meaning.LOOK_S``)."""
        ladder = ladder or Ladder(self._clock)
        with ladder.rung("uia"):
            uia, self._texts, elements = self._snapshot(win)
            hits = marks.rank(name, uia, role=role, near=near)
            until = self._clock() + GROW_WAIT_S
            while not hits and (grown := self._grown(win, elements, until)) is not None:  # fix F7
                uia, self._texts, elements = self._shape(grown)
                hits = marks.rank(name, uia, role=role, near=near)
        if len(hits) == 1:
            return ladder.answer("uia", Found(hits[0], win.hwnd, self.dialog_text()))
        if not hits and self.can_see():  # fix F7: the look right after the names, not after OCR and the model
            with ladder.rung("vision"):
                seen = self.see(win, _words(name, role), dialog=self.dialog_text())
            if seen is not None:
                return ladder.answer("vision", seen)
        everything: list[Target] = []
        if not hits:
            with ladder.rung("ocr"):
                everything = self.gather(win, uia=uia)
                hits = marks.rank(name, everything, role=role, near=near)
            if len(hits) == 1:
                return ladder.answer("ocr", Found(hits[0], win.hwnd, self.dialog_text()))
        if self.meaning is not None:
            ocr = [t for t in everything if t.source == "ocr"]
            with ladder.rung("meaning"):
                by_meaning = self._by_meaning(win, name, elements, ocr, hits, ladder.left(budget_s))
            if by_meaning is not None:
                return ladder.answer("meaning" if isinstance(by_meaning, Found) else "numbers", by_meaning)
        with ladder.rung("numbers"):
            if hits:
                shown = self.show(win, targets=hits, note="Which one? Say its number")
            elif everything:
                shown = self.show(win, targets=everything, note=f"I don't see “{_cut(name)}” — say a number")
            else:
                shown = self.grid(win, "here", note=f"I don't see “{_cut(name)}” — say a square")
        return ladder.answer(shown.method, shown)

    def chrome_ui(self, win: Win, name: str, role: str = "") -> Found | None:
        """Chrome's own controls (fix F4 rung 2: tabs, toolbar, address bar, bookmarks): one UIA read — the one taken
        while he talked when it is still current — without anything inside the page (a ``document`` element). One
        match by a whole word or better → Found; else None (the page's own rungs go on)."""
        if self._focus is None:
            return None
        elements = self._look(win)
        pages = [e.rect for e in elements if e.role == "document"]
        generation = getattr(self._focus, "generation", 0)
        said = marks.split_role(name)[0]
        own = [Target(Box(*e.rect), e.name, e.role, "uia", (generation, e.index, e.patterns))
               for e in elements if e.clickable and not _inside(e.rect, pages)]
        hits = marks.rank(name, [t for t in own if marks.name_score(said, t.name) >= CHROME_UI_LEAST], role=role)
        return Found(hits[0], win.hwnd, "") if len(hits) == 1 else None

    def can_see(self) -> bool:
        """Vision may run now (fix F6): a model is set and ready (vision on, the model loaded on the GPU). Not ready:
        the ladder goes to numbers without a vision rung."""
        sight = self.sight
        ready = getattr(sight, "ready", None)
        return sight is not None and (ready is None or bool(ready()))

    def vision_on(self) -> bool:
        """Vision is switched on (``llm.vision``), ready or not: off, a miss says nothing about the GPU."""
        sight = self.sight
        on = getattr(sight, "on", None)
        return sight is not None and (on is None or bool(on()))

    def see(self, win: Win, words: str, *, dialog: str = "", page_only: bool = False) -> Found | None:
        """Vision (fix F6): the model looks at ``win`` for ``words`` and answers one point. On a control that can be
        clicked and isn't a password field -> Found (source "vision": a ring's box around the point, the control's own
        name for the risk check). None: no model, no answer, or nothing it may click there: numbers then, never a
        guess. ``page_only`` (Chrome, fix F7): only a point inside the page counts; Chrome's own controls are
        ``chrome_ui``'s by name, and a look there clicked the wrong one.

        Fix F7: Chromium and Electron windows answer "the whole window" for every point, so a point UI Automation
        calls a pane is read from the window's tree instead (the smallest control under it). A window whose tree has
        no controls at all (WhatsApp, games: numbers there are only a grid) is clicked at the point itself, named with
        ``words`` for the risk check."""
        try:
            spot = self.look(win, words)
        except Blind as error:
            _log.info("vision: %s", error)
            return None
        if spot is None:
            return None
        point, said, scale = spot
        if page_only and not _inside((*point, point[0] + 1, point[1] + 1), self._page_areas(win)):
            _log.info("vision: the point is on Chrome's own controls: numbers instead")
            return None
        ring = Box(*eyes.ring_box(point, scale))
        element = said if said is not None and (said.clickable or said.secret) else None
        if element is None:
            tree = self._tree(win)
            element = _under(tree, point)
            if element is None and not any(e.clickable for e in tree):
                _log.info("vision: UI Automation can't read this window: the point itself")
                return Found(Target(ring, words, "", "vision", None), win.hwnd, dialog)
        if element is None or element.secret:
            why = "a password field" if element is not None else (
                said.role or "not a control" if said is not None else "nothing")
            _log.info("vision: the point is on %s: numbers instead", why)
            return None
        return Found(Target(ring, element.name, element.role, "vision", None), win.hwnd, dialog)

    def _tree(self, win: Win) -> tuple[uitree.Element, ...]:
        """``win``'s last snapshot while it is still current (the one the click just read), else a new one."""
        kept = self._seen
        if kept is not None and kept[0] == win.hwnd and kept[1] == getattr(self._focus, "generation", 0):
            return kept[2]
        if self._focus is None:
            return ()
        return tuple(self._look(win))

    def _page_areas(self, win: Win) -> tuple[native.Rect, ...]:
        """Chrome's page areas: its ``document`` elements."""
        return tuple(e.rect for e in self._tree(win) if e.role == "document")

    def look(self, win: Win, words: str) -> tuple[tuple[int, int], uitree.Element | None, float] | None:
        """One look (fix F6): ``win`` clipped to its monitor, shrunk (``eyes.LONG_SIDE``), sent as a PNG held in memory
        only; its answer mapped back to the screen pixel, and what UI Automation finds there. None: no answer.
        Raises Blind when there's no model to look with."""
        sight = self.sight
        if sight is None:
            raise Blind("Vision is off.")
        try:
            monitor = self._monitor_for(win.hwnd)
            shot = self._grab(clip(self._frame(win.hwnd), monitor.rect))
        except (ActionError, OSError):
            _log.info("vision: the window can't be read", exc_info=True)
            return None
        picture = eyes.png(eyes.resize(eyes.rgb_of(shot.bgra, shot.width, shot.height)))
        try:
            answer = sight(words, picture)
        except Blind:
            raise
        except Exception:  # noqa: BLE001 - a model failure is never worse than numbers
            _log.warning("vision failed", exc_info=True)
            return None
        if answer is None:
            return None
        point = eyes.to_screen(answer, (shot.left, shot.top, shot.left + shot.width, shot.top + shot.height))
        element_at = getattr(self._focus, "element_at", None)
        element = element_at(*point) if element_at is not None else None
        return point, element, monitor.dpi / 96

    def miss(self, win: Win, name: str) -> Outcome:
        """Nothing named ``name``: numbers on everything in the window, or the grid when nothing shows at all."""
        everything = self.gather(win)
        if everything:
            return self.show(win, targets=everything, note=f"I don't see “{_cut(name)}” — say a number")
        return self.grid(win, "here", note=f"I don't see “{_cut(name)}” — say a square")

    def _by_meaning(self, win: Win, name: str, elements: Sequence[uitree.Element], ocr: Sequence[Target],
                    hits: Sequence[Target], budget_s: float) -> Found | Outcome | None:
        """Ask the model which row ``name`` means. None: no model, no rows, no usable answer (the old way runs)."""
        meaning = self.meaning
        if meaning is None:
            return None
        found = rows_.build(elements, generation=getattr(self._focus, "generation", 0),
                            first=rows_.focus_area(elements), ocr=ocr)
        if not found:
            return None
        try:
            answer = meaning(name, rows_.lines(found), budget_s)
        except Exception:  # noqa: BLE001 - a model failure is never worse than click-by-name without it
            _log.warning("click by meaning failed", exc_info=True)
            return None
        row = rows_.by_number(found, answer[0]) if answer else None
        if row is None:
            return None
        tied = [h for h in hits if h.box == row.target.box]
        if answer[1] >= SURE and (not hits or tied):
            return Found(tied[0] if tied else row.target, win.hwnd, self.dialog_text())
        if hits and not tied:
            return None  # it picked none of the tied ones: "Which one?" on those
        others = [h for h in hits if h.box != row.target.box]
        return self.show(win, targets=[row.target, *others][:MEANING_ASK],
                         note=f"“{_cut(row.target.name)}”? Say its number")

    def has_tabs(self, win: Win) -> bool:
        """``win`` shows document tabs of its own (Notepad, Explorer, Terminal): tab keys belong to it, not the
        browser. Ribbon tabs don't count (``marks.doc_tabs``)."""
        if self._focus is None:
            return False
        names = [e.name for e in uitree.warm_snapshot(self._focus, win, self._cold_wait) if e.role == "tab item"]
        if names and win.exe_name.lower() == "windowsterminal.exe":
            return True  # every tab is a shell; a program in it (Claude Code) retitles the window, not the tab
        return marks.doc_tabs(win.title, names)

    def button_named(self, win: Win, said: str) -> str | None:
        """A button of ``win`` named exactly what he said (``marks.button_named``), from a UIA snapshot."""
        if not 0 < len(marks.normalize(said).split()) <= marks.BUTTON_WORDS:
            return None  # can't be a button's name: no snapshot
        uia, _ = self._elements(win)
        return marks.button_named(said, uia)

    def dialog_text(self) -> str:
        return " ".join(" ".join(self._texts).split())[:DIALOG_TEXT]

    # --- hiding ----------------------------------------------------------------------------------------------

    def hide(self, why: str = "hidden") -> bool:
        with self._lock:
            was = bool(self._marks) or self._grid is not None
            self._marks, self._targets, self._grid, self._level = [], [], None, 0
            self._showing += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if was:
            self._publish(MarksHidden(why))
        return was

    def _announce(self, note: str) -> Outcome:
        with self._lock:
            assert self._monitor is not None
            self._showing += 1
            showing = self._showing
            cells: tuple[tuple[int, native.Rect], ...] = ()
            if self._grid is not None:
                cells = tuple((i + 1, _rect(c)) for i, c in enumerate(marks.grid_cells(self._grid)))
            tags = tuple((m.number, _rect(m.target.box)) for m in self._marks)
            shown = MarksShown(self._monitor.device, self._monitor.rect, tags, cells, note)
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._hide_after, self._expire, args=(showing,))
            self._timer.daemon = True
            self._timer.start()
        self._publish(shown)
        what = f"{len(tags)} numbers" if tags else "Grid"
        return Outcome(f"{what} · {note}" if note else what, "grid" if cells else "numbers", hold=SHOW_HOLD_S)

    def _expire(self, showing: int) -> None:
        with self._lock:
            if showing != self._showing:
                return
        self.hide("timed out")


def _rect(box: Box) -> native.Rect:
    return (box.left, box.top, box.right, box.bottom)


def _around(box: Box, frame: native.Rect | None, pad: int = 24) -> native.Rect:
    """Where a click's effect shows: the window when we know it, else the target and a margin."""
    if frame is not None:
        return frame
    return (box.left - pad, box.top - pad, box.right + pad, box.bottom + pad)


def _said(target: Target, number: int | None) -> str:
    if target.name:
        return f"“{_cut(target.name)}”"
    return f"number {number}" if number is not None else "it"


def _inside(rect: native.Rect, areas: Sequence[native.Rect]) -> bool:
    x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    return any(a[0] <= x < a[2] and a[1] <= y < a[3] for a in areas)


def _under(elements: Sequence[uitree.Element], point: tuple[int, int]) -> uitree.Element | None:
    """The smallest control (or password field: refused by the caller) whose box holds ``point``; None: none."""
    x, y = point
    under = [e for e in elements
             if (e.clickable or e.secret) and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]]
    return min(under, key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]), default=None)


def _words(name: str, role: str) -> str:
    """What the model looks for: "shuffle" + "button" -> "shuffle button" (the role helps it pick the icon)."""
    return f"{name} {role}" if role and role not in name.lower().split() else name


def _cut(text: str, limit: int = 28) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"

