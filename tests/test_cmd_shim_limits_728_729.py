"""#728 (command line length through a .cmd shim) and #729 (`!` with cmd's delayed expansion on).
Suffix-based, fake shim files, Popen patched: no real CLI starts. The registry is never read or written for real."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import ccx.runners  # noqa: F401  (import order: runners loads the adapters)
from ccx import semantic_cli
from ccx.agents.claude import claude_invocation
from ccx.delegate import env_failure, env_hint
from ccx.cliparts import Invocation
from ccx.runners import execute
from ccx.semantic_cli import CMD_LINE_MAX, cmd_line_len, launch_argv, through_shim

_ORIGINAL = semantic_cli.delayed_expansion_on      # the autouse fixture patches the module attribute

FAKES = Path(__file__).parent / "fakes"


def _shim(tmp_path, name="claude"):
    shim = tmp_path / f"{name}.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    return shim


def _run(argv, tmp_path, agent="claude"):
    seen: list = []

    def fake_popen(a, **kw):
        seen.append(a)
        raise OSError("stop here")

    with patch("subprocess.Popen", fake_popen):
        oc, _, _ = execute(agent, Invocation(argv=argv, stdin="", cwd=tmp_path), 5, {})
    return oc, seen


@pytest.fixture(autouse=True)
def _no_delayed_expansion():
    with patch.object(semantic_cli, "delayed_expansion_on", return_value=False):
        yield


# ---- #728: length ----------------------------------------------------------------------------------------------

def test_long_line_through_shim_is_refused_as_env(tmp_path):
    shim = _shim(tmp_path)
    oc, seen = _run([str(shim), "-p", "--settings", "x" * (CMD_LINE_MAX + 10)], tmp_path)
    assert seen == [] and not oc.ok and oc.kind == "error"
    assert "ccx launch refused" in oc.error and "command line is too long" in oc.error and "CCX_CLAUDE_BIN" in oc.error
    # the run loop takes it for the machine's problem: no climbing to another model or agent
    assert env_failure(None, False, "error", oc.error)
    hint = env_hint({"run_id": "r1", "to": "claude", "env_error": oc.error})
    assert "8100" in hint and "nothing ran" in hint


def test_line_exactly_at_the_limit_still_runs(tmp_path):
    shim = _shim(tmp_path)
    base = cmd_line_len([str(shim), "-p", "x"]) - 1
    argv = [str(shim), "-p", "x" * (CMD_LINE_MAX - base)]
    assert cmd_line_len(argv) == CMD_LINE_MAX
    _, seen = _run(argv, tmp_path)
    assert seen == [argv]


def test_direct_exe_has_no_length_limit(tmp_path):
    shim = _shim(tmp_path)
    (tmp_path / "claude.exe").touch()
    argv = [str(shim), "-p", "x" * 20000]
    assert launch_argv(argv)[1:] == argv[1:] and not through_shim(argv)


def test_non_shim_argv_never_checked():
    argv = ["/usr/bin/claude", "x" * 20000]
    assert launch_argv(argv) == argv and not through_shim(argv)


def test_through_shim_needs_a_missing_direct_entry(tmp_path):
    shim = _shim(tmp_path)
    assert through_shim([str(shim)])
    (tmp_path / "claude.exe").touch()
    assert not through_shim([str(shim)])


def test_length_counts_utf16_units_not_code_points():
    argv = ["x.cmd", "😀" * 10]      # 10 code points, 20 UTF-16 units
    assert cmd_line_len(argv) == len("x.cmd") + 1 + 20
    assert cmd_line_len(["x.cmd", "😀" * 4000]) > CMD_LINE_MAX      # 4000 code points, 8000 units


def test_the_limit_stays_under_the_measured_one():
    # measured 2026-12-01, Windows 11 10.0.26200: an argument of 7987 characters already failed through an npm-style shim
    assert CMD_LINE_MAX < 7900


# ---- #728: settings go to a file earlier when the line goes through a shim ---------------------------------------

def _big_settings(monkeypatch, tmp_path, n):
    f = tmp_path / "unit-settings-728.json"
    f.write_text(json.dumps({"permissions": {"deny": [f"Read(//d/forbidden/{i:03d}/{'x' * 40}/**)" for i in range(n)]}}),
                 encoding="utf-8")
    monkeypatch.setenv("CCX_CLAUDE_SETTINGS", str(f))
    for k in ("CCX_CLAUDE_SETTING_SOURCES", "CCX_CLAUDE_NO_SKILLS"):
        monkeypatch.delenv(k, raising=False)


def _inv(tmp_path):
    return claude_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="x", run_dir=tmp_path)


def test_medium_settings_stay_inline_when_claude_starts_directly(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKES / "fake_claude.py"))
    _big_settings(monkeypatch, tmp_path, 60)      # ~4 KB, under SETTINGS_INLINE_MAX
    inv = _inv(tmp_path)
    assert inv.settings_file is None and inv.argv[inv.argv.index("--settings") + 1].startswith("{")


def test_medium_settings_go_to_a_file_through_a_shim_so_the_line_fits(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(_shim(tmp_path)))
    _big_settings(monkeypatch, tmp_path, 60)      # ~4 KB inline + the schema is ~5.8 KB on the line
    monkeypatch.setattr(semantic_cli, "CMD_LINE_MAX", 5000)     # a smaller limit so the case does not depend on path lengths
    inv = _inv(tmp_path)
    assert inv.settings_file is not None
    assert cmd_line_len(inv.argv) <= 5000
    assert launch_argv(inv.argv) == inv.argv      # and ccx would start it, not refuse it


def test_small_settings_stay_inline_through_a_shim(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(_shim(tmp_path)))
    monkeypatch.delenv("CCX_CLAUDE_SETTINGS", raising=False)
    inv = _inv(tmp_path)
    assert inv.settings_file is None and cmd_line_len(inv.argv) <= CMD_LINE_MAX


# ---- #729: `!` ---------------------------------------------------------------------------------------------------

def test_bang_runs_when_delayed_expansion_is_off(tmp_path):
    argv = [str(_shim(tmp_path)), "-p", "--json-schema", '{"a":"!PATH!"}']
    _, seen = _run(argv, tmp_path)
    assert seen == [argv]


def test_bang_is_refused_when_delayed_expansion_is_on(tmp_path):
    argv = [str(_shim(tmp_path)), "-p", "--json-schema", '{"a":"!PATH!"}']
    with patch.object(semantic_cli, "delayed_expansion_on", return_value=True):
        oc, seen = _run(argv, tmp_path)
    assert seen == [] and "ccx launch refused" in oc.error and "CCX_CLAUDE_BIN" in oc.error and "!" in oc.error


def test_bang_with_a_direct_entry_is_untouched_even_when_delayed_expansion_is_on(tmp_path):
    shim = _shim(tmp_path)
    (tmp_path / "claude.exe").touch()
    argv = [str(shim), "!PATH!"]
    with patch.object(semantic_cli, "delayed_expansion_on", return_value=True):
        assert launch_argv(argv)[1:] == ["!PATH!"]


@pytest.mark.skipif(sys.platform != "win32", reason="winreg")
def test_registry_reader_follows_hkcu_then_hklm():
    import winreg

    class Key:
        def __init__(self, hive):
            self.hive = hive

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def run(values):
        def opener(hive, path, reserved=0, access=0):
            assert access & winreg.KEY_WOW64_64KEY      # the 64-bit view, also from a 32-bit Python
            if hive not in values:
                raise OSError
            return Key(hive)

        def query(k, name):
            return values[k.hive], winreg.REG_DWORD

        with patch.object(winreg, "OpenKey", opener), patch.object(winreg, "QueryValueEx", query):
            return _ORIGINAL()

    assert run({}) is False
    assert run({winreg.HKEY_LOCAL_MACHINE: 1}) is True
    assert run({winreg.HKEY_CURRENT_USER: 0, winreg.HKEY_LOCAL_MACHINE: 1}) is False   # HKCU wins
    assert run({winreg.HKEY_CURRENT_USER: 1}) is True
