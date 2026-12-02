"""#827: a check whose first word is a bare program name that cannot be found fails for a reason that says nothing
about the work, so it is `check_broken` (no climb up the ladder), not `check_failed`.

Real shells: cmd.exe on Windows (its "not found" exit code is 1, in the system's language), Git Bash for commands that
need it, /bin/sh on Linux and macOS (the POSIX cases only run on CI). The conservative side is pinned as hard as the
new side: a test that fails (exit 1), a path, `VAR=x prog`, a shell builtin, `||` / `|` / `;` all stay `check_failed`.
NoDefaultCurrentDirectoryInExePath (set in a Claude Code desktop shell, not in a person's terminal) is controlled in
the env handed to run_check, both ways. No real agent CLI is called; the hub is a temp directory."""
from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402

from ccx import workspace  # noqa: E402
from ccx.check_shell import find_bash  # noqa: E402

NT = os.name == "nt"
VAR = "NoDefaultCurrentDirectoryInExePath"
win = pytest.mark.skipif(not NT, reason="cmd.exe case")
posix = pytest.mark.skipif(NT, reason="POSIX sh case (CI)")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setenv("CCX_CONFIG", str(tmp_path / "user-config.toml"))
    monkeypatch.delenv("CLAUDE_CODE_MESSAGING_SOCKET", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_MESSAGING_TOKEN", raising=False)


def make_env(nd, extra_path=()):
    """nd: None = the variable is absent (a person's terminal), "1" = set (a Claude Code desktop shell)."""
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    env["PATH"] = os.pathsep.join([*map(str, extra_path), str(Path(sys.executable).parent), env["PATH"]])
    if nd is not None:
        env[VAR] = nd
    return env


def tool(dirpath, name, code):
    """A program on a PATH directory that exits with `code`."""
    dirpath.mkdir(exist_ok=True)
    if NT:
        (dirpath / f"{name}.cmd").write_text(f"@echo off\r\nexit /b {code}\r\n")
    else:
        f = dirpath / name
        f.write_text(f"#!/bin/sh\nexit {code}\n")
        f.chmod(f.stat().st_mode | stat.S_IXUSR)


def check(cmd, tmp_path, nd=None, extra_path=()):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return workspace.run_check(cmd, work, env=make_env(nd, extra_path), timeout=60)


def is_broken(out):
    return out.get("status") == "check_broken" and "check program not found" in out["broken"]


NOT_FOUND = [pytest.param(None, id="nd-absent"), pytest.param("1", id="nd-1")]


@pytest.mark.parametrize("nd", NOT_FOUND)
def test_missing_program_is_broken_and_names_it(tmp_path, nd):
    out = check("nosuchprog827 --version", tmp_path, nd)
    assert not out["passed"] and out["exit"] != 0
    assert is_broken(out)
    assert "nosuchprog827" in out["broken"].split(";")[0]          # the lead's one-line reason carries the name
    assert "not the code" in out["broken"]


def test_missing_program_before_and_is_broken(tmp_path):
    assert is_broken(check("nosuchprog827 && echo hi", tmp_path))


@pytest.mark.parametrize("nd", NOT_FOUND)
def test_a_failing_test_is_still_failed(tmp_path, nd):
    tool(tmp_path / "bin", "tool827", 1)
    out = check("tool827 --run", tmp_path, nd, [tmp_path / "bin"])
    assert out["exit"] == 1 and not out["passed"] and "status" not in out


@pytest.mark.parametrize("code", [2, 126, 127])
def test_a_found_program_that_exits_with_a_not_found_looking_code_is_still_failed(tmp_path, code):
    tool(tmp_path / "bin", "tool827", code)
    out = check("tool827", tmp_path, None, [tmp_path / "bin"])
    assert out["exit"] == code and "status" not in out


def test_python_with_a_missing_script_is_still_failed(tmp_path):
    py = Path(sys.executable).name                               # bare name, found through the PATH entry
    out = check(f"{py} nosuch827.py", tmp_path)
    assert not out["passed"] and "status" not in out


def test_python_dash_m_missing_module_is_not_judged(tmp_path):
    py = Path(sys.executable).name
    out = check(f"{py} -m nosuchmodule827", tmp_path)
    assert not out["passed"] and "status" not in out


@win
@pytest.mark.parametrize("cmd", [".\\nosuch827", "C:\\nosuchdir827\\x.exe", "nosuchdir827\\x", "./nosuch827"])
def test_windows_paths_are_not_judged(tmp_path, cmd):
    out = check(cmd, tmp_path)
    assert not out["passed"] and "status" not in out


@posix
@pytest.mark.parametrize("cmd", ["./nosuch827", "/nosuchdir827/x", "nosuchdir827/x"])
def test_posix_paths_are_not_judged(tmp_path, cmd):
    out = check(cmd, tmp_path)
    assert not out["passed"] and "status" not in out


@win
@pytest.mark.parametrize("cmd", ["dir nosuchfile827", "cd nosuchdir827", "type nosuchfile827", "copy nosuch827 x827"])
def test_cmd_internal_command_failures_are_not_judged(tmp_path, cmd):
    out = check(cmd, tmp_path)
    assert not out["passed"] and "status" not in out


@posix
@pytest.mark.parametrize("cmd", ["cd nosuchdir827", "test -f nosuch827", "exit 3", "exit 127", "false"])
def test_posix_builtin_failures_are_not_judged(tmp_path, cmd):
    out = check(cmd, tmp_path)
    assert not out["passed"] and "status" not in out


@pytest.mark.parametrize("cmd", ["nosuchprog827 || cd nosuchdir827", "nosuchprog827 | cd nosuchdir827",
                                 "nosuchprog827 & cd nosuchdir827"])
def test_pipes_and_or_lists_are_not_judged(tmp_path, cmd):
    out = check(cmd, tmp_path)
    assert not out["passed"] and "status" not in out


@posix
def test_semicolon_lists_are_not_judged(tmp_path):
    out = check("nosuchprog827; cd nosuchdir827", tmp_path)
    assert not out["passed"] and "status" not in out


@pytest.mark.skipif(not NT or not find_bash(os.environ), reason="needs Git Bash on Windows")
@pytest.mark.parametrize("nd", NOT_FOUND)
def test_git_bash_unknown_program_127_is_broken_and_found_program_is_not(tmp_path, nd):
    out = check("nosuchprog827 $HOME", tmp_path, nd)               # $HOME: bash syntax, so Git Bash runs it
    assert out["exit"] == 127 and is_broken(out)
    tool(tmp_path / "bin", "tool827", 1)                            # a .cmd: Windows PATH finds it, bash does not (127)
    out = check("tool827 $HOME", tmp_path, nd, [tmp_path / "bin"])
    assert out["exit"] == 127 and "status" not in out               # resolved, so not judged
    (tmp_path / "bin" / "script827").write_text("#!/bin/sh\nexit 1\n")   # bash runs it; the Windows lookup cannot see it
    out = check("script827 $HOME", tmp_path, nd, [tmp_path / "bin"])
    assert out["exit"] == 1 and "status" not in out                 # unresolved but exit 1, not 127: not judged
    out = check("grep -q nosuchword827 $HOME/nosuchfile827", tmp_path, nd)     # a /usr/bin program, not on PATH
    assert "program not found" not in out.get("broken", "")


@pytest.mark.skipif(not NT or not find_bash(os.environ), reason="needs Git Bash on Windows")
def test_bash_syntax_prefix_and_export_are_not_judged(tmp_path):
    for cmd in ("FOO=1 nosuchprog827", "export FOO=1 && nosuchprog827", "export FOO=1 && cd nosuchdir827"):
        out = check(cmd, tmp_path)
        assert not out["passed"] and "program not found" not in out.get("broken", ""), cmd


@posix
def test_posix_env_prefix_is_not_judged(tmp_path):
    out = check("FOO=1 nosuchprog827", tmp_path)
    assert out["exit"] == 127 and "status" not in out


@posix
def test_posix_missing_program_is_broken_only_on_127(tmp_path):
    out = check("nosuchprog827", tmp_path)
    assert out["exit"] == 127 and is_broken(out)


@win
def test_cmd_finds_a_program_in_the_task_directory_when_the_variable_is_absent(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "tool827.cmd").write_text("@echo off\r\nexit /b 1\r\n")
    out = check("tool827", tmp_path, None)                         # cmd.exe runs ./tool827.cmd: a real failure
    assert out["exit"] == 1 and "status" not in out


@win
def test_cmd_does_not_look_in_the_task_directory_when_the_variable_is_set(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "tool827.cmd").write_text("@echo off\r\nexit /b 1\r\n")
    out = check("tool827", tmp_path, "1")                          # not found: the check could not run
    assert is_broken(out) and "tool827" in out["broken"]


@win
def test_no_cwd_exe_switch_makes_a_task_directory_program_not_found(tmp_path):
    from ccx import config
    config.set_setting(config.paths(), "check.no_cwd_exe", "true")
    work = tmp_path / "work"
    work.mkdir()
    (work / "tool827.cmd").write_text("@echo off\r\nexit /b 1\r\n")
    out = check("tool827", tmp_path, None)                         # #760: cmd.exe is told to skip "." -> not found
    assert is_broken(out)
    assert ".\\tool827.cmd" in out["tail"].lower()                  # the #760 hint is still there


def test_first_word_rules_without_a_shell(tmp_path, monkeypatch):
    f = workspace._unresolved_program
    env = {"PATH": str(tmp_path)}
    assert f("nosuch827 --x", tmp_path, env, True) == "nosuch827"
    assert f("nosuch827", tmp_path, env, True) == "nosuch827"
    for same in ('"nosuch827" x', "'nosuch827' x", "./nosuch827", "FOO=1 nosuch827", "$X nosuch827", "%X% y", "-x",
                 "nosuch827 | y", "nosuch827 || y", "nosuch827 & y", "nosuch827; y", "nosuch827\ny", "nosuch827 `y`",
                 "nosuch827 $(y)", "cd x", "echo x", "export X=1", "exit 1", "if x", ""):
        assert f(same, tmp_path, env, True) == "", same
    assert f("dir x", tmp_path, env, False) == "" and f("echo x", tmp_path, env, False) == ""
    assert f("nosuch827 && x", tmp_path, env, False) == "nosuch827"


class TestCheckMissingProgramCli(Env):
    def test_run_does_not_climb_for_a_missing_program_and_says_why(self):
        r = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "write", "--review", "off", "--check",
                     "nosuchprog827 --version", "do it")
        out = json.loads(r.stdout)
        self.assertEqual(out["kind"], "check_broken", out)
        self.assertFalse(out["ok"])
        self.assertTrue(out["needs_lead"].startswith("check_broken: check program not found: nosuchprog827"), out)
        self.assertEqual(len(self.calls()), 1)                       # no climb: more spending cannot find a program


if __name__ == "__main__":
    unittest.main()
