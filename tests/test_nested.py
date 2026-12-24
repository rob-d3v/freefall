"""Agent space (freefall/nested.py): a second desktop answering like Hyprland."""

import json
import os
import socket
import struct
import threading

import pytest

from freefall import hyprland, nested
from freefall.act import linux_open, wayland_input

REAL_RUNNING = hyprland.running  # conftest replaces it for every test

TREE = {
    "type": "root", "id": 1, "focus": [2], "nodes": [
        {"type": "output", "id": 2, "focus": [4, 3], "nodes": [
            {"type": "workspace", "id": 3, "name": "1", "focus": [5, 6], "nodes": [
                {"type": "con", "id": 6, "pid": 60, "app_id": "foot", "name": "shell", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}},
                {"type": "con", "id": 5, "pid": 50, "app_id": "google-chrome", "name": "Mail", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}},
            ]},
            {"type": "workspace", "id": 4, "name": "2", "focus": [7], "nodes": [], "floating_nodes": [
                {"type": "floating_con", "id": 7, "pid": 70, "focused": True, "name": "Open File", "window_properties": {"class": "Zenity"}, "rect": {"x": 1, "y": 2, "width": 3, "height": 4}},
            ]},
        ]},
    ],
}  # fmt: skip


@pytest.fixture
def space(monkeypatch):
    sent = []

    def fake(*args):
        sent.append(args)
        return json.dumps(TREE) if args == ("-t", "get_tree") else "[]"

    monkeypatch.setattr(nested.sys, "platform", "linux")
    monkeypatch.setenv("FREEFALL_ESPACO", "1")
    monkeypatch.setenv("SWAYSOCK", "/x")
    monkeypatch.delenv("FREEFALL_ESPACO_ABRIR", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-9")
    monkeypatch.delenv("FREEFALL_X11", raising=False)
    monkeypatch.setattr(nested, "swaymsg", fake)
    return sent


def test_off_unless_asked(monkeypatch):
    monkeypatch.setenv("SWAYSOCK", "/x")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.delenv("FREEFALL_ESPACO", raising=False)
    assert not nested.active()


def test_windows_and_focus(space):
    assert REAL_RUNNING()
    assert [w["class"] for w in hyprland.windows()] == ["Zenity", "google-chrome", "foot"]
    assert hyprland.active_window()["title"] == "Open File"
    hyprland.run_action("focus", "mail")
    assert space[-1] == ("[con_id=5] focus",)


def test_actions_stay_in_the_space(space, monkeypatch):
    monkeypatch.setattr(hyprland, "_run", lambda *a, **k: pytest.fail("touched the user's Hyprland"))
    for action, arg in [("workspace", "3"), ("move-to", "+1"), ("close", ""), ("focus-dir", "l")]:
        hyprland.run_action(action, arg)
    assert space[-4:] == [
        ("workspace number 3",),
        ("move container to workspace next, workspace next",),
        ("kill",),
        ("focus left",),
    ]
    for bad in ("exec foot", "3; exit", ""):
        with pytest.raises(hyprland.HyprlandError):
            hyprland.run_action("workspace", bad)
    with pytest.raises(hyprland.HyprlandError):
        hyprland.run_action("exec", "foot")


def test_links_use_the_space_browser(space, monkeypatch):
    ran = []
    monkeypatch.setattr(linux_open, "_spawn", ran.append)
    monkeypatch.setenv("FREEFALL_ESPACO_PERFIL", "/p")
    linux_open.open_target("https://example.com/")
    assert ran[0][-1] == "https://example.com/" and "--user-data-dir=/p" in ran[0]
    monkeypatch.setattr(linux_open, "find_app", lambda t: "google-chrome.desktop")
    linux_open.open_target("Chrome")
    assert "--user-data-dir=/p" in ran[1]


class FakeCompositor(threading.Thread):
    """Enough of a Wayland server to record what the devices send."""

    def __init__(self, path, names):
        super().__init__(daemon=True)
        self.names, self.requests = names, []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(1)

    def run(self):
        conn, _ = self.server.accept()
        buf = b""
        while data := conn.recv(65536):
            buf += data
            while len(buf) >= 8:
                obj, head = struct.unpack_from("<II", buf)
                size = head >> 16
                if len(buf) < size:
                    break
                body, buf = buf[8:size], buf[size:]
                self.requests.append((obj, head & 0xFFFF, body))
                if (obj, head & 0xFFFF) == (1, 1):
                    for i, name in enumerate(self.names):
                        ev = struct.pack("<I", i + 1) + wayland_input._string(name) + struct.pack("<I", 1)
                        conn.sendall(struct.pack("<II", 2, (8 + len(ev)) << 16) + ev)
                if (obj, head & 0xFFFF) == (1, 0):
                    conn.sendall(body + struct.pack("<II", 12 << 16, 0))


@pytest.mark.skipif(not hasattr(socket, "send_fds"), reason="needs Unix sockets")
def test_devices_speak_wayland(tmp_path, monkeypatch):
    path = str(tmp_path / "w")
    server = FakeCompositor(path, wayland_input.WaylandDevices.NEEDS)
    server.start()
    monkeypatch.setenv("WAYLAND_DISPLAY", path)
    dev = wayland_input.WaylandDevices(b"xkb_keymap {}")
    dev.move(5000, 20, 1920, 1080)
    dev.button(0x110, True)
    dev.wheel(0, 3)
    dev.key(30, True, 4)
    sent = [(op, body) for obj, op, body in server.requests if obj == dev.pointer]
    assert struct.unpack("<IIIII", sent[0][1])[1:] == (1919, 20, 1920, 1080)
    assert struct.unpack("<III", sent[2][1])[1:] == (0x110, 1)
    assert struct.unpack("<IIii", sent[5][1])[1:] == (0, 3 * 15 * 256, 3)
    keys = [(op, body) for obj, op, body in server.requests if obj == dev.keyboard]
    assert struct.unpack("<III", keys[1][1])[1:] == (30, 1)
    assert struct.unpack("<IIII", keys[2][1]) == (4, 0, 0, 0)
    dev.close()


@pytest.mark.skipif(not hasattr(socket, "send_fds"), reason="needs Unix sockets")
def test_a_desktop_without_virtual_devices_is_refused(tmp_path, monkeypatch):
    path = str(tmp_path / "w")
    FakeCompositor(path, ("wl_seat",)).start()
    monkeypatch.setenv("WAYLAND_DISPLAY", path)
    with pytest.raises(RuntimeError, match="virtual_pointer"):
        wayland_input.WaylandDevices(b"")
    assert os.path.exists(path)


def test_a_launcher_can_open_the_browser(monkeypatch):
    monkeypatch.setenv("FREEFALL_ESPACO_ABRIR", "robos-espaco navegador")
    assert nested.browser_args("https://example.com/") == ["robos-espaco", "navegador", "https://example.com/"]


def test_turn_file_says_who_has_control(space, monkeypatch, tmp_path):
    turn = tmp_path / "controle"
    assert not nested.user_has_control()  # no file configured
    monkeypatch.setenv("FREEFALL_ESPACO_CONTROLE", str(turn))
    assert not nested.user_has_control()  # not written yet
    for text, user in (("agente", False), ("robson", True), ("chamando\tcode from the phone", True), ("", False)):
        turn.write_text(text)
        assert nested.user_has_control() is user


def test_executor_waits_for_its_turn_and_then_looks_again():
    import asyncio

    from freefall.act.events import OSEvent
    from freefall.act.executor import USER_HAD_CONTROL, ExecResult, Executor
    from freefall.clock import SessionClock

    class Shared:
        turns = [False, True, True, False]
        posted: list = []

        def user_has_control(self):
            return self.turns.pop(0) if self.turns else False

        def post(self, ev):
            self.posted.append(ev.kind)

    executor = Executor(Shared(), SessionClock(), live=True)
    res = ExecResult(command=type("C", (), {"verb": "click"})())
    res.events = [OSEvent("mouse_move", 1, 1), OSEvent("mouse_down", 1, 1), OSEvent("mouse_up", 1, 1)]
    asyncio.run(executor._post_events(res))
    assert executor.backend.posted == ["mouse_move"]
    assert res.error == USER_HAD_CONTROL
    assert executor.backend.turns == []
