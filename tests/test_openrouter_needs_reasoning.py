"""robOS: gpt-6 plans with low reasoning; the others keep it off."""

import pytest

from freefall.config import Config
from freefall.providers.openrouter import create


@pytest.mark.parametrize(
    "model, reasoning",
    [
        ("openai/gpt-6-luna", {"effort": "low", "exclude": True}),
        ("google/gemini-3.1-flash-lite", {"enabled": False}),
    ],
)
def test_reasoning_by_model(monkeypatch, model, reasoning):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    assert create(model, Config()).payload([], [], 600)["reasoning"] == reasoning
