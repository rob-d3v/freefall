"""Linux user-input monitor: reads the physical keyboards and pointers.

Listen-only (no grab): events still reach the compositor. Freefall's own
virtual device (hyprland_input.DEVICE_NAME) is skipped, and text typed by
wtype goes through the virtual-keyboard protocol, never through evdev, so
everything read here is the user's. Needs read access to /dev/input/event*
(group `input`). Devices plugged in later are picked up every two seconds.
"""

from __future__ import annotations

import os
import selectors
import time

from .hyprland_input import DEVICE_NAME

KEY_ESC = 1


def _kind(ecodes, ev) -> str | None:
    if ev.type == ecodes.EV_KEY and ev.value == 1:
        return "mouse_down" if ecodes.BTN_MISC <= ev.code < ecodes.KEY_OK else "key_down"
    if ev.type == ecodes.EV_REL:
        if ev.code in (ecodes.REL_WHEEL, ecodes.REL_HWHEEL):
            return "scroll"
        if ev.code in (ecodes.REL_X, ecodes.REL_Y):
            return "mouse_move"
    if ev.type == ecodes.EV_ABS and ev.code in (ecodes.ABS_X, ecodes.ABS_Y):
        return "mouse_move"  # touchpads and tablets
    return None


def _wanted(dev, ecodes) -> bool:
    if dev.name == DEVICE_NAME:
        return False
    caps = dev.capabilities()
    keys = set(caps.get(ecodes.EV_KEY, []))
    return ecodes.KEY_ESC in keys or ecodes.BTN_LEFT in keys or ecodes.BTN_TOUCH in keys


def run_hook(monitor) -> None:
    from evdev import InputDevice, ecodes, list_devices

    sel = selectors.DefaultSelector()
    opened: dict[str, InputDevice] = {}
    monitor._linux_stop = False

    def scan() -> None:
        for path in list_devices():
            if path in opened:
                continue
            try:
                dev = InputDevice(path)
            except OSError:
                continue
            if _wanted(dev, ecodes):
                opened[path] = dev
                sel.register(dev, selectors.EVENT_READ)
            else:
                dev.close()

    scan()
    if not opened:
        raise RuntimeError("no readable keyboard or mouse in /dev/input (is the user in group input?)")
    monitor._ready.set()
    last_scan = time.monotonic()
    last_move = 0.0
    while not monitor._linux_stop:
        for key, _ in sel.select(timeout=0.5):
            dev = key.fileobj
            try:
                events = list(dev.read())
            except OSError:  # unplugged
                sel.unregister(dev)
                opened.pop(dev.path, None)
                continue
            for ev in events:
                kind = _kind(ecodes, ev)
                if kind is None:
                    continue
                now = time.monotonic()
                if kind == "mouse_move":
                    # A pointer reports hundreds of motions a second: one is enough.
                    if now - last_move < 0.05:
                        continue
                    last_move = now
                try:
                    monitor.handle(kind, ev.code if kind == "key_down" else None, False, now)
                except Exception:
                    pass
        if time.monotonic() - last_scan > 2.0 and os.path.isdir("/dev/input"):
            scan()
            last_scan = time.monotonic()
    for dev in opened.values():
        dev.close()


def stop_hook(monitor) -> None:
    monitor._linux_stop = True
    thread = getattr(monitor, "_thread", None)
    import threading

    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)
