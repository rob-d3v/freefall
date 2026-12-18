"""X11 mode: drive a virtual X screen (Xvfb) instead of the Hyprland session.

FREEFALL_X11=1 with DISPLAY=:N runs every part of a live run inside that X
screen: capture with mss, pointer and keys with xdotool, no Hyprland
commands, no reading of the physical keyboard. Nothing reaches the desktop
the user is looking at, so an agent can work (or be tested) off-screen:

    agente-tela x                         # Xvfb :99
    DISPLAY=:99 FREEFALL_X11=1 freefall run --live --text "..."

Off unless both are set.
"""

from __future__ import annotations

import os
import subprocess
import sys


def active() -> bool:
    return (
        sys.platform.startswith("linux")
        and os.environ.get("FREEFALL_X11") == "1"
        and bool(os.environ.get("DISPLAY"))
    )


def xdotool(*args: str, timeout: float = 30.0) -> str:
    done = subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise OSError(done.returncode, f"xdotool {args[0]} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def list_displays():
    import mss

    from .types import DisplayGeometry

    with mss.MSS() as sct:
        mons = sct.monitors[1:] or sct.monitors[:1]
    return [
        DisplayGeometry(
            display_id=i + 1,
            x=float(m["left"]),
            y=float(m["top"]),
            width_pt=float(m["width"]),
            height_pt=float(m["height"]),
            scale=1.0,
            is_main=i == 0,
        )
        for i, m in enumerate(mons)
    ]


def cursor_position() -> tuple[float, float]:
    vals = dict(
        line.split("=", 1) for line in xdotool("getmouselocation", "--shell").splitlines() if "=" in line
    )
    return float(vals.get("X", 0)), float(vals.get("Y", 0))
