"""#649: free text given to `codex queue` as an argument must never go through a .cmd shim (cmd.exe interprets it)."""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx.commands import board, delegation
from ccx.semantic_cli import direct_argv

NASTY = 'say "hi" & calc | echo %PATH%\nsecond line'
IDLE = {"busy": False, "why": ""}


def _shim(tmp_path: Path, native: bool = False, npm_entry: bool = False) -> Path:
    shim = tmp_path / "codex.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    if native:
        (tmp_path / "codex.exe").touch()
    if npm_entry:
        entry = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        entry.parent.mkdir(parents=True)
        entry.touch()
        (tmp_path / "node.exe").touch()
    return shim


def _run_recorder(calls):
    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="queued", stderr="")
    return fake_run


def test_direct_argv_codex_npm_entry_keeps_text_literal(tmp_path):
    shim = _shim(tmp_path, npm_entry=True)
    out = direct_argv([str(shim), "queue", "--message", NASTY])
    assert Path(out[0]).resolve() == (tmp_path / "node.exe").resolve()
    assert Path(out[1]).resolve() == (tmp_path / "node_modules/@openai/codex/bin/codex.js").resolve()
    assert out[-1] == NASTY


def test_direct_argv_unknown_shim_fails(tmp_path):
    shim = _shim(tmp_path)
    with pytest.raises(ValueError, match="batch shim"):
        direct_argv([str(shim), "queue", "--message", NASTY])


def test_push_codex_never_passes_text_to_cmd_shim(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_CODEX_BIN", str(_shim(tmp_path, native=True)))
    calls: list = []
    e = {"id": 1, "from": "claude:c1", "thread": "t", "text": NASTY}
    with patch("ccx.usage.thread_activity", return_value=IDLE), \
            patch("subprocess.run", _run_recorder(calls)):
        r = board.push_codex(tmp_path, e, "thr-1", 0)
    assert r["ok"] is True
    assert Path(calls[0][0]).suffix.lower() == ".exe"
    assert NASTY in calls[0][calls[0].index("--message") + 1]


def test_push_codex_refuses_when_only_a_cmd_shim_exists(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_CODEX_BIN", str(_shim(tmp_path)))
    calls: list = []
    e = {"id": 1, "from": "claude:c1", "thread": "t", "text": NASTY}
    with patch("ccx.usage.thread_activity", return_value=IDLE), \
            patch("subprocess.run", _run_recorder(calls)):
        r = board.push_codex(tmp_path, e, "thr-1", 0)
    assert calls == []
    assert r["ok"] is False and "batch shim" in r["why"] and r["next"]


def test_send_refuses_when_only_a_cmd_shim_exists(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CCX_CODEX_BIN", str(_shim(tmp_path)))
    calls: list = []
    a = argparse.Namespace(list=False, thread="thr-1", message=[NASTY], force=True, wait=0)
    with patch("subprocess.run", _run_recorder(calls)):
        rc = delegation.cmd_send(a)
    assert rc == 2 and calls == []
    assert "batch shim" in capsys.readouterr().out


def _both_entries(tmp_path: Path) -> None:
    for parts in (("@anthropic-ai", "claude-code", "cli.js"), ("@openai", "codex", "bin", "codex.js")):
        entry = tmp_path.joinpath("node_modules", *parts)
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.touch()
    (tmp_path / "node.exe").touch()


def test_mixed_install_picks_the_entry_that_belongs_to_the_shim(tmp_path):
    _both_entries(tmp_path)
    assert direct_argv([str(tmp_path / "codex.cmd"), "x"])[1].endswith("codex.js")
    assert direct_argv([str(tmp_path / "claude.cmd"), "x"])[1].endswith("cli.js")


def test_claude_shim_without_its_own_entry_fails_closed(tmp_path):
    entry = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    entry.parent.mkdir(parents=True)
    entry.touch()
    (tmp_path / "node.exe").touch()
    with pytest.raises(ValueError, match="batch shim"):
        direct_argv([str(tmp_path / "claude.cmd"), "x"])


def test_push_codex_runs_node_entry_with_exact_text(tmp_path, monkeypatch):
    shim = _shim(tmp_path, npm_entry=True)
    monkeypatch.setenv("CCX_CODEX_BIN", str(shim))
    calls: list = []
    e = {"id": 1, "from": "claude:c1", "thread": "t", "text": NASTY}
    with patch("ccx.usage.thread_activity", return_value=IDLE), \
         patch("subprocess.run", _run_recorder(calls)):
        r = board.push_codex(tmp_path, e, "thr-1", 0)
    assert r["ok"] is True
    assert Path(calls[0][0]).name == "node.exe" and calls[0][1].endswith("codex.js")
    assert calls[0][calls[0].index("--message") + 1] == board.pushed_text(e)


def _entry_only(tmp_path: Path) -> Path:
    shim = _shim(tmp_path)
    entry = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    entry.parent.mkdir(parents=True)
    entry.touch()
    return shim


@pytest.mark.parametrize("name", ["node.cmd", "node.bat"])
def test_node_batch_shim_on_path_fails_closed(tmp_path, name):
    shim = _entry_only(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    with patch("ccx.semantic_cli.shutil.which", return_value=str(other / name)):
        with pytest.raises(ValueError, match="batch shim"):
            direct_argv([str(shim), "queue", "--message", NASTY])


def test_node_exe_found_on_path_is_accepted(tmp_path):
    shim = _entry_only(tmp_path)
    node = tmp_path / "elsewhere" / "node.exe"
    with patch("ccx.semantic_cli.shutil.which", return_value=str(node)):
        out = direct_argv([str(shim), "queue", "--message", NASTY])
    assert out[0] == str(node) and out[1].endswith("codex.js") and out[-1] == NASTY
