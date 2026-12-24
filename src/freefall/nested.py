"""Agent space: a second, separate desktop (sway) with its own mouse, keyboard
and windows, so a run never touches the user's Hyprland session.

FREEFALL_ESPACO=1 with SWAYSOCK and WAYLAND_DISPLAY of that sway turns it on.
The rest of Freefall reads the desktop through freefall/hyprland.py; this
module answers the same questions (monitors, clients, active window...) in
the same shape, from `swaymsg`, so nothing else has to know the difference.
Input goes through act/wayland_input.py.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys

# sway does not report where the pointer is; only this process moves it.
_cursor: tuple[float, float] = (960.0, 540.0)


def active() -> bool:
    return (
        sys.platform.startswith("linux")
        and os.environ.get("FREEFALL_ESPACO") == "1"
        and bool(os.environ.get("SWAYSOCK"))
        and bool(os.environ.get("WAYLAND_DISPLAY"))
    )


def user_has_control() -> bool:
    """The user took the space's mouse and keyboard (or was asked to): the run
    must neither act nor look. FREEFALL_ESPACO_CONTROLE names a file whose
    first word says whose turn it is; anything but "agente" is the user."""
    path = os.environ.get("FREEFALL_ESPACO_CONTROLE")
    if not path or not active():
        return False
    try:
        with open(path, encoding="utf-8") as f:
            words = f.read().split()
    except OSError:
        return False
    return bool(words) and words[0] != "agente"


def swaymsg(*args: str) -> str:
    from .hyprland import HyprlandError

    try:
        done = subprocess.run(["swaymsg", "-r", *args], capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise HyprlandError(f"agent space did not answer: {exc}") from None
    if done.returncode != 0:
        raise HyprlandError(f"agent space: {(done.stderr or done.stdout).strip()[:200]}")
    return done.stdout


def cursor() -> tuple[float, float]:
    return _cursor


def set_cursor(x: float, y: float) -> None:
    global _cursor
    _cursor = (float(x), float(y))


def _views() -> list[dict]:
    """Every window, with its workspace and the most recently focused first."""
    out: list[dict] = []

    def walk(node: dict, ws: dict | None) -> None:
        if node.get("type") == "workspace":
            ws = node
        kids = (node.get("nodes") or []) + (node.get("floating_nodes") or [])
        if node.get("pid") and not kids:
            out.append({**node, "_ws": ws or {}})
            return
        order = {i: n for n, i in enumerate(node.get("focus") or [])}
        for kid in sorted(kids, key=lambda k: order.get(k["id"], 999)):
            walk(kid, ws)

    walk(json.loads(swaymsg("-t", "get_tree")), None)
    out.sort(key=lambda v: not v.get("focused"))
    return out


def _client(view: dict, i: int) -> dict:
    r = view.get("rect") or {}
    cls = view.get("app_id") or (view.get("window_properties") or {}).get("class") or ""
    return {
        "address": str(view["id"]),
        "class": cls,
        "title": view.get("name") or "",
        "workspace": {"name": view["_ws"].get("name")},
        "monitor": 0,
        "pid": view.get("pid"),
        "at": [r.get("x"), r.get("y")],
        "size": [r.get("width"), r.get("height")],
        "floating": view.get("type") == "floating_con",
        "focusHistoryID": i,
    }


def query(what: str):
    """The answers hyprland.query() gives, for this desktop."""
    if what == "monitors":
        return [
            {
                "id": i,
                "name": o["name"],
                "x": o["rect"]["x"],
                "y": o["rect"]["y"],
                "width": o["current_mode"]["width"],
                "height": o["current_mode"]["height"],
                "scale": o.get("scale") or 1.0,
                "focused": bool(o.get("focused")),
            }
            for i, o in enumerate(json.loads(swaymsg("-t", "get_outputs")))
            if o.get("active")
        ]
    if what == "clients":
        return [_client(v, i) for i, v in enumerate(_views())]
    if what == "activewindow":
        return next((_client(v, 0) for v in _views() if v.get("focused")), {})
    if what == "activeworkspace":
        ws = next((w for w in json.loads(swaymsg("-t", "get_workspaces")) if w.get("focused")), {})
        return {"name": ws.get("name"), "monitor": ws.get("output")}
    if what == "cursorpos":
        return {"x": _cursor[0], "y": _cursor[1]}
    raise ValueError(f"unknown query {what!r}")


_DIRS = {"l": "left", "r": "right", "u": "up", "d": "down"}
_WORKSPACE = {"+1": "next", "e+1": "next", "-1": "prev", "e-1": "prev"}
_SIMPLE = {
    "fullscreen": "fullscreen toggle",
    "float": "floating toggle",
    "center": "move position center",
    "pin": "sticky toggle",
    "close": "kill",
}


def command(action: str, arg: str) -> str:
    """The sway command for one already validated `hypr` action."""
    if action in ("workspace", "move-to"):
        target = _WORKSPACE.get(arg) or f"number {int(arg)}"
        go = f"workspace {target}"
        return go if action == "workspace" else f"move container to {go}, {go}"
    if action == "focus":
        return f"[con_id={int(arg)}] focus"
    if action == "focus-dir":
        return f"focus {_DIRS[arg]}"
    if action == "monitor":
        return "focus output " + (_DIRS.get(arg) or "left")
    return _SIMPLE[action]


def run(action: str, arg: str = "") -> None:
    swaymsg(command(action, arg))


# -- opening things ----------------------------------------------------------

BROWSERS = ("google-chrome", "chromium", "brave", "microsoft-edge", "vivaldi")


def browser_args(url: str | None = None) -> list[str]:
    """The browser of the agent space. It needs its own profile folder: with
    the user's, Chrome hands the page to the window already open on the
    user's desktop. An open one gets the page in the same window."""
    if launcher := os.environ.get("FREEFALL_ESPACO_ABRIR"):  # e.g. "robos-espaco navegador"
        return shlex.split(launcher) + ([url] if url else [])
    profile = os.environ.get("FREEFALL_ESPACO_PERFIL") or os.path.expanduser("~/.config/chrome-espaco")
    exe = os.environ.get("FREEFALL_ESPACO_NAVEGADOR") or "google-chrome-stable"
    args = [
        exe, f"--user-data-dir={profile}", "--ozone-platform=wayland", "--no-first-run",
        "--no-default-browser-check", "--mute-audio", "--disable-features=Vulkan", "--password-store=basic",
        "--hide-crash-restore-bubble",
    ]
    return args + ([url] if url else [])


def app_env() -> dict[str, str]:
    """Apps opened by the run must not see the user's compositor."""
    env = {k: v for k, v in os.environ.items() if k != "HYPRLAND_INSTANCE_SIGNATURE"}
    env["XDG_CURRENT_DESKTOP"] = "sway"
    return env
