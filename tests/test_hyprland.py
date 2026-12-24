import asyncio
from types import SimpleNamespace

import pytest

from freefall import hyprland, instant
from freefall.act import hyprland_input
from freefall.capture import displays_hypr
from freefall.commands import Command, parse_line
from freefall.safety.gate import SafetyGate


@pytest.fixture
def hypr(monkeypatch):
    calls = []
    clients = [
        {"address": "0x1", "class": "google-chrome", "title": "Inbox", "workspace": {"name": "2"}, "focusHistoryID": 1},
        {"address": "0x2", "class": "Alacritty", "title": "chrome notes", "workspace": {"name": "1"}, "focusHistoryID": 0},
    ]

    def run(args, timeout=3.0):
        calls.append(args)
        if args[:2] == ["-j", "clients"]:
            import json

            return json.dumps(clients)
        return "ok"

    monkeypatch.setattr(hyprland, "_run", run)
    monkeypatch.setattr(hyprland, "_LUA", None)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    return calls


def test_lua_and_classic_dispatch(hypr, monkeypatch):
    assert hyprland.lua_mode()
    hyprland.run_action("workspace", "3")
    assert hypr[-1] == ["dispatch", 'hl.dsp.focus({ workspace = "3", on_current_monitor = true })']
    hyprland.move_cursor(10.4, 20.6)
    assert hypr[-1] == ["dispatch", "hl.dsp.cursor.move({ x = 10, y = 21 })"]
    monkeypatch.setattr(hyprland, "_LUA", False)
    hyprland.run_action("move-to", "4")
    assert hypr[-1] == ["dispatch", "movetoworkspace", "4"]
    hyprland.move_cursor(1, 2)
    assert hypr[-1] == ["dispatch", "movecursor", "1", "2"]


def test_focus_prefers_class_then_title(hypr):
    assert "google-chrome" in hyprland.run_action("focus", "chrome")
    assert hypr[-1] == ["dispatch", 'hl.dsp.focus({ window = "address:0x1" })']
    assert "Alacritty" in hyprland.run_action("focus", "notes")
    with pytest.raises(hyprland.HyprlandError):
        hyprland.run_action("focus", "nothing like this")


def test_bad_arguments_and_unknown_actions(hypr):
    for action, arg in (("workspace", "abc"), ("workspace", "0"), ("focus-dir", "x"), ("exec", "rm -rf ~")):
        with pytest.raises(hyprland.HyprlandError):
            hyprland.run_action(action, arg)


def test_lua_strings_are_escaped():
    assert hyprland._lua_str('a"b\\c') == '"a\\"b\\\\c"'


def test_parse_hypr_lines():
    cmd = parse_line('hypr workspace "3"')
    assert isinstance(cmd, Command) and cmd.args == {"action": "workspace", "arg": "3"}
    assert parse_line("hypr focus chrome").args == {"action": "focus", "arg": "chrome"}
    assert parse_line("hypr exec kitty").reason.startswith("hypr needs an action")


def test_gate_allows_layout_and_asks_before_close():
    gate = SafetyGate(None)
    assert gate.rule_check(parse_line("hypr workspace 2")).action == "allow"
    assert gate.rule_check(parse_line("hypr close")).action == "confirm"


def test_instant_portuguese_and_english(monkeypatch):
    monkeypatch.setattr(hyprland, "running", lambda: True)
    cases = {
        "vai pro workspace 2": 'hypr workspace "2"',
        "workspace 3": 'hypr workspace "3"',
        "manda pro workspace 5": 'hypr move-to "5"',
        "tela cheia": "hypr fullscreen",
        "foca no chrome": 'hypr focus "chrome"',
    }
    for said, line in cases.items():
        assert instant.plan(instant.match(said, platform="linux"), 100, 100) == [line]
    assert instant.match("workspace 3", platform="macos") is None
    assert instant.match("vai pro chrome e abre o gmail", platform="linux") is None


def test_monitor_geometry_is_logical():
    d = displays_hypr.geometry({"id": 1, "x": 2560, "y": 0, "width": 3840, "height": 2160, "scale": 2, "transform": 1})
    assert (d.x, d.width_pt, d.height_pt, d.scale) == (2560, 1080, 1920, 2)


def test_key_codes_cover_named_keys():
    ecodes = SimpleNamespace(**{f"KEY_{k}": i for i, k in enumerate(
        ["A", "Z", "0", "9", "F1", "F12", "ENTER", "LEFTMETA", "LEFTCTRL", "MINUS"])})
    for name in ("a", "z", "0", "9", "f1", "f12", "return", "cmd", "control", "-"):
        assert hyprland_input.key_name_to_code(name, ecodes) is not None, name
    assert hyprland_input.key_name_to_code("/", ecodes) is None  # typed as text instead


def test_grim_follows_the_focused_monitor(monkeypatch):
    from freefall.capture import backends
    from freefall.types import DisplayGeometry

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    grim = backends.GrimBackend()
    start = DisplayGeometry(1, 0, 0, 2560, 1080, 1.0)
    other = DisplayGeometry(0, 2560, 259, 1920, 1080, 1.0)
    monkeypatch.setattr(displays_hypr, "focused_display", lambda: other)
    assert grim.follow(start) == other
    grim.follow_focus = False
    assert grim.follow(start) == start
    grim.follow_focus = True
    monkeypatch.setattr(displays_hypr, "focused_display", lambda: (_ for _ in ()).throw(RuntimeError("gone")))
    assert grim.follow(start) == start


def test_address_bar_after_ctrl_t_in_browser():
    from freefall.brain import loop as L
    assert L.is_browser("google-chrome") and L.is_browser("Chromium") and not L.is_browser("kitty")
    assert frozenset({"ctrl", "t"}) in L.ADDRESS_BAR_KEYS and frozenset({"ctrl", "w"}) not in L.ADDRESS_BAR_KEYS
    assert L.ADDRESS_BAR["role"] in L.TEXT_ROLES


def test_reason_pt():
    from freefall.safety.gate import reason_pt
    assert reason_pt("the focused element is unknown").startswith("não sei")
    assert reason_pt("risk 0.81 >= 0.5") == "risco 0.81 (acima de 0.5)"
    assert reason_pt("something else") == "something else"


def test_dialog_input_is_the_answer(monkeypatch):
    import time
    from types import SimpleNamespace
    from freefall.brain import loop as L
    monkeypatch.setattr("freefall.safety.gate._desktop_dialog", lambda: "/usr/bin/zenity")
    b = SimpleNamespace(cfg=SimpleNamespace(app_client=False), _asked_t=10.0, _answered_t=float("-inf"), _answering=True)
    f = L.Brain._answers_dialog if hasattr(L, "Brain") else None
    assert f is not None
    assert f(b, 11.0)
    b._answering = False; b._answered_t = 12.0
    assert f(b, 13.0) and not f(b, 14.0) and not f(b, 9.0)
    monkeypatch.setattr("freefall.safety.gate._desktop_dialog", lambda: None)
    b._answering = True
    assert not f(b, 11.0)


def test_timed_and_sustained_tasks():
    from freefall.brain.loop import task_seconds, sustained_task
    assert task_seconds("jogue mahjong por 1min") == 60
    assert task_seconds("play for 30 seconds") == 30
    assert task_seconds("jogue por um minuto") == 60
    assert task_seconds("abre o chrome") is None
    # A clock time or the length of a thing is not a time to keep going for
    # (robOS 23/12: "post agendado às 19h" kept the run alive for 26 dones).
    assert task_seconds("escreva exatamente: post agendado às 19h. Depois pare.") is None
    assert task_seconds("agende o post para 24/12 às 10h") is None
    assert task_seconds("envie o vídeo de 30 segundos") is None
    assert task_seconds("espere 10 segundos e feche") == 10
    assert not sustained_task("agende o post para 24/12 às 10h")
    assert sustained_task("jogue mahjong no navegador")
    assert sustained_task("keep scrolling the feed")
    assert not sustained_task("abre uma aba nova e pesquisa mahjong online")


def test_gemini_empty_reply_retries_then_explains(monkeypatch):
    import asyncio
    import pytest
    from freefall.providers import gemini as G
    from freefall.providers.base import Message, ProviderError

    calls = []

    async def fake_sse(url, headers, payload, timing, base_url, **_kw):
        calls.append(payload["generationConfig"]["maxOutputTokens"])
        if len(calls) == 1:
            yield {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "x", "thought": True}]}}],
                   "usageMetadata": {"thoughtsTokenCount": 600}}
        else:
            yield {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "press ctrl+t\n"}]}}]}

    monkeypatch.setattr(G, "sse_json", fake_sse)
    p = G.GeminiProvider("gemini-4-hydrogen", "k", "https://x")

    async def run():
        return "".join([c async for c in p.stream([Message("user", "hi")], max_tokens=600)])

    assert asyncio.run(run()) == "press ctrl+t\n"
    assert len(calls) == 2 and calls[0] >= 600 and calls[1] == 4 * calls[0]

    async def always_empty(url, headers, payload, timing, base_url, **_kw):
        yield {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]}

    monkeypatch.setattr(G, "sse_json", always_empty)
    with pytest.raises(ProviderError, match="SAFETY"):
        asyncio.run(run())


def test_answer_then_done_ends_without_more_turns(monkeypatch):
    from brain_host import as_brain_host
    from test_coordinates import run_brain

    as_brain_host(monkeypatch, "macos")

    brain, provider, result = run_brain(1280, 831, ['answer "Mínima 17 °C, máxima 24 °C"\ndone "Informei."\n'] * 3)
    assert result.status == "done"
    assert len(provider.calls) == 1
    assert brain.said == ["Mínima 17 °C, máxima 24 °C"]


def test_doctor_on_linux_names_linux_fixes(monkeypatch):
    from freefall import cli
    from freefall.config import Config

    monkeypatch.setattr(cli.sys, "platform", "linux")
    perms = [("Hyprland", "ok (Lua config)", ""), ("wtype", "MISSING", ""), ("Microphone", "unknown", "")]
    fixes = cli.doctor_fixes(perms, {"gemini"}, set(), Config())
    assert any("wtype" in f for f in fixes)
    assert not any("System Settings" in f for f in fixes)


def test_conversation_keeps_the_answer_not_the_verifier(tmp_path, monkeypatch):
    import json
    from freefall import cli

    p = tmp_path / "c.jsonl"
    monkeypatch.setenv("FREEFALL_CONVERSA", str(p))
    r = SimpleNamespace(status="done", summary="verified complete by step_done (p=0.88)", error=None)
    cli._conversa_save("joga mahjong", r)
    cli._conversa_save("e a máxima?", SimpleNamespace(status="done", summary="Informei.", error=None), "24 °C")
    rows = [json.loads(l) for l in p.read_text().splitlines()]
    assert "step_done" not in json.dumps(rows)
    assert "24 °C" in json.dumps(rows, ensure_ascii=False)
