"""Detectors that feed the gate (SPEC §5): another app recording (a call), speakers playing.

Both ask the Windows audio engine through the MMDevice API (plain ctypes COM):
- mic busy: an active capture session, on any active input device, owned by a process
  other than Nova. (SPEC suggested the ConsentStore LastUsedTimeStop registry values;
  on this laptop they stopped updating on 2026-10-28, for every app.)
- speakers: the peak meter of the default output device, sampled while he talks.

And the ducker (his choice after the fix F4 demo, where a video drowned his "stop the video"): while a talk session
listens, other apps playing on the default output go down to a share of their volume (ISimpleAudioVolume per
session), and back up when it closes.

Use an ``AudioDetector`` from one thread only; COM is initialized on that thread.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
from collections.abc import Callable, Collection, Sequence
from ctypes import POINTER, byref, c_float, c_int, c_uint, c_void_p, wintypes
from pathlib import Path
from typing import Protocol

from . import paths

_log = logging.getLogger(__name__)

PEAK_THRESHOLD = 0.01  # -40 dBFS: anything audible
PLAYING_SHARE = 0.25  # this share of the samples taken while he talked were above it


def speakers_playing(peaks: Sequence[float], threshold: float = PEAK_THRESHOLD, share: float = PLAYING_SHARE) -> bool:
    """Were the speakers playing while he talked? ``peaks`` = meter samples taken during the utterance."""
    if not peaks:
        return False
    loud = sum(1 for peak in peaks if peak > threshold)
    return loud / len(peaks) >= share


# --- the ducker ------------------------------------------------------------------------------------------

SAME_LEVEL = 0.01  # a session within this of the level Nova set is still where Nova left it
DUCK_FILE = paths.DATA / "ducked.json"


class AppVolume(Protocol):
    """One app's audio session on the speakers."""

    identifier: str  # the app's session identifier: the same for all its sessions, and after it restarts
    pid: int
    active: bool  # playing now (or a moment ago)

    def level(self) -> float: ...
    def set(self, level: float) -> None: ...


class Ducker:
    """Turns other apps down and back. What it turned down is kept in ``path`` until it is back: Windows remembers an
    app's level, so a crash or a killed Nova would leave the video quiet for good; the next start puts it right."""

    def __init__(self, sessions: Callable[[], Sequence[AppVolume]], path: Path) -> None:
        self._sessions = sessions
        self._path = path
        self._down = self._load()  # identifier -> (its level before, the level Nova set)

    def turn_down(self, to: float, skip: Collection[int]) -> int:
        """Sessions playing now, of apps other than ``skip`` (Nova, an app on a call), to ``to`` of their level. An app
        already down stays where it is. Returns how many sessions went down."""
        if not 0 <= to < 1:
            return 0
        turned = 0
        fresh: set[str] = set()
        try:
            for s in self._sessions():
                if not s.active or s.pid in skip or not s.identifier:
                    continue
                if s.identifier in fresh:  # another session of an app turned down just now
                    s.set(self._down[s.identifier][1])
                    turned += 1
                    continue
                if s.identifier in self._down:
                    continue
                level = s.level()
                if level <= 0:
                    continue
                s.set(level * to)
                self._down = {**self._down, s.identifier: (level, s.level())}
                fresh.add(s.identifier)
                turned += 1
        finally:  # a COM error halfway: what already went down is still written down
            if fresh:
                self._save()
        return turned

    def turn_back(self) -> int:
        """Every session still where Nova set it goes back; one he moved since stays. An app not running now keeps its
        entry (Windows gives its next launch the level Nova set). Returns how many sessions came back."""
        if not self._down:
            return 0
        back = 0
        settled: set[str] = set()  # back up, or moved by him: either way no longer Nova's to put back
        try:
            for s in self._sessions():
                if s.identifier not in self._down:
                    continue
                before, set_to = self._down[s.identifier]
                if abs(s.level() - set_to) <= SAME_LEVEL:
                    s.set(before)
                    back += 1
                settled.add(s.identifier)
        finally:  # a COM error halfway: the rest stays written down for next time
            self._down = {k: v for k, v in self._down.items() if k not in settled}
            self._save()
        return back

    def _load(self) -> dict[str, tuple[float, float]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return {str(k): (float(v[0]), float(v[1])) for k, v in data.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, LookupError, AttributeError) as error:
            _log.warning("ducker: ignoring %s (%s)", self._path.name, error)
            return {}

    def _save(self) -> None:
        try:
            if not self._down:
                self._path.unlink(missing_ok=True)
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            part = self._path.with_suffix(".part")
            part.write_text(json.dumps({k: list(v) for k, v in self._down.items()}), encoding="utf-8")
            part.replace(self._path)
        except OSError as error:
            _log.warning("ducker: couldn't write %s (%s)", self._path.name, error)


# --- COM plumbing ----------------------------------------------------------------------------------------

_ole32 = ctypes.OleDLL("ole32")
_free = ctypes.WinDLL("ole32").CoTaskMemFree  # void: not through OleDLL, which reads every return as an HRESULT
_free.argtypes = [c_void_p]
_free.restype = None
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

_CLSCTX_ALL = 0x17
_COINIT_MULTITHREADED = 0x0
_E_RENDER, _E_CAPTURE = 0, 1
_E_MULTIMEDIA = 1
_DEVICE_STATE_ACTIVE = 0x1
_SESSION_ACTIVE = 1
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    guid = _GUID()
    _ole32.CLSIDFromString(ctypes.c_wchar_p(text), byref(guid))
    return guid


_CLSID_MMDeviceEnumerator = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioSessionManager2 = _guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_IAudioSessionControl2 = _guid("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
_IID_IAudioMeterInformation = _guid("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
_IID_ISimpleAudioVolume = _guid("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")


def _call(pointer: c_void_p, index: int, *args: object, types: Sequence[object] = ()) -> None:
    """Call vtable slot ``index`` of a COM interface; a failing HRESULT raises OSError."""
    vtable = ctypes.cast(pointer, POINTER(POINTER(c_void_p)))[0]
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(vtable[index])
    method(pointer, *args)


def _release(pointer: c_void_p) -> None:
    if pointer:
        vtable = ctypes.cast(pointer, POINTER(POINTER(c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtable[2])(pointer)


def _activate(device: c_void_p, iid: _GUID) -> c_void_p:
    out = c_void_p()
    _call(device, 3, byref(iid), _CLSCTX_ALL, None, byref(out),
          types=(POINTER(_GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p)))
    return out


def _process_name(pid: int) -> str:
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return f"process {pid}"
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, byref(size)):
            return f"process {pid}"
        return os.path.basename(buffer.value)
    finally:
        _kernel32.CloseHandle(handle)


class _Session:
    """An app's session on the speakers, through its ISimpleAudioVolume (released by the detector after each use)."""

    def __init__(self, identifier: str, pid: int, active: bool, volume: c_void_p) -> None:
        self.identifier, self.pid, self.active, self.volume = identifier, pid, active, volume

    def level(self) -> float:
        out = c_float()
        _call(self.volume, 4, byref(out), types=(POINTER(c_float),))  # GetMasterVolume
        return float(out.value)

    def set(self, level: float) -> None:
        _call(self.volume, 3, c_float(min(max(level, 0.0), 1.0)), None, types=(c_float, c_void_p))  # SetMasterVolume


class AudioDetector:
    def __init__(self, own_pid: int | None = None, duck_file: Path = DUCK_FILE) -> None:
        _ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        self._own = os.getpid() if own_pid is None else own_pid
        self._enumerator = c_void_p()
        _ole32.CoCreateInstance(byref(_CLSID_MMDeviceEnumerator), None, _CLSCTX_ALL, byref(_IID_IMMDeviceEnumerator),
                                byref(self._enumerator))
        self._meter: c_void_p | None = None
        self._names: dict[int, str] = {}
        self._warned: set[str] = set()
        self._opened: list[_Session] = []
        self._ducker = Ducker(self._speaker_sessions, duck_file)

    def _warn(self, what: str, error: Exception) -> None:
        if what not in self._warned:
            self._warned.add(what)
            _log.warning("audio detector: %s failed (%s); treating it as no", what, error)

    def recording_apps(self) -> list[str]:
        """Names of other processes recording from any input device right now (empty if none / unknown)."""
        try:
            pids = self._recording_pids()
        except OSError as error:
            self._warn("listing recording apps", error)
            return []
        for pid in pids:
            if pid not in self._names:
                self._names[pid] = _process_name(pid)
        return [self._names[pid] for pid in pids]

    def turn_down(self, to: float) -> int:
        """Other apps playing on the speakers to ``to`` of their volume; not Nova, nor an app recording too (a call).
        Returns how many sessions went down."""
        try:
            return self._ducker.turn_down(to, {self._own, *self._recording_pids()})
        except OSError as error:
            self._warn("turning other apps down", error)
            return 0
        finally:
            self._close_sessions()

    def turn_back(self) -> int:
        """What ``turn_down`` turned down (now, or before a crash) back where it was."""
        try:
            return self._ducker.turn_back()
        except OSError as error:
            self._warn("turning other apps back up", error)
            return 0
        finally:
            self._close_sessions()

    def _recording_pids(self) -> list[int]:
        pids: list[int] = []
        devices = c_void_p()
        try:
            _call(self._enumerator, 3, _E_CAPTURE, _DEVICE_STATE_ACTIVE, byref(devices),
                  types=(c_int, wintypes.DWORD, POINTER(c_void_p)))
            count = c_uint()
            _call(devices, 3, byref(count), types=(POINTER(c_uint),))
            for index in range(count.value):
                device = c_void_p()
                _call(devices, 4, index, byref(device), types=(c_uint, POINTER(c_void_p)))
                try:
                    pids.extend(self._recording_on(device))
                finally:
                    _release(device)
        finally:
            _release(devices)
        return pids

    def _recording_on(self, device: c_void_p) -> list[int]:
        manager = _activate(device, _IID_IAudioSessionManager2)
        sessions = c_void_p()
        found: list[int] = []
        try:
            _call(manager, 5, byref(sessions), types=(POINTER(c_void_p),))
            count = c_int()
            _call(sessions, 3, byref(count), types=(POINTER(c_int),))
            for index in range(count.value):
                control, control2 = c_void_p(), c_void_p()
                try:
                    _call(sessions, 4, index, byref(control), types=(c_int, POINTER(c_void_p)))
                    state = c_int()
                    _call(control, 3, byref(state), types=(POINTER(c_int),))
                    if state.value != _SESSION_ACTIVE:
                        continue
                    _call(control, 0, byref(_IID_IAudioSessionControl2), byref(control2),
                          types=(POINTER(_GUID), POINTER(c_void_p)))
                    pid = wintypes.DWORD()
                    _call(control2, 14, byref(pid), types=(POINTER(wintypes.DWORD),))
                    if pid.value and pid.value != self._own:
                        found.append(pid.value)
                finally:
                    _release(control2)
                    _release(control)
        finally:
            _release(sessions)
            _release(manager)
        return found

    def _speaker_sessions(self) -> list[_Session]:
        """Every app session on the default output (not the system sounds), open until ``_close_sessions``."""
        device, manager, sessions = c_void_p(), c_void_p(), c_void_p()
        found: list[_Session] = []
        try:
            _call(self._enumerator, 4, _E_RENDER, _E_MULTIMEDIA, byref(device), types=(c_int, c_int, POINTER(c_void_p)))
            manager = _activate(device, _IID_IAudioSessionManager2)
            _call(manager, 5, byref(sessions), types=(POINTER(c_void_p),))
            count = c_int()
            _call(sessions, 3, byref(count), types=(POINTER(c_int),))
            for index in range(count.value):
                control, control2, volume = c_void_p(), c_void_p(), c_void_p()
                try:
                    _call(sessions, 4, index, byref(control), types=(c_int, POINTER(c_void_p)))
                    _call(control, 0, byref(_IID_IAudioSessionControl2), byref(control2),
                          types=(POINTER(_GUID), POINTER(c_void_p)))
                    pid = wintypes.DWORD()
                    _call(control2, 14, byref(pid), types=(POINTER(wintypes.DWORD),))
                    if not pid.value:
                        continue  # the system sounds
                    state = c_int()
                    _call(control, 3, byref(state), types=(POINTER(c_int),))
                    text = c_void_p()
                    _call(control2, 12, byref(text), types=(POINTER(c_void_p),))  # GetSessionIdentifier
                    try:
                        identifier = ctypes.wstring_at(text.value) if text.value else ""
                    finally:
                        _free(text)
                    _call(control, 0, byref(_IID_ISimpleAudioVolume), byref(volume),
                          types=(POINTER(_GUID), POINTER(c_void_p)))
                    found.append(_Session(identifier, pid.value, state.value == _SESSION_ACTIVE, volume))
                    volume = c_void_p()  # the session holds it now
                except OSError as error:
                    self._warn("reading an app's audio session", error)
                finally:
                    _release(volume)
                    _release(control2)
                    _release(control)
        finally:
            _release(sessions)
            _release(manager)
            _release(device)
        self._opened.extend(found)
        return found

    def _close_sessions(self) -> None:
        for s in self._opened:
            _release(s.volume)
        self._opened = []

    def refresh_speakers(self) -> None:
        """Re-pick the default output device (call at the start of each utterance)."""
        if self._meter is not None:
            _release(self._meter)
            self._meter = None
        device = c_void_p()
        try:
            _call(self._enumerator, 4, _E_RENDER, _E_MULTIMEDIA, byref(device), types=(c_int, c_int, POINTER(c_void_p)))
            self._meter = _activate(device, _IID_IAudioMeterInformation)
        except OSError as error:
            self._warn("opening the speaker meter", error)  # e.g. no output device at all
        finally:
            _release(device)

    def speaker_peak(self) -> float | None:
        if self._meter is None:
            return None
        peak = c_float()
        try:
            _call(self._meter, 3, byref(peak), types=(POINTER(c_float),))
        except OSError as error:
            self._warn("reading the speaker meter", error)
            return None
        return float(peak.value)

    def close(self) -> None:
        if self._meter is not None:
            _release(self._meter)
            self._meter = None
        _release(self._enumerator)
        self._enumerator = c_void_p()
