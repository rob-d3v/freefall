"""Keyboard focus on a Hyprland or X11 desktop, for the safety gate.

The focused window comes from hyprctl or xdotool, its focused element from AT-SPI
(atspi_focus.py under the system Python, which has PyGObject). None off
Linux, outside Hyprland, or when the app exposes no accessibility tree:
the gate then asks before Space, Return or spaced text, as before.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).with_name("atspi_focus.py")


def _system_python() -> str | None:
    for p in ("/usr/bin/python3", shutil.which("python3")):
        if p and Path(p).exists():
            return p
    return None


def focused_element() -> dict | None:
    if not sys.platform.startswith("linux"):
        return None
    from .. import x11
    from ..front_window import active_window

    if x11.virtual():
        return None  # the accessibility bus is the user's desktop, not Xvfb
    win = active_window()
    py = _system_python()
    if not win or not win.get("pid") or py is None:
        return None
    try:
        done = subprocess.run([py, "-I", str(_SCRIPT), str(int(win["pid"]))], capture_output=True, text=True, timeout=2)
        el = json.loads(done.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None
    return el if isinstance(el, dict) and el.get("role") else None
