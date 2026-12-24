"""Live input into the agent space (freefall/nested.py): a virtual mouse and
keyboard that belong to that compositor alone.

It speaks the Wayland wire protocol directly (two small wlroots protocols,
virtual-pointer and virtual-keyboard), because the devices must stay plugged
in for the whole run: a tool that exits after each click takes the mouse, and
any held key, with it. Nothing goes through /dev/uinput, which is global and
would reach the user's own session.
"""

from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time

from .. import nested
from .events import OSEvent
from .hyprland_input import _BUTTONS, key_name_to_code, wtype_chunks, wtype_command

_MOD_BITS = {
    "KEY_LEFTSHIFT": 1, "KEY_RIGHTSHIFT": 1,
    "KEY_LEFTCTRL": 4, "KEY_RIGHTCTRL": 4,
    "KEY_LEFTALT": 8, "KEY_RIGHTALT": 128,
    "KEY_LEFTMETA": 64, "KEY_RIGHTMETA": 64,
}  # fmt: skip
_WHEEL_STEP = 15.0  # what one notch of a real wheel sends


def _string(text: str) -> bytes:
    raw = text.encode() + b"\0"
    return struct.pack("<I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _fixed(value: float) -> int:
    return int(round(value * 256))


class WaylandDevices:
    """One connection holding one virtual pointer and one virtual keyboard."""

    NEEDS = ("wl_seat", "zwlr_virtual_pointer_manager_v1", "zwp_virtual_keyboard_manager_v1")

    def __init__(self, keymap: bytes) -> None:
        path = os.environ["WAYLAND_DISPLAY"]
        if not path.startswith("/"):
            path = os.path.join(os.environ["XDG_RUNTIME_DIR"], path)
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(5)
        self._sock.connect(path)
        self._next = 2
        self._buf = b""
        self._globals: dict[str, tuple[int, int]] = {}
        self._registry = self._new()
        self._send(1, 1, struct.pack("<I", self._registry))
        self.roundtrip()
        if missing := [n for n in self.NEEDS if n not in self._globals]:
            raise RuntimeError(f"this desktop has no {', '.join(missing)}")
        seat, pointers, keyboards = (self._bind(n) for n in self.NEEDS)
        self.pointer, self.keyboard = self._new(), self._new()
        self._send(pointers, 0, struct.pack("<II", seat, self.pointer))
        self._send(keyboards, 0, struct.pack("<II", seat, self.keyboard))
        with tempfile.TemporaryFile() as f:
            f.write(keymap + b"\0")
            f.flush()
            self._send(self.keyboard, 0, struct.pack("<II", 1, len(keymap) + 1), fd=f.fileno())
            self.roundtrip()

    def _new(self) -> int:
        self._next += 1
        return self._next - 1

    def _bind(self, name: str) -> int:
        number, _version = self._globals[name]
        new = self._new()
        self._send(self._registry, 0, struct.pack("<I", number) + _string(name) + struct.pack("<II", 1, new))
        return new

    def _send(self, obj: int, opcode: int, body: bytes = b"", fd: int | None = None) -> None:
        msg = struct.pack("<II", obj, (8 + len(body)) << 16 | opcode) + body
        if fd is None:
            self._sock.sendall(msg)
        else:
            socket.send_fds(self._sock, [msg], [fd])

    def roundtrip(self) -> None:
        """Wait until the compositor has handled everything sent so far."""
        callback = self._new()
        self._send(1, 0, struct.pack("<I", callback))
        while True:
            while len(self._buf) >= 8:
                obj, head = struct.unpack_from("<II", self._buf)
                size, opcode = head >> 16, head & 0xFFFF
                if len(self._buf) < size:
                    break
                body, self._buf = self._buf[8:size], self._buf[size:]
                if obj == 1 and opcode == 0:
                    n = struct.unpack_from("<I", body, 8)[0]
                    raise RuntimeError(f"the desktop refused the input: {body[12 : 11 + n].decode(errors='replace')}")
                if obj == self._registry and opcode == 0:
                    number, n = struct.unpack_from("<II", body)
                    name = body[8 : 7 + n].decode()
                    self._globals[name] = (number, struct.unpack_from("<I", body, 8 + n + (-n % 4))[0])
                if obj == callback:
                    return
            data = self._sock.recv(65536)
            if not data:
                raise RuntimeError("the agent space closed")
            self._buf += data

    @staticmethod
    def _ms() -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    def _pointer(self, opcode: int, body: bytes) -> None:
        self._send(self.pointer, opcode, body)
        self._send(self.pointer, 4)  # frame
        self.roundtrip()

    def move(self, x: float, y: float, width: int, height: int) -> None:
        cx, cy = (min(max(round(v), 0), top - 1) for v, top in ((x, width), (y, height)))
        self._pointer(1, struct.pack("<IIIII", self._ms(), cx, cy, width, height))

    def button(self, code: int, down: bool) -> None:
        self._pointer(2, struct.pack("<III", self._ms(), code, int(down)))

    def wheel(self, axis: int, notches: int) -> None:
        self._send(self.pointer, 5, struct.pack("<I", 0))  # source: a wheel
        self._pointer(7, struct.pack("<IIii", self._ms(), axis, _fixed(notches * _WHEEL_STEP), notches))

    def key(self, code: int, down: bool, modifiers: int) -> None:
        self._send(self.keyboard, 1, struct.pack("<III", self._ms(), code, int(down)))
        self._send(self.keyboard, 2, struct.pack("<IIII", modifiers, 0, 0, 0))
        self.roundtrip()

    def close(self) -> None:
        self._sock.close()


def compile_keymap() -> bytes:
    layout = os.environ.get("FREEFALL_ESPACO_TECLADO", "br")
    done = subprocess.run(["xkbcli", "compile-keymap", "--layout", layout], capture_output=True, timeout=10)
    if done.returncode != 0 or not done.stdout:
        raise RuntimeError(f"no keyboard map for layout {layout!r} (xkbcli)")
    return done.stdout


class NestedBackend:
    name = "espaco"

    def __init__(self) -> None:
        if not nested.active():
            raise RuntimeError("the agent space needs FREEFALL_ESPACO=1, SWAYSOCK and WAYLAND_DISPLAY")
        if shutil.which("wtype") is None:
            raise RuntimeError("wtype is missing: install it (pacman -S wtype) to type text")
        from evdev import ecodes

        self._e = ecodes
        self._size = self._bounds()
        self._dev = WaylandDevices(compile_keymap())
        self._down: set[int] = set()
        self._buttons: set[int] = set()
        self._mods = {getattr(ecodes, name): bit for name, bit in _MOD_BITS.items()}
        self._dev.move(*nested.cursor(), *self._size)

    @staticmethod
    def _bounds() -> tuple[int, int]:
        mons = nested.query("monitors")
        if not mons:
            raise RuntimeError("the agent space has no screen")
        return (
            round(max(m["x"] + m["width"] / m["scale"] for m in mons)),
            round(max(m["y"] + m["height"] / m["scale"] for m in mons)),
        )

    def _key(self, code: int, down: bool) -> None:
        (self._down.add if down else self._down.discard)(code)
        bits = 0
        for held in self._down:
            bits |= self._mods.get(held, 0)
        self._dev.key(code, down, bits)

    def _move(self, x: float, y: float) -> None:
        self._dev.move(x, y, *self._size)
        nested.set_cursor(x, y)

    def user_has_control(self) -> bool:
        return nested.user_has_control()

    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up", "scroll"}:
            if e.x is not None and e.y is not None:
                self._move(e.x, e.y)
            if e.kind in ("mouse_down", "mouse_up"):
                attr = _BUTTONS.get(e.button)
                if attr is None:
                    raise ValueError(f"unknown mouse button {e.button!r}")
                code = getattr(self._e, attr)
                down = e.kind == "mouse_down"
                (self._buttons.add if down else self._buttons.discard)(code)
                self._dev.button(code, down)
            elif e.kind == "scroll":
                # dy < 0 is down and dx > 0 is left (CGEvent lines); Wayland is the opposite.
                if e.dy:
                    self._dev.wheel(0, -int(e.dy))
                if e.dx:
                    self._dev.wheel(1, -int(e.dx))
            return
        if e.kind in {"key_down", "key_up"}:
            code = key_name_to_code(e.key or "", self._e)
            if code is None:
                if e.key and len(e.key) == 1:
                    if e.kind == "key_down":
                        self._type(e.key)
                    return
                raise ValueError(f"unavailable key in the agent space: {e.key!r}")
            self._key(code, e.kind == "key_down")
            return
        if e.kind == "unicode":
            self._type((e.text or "").replace("\r\n", "\n"))
            return
        raise ValueError(f"unknown event kind {e.kind}")

    def _type(self, text: str) -> None:
        if not text:
            return
        if any(self._mods.get(code, 0) & ~1 for code in self._down):
            raise ValueError("release the held modifiers before typing text")
        for chunk in wtype_chunks(text):
            done = subprocess.run(wtype_command(chunk), capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise OSError(done.returncode, f"wtype failed: {done.stderr.strip()[:200]}")

    def release_everything(self) -> None:
        for code in list(self._down):
            self._key(code, False)
        for code in list(self._buttons):
            self._buttons.discard(code)
            self._dev.button(code, False)

    def close(self) -> None:
        try:
            self.release_everything()
        finally:
            self._dev.close()
