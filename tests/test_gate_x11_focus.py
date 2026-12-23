"""On the virtual X screen (--fora) there is no accessibility tree: a plain Return must not be
denied just because the focus is unknown; on the real desktop it still asks."""

import asyncio
import sys

import pytest

from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate

from test_gate_round3 import FakeDecider


def _verdict():
    gate = SafetyGate(FakeDecider({"risk": 0}), platform="linux")
    return asyncio.run(gate.check(parse_line("press return")))


def test_return_asks_on_the_real_desktop(monkeypatch):
    monkeypatch.delenv("FREEFALL_X11", raising=False)
    assert _verdict().action == "confirm"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Xvfb is Linux only")
def test_return_is_allowed_on_xvfb_when_risk_is_low(monkeypatch):
    monkeypatch.setenv("FREEFALL_X11", "1")
    monkeypatch.setenv("DISPLAY", ":99")
    assert _verdict().action == "allow"


def _quit(confirmations):
    gate = SafetyGate(FakeDecider({"risk": 0}), platform="linux", confirmations=confirmations)
    return asyncio.run(gate.check(parse_line("press ctrl+q")))


def test_quit_shortcut_still_asks_on_the_real_desktop_without_confirmations(monkeypatch):
    monkeypatch.delenv("FREEFALL_X11", raising=False)
    assert _quit(False).action == "confirm"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Xvfb is Linux only")
def test_quit_shortcut_runs_on_xvfb_without_confirmations(monkeypatch):
    monkeypatch.setenv("FREEFALL_X11", "1")
    monkeypatch.setenv("DISPLAY", ":99")
    assert _quit(False).action == "allow"
