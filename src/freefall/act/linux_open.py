"""`open` on Linux: an app by its menu name, a folder, or an http(s)/mailto link.

Apps come from the .desktop entries the launcher shows (XDG data dirs,
NoDisplay and Hidden skipped), matched by Name, then file id, then
GenericName/Keywords. They start detached through `uwsm-app` when present
(Omarchy), else `gtk-launch`. Links and folders go to `xdg-open`. Nothing
runs through a shell, and a name never becomes a command line.
"""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
from pathlib import Path

from .. import nested
from ..open_links import SCHEME, link_error


def _data_dirs() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    rest = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return [home, *(Path(d) for d in rest if d)]


def desktop_entries() -> dict[str, dict]:
    """desktop id -> {name, generic, keywords}; earlier dirs win."""
    out: dict[str, dict] = {}
    for base in _data_dirs():
        apps = base / "applications"
        if not apps.is_dir():
            continue
        for f in sorted(apps.rglob("*.desktop")):
            did = str(f.relative_to(apps)).replace("/", "-")
            if did in out:
                continue
            cp = configparser.RawConfigParser(strict=False, interpolation=None)
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except (KeyError, configparser.Error, UnicodeDecodeError):
                continue
            if e.get("Type", "Application") != "Application":
                continue
            if e.get("NoDisplay", "").lower() == "true" or e.get("Hidden", "").lower() == "true":
                out[did] = None  # masks lower-priority copies
                continue
            out[did] = {
                "name": e.get("Name", ""),
                "generic": e.get("GenericName", ""),
                "keywords": e.get("Keywords", ""),
            }
    return {k: v for k, v in out.items() if v}


def find_app(name: str) -> str | None:
    want = name.strip().lower().removesuffix(".desktop")
    entries = desktop_entries()
    tests = (
        lambda did, e: e["name"].lower() == want,
        lambda did, e: did.lower().removesuffix(".desktop") == want,
        lambda did, e: did.lower().removesuffix(".desktop").split(".")[-1] == want,
        lambda did, e: e["name"].lower().startswith(want),
        lambda did, e: want in e["name"].lower(),
        lambda did, e: want in e["generic"].lower() or want in e["keywords"].lower().split(";"),
    )
    for test in tests:
        for did, e in sorted(entries.items()):
            if test(did, e):
                return did
    return None


def _virtual_env() -> dict[str, str] | None:
    """The environment for an app opened off the user's desktop, or None."""
    return nested.app_env() if nested.active() else _x11_env()


def _x11_env() -> dict[str, str] | None:
    """X11 mode (freefall/x11.py): the app must open on the virtual X screen,
    so the Wayland and Hyprland variables of the user's session are dropped."""
    from .. import x11

    if not x11.active():
        return None
    env = {k: v for k, v in os.environ.items() if k not in {"WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"}}
    env.update(GDK_BACKEND="x11", QT_QPA_PLATFORM="xcb", ELECTRON_OZONE_PLATFORM_HINT="x11")
    return env


def _spawn(args: list[str]) -> None:
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=_virtual_env(),
    )


def _open_nested(text: str) -> str:
    """`open` in the agent space (freefall/nested.py): links and browsers use
    that space's own browser, never the one running on the user's desktop."""
    if SCHEME.match(text):
        if err := link_error(text):
            raise ValueError(err)
        _spawn(nested.browser_args(text))
        return text
    path = Path(os.path.expanduser(text))
    if path.is_absolute() and path.is_dir():
        _spawn(["gio", "open", str(path)])
        return str(path)
    did = find_app(text)
    if did is None:
        raise ValueError(f"no app named {text!r} in the launcher")
    if did.lower().startswith(nested.BROWSERS):
        _spawn(nested.browser_args())
    else:
        _spawn(["gtk-launch", did.removesuffix(".desktop")])
    return did


def open_target(text: str) -> str:
    text = text.strip()
    if nested.active():
        return _open_nested(text)
    x11_mode = _x11_env() is not None
    if SCHEME.match(text) and x11_mode:
        # xdg-open hands a link to the browser already running on the
        # user's desktop: it would open there, not on the virtual screen.
        raise ValueError("X11 mode: links do not open with open; use the address bar of a browser on this screen")
    if SCHEME.match(text):
        if err := link_error(text):
            raise ValueError(err)
        _spawn(["xdg-open", text])
        return text
    path = Path(os.path.expanduser(text))
    if path.is_absolute() and path.is_dir() and x11_mode:
        raise ValueError("X11 mode: folders do not open with open; use a terminal on this screen")
    if path.is_absolute() and path.is_dir():
        _spawn(["xdg-open", str(path)])
        return str(path)
    did = find_app(text)
    if did is None:
        raise ValueError(f"no app named {text!r} in the launcher")
    if shutil.which("uwsm-app") and not x11_mode:  # uwsm-app starts it in the user's session
        _spawn(["uwsm-app", "--", did])
    else:
        _spawn(["gtk-launch", did.removesuffix(".desktop")])
    return did
