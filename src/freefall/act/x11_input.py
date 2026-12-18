"""Live input into an X screen (FREEFALL_X11=1, see freefall/x11.py) with
xdotool: the pointer, buttons, wheel and keys of that X server only."""

from __future__ import annotations

import time

from .. import x11
from .events import OSEvent

_BUTTONS = {"left": "1", "middle": "2", "right": "3"}
_NAMED = {
    "return": "Return",
    "tab": "Tab",
    "space": "space",
    "delete": "BackSpace",
    "escape": "Escape",
    "forwarddelete": "Delete",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "left": "Left",
    "right": "Right",
    "up": "Up",
    "down": "Down",
    "help": "Help",
    "capslock": "Caps_Lock",
    "volumeup": "XF86AudioRaiseVolume",
    "volumedown": "XF86AudioLowerVolume",
    "mute": "XF86AudioMute",
    "cmd": "Super_L",
    "rightcmd": "Super_R",
    "shift": "Shift_L",
    "rightshift": "Shift_R",
    "option": "Alt_L",
    "rightoption": "Alt_R",
    "control": "Control_L",
    "rightcontrol": "Control_R",
    "-": "minus",
    "=": "equal",
    "+": "plus",
    ",": "comma",
    ".": "period",
}
_MODS = {"Super_L", "Super_R", "Control_L", "Control_R", "Alt_L", "Alt_R"}


def keysym(name: str) -> str | None:
    if len(name) == 1 and (name.isalpha() or name.isdigit()):
        return name
    if name.startswith("f") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return f"F{int(name[1:])}"
    return _NAMED.get(name)


class X11Backend:
    name = "x11"

    def __init__(self) -> None:
        if not x11.active():
            raise RuntimeError("X11 mode needs FREEFALL_X11=1 and DISPLAY")
        x11.xdotool("getmouselocation")  # fails early when the X server is gone
        self._down: set[str] = set()
        self._buttons: set[str] = set()

    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up", "scroll"}:
            if e.x is not None and e.y is not None:
                x11.xdotool("mousemove", "--sync", str(round(e.x)), str(round(e.y)))
            if e.kind in ("mouse_down", "mouse_up"):
                b = _BUTTONS.get(e.button)
                if b is None:
                    raise ValueError(f"unknown mouse button {e.button!r}")
                x11.xdotool("mousedown" if e.kind == "mouse_down" else "mouseup", b)
                (self._buttons.add if e.kind == "mouse_down" else self._buttons.discard)(b)
            elif e.kind == "scroll":
                # dy < 0 is down (CGEvent lines), dx > 0 is left.
                if e.dy:
                    x11.xdotool("click", "--repeat", str(abs(int(e.dy))), "5" if e.dy < 0 else "4")
                if e.dx:
                    x11.xdotool("click", "--repeat", str(abs(int(e.dx))), "6" if e.dx > 0 else "7")
            return
        if e.kind in {"key_down", "key_up"}:
            sym = keysym(e.key or "")
            if sym is None:
                if e.key and len(e.key) == 1:
                    if e.kind == "key_down":
                        self._type(e.key)
                    return
                raise ValueError(f"unavailable key on X11: {e.key!r}")
            x11.xdotool("keydown" if e.kind == "key_down" else "keyup", sym)
            (self._down.add if e.kind == "key_down" else self._down.discard)(sym)
            return
        if e.kind == "unicode":
            self._type((e.text or "").replace("\r\n", "\n"))
            return
        raise ValueError(f"unknown event kind {e.kind}")

    def _type(self, text: str) -> None:
        if not text:
            return
        if self._down & _MODS:
            raise ValueError("release the held modifiers before typing text")
        x11.xdotool("type", "--delay", "4", "--", text, timeout=60)

    def release_everything(self) -> None:
        for sym in list(self._down):
            try:
                x11.xdotool("keyup", sym)
            finally:
                self._down.discard(sym)
        for b in list(self._buttons):
            try:
                x11.xdotool("mouseup", b)
            finally:
                self._buttons.discard(b)

    def close(self) -> None:
        self.release_everything()
