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


def git_cmd_only_env(nd):
    """What a person's terminal usually has: Git's `cmd` directory on PATH, not `usr\\bin` (Git Bash adds that itself),
    so `sh` and `env` are invisible to a Windows PATH lookup. Built explicitly: the session PATH may carry usr\\bin."""
    gitdir = next((Path(d) for d in os.environ["PATH"].split(os.pathsep)
                   if d and Path(d).name.lower() == "cmd" and (Path(d) / "git.exe").is_file()), None)
    if gitdir is None:
        pytest.skip("no Git\\cmd on PATH")
    env = make_env(nd)
    env["PATH"] = os.pathsep.join([str(gitdir), os.path.join(os.environ["SystemRoot"], "System32")])
    assert find_bash(env), "Git Bash must be found from Git\\cmd alone"
    return env


@pytest.mark.skipif(not NT or not find_bash(os.environ), reason="needs Git Bash on Windows")
@pytest.mark.parametrize("nd", NOT_FOUND)
@pytest.mark.parametrize("cmd", [
    "nosuchprog827 \"$HOME\"",                       # Git Bash says 127; on Windows the lookup is not trusted there
    "sh -c 'exit 127' \"$HOME\"",                    # `sh` is Git Bash's own (usr/bin), not on the Windows PATH
    "env FOO=1 ./build/test_bin827 \"$HOME\"",       # the missing thing is the product, not `env`
    "FOO=1 nosuchprog827", "export FOO=1 && nosuchprog827", "export FOO=1 && cd nosuchdir827",
])
def test_git_bash_checks_are_never_judged(tmp_path, nd, cmd):
    work = tmp_path / "work"
    work.mkdir()
    out = workspace.run_check(cmd, work, env=git_cmd_only_env(nd), timeout=60)
    assert not out["passed"] and out["exit"] != 0
    assert "status" not in out, out                                  # check_failed, as before this change


@pytest.mark.skipif(not NT or not find_bash(os.environ), reason="needs Git Bash on Windows")
def test_git_bash_program_on_the_session_path_is_never_judged(tmp_path):
    tool(tmp_path / "bin", "tool827", 1)                             # a .cmd: bash does not run it (127)
    out = check("tool827 \"$HOME\"", tmp_path, None, [tmp_path / "bin"])
    assert out["exit"] == 127 and "status" not in out


@posix
def test_posix_env_prefix_is_not_judged(tmp_path):
    out = check("FOO=1 nosuchprog827", tmp_path)
    assert out["exit"] == 127 and "status" not in out


@posix
def test_posix_missing_program_is_broken_only_on_127(tmp_path):
    out = check("nosuchprog827", tmp_path)
    assert out["exit"] == 127 and is_broken(out)


@win
@pytest.mark.parametrize("nd", NOT_FOUND)
@pytest.mark.parametrize("entry", ["nm827\\.bin", "."])
def test_program_found_through_a_relative_path_entry_is_not_judged(tmp_path, nd, entry):
    work = tmp_path / "work"
    (work / entry).mkdir(parents=True, exist_ok=True)
    (work / entry / "jest830.cmd").write_text("@echo off\r\necho x>\"%~dp0ran830.marker\"\r\nexit /b 1\r\n")
    out = check("jest830 --ci", tmp_path, nd, [entry])               # cmd.exe resolves the entry in the task directory
    assert (work / entry / "ran830.marker").exists()                 # the program ran, and its tests failed
    assert out["exit"] == 1 and not out["passed"] and "status" not in out


@posix
@pytest.mark.parametrize("entry", ["bin827", "", "."])
def test_posix_program_found_through_a_relative_path_entry_is_not_judged(tmp_path, entry):
    work = tmp_path / "work"
    (work / (entry or ".")).mkdir(parents=True, exist_ok=True)
    tool(work / (entry or "."), "tool827", 127)                      # found by sh in the task directory, exits 127 itself
    out = check("tool827", tmp_path, None, [entry])
    assert out["exit"] == 127 and "status" not in out


@win
@pytest.mark.parametrize("nd", NOT_FOUND)
@pytest.mark.parametrize("head", ["cd..", "cd.", "echo.", "echo:", "echo,", "dir.", "dir/b", "cd\\", "echo(", "set/a x=1",
                                  "type nul"])
def test_cmd_internal_commands_written_without_a_space_are_not_judged(tmp_path, nd, head):
    py = Path(sys.executable).name
    out = check(f'{head} && {py} -c "raise SystemExit(1)"', tmp_path, nd)
    assert out["exit"] == 1 and "status" not in out, out


@win
def test_pathext_of_the_check_env_decides_what_is_found(tmp_path):
    tool(tmp_path / "bin", "tool827", 1)
    env = make_env(None, [tmp_path / "bin"])
    env["PATHEXT"] = ".EXE;.BAT"                                     # no .CMD: cmd.exe cannot run tool827.cmd either
    work = tmp_path / "work"
    work.mkdir()
    out = workspace.run_check("tool827", work, env=env, timeout=60)
    assert is_broken(out)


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
    assert ".\\tool827.cmd" in out["broken"] and "not on PATH" not in out["broken"]   # the way out, not a PATH hunt


@win
def test_no_cwd_exe_switch_makes_a_task_directory_program_not_found(tmp_path):
    from ccx import config, settings
    settings.set_setting(config.paths(), "check.no_cwd_exe", "true")
    work = tmp_path / "work"
    work.mkdir()
    (work / "tool827.cmd").write_text("@echo off\r\nexit /b 1\r\n")
    out = check("tool827", tmp_path, None)                         # #760: cmd.exe is told to skip "." -> not found
    assert is_broken(out)
    assert ".\\tool827.cmd" in out["tail"].lower()                  # the #760 hint is still there


def test_first_word_rules_without_a_shell(tmp_path):
    f = workspace._unresolved_program
    env = {"PATH": str(tmp_path)}                                    # one absolute entry, on either platform
    sh = not NT
    assert f("nosuch827 --x", tmp_path, env, sh) == "nosuch827"
    assert f("nosuch827", tmp_path, env, sh) == "nosuch827"
    assert f("nosuch827 && x", tmp_path, env, sh) == "nosuch827"
    for same in ('"nosuch827" x', "'nosuch827' x", "./nosuch827", "FOO=1 nosuch827", "$X nosuch827", "%X% y", "-x",
                 "nosuch827 | y", "nosuch827 || y", "nosuch827 & y", "nosuch827; y", "nosuch827\ny", "nosuch827 `y`",
                 "nosuch827 $(y)", "cd x", "echo x", "exit 1", "if x", ""):
        assert f(same, tmp_path, env, sh) == "", same
    assert f("export X=1", tmp_path, env, True) == ""


def test_relative_path_entries_are_recognised():
    r = workspace._relative_path_entry
    assert r("/usr/bin:/bin", True) is False
    assert all(r(p, True) for p in ("/usr/bin:", ":/usr/bin", "/usr/bin:.", "/usr/bin:node_modules/.bin", "~/bin"))
    assert r("C:\\Windows;C:/bin;\\\\srv\\share;;%X%\\bin;\"D:\\x y\"", False) is False   # empty and %VAR% too
    assert all(r("C:\\Windows;" + p, False) for p in ("nm\\.bin", ".", "C:sub", "\\sub", "bin", "..\\x"))


@win
def test_cmd_internal_commands_are_recognised_by_their_letters(tmp_path):
    f = workspace._unresolved_program
    env = {"PATH": str(tmp_path)}
    for w in ("cd..", "cd.", "echo.", "echo:", "echo,", "dir.", "rem.", "type.", "ECHO.", "set/a"):
        assert f(w + " && x", tmp_path, env, False) == "", w
    assert f("echoes x", tmp_path, env, False) == "echoes"            # only the letters before a dot or digit count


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
