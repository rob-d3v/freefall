"""Live input into an X screen (FREEFALL_X11=1, see freefall/x11.py) with
xdotool: the pointer, buttons, wheel and keys of that X server only."""

from __future__ import annotations

import re
import subprocess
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
        self._spare: list[int] | None = None  # keycodes with no symbol
        self._mapped: dict[str, int] = {}  # character -> spare keycode it is on

    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up", "scroll"}:
            if e.x is not None and e.y is not None:
                # --sync waits for a move: xdotool 3.20160805 (Linux Mint 21 and 22) waits
                # about 15 s when the pointer is already there. X runs requests in order anyway.
                sync = [] if x11.desktop() else ["--sync"]
                x11.xdotool("mousemove", *sync, str(round(e.x)), str(round(e.y)))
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
        if not x11.desktop():
            x11.xdotool("type", "--delay", "4", "--", text, timeout=60)
            return
        for part in self._mapped_parts(text):
            x11.xdotool("type", "--delay", "8", "--", part, timeout=120)

    def _mapped_parts(self, text: str):
        """Pieces of `text`, each typed with every accented character already
        on a key. xdotool 3.20160805 puts a character the layout lacks on a
        spare key, types it and clears the key at once; apps look the key up
        later and lose the character. Here the characters stay on spare keys
        until `close`, and xdotool finds them there."""
        if self._spare is None:
            table = subprocess.run(["xmodmap", "-pke"], capture_output=True, text=True, timeout=5).stdout
            self._spare = [int(m[1]) for m in re.finditer(r"^keycode\s+(\d+) =\s*$", table, re.M)]
        spare = self._spare
        if not spare:
            yield text
            return
        part, needed = "", []
        for ch in text:
            if ord(ch) > 126 and ch not in needed:
                if len(needed) == len(spare):
                    self._map(needed)
                    yield part
                    time.sleep(0.3)  # the app reads the keys typed so far before they change
                    part, needed = "", []
                needed.append(ch)
            part += ch
        self._map(needed)
        yield part

    def _map(self, chars: list[str]) -> None:
        new = [c for c in chars if c not in self._mapped]
        if not new:
            return
        free = [k for k in self._spare if k not in self._mapped.values()]
        if len(free) < len(new):
            self._mapped, free, new = {}, list(self._spare), list(chars)
        self._mapped.update(zip(new, free))
        self._xmodmap([f"keycode {self._mapped[c]} = U{ord(c):04X}" for c in new])
        time.sleep(0.1)

    @staticmethod
    def _xmodmap(lines: list[str]) -> None:
        subprocess.run(["xmodmap", *(a for line in lines for a in ("-e", line))], capture_output=True, timeout=5)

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
        if self._mapped:
            self._xmodmap([f"keycode {k} =" for k in self._mapped.values()])
            self._mapped = {}
