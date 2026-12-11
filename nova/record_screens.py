"""`nova record-screens` (fix F6): his own screens, for `nova bench-vision` to score local vision on.

The console names a target ("Spotify: click the shuffle button"); he gets there with plain clicks (tabs, popups, the
Start menu: never an answer), then Ctrl+clicks it in the real app, once. The Ctrl+click is the ground truth: where he clicked, and the UIA element under it (its box, role, whether it has a name). The
picture is the front window as Nova would grab it, from just *before* the click, while the mouse was at least
``AWAY_PX`` away (no hover highlight or tooltip giving the answer away). A click in his own console skips a target.

Targets come from ``config/screen_targets.yaml``. Each is saved as ``fixtures/screens/NN-words.png`` (full size)
with ``manifest.json`` next to it: geometry and flags only, no window titles or element names. The folder is
git-ignored and never committed: the pictures are his screens.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections import deque
from collections.abc import Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import yaml

from . import paths
from .actions import native, screen, uia, uitree
from .actions.native import ActionError
from .actions.screen import Shot
from .brain import eyes

TARGETS = paths.CONFIG / "screen_targets.yaml"
SCREENS = paths.ROOT / "fixtures" / "screens"
MANIFEST = "manifest.json"
NEXT_STEP = "uv run nova bench-vision"
AWAY_PX = 64  # logical px between the mouse and his click in the picture kept
GRAB_S = 0.25  # one picture of the front window this often
POLL_S = 0.01  # the mouse button, this often
MAX_AGE_S = 3.0  # the picture kept is at most this old at the click
FRAMES = 14  # pictures held (~3.5 s)
TRIES = 3  # Ctrl+clicks on one target before it is skipped
SETTLE_S = 0.5  # after a plain click (a tab switch, a popup closed), no picture until the window has settled
_VK_LBUTTON = 0x01
_VK_CONTROL = 0x11


@dataclass(frozen=True)
class Target:
    id: int
    app: str
    say: str
    note: str = ""

    @property
    def slug(self) -> str:
        return slug(self.id, self.say)


@dataclass(frozen=True)
class Frame:
    at: float  # the clock when grabbed
    hwnd: int
    area: native.Rect  # the window's frame clipped to its screen: what was grabbed
    cursor: tuple[int, int]
    shot: Shot


class World(Protocol):
    """The Windows side of recording (a fake in tests)."""

    home: int  # his console: a click there skips

    def now(self) -> float: ...
    def wait(self, seconds: float) -> None: ...
    def cursor(self) -> tuple[int, int]: ...
    def pressed(self) -> bool: ...
    def armed(self) -> bool: ...  # Ctrl is held: this click is the answer
    def window_at(self, point: tuple[int, int]) -> int: ...
    def front(self) -> int: ...
    def area(self, hwnd: int) -> native.Rect: ...
    def scale(self, hwnd: int) -> float: ...
    def exe(self, hwnd: int) -> str: ...
    def grab(self, area: native.Rect) -> Shot: ...
    def element_at(self, point: tuple[int, int]) -> uitree.Element | None: ...
    def say(self, text: str) -> None: ...


def slug(number: int, words: str) -> str:
    return f"{number:02d}-" + "-".join(re.findall(r"[a-z0-9]+", words.lower()))


def load_targets(path: Path = TARGETS) -> list[Target]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [Target(i, str(row["app"]), str(row["say"]), str(row.get("note", ""))) for i, row in enumerate(rows, 1)]


def chosen(targets: Sequence[Target], *, start: int = 1, ids: Sequence[int] = ()) -> list[Target]:
    """The targets to record: ``ids`` when given (redo just those), else from ``start`` on."""
    if ids:
        return [t for t in targets if t.id in set(ids)]
    return [t for t in targets if t.id >= start]


def pick(frames: Sequence[Frame], hwnd: int, area: native.Rect, click: tuple[int, int], scale: float, *,
         now: float, away: int = AWAY_PX, max_age: float = MAX_AGE_S) -> Frame | None:
    """The latest picture of the clicked window, unmoved, recent, with the mouse ``away`` logical px off the click."""
    for frame in reversed(frames):
        if (frame.hwnd == hwnd and frame.area == area and now - frame.at <= max_age
                and math.dist(frame.cursor, click) >= away * scale):
            return frame
    return None


def entry(target: Target, frame: Frame, click: tuple[int, int], element: uitree.Element | None, scale: float,
          exe: str, *, now: float) -> dict[str, Any]:
    """One manifest line: geometry and flags. Never the window title or the element's name (they can hold mail
    subjects, file names)."""
    found = None
    if element is not None:
        found = {"role": element.role, "clickable": element.clickable, "named": bool(element.name.strip()),
                 "rect": list(element.rect)}
    return {"id": target.id, "file": f"{target.slug}.png", "app": target.app, "say": target.say, "exe": exe,
            "frame": list(frame.area), "click": list(click), "scale": scale, "age_ms": round((now - frame.at) * 1000),
            "element": found}


def merge(manifest: Sequence[dict[str, Any]], new: dict[str, Any]) -> list[dict[str, Any]]:
    """The manifest with ``new`` in place of the same target's old line, in target order."""
    return sorted([*(e for e in manifest if e["id"] != new["id"]), new], key=lambda e: e["id"])


def rgb(shot: Shot) -> np.ndarray:
    return eyes.rgb_of(shot.bgra, shot.width, shot.height)


def load_manifest(folder: Path) -> list[dict[str, Any]]:
    path = folder / MANIFEST
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _next_click(world: World, frames: deque[Frame]) -> tuple[int, int]:
    """Grab the front window every ``GRAB_S`` until a Ctrl+click (the answer) or a click in his console (skip);
    where it went down. A plain click elsewhere is him getting there: the pictures so far go, and none is taken
    until ``SETTLE_S`` after it."""
    last, was_down, front, quiet_until = -math.inf, world.pressed(), 0, -math.inf
    while True:
        now = world.now()
        if now - last >= GRAB_S and now >= quiet_until:
            last = now
            hwnd = world.front()
            if hwnd and hwnd != world.home:
                area = world.area(hwnd)
                if hwnd != front:  # Chromium builds its accessibility tree once asked: ask before the click
                    world.element_at(((area[0] + area[2]) // 2, (area[1] + area[3]) // 2))
                    front = hwnd
                try:
                    frames.append(Frame(now, hwnd, area, world.cursor(), world.grab(area)))
                except ActionError:
                    pass
        down = world.pressed()
        if down and not was_down:
            point = world.cursor()
            if world.armed() or world.window_at(point) == world.home:
                return point
            frames.clear()
            quiet_until = world.now() + SETTLE_S
        was_down = down
        world.wait(POLL_S)


def _released(world: World) -> None:
    while world.pressed():
        world.wait(POLL_S)


def record(targets: Sequence[Target], folder: Path, world: World, *, tries: int = TRIES) -> int:
    """One click per target; each kept one is saved at once (stop any time, run again with ``--start``)."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(folder)
    kept = 0
    frames: deque[Frame] = deque(maxlen=FRAMES)
    for target in targets:
        note = f"  ({target.note})" if target.note else ""
        world.say(f"[{target.id}] {target.app}: click {target.say}{note}")
        for _ in range(tries):
            click = _next_click(world, frames)
            hwnd = world.window_at(click)
            if hwnd == world.home:
                world.say("  skipped")
                _released(world)
                break
            element = world.element_at(click)
            now, exe, scale = world.now(), world.exe(hwnd), world.scale(hwnd)
            frame = pick(frames, hwnd, world.area(hwnd), click, scale, now=now)
            _released(world)
            if exe.lower().startswith("fusion"):
                world.say("  Not Fusion: click it in the app named.")
                continue
            if frame is None:
                world.say("  No picture of it with the mouse away. Move the mouse off it, wait a second, click again.")
                continue
            line = entry(target, frame, click, element, scale, exe, now=now)
            (folder / line["file"]).write_bytes(eyes.png(rgb(frame.shot)))
            manifest = merge(manifest, line)
            (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
            kept += 1
            world.say(f"  saved: {_landed(element)} in {exe}  (wrong? run again with --ids {target.id})")
            break
        else:
            world.say("  skipped")
        frames.clear()
    return kept


def _landed(element: uitree.Element | None) -> str:
    """What a click hit, for his console: the role and whether it has a name, never the name."""
    if element is None:
        return "nothing UIA knows"
    return f"{element.role or 'control'} ({'named' if element.name.strip() else 'no name'})"


class _Desk:
    """The real ``World``: his mouse, his windows, mss pictures, UIA at a point."""

    def __init__(self) -> None:
        self._focus = uia.FocusReader()
        self.home = native.root(native.foreground())

    def now(self) -> float:
        return time.perf_counter()

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def cursor(self) -> tuple[int, int]:
        return native.cursor()

    def pressed(self) -> bool:
        return bool(native.user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)

    def armed(self) -> bool:
        return bool(native.user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000)

    def window_at(self, point: tuple[int, int]) -> int:
        with native.dpi_aware():
            under = native.user32.WindowFromPoint(wintypes.POINT(*point))
        return native.root(int(under)) if under else 0

    def front(self) -> int:
        hwnd = native.foreground()
        return 0 if not hwnd or native.user32.IsIconic(hwnd) else hwnd

    def _monitor(self, hwnd: int) -> native.Monitor:
        found = native.monitors()
        handle = native.monitor_of(hwnd)
        return next((m for m in found if m.handle == handle), next(m for m in found if m.primary))

    def area(self, hwnd: int) -> native.Rect:
        from .actions.pointing import clip  # here: pointing pulls in the overlay

        return clip(native.frame_rect(hwnd), self._monitor(hwnd).rect)

    def scale(self, hwnd: int) -> float:
        return self._monitor(hwnd).dpi / 96

    def exe(self, hwnd: int) -> str:
        win = native.describe(hwnd)
        return win.exe_name if win else ""

    def grab(self, area: native.Rect) -> Shot:
        return screen.grab(area)

    def element_at(self, point: tuple[int, int]) -> uitree.Element | None:
        return self._focus.element_at(*point, timeout=0.6)

    def say(self, text: str) -> None:
        print(text, flush=True)


def main(*, start: int = 1, list_only: bool = False, ids: Sequence[int] = ()) -> int:
    try:
        targets = chosen(load_targets(), start=start, ids=ids)
    except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
        print(f"Can't read {TARGETS.name}: {error}")
        return 1
    if list_only:
        for target in targets:
            print(f"{target.id:2d}  {target.app}: {target.say}" + (f"  ({target.note})" if target.note else ""))
        return 0
    print(f"{len(targets)} things to click, about {len(targets) * 10 / 60:.0f} minutes. For each: get there with plain "
          "clicks (switch tabs, close popups, open the app: none of them counts), rest the mouse off the target for a "
          "second, then hold Ctrl and click it once.\nClick this window to skip one; Ctrl+C here to stop (what you "
          "kept is saved; --start N carries on, --ids N N redoes some).\n", flush=True)
    try:
        kept = record(targets, SCREENS, _Desk())
    except KeyboardInterrupt:
        print("\nStopped. What you kept is saved.")
        return 1
    print(f"\nKept {kept}. Next: {NEXT_STEP}")
    return 0
