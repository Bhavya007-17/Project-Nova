"""Lets the pure-logic tests run off Windows (macOS / Linux dev machines); does nothing on Windows.

See ``nova/offwindows.py``. CI runs on Windows and stays the judge.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from nova import offwindows  # noqa: E402

if offwindows.install():
    # Opens a real Qt Quick window through Win32 calls; it aborts the interpreter off Windows.
    collect_ignore = ["tests/test_island_qt.py"]
