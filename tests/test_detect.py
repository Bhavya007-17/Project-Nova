"""The ducker (his choice after the F4 demo, where a video drowned his "stop the video"): other apps go down while a
talk session listens and come back after; what it turned down is kept in a file, so a crash is put right at next start."""

import json

import pytest

from nova.detect import Ducker


class FakeSession:
    def __init__(self, identifier, pid, level, active=True):
        self.identifier, self.pid, self.volume, self.active = identifier, pid, level, active

    def level(self):
        return self.volume

    def set(self, level):
        self.volume = round(level, 4)  # Windows keeps a float32


def test_other_apps_go_down_to_a_fifth_and_come_back(tmp_path):
    video = FakeSession("chrome", 11, 0.8)
    paused = FakeSession("player", 12, 0.5, active=False)
    mine = FakeSession("nova", 99, 1.0)
    call = FakeSession("callapp", 13, 1.0)  # also recording (a call): never turned down
    muted = FakeSession("muted", 14, 0.0)
    d = Ducker(lambda: [video, paused, mine, call, muted], tmp_path / "ducked.json")
    assert d.turn_down(0.2, skip={99, 13}) == 1
    assert video.volume == pytest.approx(0.16)
    assert (paused.volume, mine.volume, call.volume, muted.volume) == (0.5, 1.0, 1.0, 0.0)
    assert d.turn_down(0.2, skip={99, 13}) == 0 and video.volume == pytest.approx(0.16)  # never lower than once
    assert d.turn_back() == 1 and video.volume == 0.8
    assert not (tmp_path / "ducked.json").exists()


def test_nothing_changes_at_full_volume_or_with_nothing_down(tmp_path):
    video = FakeSession("chrome", 11, 0.8)
    d = Ducker(lambda: [video], tmp_path / "ducked.json")
    assert d.turn_down(1.0, skip=()) == 0 and d.turn_back() == 0 and video.volume == 0.8


def test_a_level_he_changed_meanwhile_stays(tmp_path):
    video = FakeSession("chrome", 11, 0.8)
    d = Ducker(lambda: [video], tmp_path / "ducked.json")
    d.turn_down(0.2, skip=())
    video.volume = 0.5  # he moved it in the volume mixer
    assert d.turn_back() == 0 and video.volume == 0.5
    assert not (tmp_path / "ducked.json").exists()


def test_every_session_of_an_app_goes_down_and_back(tmp_path):
    tabs = [FakeSession("chrome", 11, 0.8), FakeSession("chrome", 11, 0.8)]
    d = Ducker(lambda: tabs, tmp_path / "ducked.json")
    assert d.turn_down(0.2, skip=()) == 2
    assert [t.volume for t in tabs] == [pytest.approx(0.16)] * 2
    d.turn_back()
    assert [t.volume for t in tabs] == [0.8, 0.8]


def test_a_crash_while_down_is_put_right_at_the_next_start(tmp_path):
    video = FakeSession("chrome", 11, 0.8)
    Ducker(lambda: [video], tmp_path / "ducked.json").turn_down(0.2, skip=())
    assert json.loads((tmp_path / "ducked.json").read_text(encoding="utf-8"))  # Nova killed here; Windows keeps 0.16
    assert Ducker(lambda: [video], tmp_path / "ducked.json").turn_back() == 1 and video.volume == 0.8


def test_an_app_closed_while_down_comes_back_when_it_is_seen_again(tmp_path):
    found = [FakeSession("chrome", 11, 0.8)]
    d = Ducker(lambda: found, tmp_path / "ducked.json")
    d.turn_down(0.2, skip=())
    found.clear()  # closed during the talk: Windows remembers 0.16 for its next launch
    assert d.turn_back() == 0
    found.append(FakeSession("chrome", 21, 0.16))
    assert d.turn_down(0.2, skip=()) == 0 and found[0].volume == 0.16  # already down: not lower
    assert d.turn_back() == 1 and found[0].volume == 0.8


def test_a_broken_file_is_ignored(tmp_path):
    (tmp_path / "ducked.json").write_text("{not json", encoding="utf-8")
    video = FakeSession("chrome", 11, 0.8)
    d = Ducker(lambda: [video], tmp_path / "ducked.json")
    assert d.turn_back() == 0 and d.turn_down(0.2, skip=()) == 1


class FlakySession(FakeSession):
    fail = False

    def set(self, level):
        if self.fail:
            raise OSError("the app's session went away")
        super().set(level)


def test_a_failure_halfway_down_still_keeps_what_went_down(tmp_path):
    video, gone = FakeSession("chrome", 11, 0.8), FlakySession("player", 12, 0.5)
    gone.fail = True
    file = tmp_path / "ducked.json"
    with pytest.raises(OSError):
        Ducker(lambda: [video, gone], file).turn_down(0.2, skip=())
    assert video.volume == pytest.approx(0.16) and list(json.loads(file.read_text())) == ["chrome"]


def test_a_failure_halfway_back_keeps_the_rest_for_next_time(tmp_path):
    video, player = FakeSession("chrome", 11, 0.8), FlakySession("player", 12, 0.5)
    file = tmp_path / "ducked.json"
    d = Ducker(lambda: [video, player], file)
    assert d.turn_down(0.2, skip=()) == 2
    player.fail = True
    with pytest.raises(OSError):
        d.turn_back()
    assert video.volume == 0.8 and list(json.loads(file.read_text())) == ["player"]
    player.fail = False
    assert Ducker(lambda: [video, player], file).turn_back() == 1 and player.volume == 0.5 and not file.exists()

