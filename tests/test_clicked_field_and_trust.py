"""A pixel click on a browser page names no element (Chrome gives no AT-SPI
focus), so typing with a space after it asked and a run with nobody to answer
stopped (2026-12-17, "Sala do desenvolvimento"). The click now stands for a
text field; Space and Return wait until some typing went in. Plus the trust
level: FREEFALL_CONFIAR words of the active window skip the OK for spaced text
whose only reason to ask is the unknown focus."""

import asyncio
import sys

import pytest

from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate

from test_brain import make

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux focus inference")


def brain_in_browser(monkeypatch, in_browser=True):
    brain, _, _, _ = make('done "x"\n')
    monkeypatch.setattr(brain, "_in_browser", lambda: in_browser)
    monkeypatch.setattr(brain, "client_focus", lambda: None)
    return brain


def plan(brain, line):
    return brain._plan(parse_line(line))


def test_spaced_text_after_a_page_click_has_a_text_field_focus(monkeypatch):
    brain = brain_in_browser(monkeypatch)
    plan(brain, "click 640 305 left")
    out = plan(brain, 'type "Sala do desenvolvimento"')
    assert [e["role"] for e in out["targets"]] == ["AXTextField"]


def test_return_and_space_wait_for_typing_into_the_clicked_field(monkeypatch):
    brain = brain_in_browser(monkeypatch)
    plan(brain, "click 640 305 left")
    assert plan(brain, "press return")["targets"] == []  # unknown: asks
    plan(brain, "click 640 305 left")
    assert plan(brain, 'type "x\\ny"')["targets"] == []
    plan(brain, 'type "firevision"')
    assert plan(brain, "press return")["targets"]  # text went in: a field


def test_no_inference_outside_a_browser(monkeypatch):
    brain = brain_in_browser(monkeypatch, in_browser=False)
    plan(brain, "click 640 305 left")
    assert plan(brain, 'type "a b"')["targets"] == []


def test_tab_drops_the_inferred_field(monkeypatch):
    brain = brain_in_browser(monkeypatch)
    plan(brain, "click 640 305 left")
    plan(brain, 'type "a\\tb"')
    assert plan(brain, 'type "c d"')["targets"] == []


# ------------------------------------------------ trust level
def gate(monkeypatch, trust, title="Dispositivos - FireVision - Google Chrome"):
    from freefall import hyprland

    monkeypatch.setattr(hyprland, "running", lambda: True)
    monkeypatch.setattr(hyprland, "active_window", lambda: {"class": "google-chrome", "title": title, "address": "0x1"})
    return SafetyGate(None, trust=trust)


def verdict(g, text, reason="the focused element is unknown"):
    from freefall.safety.gate import Verdict

    return g.ordered_verdict(parse_line(text), Verdict("confirm", reason))


def test_trusted_window_skips_the_unknown_focus_ok_for_spaced_text(monkeypatch):
    v = verdict(gate(monkeypatch, ["firevision"]), 'type "Sala do desenvolvimento"')
    assert v.action == "allow" and "trusted window" in v.reason


@pytest.mark.parametrize(
    "line, reason",
    [
        ("press return", "the focused element is unknown"),
        ('type "a b\\nc"', "the focused element is unknown"),
        ('type "pagar agora"', "risk 0.90 >= 0.6"),
        ('type "a b"', "target is button \"Delete\""),
    ],
)
def test_trust_never_covers_return_scores_or_risky_targets(monkeypatch, line, reason):
    assert verdict(gate(monkeypatch, ["firevision"]), line, reason).action == "confirm"


def test_other_windows_and_no_trust_still_ask(monkeypatch):
    assert verdict(gate(monkeypatch, ["firevision"], title="Gmail"), 'type "a b"').action == "confirm"
    assert verdict(gate(monkeypatch, []), 'type "a b"').action == "confirm"
