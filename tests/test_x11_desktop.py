"""FREEFALL_X11=desktop: the user's own X11 session (Linux Mint). It drives with xdotool like the
virtual screen, but keeps every guard of a real desktop."""

import asyncio
import sys

import brain_host
import pytest
import test_gate_x11_focus as gate_cases

from freefall import front_window, hyprland, x11
from freefall.act import linux_open
from freefall.act.interrupt_x11 import Parser, xtest_ids
from freefall.commands import parse_line
from freefall.safety import gate as gate_module
from freefall.safety.gate import Verdict

LISTING = """⎡ Virtual core pointer                          id=2    [master pointer  (3)]
⎜   ↳ Virtual core XTEST pointer                id=4    [slave  pointer  (2)]
⎜   ↳ Logitech Mouse                            id=10   [slave  pointer  (2)]
⎣ Virtual core keyboard                         id=3    [master keyboard (2)]
    ↳ Virtual core XTEST keyboard               id=5    [slave  keyboard (3)]
    ↳ AT Translated Set 2 keyboard              id=11   [slave  keyboard (3)]
"""


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("FREEFALL_X11", "desktop")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "x")
    monkeypatch.setattr(front_window, "active_window", lambda: None)


def test_modes(desktop, monkeypatch):
    assert x11.active() and x11.desktop() and not x11.virtual()
    assert not hyprland.running()
    assert linux_open._x11_env() is None  # links and folders open in the user's session
    monkeypatch.setenv("FREEFALL_X11", "1")
    assert x11.active() and x11.virtual() and not x11.desktop()


def test_the_gate_still_asks_on_a_real_x11_desktop(desktop, monkeypatch):
    brain_host.as_brain_host(monkeypatch, "linux")
    assert gate_cases._verdict().action == "confirm"
    assert gate_cases._quit(False).action == "confirm"


def _events(kind, source, detail):
    return [f"EVENT type 13 ({kind})", f"    device: 3 ({source})", f"    detail: {detail}", "    valuators:"]


def test_only_the_users_own_input_counts():
    own = xtest_ids(LISTING)
    assert own == {4, 5}
    p = Parser(own)
    assert [p.feed(line) for line in _events("RawKeyPress", 5, 9)] == [None] * 4  # xdotool's Esc
    assert (("key_down", 1)) in [p.feed(line) for line in _events("RawKeyPress", 11, 9)]  # the user's Esc
    assert ("mouse_down", None) in [p.feed(line) for line in _events("RawButtonPress", 10, 1)]
    assert ("scroll", None) in [p.feed(line) for line in _events("RawButtonPress", 10, 5)]
    assert ("mouse_move", None) in [p.feed(line) for line in _events("RawMotion", 10, 0)]
    assert [p.feed(line) for line in _events("RawKeyRelease", 11, 9)] == [None] * 4


@pytest.mark.parametrize("yes", [True, False])
def test_windows_confirmation_box(monkeypatch, yes):
    monkeypatch.setattr(gate_module.sys, "platform", "win32")
    monkeypatch.setenv("FREEFALL_CONFIRM", "desktop")
    asked, restored = [], []
    monkeypatch.setattr(front_window, "remember", lambda: 7)
    monkeypatch.setattr(front_window, "restore", restored.append)
    monkeypatch.setattr(front_window, "message_box_yes", lambda t, text, ms: asked.append(text) or yes)
    ok = asyncio.run(gate_module.terminal_confirm(parse_line("press return"), Verdict("confirm", "risk 0.90 >= 0.6")))
    assert ok is yes and len(asked) == 1 and "risco 0.90" in asked[0]
    assert restored == ([7] if yes else [])


def test_windows_confirmation_box_failure_is_a_no(monkeypatch):
    monkeypatch.setattr(gate_module.sys, "platform", "win32")
    monkeypatch.setenv("FREEFALL_CONFIRM", "desktop")
    monkeypatch.setattr(front_window, "remember", lambda: None)

    def broken(*_):
        raise OSError("no desktop")

    monkeypatch.setattr(front_window, "message_box_yes", broken)
    assert asyncio.run(gate_module.terminal_confirm(parse_line("press return"), Verdict("confirm", "x"))) is False


@pytest.fixture
def typed(desktop, monkeypatch):
    from freefall.act import x11_input

    calls = []
    monkeypatch.setattr(x11, "xdotool", lambda *a, **k: calls.append(("xdotool", *a)) or "")
    monkeypatch.setattr(x11_input.time, "sleep", lambda s: None)
    monkeypatch.setattr(x11_input.X11Backend, "_xmodmap", staticmethod(lambda lines: calls.append(("map", *lines))))
    backend = x11_input.X11Backend()
    backend._spare = [97, 103]
    calls.clear()
    return backend, calls


def test_accents_sit_on_spare_keys_before_they_are_typed(typed):
    backend, calls = typed
    backend._type("a\u00e7\u00e3o")
    assert calls == [("map", "keycode 97 = U00E7", "keycode 103 = U00E3"), ("xdotool", "type", "--delay", "8", "--", "a\u00e7\u00e3o")]
    calls.clear()
    backend._type("\u00e7\u00e3\u00e9!")  # one more character than there are spare keys
    assert "".join(c[-1] for c in calls if c[0] == "xdotool") == "\u00e7\u00e3\u00e9!"
    backend.close()
    assert calls[-1] == ("map", "keycode 97 =")


def test_moves_do_not_wait_on_a_real_desktop(typed):
    from freefall.act.events import OSEvent

    backend, calls = typed
    backend.post(OSEvent("mouse_move", x=5, y=6))
    assert calls == [("xdotool", "mousemove", "5", "6")]


@pytest.mark.parametrize(
    "line, el, runs",
    [
        ('type "a b"', {"role": "AXTextField", "subrole": ""}, True),
        ('type "a b"', {"role": "AXSecureTextField", "subrole": "secure"}, False),
        ('type "a b"', {"role": "AXButton", "subrole": ""}, False),
        ('type "a b"', None, False),
        ('type "a\\nb"', {"role": "AXTextField", "subrole": ""}, False),
        ("press return", {"role": "AXTextField", "subrole": ""}, False),
    ],
)
def test_text_runs_only_in_a_field_read_after_the_click(desktop, line, el, runs):
    from types import SimpleNamespace

    from freefall.brain.loop import Brain

    fake = SimpleNamespace(client_focus=lambda: el, gate=SimpleNamespace(held_keys=set))
    v = Verdict("confirm", "the focused element is unknown")
    assert asyncio.run(Brain._typing_in_a_known_field(fake, parse_line(line), v)) is runs
