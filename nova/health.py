"""The health line (fix F2): one ``key=value`` line in nova.log every 60 s, from its own thread.

    health cpu_pct=1.9 rss_mb=640 utterances_pm=3.0 partials_pm=6.0 finals_pm=2.0 skipped_pm=1.0 decode_s_pm=0.84
    partial_s_pm=0.52 final_s_pm=0.32 hook_late=0 hook_reinstalls=0 mic="Microphone Array (...)" brain="Brain ready ..."

CPU is cycle counts (``nova/cpu.py``), not ``time.process_time()``: Windows bills that by 15.6 ms ticks, which misreads
32 ms audio callbacks (GOTCHAS). ``_pm`` = per minute since the last line; hook counts are since the last line too.
This is the meter for F2 and F5's soak; Stage 11 extends it.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

from . import cpu

_log = logging.getLogger(__name__)

EVERY_S = 60.0


@dataclass(frozen=True)
class Decodes:
    """Running totals from the speech worker (``SpeechWorker.decodes``)."""

    utterances: int = 0
    partials: int = 0
    finals: int = 0
    partial_s: float = 0.0
    final_s: float = 0.0
    skipped: int = 0  # finals not decoded: speech nobody addressed (fix F2)


@dataclass(frozen=True)
class Sample:
    at: float  # perf_counter seconds
    cycles: int  # process cycle count
    rss_mb: float
    decodes: Decodes
    hook_late: int  # running totals (HookStats)
    hook_reinstalls: int
    mic: str
    brain: str


def _quoted(text: str) -> str:
    return '"' + (text.replace('"', "'") or "-") + '"'


def health_line(before: Sample, after: Sample, hz: float) -> str:
    seconds = after.at - before.at
    minutes = seconds / 60 if seconds > 0 else 0.0

    def pm(value: float) -> float:
        return value / minutes if minutes else 0.0

    a, b = after.decodes, before.decodes
    cpu_pct = 100 * (after.cycles - before.cycles) / hz / seconds if seconds > 0 and hz > 0 else 0.0
    partial_s, final_s = a.partial_s - b.partial_s, a.final_s - b.final_s
    return (
        f"health cpu_pct={cpu_pct:.1f} rss_mb={after.rss_mb:.0f}"
        f" utterances_pm={pm(a.utterances - b.utterances):.1f} partials_pm={pm(a.partials - b.partials):.1f}"
        f" finals_pm={pm(a.finals - b.finals):.1f} skipped_pm={pm(a.skipped - b.skipped):.1f}"
        f" decode_s_pm={pm(partial_s + final_s):.2f} partial_s_pm={pm(partial_s):.2f} final_s_pm={pm(final_s):.2f}"
        f" hook_late={after.hook_late - before.hook_late} hook_reinstalls={after.hook_reinstalls - before.hook_reinstalls}"
        f" mic={_quoted(after.mic)} brain={_quoted(after.brain)}"
    )


class _Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
_k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL


def rss_mb() -> float:
    """This process's working set, MB (0 if Windows won't say)."""
    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    if not _k32.K32GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return 0.0
    return counters.WorkingSetSize / 2**20


class HealthMeter:
    """Samples the counters every ``EVERY_S`` and logs the difference. Every source is a callable, read on this thread."""

    def __init__(
        self,
        *,
        decodes: Callable[[], Decodes],
        hook: Callable[[], tuple[int, int]],  # (late, reinstalls) running totals
        mic: Callable[[], str],
        brain: Callable[[], str],
        hz: Callable[[], float] = cpu.cycles_per_core_second,
        cycles: Callable[[], int] = cpu.process_cycles,
        clock: Callable[[], float] = time.perf_counter,
        rss: Callable[[], float] = rss_mb,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._decodes = decodes
        self._hook = hook
        self._mic = mic
        self._brain = brain
        self._hz = hz
        self._cycles = cycles
        self._clock = clock
        self._rss = rss
        self._log = log or (lambda line: _log.info("%s", line))
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.run, args=(self._stop.wait,), name="nova-health", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _sample(self) -> Sample:
        late, reinstalls = self._hook()
        return Sample(self._clock(), self._cycles(), self._rss(), self._decodes(), late, reinstalls,
                      self._mic(), self._brain())

    def run(self, wait: Callable[[float], bool]) -> None:
        """Until ``wait`` returns True (stop was set). A failed beat is logged and skipped, never fatal."""
        try:
            hz = self._hz()
            before = self._sample()
        except Exception:  # noqa: BLE001 - the meter must never take Nova down
            _log.exception("health meter could not start")
            return
        while not wait(EVERY_S):
            try:
                after = self._sample()
                self._log(health_line(before, after, hz))
                before = after
            except Exception:  # noqa: BLE001
                _log.exception("health line failed")
