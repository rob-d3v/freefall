"""Typing on Hyprland must not press Backspace or Tab, and must not loop (robOS 23/12)."""

import asyncio

import pytest

from freefall.act.hyprland_input import WTYPE_SAFE_CHARS, wtype_chunks, wtype_command
from test_brain import _live, _screen_moves_after_each_action


@pytest.mark.parametrize("text", ["support@example.solutions", "ação é ótima, 100% \"ok\"", "aaaa", "x", "".join(map(chr, range(33, 127)))])
def test_no_piece_reaches_the_backspace_slot(text):
    chunks = wtype_chunks(text)
    assert "".join(chunks) == text
    assert all(0 < len(set(c)) <= WTYPE_SAFE_CHARS for c in chunks)


def test_empty_text_types_nothing():
    assert wtype_chunks("") == []


def test_the_esc_slot_goes_to_a_shift_tap_and_text_is_never_an_option():
    cmd = wtype_command("-k Return")
    assert cmd[1:3] == ["-k", "Shift_L"] and cmd[-2:] == ["--", "-k Return"]


def test_same_text_over_and_over_stops_even_when_the_screen_moves():
    turns = [f'click {n} 375\ntype "someone@example.com"\n' for n in range(1, 9)]
    brain, provider, _, _ = _live(turns, max_turns=8)
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("fill the field"))
    assert result.status == "stuck" and result.turns == 4
    assert "someone@example.com" not in result.error
    assert "3 turns in a row" in provider.calls[3]["messages"][1].content


def test_different_texts_do_not_count():
    turns = [f'type "field number {n}"\n' for n in range(1, 7)]
    brain, _, _, _ = _live(turns, max_turns=6)
    _screen_moves_after_each_action(brain)
    assert asyncio.run(brain.run("fill the form")).status != "stuck"
