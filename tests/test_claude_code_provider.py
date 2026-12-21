"""claude-code: provider — runs the user's own `claude -p`, never a key."""

import json

from freefall.providers import claude_code as cc
from freefall.providers.base import Message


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
    s = " ".join(argv)
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and '{"mcpServers":{}}' in argv
    assert "--no-session-persistence" in argv and "--setting-sources local" in s
    assert argv[argv.index("--system-prompt") + 1] == "SYS"


def test_child_env_drops_api_keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert "ANTHROPIC_API_KEY" not in cc.child_env()


def test_claude_plan_limit_counts_as_no_credit():
    from freefall.providers.fallback import PAUSE_NO_CREDIT, classify
    from freefall.providers.base import ProviderError

    assert classify(ProviderError("Claude Code error: You've hit your limit · resets 3pm"))[1] == PAUSE_NO_CREDIT
