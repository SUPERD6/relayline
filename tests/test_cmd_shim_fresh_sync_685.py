"""#685: `ccx fresh --launch` and `ccx sync` (MCP registration) must not hand their text arguments to a .cmd shim
(cmd.exe re-interprets & | % ^ and quotes). The logic is suffix-based, so these run on every platform with fake
shim files; no real CLI is started."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx import sync
from ccx.commands import memory

NASTY = 'proj & calc | echo %PATH% ^ "q" 中文 a b'


def _native_shim(tmp: Path, name: str = "claude") -> Path:
    shim = tmp / f"{name}.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    (tmp / f"{name}.exe").touch()
    return shim


def _fresh_args() -> argparse.Namespace:
    return argparse.Namespace(as_="claude", session=None, max_chars=None, no_model=True, note=None, launch=True)


def _run_fresh(tmp: Path, calls: list, monkeypatch) -> int:
    root = tmp / NASTY.replace('"', "").replace("^", "")[:20]
    handoff = root / ".ccx" / "handoffs" / "h & %PATH%.md"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    with patch("ccx.project.find_root", return_value=root), \
            patch.object(memory, "transcript_handoff", return_value=(tmp / "s.jsonl", "text")), \
            patch("ccx.project.handoff", return_value={"handoff": str(handoff)}), \
            patch.object(memory, "_suggest_quietly", return_value=[]), \
            patch.object(memory.leadmodel, "for_new_lead", return_value=None), \
            patch.object(memory, "_out"), \
            patch("subprocess.call", lambda argv, **kw: calls.append(argv) or 0):
        return memory.cmd_fresh(_fresh_args())


def test_fresh_launch_goes_to_native_exe_with_prompt_intact(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(_native_shim(tmp_path)))
    calls: list = []
    assert _run_fresh(tmp_path, calls, monkeypatch) == 0
    assert Path(calls[0][0]).suffix.lower() == ".exe"
    assert "h & %PATH%.md" in calls[0][-1]


def test_fresh_launch_refuses_when_only_a_cmd_shim_exists(tmp_path, monkeypatch):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(shim))
    calls: list = []
    assert _run_fresh(tmp_path, calls, monkeypatch) == 2
    assert calls == []


def test_mcp_add_json_text_reaches_native_exe_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(_native_shim(tmp_path)))
    cfg = json.dumps({"type": "stdio", "command": NASTY, "args": ["%PATH%", '"x"'], "env": {"K": "a&b"}})
    seen: list = []
    ok = subprocess.CompletedProcess([], 0, stdout="", stderr="")
    with patch("subprocess.run", lambda argv, **kw: seen.append(argv) or ok):
        sync._run_mcp([*sync.bin_argv("claude"), "mcp", "add-json", "-s", "user", "demo", cfg], "x")
        assert sync._claude_has("demo") is True
    assert Path(seen[0][0]).suffix.lower() == ".exe" and seen[0][-1] == cfg
    assert Path(seen[1][0]).suffix.lower() == ".exe"


def test_mcp_add_with_only_a_cmd_shim_is_a_clear_error_and_runs_nothing(tmp_path, monkeypatch):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(shim))
    seen: list = []
    with patch("subprocess.run", lambda argv, **kw: seen.append(argv)):
        with pytest.raises(RuntimeError, match="batch shim"):
            sync._run_mcp([*sync.bin_argv("claude"), "mcp", "add-json", "-s", "user", "d", '{"a":"%PATH%"}'], "lbl")
        assert sync._claude_has("d") is False
    assert seen == []


def test_codex_mcp_add_never_passes_env_text_to_a_cmd_shim(tmp_path, monkeypatch):
    shim = tmp_path / "codex.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    monkeypatch.setenv("CCX_CODEX_BIN", str(shim))
    seen: list = []
    with patch("subprocess.run", lambda argv, **kw: seen.append(argv)):
        with pytest.raises(RuntimeError, match="batch shim"):
            sync._run_mcp([*sync.bin_argv("codex"), "mcp", "add", "d", "--env", "K=a&b", "--", NASTY], "lbl")
    assert seen == []
