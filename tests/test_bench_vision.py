"""nova bench-vision (fix F6): the ground truth, the score, the table and the verdict, with a fake model."""

import json

import numpy as np
import pytest

from nova import bench_vision as bv
from nova.brain import eyes
from nova.brain.llm import Reply

FRAME = [0, 0, 1000, 500]


def _entry(i=1, app="Spotify", click=(100, 50), rect=(80, 40, 120, 60), clickable=True, named=False, scale=1.0):
    element = None if rect is None else {"role": "button", "clickable": clickable, "named": named, "rect": list(rect)}
    return {"id": i, "file": f"{i:02d}-x.png", "app": app, "say": "the thing", "exe": "x.exe", "frame": FRAME,
            "click": list(click), "scale": scale, "age_ms": 300, "element": element}


def test_truth_is_the_clicked_controls_box():
    assert bv.truth_box(_entry()) == (80, 40, 120, 60)


@pytest.mark.parametrize("entry", [
    _entry(rect=None),  # nothing under the click
    _entry(clickable=False),  # text or a pane: the 24 px rule
    _entry(rect=(300, 300, 400, 400)),  # a box the click isn't in
    _entry(rect=(0, 0, 1000, 300)),  # most of the window: no box at all
])
def test_truth_falls_back_to_the_click_itself(entry):
    assert bv.truth_box(entry) is None


@pytest.mark.parametrize("point, hit", [
    ((100, 100), True),  # units -> (100, 50): in the box
    ((119, 119), True),  # (119, 59): still in
    ((200, 100), False),
    (None, False),  # no answer is a miss
])
def test_score(point, hit):
    assert bv.score(_entry(), point) is hit


def test_score_without_a_box_uses_the_click_and_the_screens_scale():
    entry = _entry(rect=None, click=(100, 50), scale=2.0)
    assert bv.score(entry, (140, 100)) is True  # 40 px off: inside 48 px at 200 %
    assert bv.score(entry, (150, 100)) is False


def _result(i, side, hit, ms, app="Spotify", named=False, tokens=980):
    return bv.Result(i, app, named, side, hit, (1, 1) if hit else None, 60.0, ms - 60.0, tokens)


def test_summary_counts_hits_apps_no_name_and_time():
    results = [_result(1, 1280, True, 800), _result(2, 1280, False, 900, app="Paint"),
               _result(3, 1280, True, 1600, named=True), _result(4, 1280, True, 850, app="Paint")]
    (row,) = bv.summarize(results)
    assert (row.side, row.n, row.hits) == (1280, 4, 3) and row.pct == 75.0
    assert row.apps == {"Paint": (1, 2), "Spotify": (2, 2)}
    assert row.no_name == (2, 3)
    assert row.p50 == 875.0 and row.p95 >= 1500 and row.tokens == 980


def test_verdict_needs_85_percent_and_p95_inside_1500_ms():
    good = bv.Summary(1280, 40, 35, 87.5, {}, (30, 34), 900.0, 1400.0, 984)
    assert bv.passes(good)
    assert not bv.passes(bv.Summary(1280, 40, 33, 82.5, {}, (30, 34), 900.0, 1400.0, 984))
    assert not bv.passes(bv.Summary(1280, 40, 36, 90.0, {}, (30, 34), 900.0, 1600.0, 984))
    assert "PASS" in bv.table([good]) and "Spotify" not in bv.table([good])


def test_run_looks_at_every_picture_at_every_size(tmp_path):
    rgb = np.zeros((500, 1000, 3), dtype=np.uint8)
    entries = [_entry(1), _entry(2, rect=None, click=(500, 250))]
    for entry in entries:
        (tmp_path / entry["file"]).write_bytes(eyes.png(rgb))
    seen = []

    def look(words, picture):
        seen.append((words, eyes.unpng(picture).shape))
        return Reply('{"point_2d": [100, 100]}', 800.0, prompt_tokens=900)

    results = bv.run(entries, tmp_path, look, sides=(640, 1000))
    assert [(r.id, r.side, r.hit) for r in results] == [(1, 640, True), (2, 640, False), (1, 1000, True),
                                                       (2, 1000, False)]
    assert seen[0] == ("the thing", (320, 640, 3)) and seen[2][1] == (500, 1000, 3)
    assert all(r.request_ms == 800.0 and r.tokens == 900 for r in results)


def test_run_keeps_going_when_the_model_fails_once(tmp_path):
    from nova.brain.llm import LLMError

    entries = [_entry(1)]
    (tmp_path / entries[0]["file"]).write_bytes(eyes.png(np.zeros((10, 20, 3), dtype=np.uint8)))

    def look(words, picture):
        raise LLMError("The local model took too long.")

    (result,) = bv.run(entries, tmp_path, look, sides=(1280,))
    assert result.hit is False and result.point is None


def test_results_json_has_no_words_or_pictures():
    data = bv.results_json([_result(1, 1280, True, 800)])
    assert json.loads(data)[0]["id"] == 1 and "say" not in data
