"""X11 mode: drive a virtual X screen (Xvfb) instead of the Hyprland session.

FREEFALL_X11=1 with DISPLAY=:N runs every part of a live run inside that X
screen: capture with mss, pointer and keys with xdotool, no Hyprland
commands, no reading of the physical keyboard. Nothing reaches the desktop
the user is looking at, so an agent can work (or be tested) off-screen:

    agente-tela x                         # Xvfb :99
    DISPLAY=:99 FREEFALL_X11=1 freefall run --live --text "..."

FREEFALL_X11=desktop drives the user's own X11 session instead (Linux Mint
Cinnamon, MATE, Xfce): same capture and xdotool input, but it is a real
desktop, so the safety gate asks as usual, links and folders open, the
focused element is read, and the physical keyboard is watched for Esc
(act/interrupt_x11.py).

Off unless FREEFALL_X11 and DISPLAY are set.
"""

from __future__ import annotations

import os
import subprocess
import sys


def _mode() -> str:
    if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
        return ""
    return os.environ.get("FREEFALL_X11", "")


def virtual() -> bool:
    """An off-screen X server (Xvfb): nobody is looking at it."""
    return _mode() == "1"


def desktop() -> bool:
    """The user's own X11 session."""
    return _mode() == "desktop"


def active() -> bool:
    return virtual() or desktop()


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
