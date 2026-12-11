"""Eyes (fix F6): local vision as the last rung before numbers — the planner's own model, with its vision projector,
points at something on screen that has no usable name ("click the shuffle button", "where's the settings gear?").

Pure part: the prompt, the one-point answer, the picture's size, and the image -> screen mapping.
- qwen3.5 answers in 0-1000 units of the picture (Qwen3-VL's ``point_2d``), not in pixels, so the picture's own size
  never enters the mapping: a unit point lands on the window rectangle that was captured (physical pixels, any DPI,
  any monitor — his laptop screen sits at negative x).
- One call returns one point. The answer is held to ``SCHEMA`` by the server's grammar: ~17 tokens instead of the
  ~30 of the model's own ```json list (probe 2026-12-10: 1280 px p50 913 ms vs ~1,100 ms).
- Nothing is written to disk: the picture lives in memory for one request.
"""

from __future__ import annotations

import json
import re
import zlib
from collections.abc import Sequence
from typing import Any

import numpy as np

UNITS = 1000  # the model's coordinate range, both axes
LONG_SIDE = 1024  # the picture's long side: 1280 px hit 1 more of 40 but its p95 was 1,751 ms (bench 2026-12-11)
RING_HALF = 24  # the ring around a point, and the bench's "close enough" with no box: logical px (100 %)

SYSTEM = "You are a helpful assistant."
ASK = 'Locate "{words}" in the screenshot and output its point coordinates in JSON format: [{{"point_2d": [x, y]}}]'

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"point_2d": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": UNITS},
                                "minItems": 2, "maxItems": 2}},
    "required": ["point_2d"],
}

_TEMPLATE = re.compile(r"<\||\|>")


def _clean(words: str) -> str:
    """His words inside the template: no ChatML markers, no double quotes (the ask quotes them)."""
    return _TEMPLATE.sub("", words).replace('"', "'").strip()


def prompt(words: str, marker: str) -> str:
    """The raw ChatML prompt: the picture (``marker``: the server's media marker, new each start) then the ask.
    Thinking off (an empty think block), as Tier 1 does."""
    return (f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{marker}{ASK.format(words=_clean(words))}"
            "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= UNITS else None


def parse(text: str) -> tuple[int, int] | None:
    """The one point in the answer: ``{"point_2d": [x, y]}``, or the model's own ```json [ {...} ]``` shape.
    None for anything else (a box, two points, out of range)."""
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, list):
        if len(data) != 1:
            return None
        data = data[0]
    if not isinstance(data, dict):
        return None
    point = data.get("point_2d")
    if not isinstance(point, list) or len(point) != 2:
        return None
    x, y = (_number(v) for v in point)
    if x is None or y is None:
        return None
    return round(x), round(y)


def size_for(width: int, height: int, long_side: int = LONG_SIDE) -> tuple[int, int]:
    """The picture's size: the window's shape, its long side at most ``long_side`` (never made bigger)."""
    scale = long_side / max(width, height)
    if scale >= 1:
        return width, height
    return round(width * scale), round(height * scale)


def to_screen(point: tuple[int, int], frame: Sequence[int]) -> tuple[int, int]:
    """A unit point -> the screen pixel inside ``frame`` (the captured window: left, top, right, bottom, physical)."""
    left, top, right, bottom = frame
    x = left + round(point[0] * (right - left) / UNITS)
    y = top + round(point[1] * (bottom - top) / UNITS)
    return min(max(x, left), right - 1), min(max(y, top), bottom - 1)


def to_units(pixel: tuple[int, int], frame: Sequence[int]) -> tuple[int, int]:
    """A screen pixel inside ``frame`` -> units (the bench's ground truth, the inverse of ``to_screen``)."""
    left, top, right, bottom = frame
    return round((pixel[0] - left) * UNITS / (right - left)), round((pixel[1] - top) * UNITS / (bottom - top))


def rgb_of(bgra: bytes, width: int, height: int) -> np.ndarray:
    """A screen grab (BGRA bytes) as an H x W x 3 RGB array."""
    return np.frombuffer(bgra, dtype=np.uint8).reshape(height, width, 4)[:, :, 2::-1]


def _axis(n_in: int, n_out: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bilinear sampling along one axis: the two source indexes of each output pixel and the weight of the second."""
    pos = np.clip((np.arange(n_out) + 0.5) * (n_in / n_out) - 0.5, 0, n_in - 1)
    low = np.floor(pos).astype(np.intp)
    return low, np.minimum(low + 1, n_in - 1), (pos - low).astype(np.float32)


def resize(rgb: np.ndarray, long_side: int = LONG_SIDE) -> np.ndarray:
    """Bilinear shrink to ``size_for`` (the picture as it was probed); a picture already small enough is returned
    as it is. Rows first, then columns, in float32: ~40 ms for a 1936 px window (both at once: ~250 ms)."""
    height, width = rgb.shape[:2]
    new_w, new_h = size_for(width, height, long_side)
    if (new_w, new_h) == (width, height):
        return rgb
    y0, y1, wy = _axis(height, new_h)
    x0, x1, wx = _axis(width, new_w)
    rows = rgb[y0].astype(np.float32)
    rows += (rgb[y1] - rows) * wy[:, None, None]
    out = rows[:, x0]
    out += (rows[:, x1] - out) * wx[None, :, None]
    return np.rint(out, out=out).astype(np.uint8)


def png(rgb: np.ndarray) -> bytes:
    """The picture as a PNG (fast zlib level): what llama-server's image loader reads."""
    import mss.tools  # here, not at the top: it sets DPI awareness on import (see actions.screen)

    height, width = rgb.shape[:2]
    return mss.tools.to_png(np.ascontiguousarray(rgb).tobytes(), (width, height), level=1)


def unpng(data: bytes) -> np.ndarray:
    """A PNG that ``png`` wrote (8-bit RGB, unfiltered rows) as an H x W x 3 array: ``nova bench-vision`` reads
    ``nova record-screens``' pictures back. ValueError for any other PNG."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, width, height, idat = 8, 0, 0, []
    while pos + 8 <= len(data):
        size, kind = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + size]
        if kind == b"IHDR":
            width, height = int.from_bytes(chunk[:4], "big"), int.from_bytes(chunk[4:8], "big")
            if chunk[8:13] != bytes([8, 2, 0, 0, 0]):
                raise ValueError("not an 8-bit RGB PNG without interlace")
        elif kind == b"IDAT":
            idat.append(chunk)
        pos += 12 + size
    rows = np.frombuffer(zlib.decompress(b"".join(idat)), dtype=np.uint8).reshape(height, width * 3 + 1)
    if rows[:, 0].any():
        raise ValueError("filtered PNG rows")
    return rows[:, 1:].reshape(height, width, 3)


def hit(point: tuple[int, int], box: Sequence[int] | None, click: tuple[int, int], scale: float,
        slack: int = RING_HALF) -> bool:
    """bench-vision's rule: the point lands inside the clicked element's box (edges count), or within ``slack``
    logical px of his click when there was no box."""
    if box is not None:
        left, top, right, bottom = box
        return left <= point[0] <= right and top <= point[1] <= bottom
    return (point[0] - click[0]) ** 2 + (point[1] - click[1]) ** 2 <= (slack * scale) ** 2


def ring_box(point: tuple[int, int], scale: float, half: int = RING_HALF) -> tuple[int, int, int, int]:
    """The ring around a point with no element box: ``half`` logical px each way."""
    reach = round(half * scale)
    return point[0] - reach, point[1] - reach, point[0] + reach, point[1] + reach
