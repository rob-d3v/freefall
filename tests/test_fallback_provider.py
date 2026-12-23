"""fallback: chain of planners (providers/fallback.py)."""

from __future__ import annotations

import asyncio

import pytest

from freefall.providers import fallback, get_provider
from freefall.providers.base import ProviderError, ProviderSwitched


class Stub:
    def __init__(self, name, space="pixels", fail=None, text="click 1 2\n", after_first=False):
        self.name = name
        self.coordinate_space = space
        self.supports_images = True
        self.fail = fail
        self.text = text
        self.after_first = after_first
        self.calls = 0

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.calls += 1
        if self.fail and not self.after_first:
            raise self.fail
        yield self.text
        if self.fail:
            raise self.fail


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(fallback, "STATE_PATH", tmp_path / "fallback.json")


def chain(*stubs):
    p = fallback.FallbackProvider([s.name for s in stubs])
    p._built.update({s.name: s for s in stubs})
    p.index = p._first_available()
    return p


async def collect(p):
    return "".join([d async for d in p.stream([])])


def test_spec_builds_and_takes_first_member():
    p = get_provider("fallback:gemini:gemini-4-hydrogen|openrouter:google/gemini-3.1-flash-lite")
    assert p.name == "gemini:gemini-4-hydrogen"
    assert p.coordinate_space == "norm1000"


def test_no_credit_moves_on_in_same_space_and_remembers():
    a = Stub("gemini:a", "norm1000", fail=ProviderError("HTTP 402 from x: prepayment credits are depleted"))
    b = Stub("openrouter:b", "norm1000")
    p = chain(a, b)
    assert asyncio.run(collect(p)) == "click 1 2\n"
    assert p.name == "openrouter:b"
    assert fallback.paused_until("gemini:a") > 0
    # A new run starts at the member that works.
    q = chain(Stub("gemini:a", "norm1000"), Stub("openrouter:b", "norm1000"))
    assert q.name == "openrouter:b"


def test_other_space_asks_brain_to_plan_again():
    a = Stub("gemini:a", "norm1000", fail=ProviderError("HTTP 429 from x: rate limit"))
    b = Stub("omniroute:b", "pixels")
    p = chain(a, b)
    with pytest.raises(ProviderSwitched):
        asyncio.run(collect(p))
    assert p.coordinate_space == "pixels"
    assert asyncio.run(collect(p)) == "click 1 2\n"
    assert b.calls == 1


def test_failure_after_first_word_is_not_replayed():
    a = Stub("gemini:a", fail=ProviderError("HTTP 500 boom"), after_first=True)
    b = Stub("openrouter:b")
    p = chain(a, b)
    with pytest.raises(ProviderError):
        asyncio.run(collect(p))
    assert b.calls == 0


def test_every_member_failing_raises():
    a = Stub("gemini:a", fail=ProviderError("HTTP 503"))
    b = Stub("openrouter:b", fail=ProviderError("HTTP 503"))
    p = chain(a, b)
    with pytest.raises(ProviderError, match="every planner"):
        asyncio.run(collect(p))


def test_empty_reply_counts_as_failure():
    a = Stub("gemini:a", text="")
    b = Stub("openrouter:b")
    p = chain(a, b)
    assert asyncio.run(collect(p)) == "click 1 2\n"


def test_classify():
    assert fallback.classify(ProviderError("Gemini error: RESOURCE_EXHAUSTED: prepayment"))[1] == fallback.PAUSE_NO_CREDIT
    gemini_402 = "Gemini error: RESOURCE_EXHAUSTED: Your prepayment credits are depleted. ... higher rate limits."
    assert fallback.classify(ProviderError(gemini_402))[1] == fallback.PAUSE_NO_CREDIT
    assert fallback.classify(ProviderError("HTTP 429 from x"))[1] == fallback.PAUSE_RATE_LIMIT
    assert fallback.classify(ProviderError("Gemini error: RESOURCE_EXHAUSTED"))[1] == fallback.PAUSE_RATE_LIMIT
    codex_plan = "Codex error: You’ve hit your usage limit. Upgrade to Plus to continue using Codex, or try again at Dec 21st, 2026 8:00 PM."
    assert fallback.classify(ProviderError(codex_plan))[1] == fallback.PAUSE_NO_CREDIT
    assert fallback.classify(ProviderError("HTTP 502 from x"))[1] == fallback.PAUSE_TRANSIENT


def test_one_empty_reply_is_retried_before_leaving_the_planner():
    class OnceEmpty(Stub):
        async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
            self.calls += 1
            if self.calls > 1:
                yield self.text

    a, b = OnceEmpty("openrouter:a"), Stub("openrouter:b")
    p = chain(a, b)
    assert asyncio.run(collect(p)) == "click 1 2\n"
    assert (a.calls, b.calls) == (2, 0) and not fallback.paused_until("openrouter:a")
