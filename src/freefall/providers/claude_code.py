"""Claude plan provider: plans through the user's own Claude Code CLI.

`claude-code:<model>` runs `claude -p` (Claude Code itself, signed in by the
user with `claude` / `claude setup-token`), so people with a Claude plan can
run Freefall without an API key. It is the CLI that talks to Anthropic: this
module never reads, copies or forwards Claude Code credentials and never
pretends to be Claude Code.

Each `stream()` call is one headless, throwaway `claude -p` turn:

- input and output as stream-json (images go as base64 content blocks);
- no built-in tools (`--tools ""`), no MCP server (`--strict-mcp-config` with
  an empty list), no slash commands or skills, no session saved, no settings
  source at all and an empty working folder (the user's hooks, plugins,
  memory and CLAUDE.md stay out);
- Freefall's own system prompt replaces Claude Code's;
- API keys and the variables of a Claude Code session Freefall may itself be
  running in are removed from the child's environment, so the plan (OAuth) is
  used, not a key that happens to be set.

After a turn the next process is started and left waiting on its stdin, so
the CLI's start-up is not paid while the user waits. A process answers one
turn only: the brain sends the whole context each turn, and a reused session
would pile up old screenshots. The waiting process exits by itself when its
stdin closes, so it never outlives Freefall.

For the user's own use on their own computer: Anthropic's terms do not let a
product offer its users a Claude plan sign-in
(https://code.claude.com/docs/en/legal-and-compliance).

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

from . import _http
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

CANDIDATES = ("/usr/bin/claude", "/usr/local/bin/claude", os.path.expanduser("~/.local/bin/claude"))


def find_claude(explicit: str | None = None) -> str | None:
    for path in [explicit or os.environ.get("FREEFALL_CLAUDE_BIN") or "", *CANDIDATES]:
        if path and os.path.isabs(path) and os.access(path, os.X_OK):
            return path
    found = shutil.which("claude")
    return found if found and os.path.isabs(found) else None


# Haiku tends to write a click before it has found the target (`click 0 0`,
# then the right one), and the first line runs at once. On 16 test screens it
# hit 60 of 64 targets with this and medium effort (47 of 48 with high, which
# takes twice as long on a turn with several commands); without it, about 2 of 3.
AIM = """

Find the target before you write its click: work out where its left, right, top and bottom edges are in the screenshot ({width} px wide means the middle is x = {middle}), then click the middle of that box. The first line you write runs at once: never write a trial click, never click 0 0."""


# Claude also ends its reply at the click that opens a page; the next screenshot
# then still shows the old page, and it clicks there again.
SETTLE = """

When a click or key opens or changes a page, window or menu, write `wait 1000` as the line after it, so the next screenshot shows the result."""


def aim_hint(model: str, system: str, images: Sequence[Frame]) -> str:
    """What a Claude model that plans clicks needs told; "" for other prompts."""
    if not images or "click X Y" not in system:
        return ""
    width = images[0].width
    return (AIM.format(width=width, middle=width // 2) if "haiku" in model else "") + SETTLE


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


KEEP_ENV = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")  # where the CLI keeps its own sign-in


def child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or not k.startswith(("CLAUDE", "ANTHROPIC_"))}
    for name in (
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS",
        "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS",
    ):
        env[name] = "1"
    return env


class _Process:
    """One `claude -p` in its own empty folder, good for one turn."""

    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.loop = asyncio.get_running_loop()
        self._cwd = tempfile.TemporaryDirectory(prefix="freefall-claude-")

    async def start(self) -> _Process:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd.name,
                env=child_env(),
                limit=8 * 1024 * 1024,
            )
        except BaseException as exc:
            self._cwd.cleanup()
            if isinstance(exc, OSError):
                raise ProviderError(f"could not start Claude Code: {exc}") from exc
            raise
        return self

    def ready_for(self, argv: list[str]) -> bool:
        return self.argv == argv and self.loop is asyncio.get_running_loop() and self.proc.returncode is None

    async def close(self) -> None:
        try:
            if self.proc.returncode is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
                if self.loop is asyncio.get_running_loop():
                    await self.proc.wait()
        finally:
            self._cwd.cleanup()


# The process waiting for the next turn, one per model.
_waiting: dict[str, _Process] = {}


async def close_waiting() -> None:
    while _waiting:
        await _waiting.popitem()[1].close()


_http.closers.append(close_waiting)


class ClaudeCodeProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, claude_bin: str | None = None, timeout_s: float = 30.0):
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
            "--setting-sources", "",
            "--disable-slash-commands",
            "--effort", "medium" if "haiku" in self.model else "low",  # the thinking is most of a turn's time
        ]
        if system:
            argv += ["--system-prompt", system]
        return argv

    async def _take(self, argv: list[str]) -> _Process:
        waiting = _waiting.pop(self.name, None)
        if waiting is not None:
            if waiting.ready_for(argv):
                return waiting
            await waiting.close()
        return await _Process(argv).start()

    async def _prepare(self, argv: list[str]) -> None:
        """Start the next turn's process. Failing here is not an error: the
        next turn starts its own and reports what is wrong."""
        if self.name in _waiting:
            return
        try:
            nxt = await _Process(argv).start()
        except ProviderError:
            return
        if self.name in _waiting:  # another turn prepared one meanwhile
            await nxt.close()
        else:
            _waiting[self.name] = nxt

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = timing = StreamTiming()
        system, line = build_input(messages, images)
        argv = self.argv(system + aim_hint(self.model, system, images))
        cli = await self._take(argv)
        proc = cli.proc
        answered = False
        try:
            assert proc.stdin and proc.stdout and proc.stderr
            async with asyncio.timeout(self.timeout_s):
                try:
                    proc.stdin.write(line.encode())
                    await proc.stdin.drain()
                    proc.stdin.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # it ended early: its own words are read below
                timing.mark_headers()
                got_text = False
                while raw := await proc.stdout.readline():
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    kind = ev.get("type")
                    if kind == "stream_event":
                        inner = ev.get("event") or {}
                        delta = inner.get("delta") or {}
                        if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                            if text := delta.get("text"):
                                got_text = True
                                timing.mark_token()
                                yield text
                        elif inner.get("type") == "message_delta" and delta.get("stop_reason") == "max_tokens":
                            timing.truncated = True
                    elif kind == "result":
                        usage = ev.get("usage") or {}
                        timing.input_tokens = sum(
                            int(usage.get(k) or 0)
                            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                        )
                        timing.output_tokens = usage.get("output_tokens")
                        if ev.get("is_error"):
                            msg = str(ev.get("result") or ev.get("subtype") or "error")[:300]
                            raise ProviderError(f"Claude Code error: {msg}")
                        if not got_text and ev.get("result"):
                            timing.mark_token()
                            yield str(ev["result"])
                        timing.mark_done()
                        answered = True
                        return
                err = (await proc.stderr.read()).decode(errors="replace").strip()[-300:]
                raise ProviderError(f"Claude Code ended without a result: {err or 'no output'}")
        except TimeoutError as exc:
            raise ProviderError(f"Claude Code did not answer in {self.timeout_s:.0f} s") from exc
        finally:
            await cli.close()
            if answered:
                await self._prepare(argv)


def create(model: str, config) -> ClaudeCodeProvider:
    return ClaudeCodeProvider(model or "claude-haiku-5-5", getattr(config, "claude_bin", None))
