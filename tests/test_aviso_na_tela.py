"""robOS on-screen notice: the gate flips the state file around the OK dialog."""

import asyncio
import os

from freefall.safety import gate


def _write(path, pid, state="agindo"):
    path.write_text(f"{pid}\t{state}\tagir\tabre o chrome\n", encoding="utf-8")


def test_mark_state_swaps_only_own_line(tmp_path, monkeypatch):
    f = tmp_path / "ativo"
    monkeypatch.setenv("FREEFALL_ESTADO", str(f))
    _write(f, os.getpid())
    gate.mark_state("confirmar")
    assert f.read_text(encoding="utf-8") == f"{os.getpid()}\tconfirmar\tagir\tabre o chrome\n"
    _write(f, 1)  # another run's line
    gate.mark_state("confirmar")
    assert f.read_text(encoding="utf-8").split("\t")[1] == "agindo"


def test_mark_state_without_env_or_file_is_silent(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_ESTADO", raising=False)
    gate.mark_state("confirmar")
    monkeypatch.setenv("FREEFALL_ESTADO", str(tmp_path / "nada"))
    gate.mark_state("confirmar")
    assert not (tmp_path / "nada").exists()


def test_desktop_confirm_marks_and_restores(tmp_path, monkeypatch):
    f = tmp_path / "ativo"
    monkeypatch.setenv("FREEFALL_ESTADO", str(f))
    _write(f, os.getpid())
    seen = []

    async def fake_exec(*args, **kw):
        seen.append(f.read_text(encoding="utf-8").split("\t")[1])

        class P:
            async def wait(self):
                return 1

        return P()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    cmd = type("C", (), {})()
    monkeypatch.setattr(gate, "describe_command", lambda c: "clique")
    ok = asyncio.run(gate.desktop_confirm("zenity", cmd, gate.Verdict("confirm", "risk 0.9 >= 0.5")))
    assert ok is False
    assert seen == ["confirmar"]
    assert f.read_text(encoding="utf-8").split("\t")[1] == "agindo"
