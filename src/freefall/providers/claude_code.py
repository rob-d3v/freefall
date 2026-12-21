"""Claude plan provider: plans through the user's own Claude Code CLI.

`claude-code:<model>` runs `claude -p` (Claude Code itself, signed in by the
user with `claude` / `claude setup-token`), so people with a Claude plan can
run Freefall without an API key. It is the CLI that talks to Anthropic: this
module never reads, copies or forwards Claude Code credentials and never
pretends to be Claude Code.

Each `stream()` call is one headless, throwaway `claude -p` turn:

- input and output as stream-json (images go as base64 content blocks);
- no built-in tools (`--tools ""`), no MCP server (`--strict-mcp-config` with
  an empty list), no slash commands or skills, no session saved, only
  `local` settings from an empty working folder (the user's hooks and
  CLAUDE.md stay out);
- Freefall's own system prompt replaces Claude Code's;
- ANTHROPIC_API_KEY is removed from the child's environment, so the plan
  (OAuth) is used, not a key that happens to be set.

The reply text streams back as plain text, so it goes through the same
LineParser, safety gate and mode as every other provider.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

CANDIDATES = ("/usr/bin/claude", "/usr/local/bin/claude", os.path.expanduser("~/.local/bin/claude"))


def find_claude(explicit: str | None = None) -> str | None:
    for path in [explicit or os.environ.get("FREEFALL_CLAUDE_BIN") or "", *CANDIDATES]:
        if path and os.path.isabs(path) and os.access(path, os.X_OK):
            return path
    found = shutil.which("claude")
    return found if found and os.path.isabs(found) else None


def build_input(messages: list[Message], images: Sequence[Frame]) -> tuple[str, str]:
    """(system prompt, one stream-json user line). Earlier turns are folded
    into the one user message: each call is a fresh, history-free session."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    parts: list[str] = []
    for m in messages:
        if m.role == "system":
            continue
        parts.append(m.content if m.role == "user" else f"[your earlier reply]\n{m.content}")
    content: list[dict] = [
        {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
    ]
    content.append({"type": "text", "text": "\n\n".join(parts) or "Go on."})
    line = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    return system, line + "\n"


def child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "ANTHROPIC_BASE_URL")}
    env.setdefault("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    return env


class ClaudeCodeProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, claude_bin: str | None = None, timeout_s: float = 90.0):
        self.model = model
        self.name = f"claude-code:{model}"
        self._bin = claude_bin
        self.timeout_s = timeout_s
        self.timing = StreamTiming()

    def argv(self, system: str) -> list[str]:
        exe = find_claude(self._bin)
        if not exe:
            raise ProviderError("Claude Code CLI not found (install it and sign in with `claude`)")
        argv = [
            exe, "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--model", self.model,
            "--tools", "",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--no-session-persistence",
            "--setting-sources", "local",
            "--disable-slash-commands",
        ]
        if system:
            argv += ["--system-prompt", system]
        return argv

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        system, line = build_input(messages, images)
        argv = self.argv(system)
        with tempfile.TemporaryDirectory(prefix="freefall-claude-") as cwd:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=child_env(),
                    limit=8 * 1024 * 1024,
                )
            except OSError as exc:
                raise ProviderError(f"could not start Claude Code: {exc}") from exc
            try:
                assert proc.stdin and proc.stdout and proc.stderr
                proc.stdin.write(line.encode())
                await proc.stdin.drain()
                proc.stdin.close()
                self.timing.mark_headers()
                got_text = False
                async with asyncio.timeout(self.timeout_s):
                    while True:
                        raw = await proc.stdout.readline()
                        if not raw:
                            break
                        try:
                            ev = json.loads(raw)
                        except ValueError:
                            continue
                        kind = ev.get("type")
                        if kind == "stream_event":
                            inner = ev.get("event") or {}
                            if inner.get("type") == "content_block_delta":
                                delta = inner.get("delta") or {}
                                text = delta.get("text") if delta.get("type") == "text_delta" else None
                                if text:
                                    got_text = True
                                    self.timing.mark_token()
                                    yield text
                            elif inner.get("type") == "message_delta":
                                if (inner.get("delta") or {}).get("stop_reason") == "max_tokens":
                                    self.timing.truncated = True
                        elif kind == "result":
                            usage = ev.get("usage") or {}
                            self.timing.input_tokens = sum(
                                int(usage.get(k) or 0)
                                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                            )
                            self.timing.output_tokens = usage.get("output_tokens")
                            if ev.get("is_error"):
                                msg = str(ev.get("result") or ev.get("subtype") or "error")[:300]
                                raise ProviderError(f"Claude Code error: {msg}")
                            if not got_text and ev.get("result"):
                                self.timing.mark_token()
                                yield str(ev["result"])
                            self.timing.mark_done()
                            return
                err = (await proc.stderr.read()).decode(errors="replace").strip()[-300:]
                raise ProviderError(f"Claude Code ended without a result: {err or 'no output'}")
            except TimeoutError as exc:
                raise ProviderError(f"Claude Code did not answer in {self.timeout_s:.0f} s") from exc
            finally:
                if proc.returncode is None:
                    proc.kill()
                    try:
                        await proc.wait()
                    except Exception:
                        pass


def create(model: str, config) -> ClaudeCodeProvider:
    return ClaudeCodeProvider(model or "claude-sonnet-5-5", getattr(config, "claude_bin", None))
