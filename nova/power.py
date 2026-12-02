"""AC or battery (fix F1): ``llm.keep_alive: plugged`` keeps the model warm on AC and unloads it after 10 m on battery.

``plugged`` is never sent to a runtime: ``live`` turns it into a duration both runtimes read. On AC that is "24h", not
"-1": Ollama answers the string "-1" with HTTP 400 (see ``nova.brain.brain.TALK_KEEP_ALIVE``).
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import replace

from .config import Llm

PLUGGED = "plugged"
ON_AC_KEEP = "24h"
ON_BATTERY_KEEP = "10m"


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def _line_status() -> int | None:
    """GetSystemPowerStatus's ACLineStatus: 0 battery, 1 AC, 255 unknown; None if the call failed (~µs)."""
    try:
        status = _SystemPowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
        return status.ACLineStatus & 0xFF
    except (AttributeError, OSError):
        return None


def on_ac(read: Callable[[], int | None] = _line_status) -> bool | None:
    """On AC power? None when Windows doesn't know."""
    line = read()
    return True if line == 1 else False if line == 0 else None


def keep_alive_for(setting: str, ac: bool | None) -> str:
    """``llm.keep_alive`` as written -> what the runtime is told. Unknown power counts as battery."""
    if setting != PLUGGED:
        return setting
    return ON_AC_KEEP if ac else ON_BATTERY_KEEP


def live(llm: Llm, ac: bool | None) -> Llm:
    """The model settings with ``plugged`` turned into a duration for the power now (the same object otherwise)."""
    if llm.keep_alive != PLUGGED:
        return llm
    return replace(llm, keep_alive=keep_alive_for(llm.keep_alive, ac))


def llm_now(llm: Llm) -> Llm:
    """``live`` with the power read now (one-shot paths: ``nova say``, ``nova bench-llm``)."""
    return live(llm, on_ac())
