"""#685: `ccx sync` (MCP registration) must not hand its JSON/env text arguments to a .cmd shim (cmd.exe
re-interprets & | % ^ and quotes). `fresh --launch` is unchanged: its prompt is a fixed sentence plus a ccx-made
relative path. The logic is suffix-based, so these run on every platform with fake shim files; no real CLI is started."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx import sync

NASTY = 'proj & calc | echo %PATH% ^ "q" 中文 a b'


def _native_shim(tmp: Path, name: str = "claude") -> Path:
    shim = tmp / f"{name}.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    (tmp / f"{name}.exe").touch()
    return shim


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


def test_refusal_names_the_exact_env_variable(tmp_path, monkeypatch):
    for name in ("claude", "codex"):
        (tmp_path / f"{name}.cmd").write_text("@echo off", encoding="utf-8")
        monkeypatch.setenv(f"CCX_{name.upper()}_BIN", str(tmp_path / f"{name}.cmd"))
        with pytest.raises(RuntimeError) as e:
            sync._run_mcp([*sync.bin_argv(name), "mcp", "get", "x"], "lbl")
        assert f"CCX_{name.upper()}_BIN" in str(e.value) and "<NAME>" not in str(e.value)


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
