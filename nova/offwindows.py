"""Development stand-ins so Nova's pure logic can be imported and tested off Windows (macOS / Linux).

Many modules bind Win32 DLLs (and winreg / winrt) at import time. ``install()`` swaps in inert stand-ins: DLL
functions return 0, Windows-only modules are mocks, and ctypes' LP64 longs are narrowed to Windows' 32 bits so
struct layouts match. It is a no-op on Windows. Used by ``conftest.py`` and by ``nova eval --tier0`` off Windows;
nothing that drives real windows or the mic works with these in place.
"""

from __future__ import annotations

import sys


def install() -> bool:
    """Install the stand-ins (once). False on Windows, where nothing is needed."""
    if sys.platform == "win32":
        return False
    import ctypes

    if getattr(ctypes, "_nova_offwindows", False):
        return True
    from unittest.mock import MagicMock

    class _Func:
        def __call__(self, *_args, **_kwargs):
            return 0

    class _Dll:
        def __getattr__(self, name):
            func = _Func()
            self.__dict__[name] = func
            return func

        __getitem__ = __getattr__

    def _dll(*_args, **_kwargs):
        return _Dll()

    ctypes.WinDLL = _dll  # type: ignore[attr-defined]
    ctypes.OleDLL = _dll  # type: ignore[attr-defined]
    ctypes.windll = _Dll()  # type: ignore[attr-defined]
    ctypes.oledll = _Dll()  # type: ignore[attr-defined]
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE  # type: ignore[attr-defined]
    ctypes.HRESULT = ctypes.c_long  # type: ignore[attr-defined]
    ctypes.WinError = lambda *a, **k: OSError(*a)  # type: ignore[attr-defined]
    ctypes.get_last_error = lambda: 0  # type: ignore[attr-defined]
    ctypes.set_last_error = lambda _v: 0  # type: ignore[attr-defined]
    ctypes.FormatError = lambda *_a: "error"  # type: ignore[attr-defined]
    for name in ("winreg", "winsound"):
        sys.modules.setdefault(name, MagicMock(name=name))
    for name in ("winrt", "winrt.system", "winrt.windows", "winrt.windows.foundation",
                 "winrt.windows.foundation.collections", "winrt.windows.globalization",
                 "winrt.windows.graphics", "winrt.windows.graphics.imaging", "winrt.windows.media",
                 "winrt.windows.media.ocr", "winrt.windows.storage", "winrt.windows.storage.streams"):
        sys.modules.setdefault(name, MagicMock(name=name))

    from ctypes import wintypes

    for name in ("DWORD", "ULONG"):
        setattr(wintypes, name, ctypes.c_uint32)
    for name in ("LONG", "BOOL", "HRESULT"):
        setattr(wintypes, name, ctypes.c_int32)
    wintypes.LPDWORD = wintypes.PDWORD = ctypes.POINTER(ctypes.c_uint32)

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]

    class _Rect(ctypes.Structure):
        _fields_ = [("left", ctypes.c_int32), ("top", ctypes.c_int32),
                    ("right", ctypes.c_int32), ("bottom", ctypes.c_int32)]

    wintypes.POINT = _Point
    wintypes.RECT = _Rect
    ctypes.c_ulong = ctypes.c_uint32  # type: ignore[misc]
    ctypes.c_long = ctypes.c_int32  # type: ignore[misc]
    ctypes._nova_offwindows = True  # type: ignore[attr-defined]
    return True
