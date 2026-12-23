"""A chain of planners: the first one that answers plans the turn.

    provider = "fallback:gemini:gemini-4-hydrogen|omniroute:openrouter/openai/gpt-6-luna|openrouter:google/gemini-3.1-flash-lite"

Members are full provider specs separated by `|`, tried in order. A member
that fails before its first word (no credit, 402/429, 5xx, network, empty
reply, missing key) is set aside for a while and the next one plans the
same turn. The pause is written to ~/.cache/freefall/fallback.json, so the
next run starts straight at a member that works instead of paying a failed
request each time; once the pause ends the first member is tried again.

A failure after the first word is the turn's error as usual: half a plan is
never replayed by another model.

Members may point in different coordinate spaces (Gemini writes a 0-1000
grid, GPT writes pixels). The brain builds its prompt in the space of the
member in use, so a switch to a member with another space raises
ProviderSwitched before any text and the brain plans the turn again with the
prompt for the new member.
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import aclosing
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

from ..commands import PIXELS
from .base import Frame, Message, ProviderError, ProviderSwitched, ToolSpec

SEPARATOR = "|"
STATE_PATH = Path(os.environ.get("FREEFALL_FALLBACK_STATE", Path.home() / ".cache" / "freefall" / "fallback.json"))

# Seconds a member stays aside after each kind of failure.
PAUSE_NO_CREDIT = 6 * 3600  # credits/quota gone, key refused: a top-up takes a person
PAUSE_RATE_LIMIT = 120
PAUSE_TRANSIENT = 60  # 5xx, network, empty reply


NO_CREDIT_MARKS = (
    "402",
    "credits are depleted",
    "insufficient credits",
    "insufficient_quota",
    "prepayment",
    "billing",
    "quota",
    "not allowed for this api key",
    "http 401",
    "http 403",
    "api key not valid",
    "api key",
    "no base url",
    # Codex on a ChatGPT plan: "You've hit your usage limit. Upgrade to Plus ...
    # or try again at <date>" is a plan quota (days), not a blip.
    "usage limit",
    # Claude Code on a Claude plan: "You've hit your limit · resets 3pm".
    "hit your limit",
    "limit reached",
    "please run /login",
    "upgrade to plus",
    "not supported when using codex with a chatgpt account",
)


def classify(exc: BaseException) -> tuple[str, float]:
    """(reason in plain words, pause in seconds) for a member's failure.
    Credit first: Gemini's "credits are depleted" text also says "rate limits"."""
    text = str(exc).lower()
    if any(m in text for m in NO_CREDIT_MARKS):
        return "sem crédito ou chave recusada", PAUSE_NO_CREDIT
    if "429" in text or "rate limit" in text or "rate-limit" in text or "resource_exhausted" in text:
        return "limite de requisições", PAUSE_RATE_LIMIT
    return "falha transitória", PAUSE_TRANSIENT


def _load_state() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(STATE_PATH.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict[str, dict[str, Any]]) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
        tmp.replace(STATE_PATH)
    except OSError:
        pass


def paused_until(spec: str, now: float | None = None) -> float:
    """Epoch seconds until which `spec` is set aside (0 = available)."""
    entry = _load_state().get(spec) or {}
    until = float(entry.get("until") or 0)
    return until if until > (now if now is not None else time.time()) else 0.0


def pause(spec: str, reason: str, seconds: float) -> None:
    state = _load_state()
    state[spec] = {"until": time.time() + seconds, "reason": reason, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _save_state(state)


def clear(spec: str) -> None:
    state = _load_state()
    if state.pop(spec, None) is not None:
        _save_state(state)


def split_members(model: str) -> list[str]:
    members = [m.strip() for m in model.split(SEPARATOR) if m.strip()]
    if len(members) < 1:
        raise ValueError("fallback needs at least one provider spec, e.g. fallback:gemini:x|openrouter:y")
    if any(m.split(":", 1)[0] == "fallback" for m in members):
        raise ValueError("fallback members cannot be fallback chains")
    return members


def _say(text: str) -> None:
    print(f"freefall: {text}", file=sys.stderr, flush=True)


class FallbackProvider:
    vendor = "fallback"

    def __init__(self, members: list[str], config: Any = None) -> None:
        self.members = members
        self.config = config
        self._built: dict[str, Any] = {}
        self._failed_here: set[str] = set()  # failed in this run: never retried in it
        self.index = self._first_available()
        self.switches: list[dict[str, Any]] = []

    # -- members --------------------------------------------------------
    def _first_available(self) -> int:
        now = time.time()
        for i, spec in enumerate(self.members):
            if spec not in self._failed_here and not paused_until(spec, now):
                return i
        # All paused: try them in order anyway (a pause can be stale).
        for i, spec in enumerate(self.members):
            if spec not in self._failed_here:
                return i
        return len(self.members) - 1

    def _member(self, i: int):
        spec = self.members[i]
        if spec not in self._built:
            from . import get_provider

            self._built[spec] = get_provider(spec, self.config)
        return self._built[spec]

    @property
    def current(self):
        try:
            return self._member(self.index)
        except Exception:
            return None

    def _space_of(self, i: int) -> str:
        try:
            return getattr(self._member(i), "coordinate_space", PIXELS)
        except Exception:
            return PIXELS

    # -- what the brain reads -------------------------------------------
    @property
    def name(self) -> str:
        cur = self.current
        return str(getattr(cur, "name", self.members[self.index]))

    @property
    def coordinate_space(self) -> str:
        return self._space_of(self.index)

    @property
    def supports_images(self) -> bool:
        return bool(getattr(self.current, "supports_images", True))

    @property
    def supports_audio_in(self) -> bool:
        return bool(getattr(self.current, "supports_audio_in", False))

    @property
    def timing(self):
        return getattr(self.current, "timing", None)

    def __getattr__(self, attr: str):
        # Anything else (model, base_url, ...) is the member in use.
        if attr.startswith("_") or attr in {"members", "config", "index", "switches"}:
            raise AttributeError(attr)
        cur = self.__dict__.get("_built", {}).get(self.__dict__.get("members", [""])[self.__dict__.get("index", 0)])
        if cur is None:
            raise AttributeError(attr)
        return getattr(cur, attr)

    # -- streaming ------------------------------------------------------
    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        emptied = ""  # member that already sent one empty reply to this request
        while True:
            spec = self.members[self.index]
            space = self._space_of(self.index)
            said = False
            try:
                provider = self._member(self.index)
                # aclosing: a turn stopped half way closes the member's stream now
                # (its connection or process), not whenever it is collected.
                async with aclosing(
                    provider.stream(messages, images=images, tools=tools, max_tokens=max_tokens)
                ) as deltas:
                    async for delta in deltas:
                        if delta:
                            said = True
                        yield delta
                if not said and emptied != spec:
                    # A planner now and then answers nothing; the next try is
                    # usually fine, and cheaper than leaving it for a weaker one.
                    emptied = spec
                    continue
                if not said:
                    raise ProviderError(f"{spec} sent an empty reply")
                if paused_until(spec):
                    clear(spec)
                return
            except Exception as exc:
                if said or isinstance(exc, ProviderSwitched):
                    raise
                reason, seconds = classify(exc)
                pause(spec, reason, seconds)
                self._failed_here.add(spec)
                nxt = self._first_available()
                if nxt == self.index or spec == self.members[nxt]:
                    raise ProviderError(f"every planner in the chain failed; last: {spec}: {reason} ({exc})") from exc
                self.index = nxt
                new = self.members[nxt]
                self.switches.append({"from": spec, "to": new, "reason": reason, "error": str(exc)[:200]})
                _say(f"planejador {spec} indisponível ({reason}); usando {new}")
                if self._space_of(nxt) != space:
                    # The prompt was written for the old member's coordinates.
                    raise ProviderSwitched(f"planner switched to {new} ({reason}); planning the turn again") from exc


def create(model: str, config) -> FallbackProvider:
    return FallbackProvider(split_members(model), config)
