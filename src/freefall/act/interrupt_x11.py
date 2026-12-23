"""User-input monitor for an X11 desktop: `xinput test-xi2 --root`.

Raw XInput2 events reach a listener whatever window has the focus or a grab,
and need no permission (no group `input`, unlike /dev/input). Listen-only.
xdotool injects through the server's XTEST devices, so events whose source is
one of those are Freefall's own and are skipped; the rest come from the
user's keyboard and mouse.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time

_EVENT = re.compile(r"^EVENT type \d+ \((\w+)\)")
_DEVICE = re.compile(r"^\s+device:\s+\d+\s+\((\d+)\)")
_DETAIL = re.compile(r"^\s+detail:\s+(\d+)")
_XTEST = re.compile(r"XTEST.*\bid=(\d+)")
_KINDS = {"RawKeyPress": "key_down", "RawButtonPress": "mouse_down", "RawMotion": "mouse_move"}
_WHEEL = range(4, 8)


def xtest_ids(listing: str) -> set[int]:
    """Ids of the XTEST devices in `xinput list` output."""
    return {int(i) for i in _XTEST.findall(listing)}


class Parser:
    """Lines of `xinput test-xi2 --root` -> (kind, evdev key code or None)."""

    def __init__(self, own: set[int]):
        self.own = own
        self.kind: str | None = None
        self.source: int | None = None

    def feed(self, line: str) -> tuple[str, int | None] | None:
        if m := _EVENT.match(line):
            self.kind, self.source = _KINDS.get(m[1]), None
            return None
        if self.kind is None:
            return None
        if m := _DEVICE.match(line):
            self.source = int(m[1])
            return None
        if m := _DETAIL.match(line):
            kind, self.kind = self.kind, None
            if self.source is None or self.source in self.own:
                return None
            detail = int(m[1])
            if kind == "key_down":
                return kind, detail - 8  # X key codes are evdev codes + 8
            return ("scroll" if kind == "mouse_down" and detail in _WHEEL else kind), None
        return None


def run_hook(monitor) -> None:
    exe = shutil.which("xinput")
    if not exe:
        raise RuntimeError("xinput not found (sudo apt install xinput)")
    listing = subprocess.run([exe, "list"], capture_output=True, text=True, timeout=5)
    own = xtest_ids(listing.stdout)
    if listing.returncode != 0 or not own:
        raise RuntimeError("xinput cannot list the input devices of this X server")
    line_buffered = [shutil.which("stdbuf"), "-oL"] if shutil.which("stdbuf") else []
    monitor._x11_stop = False
    proc = subprocess.Popen(
        [*line_buffered, exe, "test-xi2", "--root"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        errors="replace",
    )
    monitor._x11_proc = proc
    time.sleep(0.3)
    if proc.poll() is not None:
        raise RuntimeError("xinput test-xi2 did not start")
    monitor._ready.set()
    parser, last_move = Parser(own), 0.0
    try:
        for line in proc.stdout:
            found = parser.feed(line)
            if found is None:
                continue
            now = time.monotonic()
            if found[0] == "mouse_move":
                if now - last_move < 0.05:
                    continue
                last_move = now
            try:
                monitor.handle(*found, False, now)
            except Exception:
                pass
    finally:
        proc.kill()
        proc.wait()
    if not monitor._x11_stop:
        # Without the monitor Esc no longer stops the run: fail closed.
        raise RuntimeError("xinput ended while Freefall was running")


def stop_hook(monitor) -> None:
    monitor._x11_stop = True
    proc = getattr(monitor, "_x11_proc", None)
    if proc is not None:
        proc.terminate()
    thread = getattr(monitor, "_thread", None)
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)
