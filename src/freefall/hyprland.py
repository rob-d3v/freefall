"""Hyprland compositor helpers: `hyprctl` JSON queries and dispatchers.

Pure wrappers around the `hyprctl` command line (no socket protocol of our
own), so the same calls work from a terminal for debugging. Coordinates are
Hyprland layout coordinates: logical pixels across all monitors, the same
space `movecursor` and `cursorpos` use.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

from . import nested

# What the planner may do with `hypr <action> [arg]`. Running programs
# (exec) and ending the session (exit) are not here: opening apps goes
# through `open`, which has its own rules. "close" asks first (it can lose work).
ACTIONS = {
    "workspace": "go to workspace N",
    "move-to": "send the focused window to workspace N (and follow it)",
    "focus": "focus a window by class or title words",
    "focus-dir": "move focus l, r, u or d",
    "monitor": "focus monitor l, r or a name",
    "fullscreen": "toggle fullscreen of the focused window",
    "float": "toggle floating of the focused window",
    "center": "center the focused (floating) window",
    "pin": "toggle pin of the focused floating window",
    "close": "close the focused window (asks first)",
}
CONFIRM_ACTIONS = frozenset({"close"})

class HyprlandError(RuntimeError):
    pass


def running() -> bool:
    """True inside a Hyprland session with hyprctl on PATH. False in X11
    mode (FREEFALL_X11=1): the run drives a virtual X screen, not Hyprland."""
    if os.environ.get("FREEFALL_X11") == "1" and os.environ.get("DISPLAY"):
        return False
    if nested.active():
        return True  # the agent space answers the same questions (freefall/nested.py)
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")) and shutil.which("hyprctl") is not None


def _run(args: list[str], timeout: float = 3.0) -> str:
    try:
        done = subprocess.run(["hyprctl", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise HyprlandError("hyprctl not found: is this a Hyprland session?") from None
    except subprocess.TimeoutExpired:
        raise HyprlandError(f"hyprctl {args[0]} timed out") from None
    if done.returncode != 0:
        raise HyprlandError(f"hyprctl {args[0]} failed: {(done.stderr or done.stdout).strip()[:200]}")
    return done.stdout


def query(what: str):
    """`hyprctl -j <what>` parsed: monitors, clients, activewindow, workspaces, cursorpos..."""
    if nested.active():
        return nested.query(what)
    out = _run(["-j", what])
    try:
        return json.loads(out)
    except ValueError:
        raise HyprlandError(f"hyprctl {what} did not answer JSON") from None


_LUA: bool | None = None


def lua_mode() -> bool:
    """Hyprland 0.55+ with a Lua config takes `hl.dsp.*(...)` expressions
    in `hyprctl dispatch`; older ones take `dispatcher args`."""
    global _LUA
    if _LUA is None:
        try:
            _LUA = _run(["dispatch", "hl.dsp.no_op()"]).strip() == "ok"
        except HyprlandError:
            _LUA = False
    return _LUA


def _check(out: str, what: str) -> None:
    out = out.strip()
    # hyprctl prints "ok" on success and the error text otherwise, still exit 0.
    if out and out != "ok":
        raise HyprlandError(f"{what}: {out[:200]}")


def dispatch(dispatcher: str, *args: str) -> None:
    """Classic dispatcher syntax (Hyprland before Lua)."""
    _check(_run(["dispatch", dispatcher, *[a for a in args if a]]), dispatcher)


def dispatch_lua(expr: str) -> None:
    """One `hl.dsp...` expression (Lua config)."""
    _check(_run(["dispatch", expr]), expr.split("(", 1)[0])


def _lua_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def monitors() -> list[dict]:
    return [m for m in query("monitors") if not m.get("disabled")]


def cursor() -> tuple[float, float]:
    p = query("cursorpos")
    return float(p["x"]), float(p["y"])


def move_cursor(x: float, y: float) -> None:
    if lua_mode():
        dispatch_lua(f"hl.dsp.cursor.move({{ x = {round(x)}, y = {round(y)} }})")
    else:
        dispatch("movecursor", str(round(x)), str(round(y)))


GLIDE_S, GLIDE_STEPS = 0.35, 30


def glide_cursor(x: float, y: float) -> None:
    """Move the pointer so the user can follow it: a straight line in a fixed
    0.35 s that starts and ends slowly, the same everywhere. A viewing
    preference (FREEFALL_SUAVE=1); off, the pointer jumps as always."""
    if os.environ.get("FREEFALL_SUAVE") == "1":
        try:
            x0, y0 = cursor()
        except (HyprlandError, KeyError, TypeError, ValueError):
            x0, y0 = x, y
        if abs(x - x0) + abs(y - y0) > 4:
            start = time.monotonic()
            for i in range(1, GLIDE_STEPS):
                t = i / GLIDE_STEPS
                k = t * t * (3 - 2 * t)
                move_cursor(x0 + (x - x0) * k, y0 + (y - y0) * k)
                time.sleep(max(0.0, start + GLIDE_S * t - time.monotonic()))
    move_cursor(x, y)


def windows() -> list[dict]:
    """Mapped windows, most useful fields only (for the planner and `focus`)."""
    out = []
    for c in query("clients"):
        if not c.get("mapped", True) or c.get("hidden"):
            continue
        out.append(
            {
                "address": c.get("address"),
                "class": c.get("class") or c.get("initialClass") or "",
                "title": c.get("title") or "",
                "workspace": (c.get("workspace") or {}).get("name"),
                "monitor": c.get("monitor"),
                "pid": c.get("pid"),
                "at": c.get("at"),
                "size": c.get("size"),
                "floating": c.get("floating"),
                "focus_history": c.get("focusHistoryID"),
            }
        )
    return out


def active_window() -> dict | None:
    w = query("activewindow")
    return w if isinstance(w, dict) and w.get("address") else None


def summary() -> str:
    """One short text block about the desktop, sent with each planner turn."""
    try:
        active = active_window() or {}
        ws = query("activeworkspace")
        lines = [f"Hyprland: workspace {ws.get('name')} on {ws.get('monitor')}"]
        lines.append(f"focused: {active.get('class', '-')} — {active.get('title', '-')[:80]}")
        if os.environ.get("FREEFALL_ESTADO"):
            # robOS draws its own notice while a run drives the screen.
            lines.append("note: the coloured frame around the screen and the Freefall notice at the top are your own run indicator; ignore them")
        for w in sorted(windows(), key=lambda w: w["focus_history"] if w["focus_history"] is not None else 99)[:12]:
            lines.append(f"  window class={w['class']} ws={w['workspace']} title={w['title'][:60]!r}")
        return "\n".join(lines)
    except HyprlandError as exc:
        return f"Hyprland: {exc}"


def find_window(words: str) -> dict | None:
    """The best window for `focus words`: class first, then title, most
    recently focused wins."""
    w = words.strip().lower()
    if not w:
        return None
    ranked = sorted(windows(), key=lambda c: c["focus_history"] if c["focus_history"] is not None else 99)
    for test in (
        lambda c: c["class"].lower() == w,
        lambda c: w in c["class"].lower(),
        lambda c: w in c["title"].lower(),
    ):
        for c in ranked:
            if test(c):
                return c
    return None


_DIRS = {"l": "l", "left": "l", "r": "r", "right": "r", "u": "u", "up": "u", "d": "d", "down": "d"}


def _run_nested(action: str, arg: str) -> str:
    """run_action for the agent space: the same arguments, checked the same way."""
    if action in ("workspace", "move-to"):
        if not (arg.isdigit() and 1 <= int(arg) <= 99) and arg not in ("+1", "-1", "e+1", "e-1"):
            raise HyprlandError("workspace takes a number from 1 to 99, +1 or -1")
    elif action == "focus":
        win = next((w for w in windows() if w.get("address") == arg[8:]), None) if arg.startswith("address:") else find_window(arg)
        if win is None:
            raise HyprlandError(f"no window matches {arg!r}")
        nested.run("focus", win["address"])
        return f"focus {win['class']} ({win['title'][:40]})"
    elif action in ("focus-dir", "monitor"):
        d = _DIRS.get(arg.lower())
        if d is None:
            raise HyprlandError(f"{action} takes l, r, u or d")
        arg = d
    nested.run(action, arg)
    return f"{action} {arg}".strip()


def run_action(action: str, arg: str = "") -> str:
    """Do one planner `hypr` action. Returns what was done, for the log."""
    if action not in ACTIONS:
        raise HyprlandError(f"unknown hypr action {action!r}; known: {', '.join(ACTIONS)}")
    arg = arg.strip()
    if nested.active():
        return _run_nested(action, arg)
    lua = lua_mode()
    if action in ("workspace", "move-to"):
        if not (arg.isdigit() and 1 <= int(arg) <= 99) and arg not in ("+1", "-1", "e+1", "e-1"):
            raise HyprlandError("workspace takes a number from 1 to 99, +1 or -1")
        if action == "workspace":
            if lua:
                dispatch_lua(f"hl.dsp.focus({{ workspace = {_lua_str(arg)}, on_current_monitor = true }})")
            else:
                dispatch("workspace", arg)
        else:
            if lua:
                dispatch_lua(f"hl.dsp.window.move({{ workspace = {_lua_str(arg)}, follow = true }})")
            else:
                dispatch("movetoworkspace", arg)
        return f"{action} {arg}"
    if action == "focus":
        win = next((w for w in windows() if w.get("address") == arg[8:]), None) if arg.startswith("address:") else find_window(arg)
        if win is None:
            raise HyprlandError(f"no window matches {arg!r}")
        if lua:
            dispatch_lua(f"hl.dsp.focus({{ window = {_lua_str('address:' + win['address'])} }})")
        else:
            dispatch("focuswindow", f"address:{win['address']}")
        return f"focus {win['class']} ({win['title'][:40]})"
    if action == "focus-dir":
        d = _DIRS.get(arg.lower())
        if d is None:
            raise HyprlandError("focus-dir takes l, r, u or d")
        dispatch_lua(f'hl.dsp.focus({{ direction = "{d}" }})') if lua else dispatch("movefocus", d)
        return f"focus-dir {d}"
    if action == "monitor":
        if not arg:
            raise HyprlandError("monitor takes l, r or a monitor name")
        target = _DIRS.get(arg.lower(), arg)
        dispatch_lua(f"hl.dsp.focus({{ monitor = {_lua_str(target)} }})") if lua else dispatch("focusmonitor", target)
        return f"monitor {target}"
    simple = {
        "fullscreen": ("hl.dsp.window.fullscreen()", ("fullscreen", "0")),
        "float": ("hl.dsp.window.float({ action = \"toggle\" })", ("togglefloating",)),
        "center": ("hl.dsp.window.center()", ("centerwindow",)),
        "pin": ("hl.dsp.window.pin()", ("pin",)),
        "close": ("hl.dsp.window.close()", ("killactive",)),
    }
    expr, classic = simple[action]
    dispatch_lua(expr) if lua else dispatch(*classic)
    return action


def check_action(action: str) -> str:
    """'ok', 'confirm' or 'deny' for a planner `hypr` line."""
    if action in CONFIRM_ACTIONS:
        return "confirm"
    return "ok" if action in ACTIONS else "deny"
