"""Choose the OS input backend: dry-run records events, live posts them."""

from __future__ import annotations

import sys

from .quartz import DryRunBackend


def live_backend():
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    if sys.platform.startswith("linux"):
        from .. import x11

        if x11.active():
            from .x11_input import X11Backend

            return X11Backend()
        from .. import nested

        if nested.active():
            from .wayland_input import NestedBackend

            return NestedBackend()
        from .hyprland_input import HyprlandBackend

        return HyprlandBackend()
    from .quartz import QuartzBackend

    return QuartzBackend()


def make_input_backend(live: bool):
    return live_backend() if live else DryRunBackend()
