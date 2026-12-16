"""Displays and cursor on Hyprland, from `hyprctl monitors` and `cursorpos`.

Geometry is in Hyprland layout (logical) pixels, like Quartz points: a
monitor's width_pt is its mode width divided by its scale, swapped when it
is rotated a quarter turn.
"""

from __future__ import annotations

from .. import hyprland
from ..types import DisplayGeometry


def geometry(m: dict) -> DisplayGeometry:
    scale = float(m.get("scale") or 1.0)
    w, h = float(m["width"]), float(m["height"])
    if int(m.get("transform") or 0) % 2 == 1:
        w, h = h, w
    return DisplayGeometry(
        display_id=int(m["id"]),
        x=float(m["x"]),
        y=float(m["y"]),
        width_pt=w / scale,
        height_pt=h / scale,
        scale=scale,
        is_main=bool(m.get("focused")),
    )


def list_displays() -> list[DisplayGeometry]:
    out = [geometry(m) for m in hyprland.monitors()]
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def focused_display() -> DisplayGeometry | None:
    for m in hyprland.monitors():
        if m.get("focused"):
            return geometry(m)
    return None


def monitor_name(display_id: int) -> str:
    for m in hyprland.monitors():
        if int(m["id"]) == display_id:
            return m["name"]
    raise RuntimeError(f"monitor {display_id} is gone")


def cursor_position() -> tuple[float, float]:
    return hyprland.cursor()
