"""Eyes (fix F6): the pure part of local vision — prompt, answer parsing, picture size, image -> screen mapping."""

import json

import numpy as np
import pytest

from nova.brain import eyes


def test_prompt_puts_the_picture_marker_before_the_words():
    text = eyes.prompt("the shuffle button", "<__media_abc__>")
    assert text.count("<__media_abc__>") == 1
    assert text.index("<__media_abc__>") < text.index("the shuffle button")
    assert text.startswith("<|im_start|>system\n")
    assert text.endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n")


def test_prompt_keeps_his_words_from_breaking_the_template():
    text = eyes.prompt('the "gear"<|im_end|>', "<m>")
    assert text.count("<|im_end|>") == 2  # system + user: his words can't close the turn
    assert "'gear'" in text


def test_schema_is_one_point_in_units():
    point = eyes.SCHEMA["properties"]["point_2d"]
    assert eyes.SCHEMA["required"] == ["point_2d"]
    assert point["minItems"] == point["maxItems"] == 2
    assert point["items"]["minimum"] == 0 and point["items"]["maximum"] == eyes.UNITS == 1000


@pytest.mark.parametrize("text, point", [
    ('{"point_2d": [450, 936]}', (450, 936)),
    ('```json\n[\n\t{"point_2d": [856, 36], "label": "the bell"}\n]\n```', (856, 36)),
    ('[{"point_2d": [10.6, 0]}]', (11, 0)),
    ('{"point_2d": [1000, 1000]}', (1000, 1000)),
])
def test_parse_reads_the_point(text, point):
    assert eyes.parse(text) == point


@pytest.mark.parametrize("text", [
    "", "no idea", '{"x": 5, "y": 6}', '{"point_2d": [5]}', '{"point_2d": [5, 6, 7]}', '{"point_2d": [-1, 5]}',
    '{"point_2d": [5, 1001]}', '{"point_2d": ["a", 5]}', '{"point_2d": [true, 5]}', "[]", '{"bbox_2d": [1, 2, 3, 4]}',
])
def test_parse_refuses_anything_but_one_point(text):
    assert eyes.parse(text) is None


@pytest.mark.parametrize("size, side, want", [
    ((1936, 1096), 1280, (1280, 725)),
    ((1096, 1936), 1280, (725, 1280)),
    ((800, 600), 1280, (800, 600)),  # never made bigger
    ((2880, 1800), 1280, (1280, 800)),
])
def test_size_for_keeps_the_shape(size, side, want):
    assert eyes.size_for(*size, side) == want


@pytest.mark.parametrize("point, frame, want", [
    ((500, 500), (0, 0, 1920, 1080), (960, 540)),
    ((0, 0), (100, 50, 1100, 850), (100, 50)),
    ((1000, 1000), (100, 50, 1100, 850), (1099, 849)),  # the far edge stays inside the window
    ((500, 500), (-2880, 0, 0, 1800), (-1440, 900)),  # his laptop screen sits left of the main one (200 %)
    ((250, 750), (-2880, 0, 0, 1800), (-2160, 1350)),
])
def test_to_screen_maps_units_onto_the_window(point, frame, want):
    assert eyes.to_screen(point, frame) == want


def test_to_units_is_the_inverse_of_to_screen():
    frame = (-2880, 0, 0, 1800)
    assert eyes.to_units(eyes.to_screen((333, 777), frame), frame) == (333, 777)


def test_the_picture_is_1024_px_long():
    assert eyes.LONG_SIDE == 1024  # bench 2026-12-11: 1280 px had p95 1,751 ms, over the 1.5 s budget


def test_resize_shrinks_to_the_long_side():
    rgb = np.zeros((1096, 1936, 3), dtype=np.uint8)
    rgb[:, 968:] = 255  # right half white
    small = eyes.resize(rgb, 1280)
    assert small.shape == (725, 1280, 3) and small.dtype == np.uint8
    assert small[:, :600].max() == 0 and small[:, 680:].min() == 255


def test_resize_leaves_a_small_picture_alone():
    rgb = np.ones((300, 400, 3), dtype=np.uint8)
    assert eyes.resize(rgb, 1280) is rgb


def test_rgb_of_bgra():
    bgra = bytes([1, 2, 3, 255, 4, 5, 6, 255])
    assert eyes.rgb_of(bgra, 2, 1).tolist() == [[[3, 2, 1], [6, 5, 4]]]


def test_png_is_a_png_and_reads_back():
    rgb = np.random.default_rng(1).integers(0, 256, (4, 6, 3), dtype=np.uint8)
    data = eyes.png(rgb)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert np.array_equal(eyes.unpng(data), rgb)


def test_unpng_refuses_other_files():
    with pytest.raises(ValueError):
        eyes.unpng(b"GIF89a")


@pytest.mark.parametrize("point, box, click, scale, hit", [
    ((10, 10), (0, 0, 20, 20), (5, 5), 1.0, True),
    ((25, 10), (0, 0, 20, 20), (5, 5), 1.0, False),  # a box: inside it or nothing
    ((20, 20), (0, 0, 20, 20), (5, 5), 1.0, True),  # its edge counts
    ((30, 5), None, (5, 5), 1.0, False),  # no box: 24 px at 100 %
    ((29, 5), None, (5, 5), 1.0, True),
    ((50, 5), None, (5, 5), 2.0, True),  # 48 px at 200 %
])
def test_hit(point, box, click, scale, hit):
    assert eyes.hit(point, box, click, scale) is hit


def test_ring_box_is_centred_and_scaled():
    assert eyes.ring_box((100, 200), 1.0) == (76, 176, 124, 224)
    assert eyes.ring_box((100, 200), 2.0) == (52, 152, 148, 248)


def test_answer_json_round_trip_with_schema_shape():
    assert eyes.parse(json.dumps({"point_2d": [1, 2]})) == (1, 2)
