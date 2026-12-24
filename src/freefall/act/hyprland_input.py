"""Live input on Hyprland (Wayland) without a RemoteDesktop portal.

xdg-desktop-portal-hyprland has no RemoteDesktop interface, so the portal
path the Rust client uses cannot post input there. This backend uses what
Hyprland itself offers:

- pointer position: `hyprctl dispatch movecursor X Y`, in layout (logical)
  coordinates, exact on every monitor and scale;
- buttons, wheel and keys: one virtual device on /dev/uinput (python-evdev),
  so modifiers stay held between `hold` and `release` lines. The user needs
  write access to /dev/uinput (group `input` on Arch/Omarchy);
- text: `wtype`, which goes through the virtual-keyboard protocol and types
  any Unicode character whatever the keyboard layout (ABNT2, US, ...).

The device is named DEVICE_NAME so the user-input monitor ignores it.
"""

from __future__ import annotations

import shutil
import subprocess
import time

from .. import hyprland
from .events import OSEvent

DEVICE_NAME = "freefall-virtual-input"

# Canonical key names (act/keys.py) -> Linux input event codes. Letters,
# digits, named keys and modifiers sit on the same physical key in every
# common layout; punctuation without modifiers goes as text through wtype.
_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_NAMED = {
    "return": "KEY_ENTER",
    "tab": "KEY_TAB",
    "space": "KEY_SPACE",
    "delete": "KEY_BACKSPACE",
    "escape": "KEY_ESC",
    "forwarddelete": "KEY_DELETE",
    "home": "KEY_HOME",
    "end": "KEY_END",
    "pageup": "KEY_PAGEUP",
    "pagedown": "KEY_PAGEDOWN",
    "left": "KEY_LEFT",
    "right": "KEY_RIGHT",
    "up": "KEY_UP",
    "down": "KEY_DOWN",
    "help": "KEY_HELP",
    "capslock": "KEY_CAPSLOCK",
    "volumeup": "KEY_VOLUMEUP",
    "volumedown": "KEY_VOLUMEDOWN",
    "mute": "KEY_MUTE",
    "cmd": "KEY_LEFTMETA",
    "rightcmd": "KEY_RIGHTMETA",
    "shift": "KEY_LEFTSHIFT",
    "rightshift": "KEY_RIGHTSHIFT",
    "option": "KEY_LEFTALT",
    "rightoption": "KEY_RIGHTALT",
    "control": "KEY_LEFTCTRL",
    "rightcontrol": "KEY_RIGHTCTRL",
    "-": "KEY_MINUS",
    "=": "KEY_EQUAL",
    "+": "KEY_EQUAL",
    ",": "KEY_COMMA",
    ".": "KEY_DOT",
}
# wtype numbers the characters of a text in order of appearance, and that number
# reaches the app as a physical key: 1 is Esc, 14 is Backspace, 15 is Tab, 28 is
# Enter. Chrome obeys the physical key, so `support@example.solutions` lost
# letters at its 14th different character (robOS 23/12: 40 turns on one field).
# Slot 1 goes to a harmless Shift tap and each call stays inside slots 2 to 13.
WTYPE_SAFE_CHARS = 12
WTYPE_FILLER = "Shift_L"


def wtype_chunks(text: str) -> list[str]:
    """Split text so no piece has more than WTYPE_SAFE_CHARS different characters."""
    chunks: list[str] = []
    start, seen = 0, set()
    for i, ch in enumerate(text):
        if ch not in seen and len(seen) == WTYPE_SAFE_CHARS:
            chunks.append(text[start:i])
            start, seen = i, set()
        seen.add(ch)
    if text:
        chunks.append(text[start:])
    return chunks


def wtype_command(chunk: str) -> list[str]:
    return ["wtype", "-k", WTYPE_FILLER, "-d", "4", "--", chunk]


_BUTTONS = {"left": "BTN_LEFT", "right": "BTN_RIGHT", "middle": "BTN_MIDDLE"}


def key_name_to_code(name: str, ecodes) -> int | None:
    if name in _LETTERS and len(name) == 1:
        return getattr(ecodes, f"KEY_{name.upper()}")
    if name.isdigit() and len(name) == 1:
        return getattr(ecodes, f"KEY_{name}")
    if name.startswith("f") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return getattr(ecodes, f"KEY_F{int(name[1:])}")
    attr = _NAMED.get(name)
    return getattr(ecodes, attr) if attr else None


class HyprlandBackend:
    name = "hyprland"

    def __init__(self) -> None:
        if not hyprland.running():
            raise RuntimeError("not a Hyprland session (HYPRLAND_INSTANCE_SIGNATURE is unset)")
        if shutil.which("wtype") is None:
            raise RuntimeError("wtype is missing: install it (pacman -S wtype) to type text")
        try:
            from evdev import UInput, ecodes
        except ImportError:
            raise RuntimeError('python-evdev is missing: pip install "freefall[hyprland]"') from None
        self._e = ecodes
        keys = [c for c in ecodes.keys if isinstance(c, int) and c < 0x2FF]
        caps = {
            ecodes.EV_KEY: sorted(set(keys) | {ecodes.BTN_LEFT, ecodes.BTN_RIGHT, ecodes.BTN_MIDDLE}),
            ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y, ecodes.REL_WHEEL, ecodes.REL_HWHEEL],
        }
        try:
            self._ui = UInput(caps, name=DEVICE_NAME)
        except PermissionError:
            raise RuntimeError(
                "no write access to /dev/uinput: add yourself to the input group "
                "(sudo usermod -aG input $USER) and log in again"
            ) from None
        # libinput needs a moment to pick up a new device before its first event.
        time.sleep(0.3)
        self._down: set[int] = set()

    def _emit(self, etype: int, code: int, value: int) -> None:
        self._ui.write(etype, code, value)
        self._ui.syn()

    def _key(self, code: int, down: bool) -> None:
        self._emit(self._e.EV_KEY, code, 1 if down else 0)
        (self._down.add if down else self._down.discard)(code)

    def post(self, e: OSEvent) -> None:
        E = self._e
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up", "scroll"}:
            if e.x is not None and e.y is not None:
                (hyprland.glide_cursor if e.kind == "mouse_move" else hyprland.move_cursor)(e.x, e.y)
                if e.kind == "mouse_drag":
                    # A drag needs pointer motion events, not just a warp: nudge
                    # so the client sees movement with the button held.
                    self._emit(E.EV_REL, E.REL_X, 1)
                    self._emit(E.EV_REL, E.REL_X, -1)
            if e.kind in ("mouse_down", "mouse_up"):
                attr = _BUTTONS.get(e.button)
                if attr is None:
                    raise ValueError(f"unknown mouse button {e.button!r}")
                self._key(getattr(E, attr), e.kind == "mouse_down")
            elif e.kind == "scroll":
                # OSEvent scroll deltas follow CGEvent lines: dy < 0 is down,
                # dx > 0 is left. evdev: REL_WHEEL < 0 is down, REL_HWHEEL > 0 right.
                if e.dy:
                    self._emit(E.EV_REL, E.REL_WHEEL, int(e.dy))
                if e.dx:
                    self._emit(E.EV_REL, E.REL_HWHEEL, -int(e.dx))
            return
        if e.kind in {"key_down", "unicode"}:
            self._check_keyboard_target()
        if e.kind in {"key_down", "key_up"}:
            code = key_name_to_code(e.key or "", E)
            if code is None:
                if e.kind == "key_down" and e.key and len(e.key) == 1:
                    # Punctuation sits on different keys in each layout: type it.
                    self._type(e.key)
                    return
                if e.kind == "key_up" and e.key and len(e.key) == 1:
                    return
                raise ValueError(f"unavailable key on Hyprland: {e.key!r}")
            self._key(code, e.kind == "key_down")
            return
        if e.kind == "unicode":
            self._type((e.text or "").replace("\r\n", "\n"))
            return
        raise ValueError(f"unknown event kind {e.kind}")

    def _check_keyboard_target(self) -> None:
        """Refuse keys while a window in FREEFALL_NO_KEYS_CLASSES has focus.

        For remote-desktop viewers: keys typed there land on another computer.
        Comma-separated, matched as substrings of the window class."""
        import os

        blocked = [c.strip().lower() for c in os.environ.get("FREEFALL_NO_KEYS_CLASSES", "").split(",") if c.strip()]
        if not blocked:
            return
        win = hyprland.active_window() or {}
        cls = (win.get("class") or "").lower()
        if any(b in cls for b in blocked):
            raise ValueError(f"keyboard refused: {win.get('title') or cls} has focus (a remote viewer); focus another window first")

    def _type(self, text: str) -> None:
        if not text:
            return
        # Held modifiers would turn typed text into shortcuts.
        if self._down & {self._e.KEY_LEFTCTRL, self._e.KEY_RIGHTCTRL, self._e.KEY_LEFTMETA, self._e.KEY_LEFTALT}:
            raise ValueError("release the held modifiers before typing text")
        for chunk in wtype_chunks(text):
            done = subprocess.run(wtype_command(chunk), capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise OSError(done.returncode, f"wtype failed: {done.stderr.strip()[:200]}")

    def release_everything(self) -> None:
        for code in list(self._down):
            self._key(code, False)

    def close(self) -> None:
        try:
            self.release_everything()
        finally:
            self._ui.close()
