"""FREEFALL_SUAVE=1: the pointer glides to its target; off, it jumps as before."""

import pytest

from freefall import hyprland


@pytest.fixture
def moves(monkeypatch):
    seen = []
    monkeypatch.setattr(hyprland, "cursor", lambda: (0.0, 0.0))
    monkeypatch.setattr(hyprland, "move_cursor", lambda x, y: seen.append((x, y)))
    monkeypatch.setattr(hyprland.time, "sleep", lambda s: None)
    return seen


def test_off_by_default(moves, monkeypatch):
    monkeypatch.delenv("FREEFALL_SUAVE", raising=False)
    hyprland.glide_cursor(300, 100)
    assert moves == [(300, 100)]


def test_glides_in_a_straight_line_and_lands_exactly(moves, monkeypatch):
    monkeypatch.setenv("FREEFALL_SUAVE", "1")
    hyprland.glide_cursor(300, 100)
    assert len(moves) == hyprland.GLIDE_STEPS and moves[-1] == (300, 100)
    assert all(abs(x - 3 * y) < 1e-6 for x, y in moves)
    assert moves == sorted(moves)
    moves.clear()
    hyprland.glide_cursor(2, 1)  # already there
    assert moves == [(2, 1)]
