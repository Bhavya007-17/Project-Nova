"""nova record-screens (fix F6): the targets, which frame goes with a click, the manifest; the recorder with fakes."""

import json

import numpy as np
import pytest

from nova import record_screens as rec
from nova.actions import uitree
from nova.actions.screen import Shot

AREA = (0, 0, 400, 300)


def _frame(at, cursor, hwnd=7, area=AREA):
    width, height = area[2] - area[0], area[3] - area[1]
    return rec.Frame(at, hwnd, area, cursor, Shot(area[0], area[1], width, height, bytes(width * height * 4)))


def _element(role_type=50000, rect=(10, 10, 40, 40), name="Shuffle", patterns=frozenset({"invoke"}), secret=False):
    return uitree.Element(-1, name, role_type, rect, patterns, secret=secret)


def test_targets_file_is_about_forty_and_never_fusion():
    targets = rec.load_targets()
    assert 35 <= len(targets) <= 45
    assert [t.id for t in targets] == list(range(1, len(targets) + 1))
    assert all(t.app and t.say for t in targets)
    assert not any("fusion" in (t.app + t.say).lower() for t in targets)
    assert len({t.slug for t in targets}) == len(targets)


def test_slug():
    assert rec.slug(3, "the Google apps grid!") == "03-the-google-apps-grid"


def test_pick_takes_the_latest_frame_with_the_cursor_away():
    frames = [_frame(1.0, (300, 200)), _frame(1.25, (200, 150)), _frame(1.5, (30, 30))]
    chosen = rec.pick(frames, 7, AREA, (25, 25), 1.0, now=1.6)
    assert chosen is frames[1]


def test_pick_scales_the_distance_with_the_screen():
    frames = [_frame(1.0, (25 + 100, 25))]
    assert rec.pick(frames, 7, AREA, (25, 25), 1.0, now=1.1) is frames[0]
    assert rec.pick(frames, 7, AREA, (25, 25), 2.0, now=1.1) is None  # 100 px is only 50 logical px at 200 %


@pytest.mark.parametrize("frame", [
    _frame(1.0, (300, 200), hwnd=8),  # another window
    _frame(1.0, (300, 200), area=(0, 0, 400, 299)),  # the window moved or resized since
    _frame(-5.0, (300, 200)),  # too old
])
def test_pick_refuses_frames_that_dont_match_the_click(frame):
    assert rec.pick([frame], 7, AREA, (25, 25), 1.0, now=1.1) is None


def test_entry_keeps_geometry_and_flags_but_no_names():
    target = rec.Target(4, "Spotify", "the shuffle button")
    frame = _frame(1.0, (300, 200))
    entry = rec.entry(target, frame, (25, 25), _element(), 1.5, "Spotify.exe", now=1.3)
    assert entry == {
        "id": 4, "file": "04-the-shuffle-button.png", "app": "Spotify", "say": "the shuffle button",
        "exe": "Spotify.exe", "frame": [0, 0, 400, 300], "click": [25, 25], "scale": 1.5, "age_ms": 300,
        "element": {"role": "button", "clickable": True, "named": True, "rect": [10, 10, 40, 40]},
    }
    assert "Shuffle" not in json.dumps(entry)


def test_entry_without_an_element():
    entry = rec.entry(rec.Target(1, "Paint", "the pencil"), _frame(1.0, (0, 0)), (5, 5), None, 1.0, "mspaint.exe",
                      now=1.0)
    assert entry["element"] is None


def test_merge_replaces_the_same_target_and_keeps_order():
    old = [{"id": 1, "x": "a"}, {"id": 3, "x": "c"}]
    assert rec.merge(old, {"id": 2, "x": "b"}) == [{"id": 1, "x": "a"}, {"id": 2, "x": "b"}, {"id": 3, "x": "c"}]
    assert rec.merge(old, {"id": 3, "x": "C"}) == [{"id": 1, "x": "a"}, {"id": 3, "x": "C"}]
    assert old == [{"id": 1, "x": "a"}, {"id": 3, "x": "c"}]


def test_nearest_clickable_climbs_from_an_icon_to_its_button():
    icon = _element(role_type=50006, patterns=frozenset())
    button = _element()
    assert uitree.nearest_clickable([icon, button]) is button
    assert uitree.nearest_clickable([icon]) is icon
    assert uitree.nearest_clickable([]) is None


def test_a_password_field_under_the_point_marks_the_clickable_parent_secret():
    field = uitree.Element(-1, "", 50020, (10, 10, 20, 20), frozenset(), secret=True)  # a part of it, not clickable
    group = uitree.Element(-1, "Sign in", 50000, (0, 0, 100, 40), frozenset({"invoke"}))
    assert uitree.nearest_clickable([field, group]).secret is True
    assert uitree.nearest_clickable([group, field]).secret is False  # a password field above the click isn't hit


class _World:
    """The recorder's Windows side, scripted: a press at a given tick, the window it lands in."""

    def __init__(self, presses, home=1, hwnd=7, plain=()):
        self.ticks = 0
        self.presses = dict(presses)  # tick -> (x, y)
        self.plain = set(plain)  # ticks whose click has no Ctrl: getting there, never an answer
        self.grabbed_at = []
        self.home, self.hwnd = home, hwnd
        self.cursor_at = (300, 200)
        self.down = False
        self.lines = []

    def now(self):
        return self.ticks * 0.05

    def wait(self, _s):
        self.ticks += 1

    def cursor(self):
        return self.presses.get(self.ticks, self.cursor_at)

    def pressed(self):
        down = self.ticks in self.presses
        return down

    def armed(self):
        return self.ticks not in self.plain

    def window_at(self, point):
        return self.home if point == (0, 0) else self.hwnd

    def front(self):
        return self.hwnd

    def area(self, hwnd):
        return AREA

    def scale(self, hwnd):
        return 1.0

    def exe(self, hwnd):
        return "Spotify.exe"

    def grab(self, area):
        self.grabbed_at.append(self.now())
        return Shot(0, 0, 400, 300, bytes(400 * 300 * 4))

    def element_at(self, point):
        return _element()

    def say(self, text):
        self.lines.append(text)


def test_record_saves_one_png_and_a_manifest_line_per_click(tmp_path):
    world = _World({20: (25, 25), 60: (0, 0), 100: (30, 30)})
    targets = [rec.Target(1, "Spotify", "the shuffle button"), rec.Target(2, "Spotify", "the bell"),
               rec.Target(3, "Spotify", "the queue button")]
    rec.record(targets, tmp_path, world)
    manifest = json.loads((tmp_path / rec.MANIFEST).read_text(encoding="utf-8"))
    assert [e["id"] for e in manifest] == [1, 3]  # the click in his own window skipped target 2
    assert sorted(p.name for p in tmp_path.glob("*.png")) == ["01-the-shuffle-button.png", "03-the-queue-button.png"]
    assert (tmp_path / "01-the-shuffle-button.png").read_bytes()[:4] == b"\x89PNG"


def test_record_asks_again_when_no_frame_has_the_cursor_away(tmp_path):
    world = _World({1: (25, 25), 40: (25, 25)})
    world.cursor_at = (26, 26)  # he hovered on it the whole time
    rec.record([rec.Target(1, "Spotify", "the shuffle button")], tmp_path, world, tries=2)
    assert not (tmp_path / rec.MANIFEST).exists()
    assert any("again" in line for line in world.lines)


def test_png_of_a_shot_is_rgb():
    shot = Shot(0, 0, 2, 1, bytes([1, 2, 3, 255, 4, 5, 6, 255]))
    assert np.array_equal(rec.rgb(shot), np.array([[[3, 2, 1], [6, 5, 4]]], dtype=np.uint8))


def test_plain_clicks_get_there_and_only_a_ctrl_click_is_the_answer(tmp_path):
    # a tab switch at tick 20 and a popup closed at tick 30 (plain), then Ctrl+click on the target at tick 80
    world = _World({20: (25, 25), 30: (40, 40), 80: (30, 30)}, plain={20, 30})
    rec.record([rec.Target(1, "Spotify", "the shuffle button")], tmp_path, world, tries=1)
    manifest = json.loads((tmp_path / rec.MANIFEST).read_text(encoding="utf-8"))
    assert [e["click"] for e in manifest] == [[30, 30]]  # no try used up by the plain clicks
    # the picture is from after the last plain click had settled, never from before it
    assert manifest[0]["age_ms"] <= round((80 - 30) * 50 - rec.SETTLE_S * 1000)
    assert not any(30 * 0.05 < t < 30 * 0.05 + rec.SETTLE_S for t in world.grabbed_at)  # (one at the click is dropped)


def test_a_saved_click_says_what_it_landed_on_but_not_its_name(tmp_path):
    world = _World({20: (25, 25)})
    rec.record([rec.Target(1, "Spotify", "the shuffle button")], tmp_path, world)
    saved = next(line for line in world.lines if "saved" in line)
    assert "button" in saved and "Spotify.exe" in saved and "Shuffle" not in saved


def test_chosen_targets_by_start_or_by_ids():
    targets = [rec.Target(i, "Spotify", f"thing {i}") for i in range(1, 6)]
    assert [t.id for t in rec.chosen(targets, start=3)] == [3, 4, 5]
    assert [t.id for t in rec.chosen(targets, ids=(4, 2, 9))] == [2, 4]
