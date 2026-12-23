"""The window in front, on Hyprland, on an X11 desktop and on Windows.

`active_window()` gives {"class", "title", "pid", "address"} or None. On
Windows "class" is the program's file name (chrome.exe, msedge.exe), which is
what names a browser. `remember` / `restore` put the keyboard back where it
was after a confirmation window took it. Everything here fails soft.
"""

from __future__ import annotations

import sys


def _x11_window() -> dict | None:
    from . import x11

    wid = x11.xdotool("getactivewindow", timeout=2).strip()
    if not wid.isdigit():
        return None
    out = {"address": wid, "class": "", "title": "", "pid": None}
    for key, command in (("title", "getwindowname"), ("pid", "getwindowpid"), ("class", "getwindowclassname")):
        try:
            out[key] = x11.xdotool(command, wid, timeout=2).strip()
        except (OSError, ValueError):
            pass  # a window without that property, or an xdotool older than getwindowclassname
    out["pid"] = int(out["pid"]) if (out["pid"] or "").isdigit() else None
    if not out["class"] and out["pid"]:
        try:
            with open(f"/proc/{out['pid']}/comm", encoding="utf-8") as f:
                out["class"] = f.read().strip()
        except OSError:
            pass
    return out


def _user32():
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    return u


def _windows_window() -> dict | None:
    import ctypes
    from ctypes import wintypes

    u = _user32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    title = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, title, len(title))
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    name = ""
    handle = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        try:
            path = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(path))
            if k.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                name = path.value.rsplit("\\", 1)[-1]
        finally:
            k.CloseHandle(handle)
    return {"address": int(hwnd), "class": name, "title": title.value, "pid": pid.value or None}


def active_window() -> dict | None:
    try:
        if sys.platform == "win32":
            return _windows_window()
        if not sys.platform.startswith("linux"):
            return None
        from . import hyprland, x11

        if x11.desktop():
            return _x11_window()
        return hyprland.active_window() if hyprland.running() else None
    except Exception:
        return None


def remember():
    """What `restore` needs to give the keyboard back, or None."""
    return (active_window() or {}).get("address")


def restore(address) -> None:
    try:
        if sys.platform == "win32":
            _user32().SetForegroundWindow(address)
            return
        from . import hyprland, x11

        if x11.desktop():
            x11.xdotool("windowactivate", "--sync", str(address), timeout=3)
        else:
            hyprland.run_action("focus", f"address:{address}")
    except Exception:
        pass


def message_box_yes(title: str, text: str, timeout_ms: int) -> bool:
    """Windows only: a Yes/No box above every window; True only on Yes."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    box = u.MessageBoxTimeoutW
    box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD]
    box.restype = ctypes.c_int
    # YESNO | ICONWARNING | DEFBUTTON2 | SYSTEMMODAL | SETFOREGROUND | TOPMOST
    flags = 0x4 | 0x30 | 0x100 | 0x1000 | 0x10000 | 0x40000
    return box(None, text, title, flags, 0, timeout_ms) == 6  # IDYES
