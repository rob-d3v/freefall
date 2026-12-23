"""claude-code: provider — runs the user's own `claude -p`, never a key."""

import asyncio
import json
import os

import pytest

from freefall.providers import claude_code as cc
from freefall.providers.base import Message, ProviderError


class _F:
    mime = "image/png"

    def b64(self):
        return "AAAA"


def test_input_has_images_first_and_system_apart():
    system, line = cc.build_input(
        [Message(role="system", content="SYS"), Message(role="user", content="do it")], [_F()]
    )
    assert system == "SYS"
    msg = json.loads(line)["message"]
    assert msg["content"][0]["type"] == "image" and msg["content"][-1]["text"] == "do it"


def test_argv_locks_tools_mcp_and_settings(tmp_path):
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    argv = cc.ClaudeCodeProvider("claude-sonnet-5-5", str(exe)).argv("SYS")
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and '{"mcpServers":{}}' in argv
    assert "--no-session-persistence" in argv and argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--system-prompt") + 1] == "SYS"


def test_child_env_drops_api_keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert "ANTHROPIC_API_KEY" not in cc.child_env()


def test_claude_plan_limit_counts_as_no_credit():
    from freefall.providers.fallback import PAUSE_NO_CREDIT, classify

    assert classify(ProviderError("Claude Code error: You've hit your limit · resets 3pm"))[1] == PAUSE_NO_CREDIT


def test_child_env_drops_the_session_freefall_runs_in(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/c")
    env = cc.child_env()
    assert "CLAUDECODE" not in env and env["CLAUDE_CONFIG_DIR"] == "/c"
    assert env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"


FAKE = """#!/usr/bin/env python3
import json, os, sys, time
open(os.environ["FAKE_LOG"], "a").write(f"{os.getpid()}\\n")
line = sys.stdin.readline()
if not line:
    sys.exit(0)
def out(ev): print(json.dumps(ev), flush=True)
def text(t): out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}})
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "limit":
    out({"type": "result", "is_error": True, "result": "You've hit your limit"}); sys.exit(1)
if mode == "crash":
    sys.stderr.write("boom"); sys.exit(1)
text("click 1 2\\n")
if mode == "hang":
    time.sleep(60)
out({"type": "result", "usage": {"input_tokens": 3, "output_tokens": 4}})
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    exe, log = tmp_path / "claude", tmp_path / "pids"
    exe.write_text(FAKE)
    exe.chmod(0o755)
    monkeypatch.setenv("FAKE_LOG", str(log))

    def pids():
        return [int(x) for x in log.read_text().split()] if log.exists() else []

    return cc.ClaudeCodeProvider("m", str(exe)), pids


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


async def ask(p, system="SYS"):
    return "".join([d async for d in p.stream([Message("system", system), Message("user", "go")])])


def test_next_turn_uses_the_waiting_process_and_none_is_left(fake):
    p, pids = fake

    async def go():
        assert await ask(p) == "click 1 2\n"
        waiting = cc._waiting[p.name].proc.pid
        assert p.timing.output_tokens == 4
        await ask(p)
        assert cc._waiting[p.name].proc.pid != waiting  # one turn each
        last = cc._waiting[p.name].proc.pid
        await cc._http.aclose_all()
        assert not cc._waiting and not alive(last) and not alive(waiting)
        assert len(pids()) <= 3  # the second turn started nothing of its own

    asyncio.run(go())


def test_another_prompt_does_not_use_the_waiting_process(fake):
    p, _ = fake

    async def go():
        await ask(p)
        old = cc._waiting[p.name]
        await ask(p, "OTHER")
        assert not alive(old.proc.pid)
        assert "OTHER" in cc._waiting[p.name].argv
        await cc.close_waiting()

    asyncio.run(go())


@pytest.mark.parametrize("mode,words", [("limit", "hit your limit"), ("crash", "boom")])
def test_failure_is_an_error_and_prepares_nothing(fake, monkeypatch, mode, words):
    p, _ = fake
    monkeypatch.setenv("FAKE_MODE", mode)

    async def go():
        with pytest.raises(ProviderError, match=words):
            await ask(p)
        assert not cc._waiting

    asyncio.run(go())


def test_timeout_is_an_error(fake, monkeypatch):
    p, pids = fake
    p.timeout_s = 1.0
    monkeypatch.setenv("FAKE_MODE", "hang")
    with pytest.raises(ProviderError, match="did not answer"):
        asyncio.run(ask(p))
    assert not any(alive(x) for x in pids())


def test_a_turn_stopped_in_the_chain_kills_the_process(fake, monkeypatch, tmp_path):
    from freefall.providers import fallback

    monkeypatch.setattr(fallback, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setenv("FAKE_MODE", "hang")
    p, pids = fake
    chain = fallback.FallbackProvider([p.name])
    chain._built[p.name] = p

    async def go():
        stream = chain.stream([Message("user", "go")])
        assert await anext(stream) == "click 1 2\n"
        await stream.aclose()
        assert not any(alive(x) for x in pids())

    asyncio.run(go())


def test_doctor_line_names_the_choice_and_the_fix(monkeypatch):
    from freefall import accounts, cli
    from freefall.config import Config

    monkeypatch.setattr(cc, "find_claude", lambda *_: "/usr/bin/claude")
    cfg = Config()
    cfg.provider = "fallback:gemini:x|claude-code:claude-haiku-5-5"
    line, fix = cli.claude_plan_check(cfg, lambda _: accounts.SIGNED_IN)
    assert "signed in" in line and "claude-code:claude-haiku-5-5" in line and "not first" in line and fix is None
    assert cli.claude_plan_check(cfg, lambda _: accounts.SIGNED_OUT)[1]


def test_only_a_model_that_plans_clicks_gets_the_hints():
    class F:
        width = 1280

    hint = cc.aim_hint("claude-haiku-5-5", "... click X Y ...", [F()])
    assert "1280 px" in hint and "x = 640" in hint
    assert cc.aim_hint("claude-sonnet-5-6", "click X Y", [F()]) == cc.SETTLE
    assert not cc.aim_hint("claude-haiku-5-5", "answer in JSON", [F()])
    assert not cc.aim_hint("claude-haiku-5-5", "click X Y", [])
