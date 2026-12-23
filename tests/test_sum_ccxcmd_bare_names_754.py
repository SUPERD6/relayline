"""#754: on Windows `ccx sum -- <cmd>` and `bin/ccx.cmd` must not start a bare program name from the current directory
(an untrusted task repo) in place of the one on PATH.

Two different mechanisms, so the tests control two different variables explicitly:
- `ccx sum` starts the program with CreateProcess, which reads NoDefaultCurrentDirectoryInExePath from ccx's OWN
  environment (here: the test process, set with monkeypatch) and searches ccx's current directory (monkeypatch.chdir).
- `bin/ccx.cmd` runs under cmd.exe, which reads it from the environment it was STARTED with (the `env=` below).
A Claude Code desktop shell already has the variable set to 1, a person's terminal does not: both values run.
Fake programs only: copies of hostname.exe / cmd.exe and small .cmd files, never a real CLI. Windows cases are skipped
elsewhere."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import summarize

ROOT = Path(__file__).resolve().parents[1]
VAR = "NoDefaultCurrentDirectoryInExePath"
win = pytest.mark.skipif(os.name != "nt", reason="the current directory is searched first on Windows only")


def system32(name: str) -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """repo = ccx's current directory (untrusted), real = the whole PATH (plus nothing else)."""
    repo, real = tmp_path / "repo", tmp_path / "realbin"
    repo.mkdir()
    real.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("PATH", str(real))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    return repo, real


# ---- ccx sum: any platform -------------------------------------------------------------------------------------

def test_posix_and_explicit_paths_are_unchanged(monkeypatch):
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="posix"))
    assert summarize.start_argv(["tool", "x"]) == ["tool", "x"]
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    for explicit in (".\\tool", "./tool", "C:\\x\\tool.exe", "sub\\tool", "C:tool"):
        assert summarize.start_argv([explicit, "a"]) == [explicit, "a"]
    assert summarize.start_argv([]) == []


def test_bare_name_is_resolved_on_path_alone(monkeypatch):
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    seen = []
    monkeypatch.setattr("ccx.runners.which", lambda name, *a, **k: seen.append(name) or "C:\\real\\tool.exe")
    assert summarize.start_argv(["tool", "-x"]) == ["C:\\real\\tool.exe", "-x"]
    assert seen == ["tool"]


def test_bare_name_not_on_path_is_an_error_that_says_how_to_run_a_local_file(tmp_path, monkeypatch):
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr("ccx.runners.which", lambda *a, **k: None)
    with pytest.raises(FileNotFoundError, match=r"not found on PATH.*\.\\tool"):
        summarize.start_argv(["tool"])
    started = []
    monkeypatch.setattr(summarize.subprocess, "run", lambda *a, **k: started.append(a))
    res = summarize.run(["tool"], tmp_path, "log")
    assert res["exit"] == 127 and "not found on PATH" in res["text"] and not started


def test_shell_mode_is_not_touched(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["shell"] = cmd, kw["shell"]
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr("ccx.runners.which", lambda *a, **k: pytest.fail("--shell must not resolve"))
    monkeypatch.setattr(summarize.subprocess, "run", fake_run)
    summarize.run(["echo", "hi"], tmp_path, "log", shell=True)
    assert seen == {"cmd": "echo hi", "shell": True}


# ---- ccx sum: real launches on Windows -------------------------------------------------------------------------

@win
@pytest.mark.parametrize("own_var", [None, "1"])
def test_sum_runs_the_program_on_path_not_the_one_in_the_current_directory(planted, monkeypatch, own_var):
    repo, real = planted
    shutil.copy(system32("hostname.exe"), repo / "tool754.exe")          # prints no REAL: would not pass the check below
    shutil.copy(system32("cmd.exe"), real / "tool754.exe")
    monkeypatch.delenv(VAR, raising=False)
    if own_var is not None:
        monkeypatch.setenv(VAR, own_var)
    res = summarize.run(["tool754", "/c", "echo REAL"], repo, "log")
    assert res["exit"] == 0 and "REAL" in res["text"]


@win
def test_sum_bare_name_that_only_exists_in_the_current_directory_is_not_run(planted, monkeypatch):
    repo, _ = planted
    shutil.copy(system32("cmd.exe"), repo / "onlyhere754.exe")
    monkeypatch.delenv(VAR, raising=False)
    res = summarize.run(["onlyhere754", "/c", "echo HERE"], repo, "log")
    assert res["exit"] == 127 and "HERE" not in res["text"] and "not found on PATH" in res["text"]
    explicit = summarize.run([".\\onlyhere754.exe", "/c", "echo HERE"], repo, "log")
    assert explicit["exit"] == 0 and "HERE" in explicit["text"]          # an explicit path is the person's choice


@win
@pytest.mark.parametrize("own_var", [None, "1"])
def test_sum_cmd_shim_on_path_wins_over_the_one_in_the_current_directory(planted, monkeypatch, own_var):
    repo, real = planted
    (repo / "shim754.cmd").write_text("@echo off\r\necho PLANTED\r\n")
    (real / "shim754.cmd").write_text("@echo off\r\necho SHIM %1\r\n")
    monkeypatch.delenv(VAR, raising=False)
    if own_var is not None:
        monkeypatch.setenv(VAR, own_var)
    monkeypatch.setenv("COMSPEC", system32("cmd.exe"))
    res = summarize.run(["shim754", "arg1"], repo, "log")
    assert res["exit"] == 0 and "SHIM arg1" in res["text"] and "PLANTED" not in res["text"]


@win
@pytest.mark.parametrize("own_var", [None, "1"])
@pytest.mark.parametrize("bad", ["a&b", "a|b", "100%", "a^b", "a<b", "a>b"])
def test_sum_cmd_shim_refuses_an_argument_cmd_exe_would_reinterpret(planted, monkeypatch, bad, own_var):
    repo, real = planted
    (real / "shim754.cmd").write_text("@echo off\r\necho RAN>ran.marker\r\n")
    monkeypatch.delenv(VAR, raising=False)
    if own_var is not None:
        monkeypatch.setenv(VAR, own_var)
    res = summarize.run(["shim754", bad], repo, "log")
    assert res["exit"] == 127 and not (repo / "ran.marker").exists()
    assert "reinterpret" in res["text"] and "--shell" in res["text"] and "explicit path" in res["text"]
    assert "CCX_" not in res["text"] and "cut the command" not in res["text"]      # no advice that cannot work here


def test_sum_npm_shape_goes_through_the_shim_and_a_percent_argument_is_refused(monkeypatch):
    """semantic_cli.direct_argv knows a direct entry only for claude and codex, so npm is an ordinary shim here."""
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr("ccx.runners.which", lambda *a, **k: "C:/nodejs/npm.CMD")
    assert summarize.start_argv(["npm", "test"]) == ["C:/nodejs/npm.CMD", "test"]
    with pytest.raises(ValueError, match="reinterpret"):
        summarize.start_argv(["npm", "run", "x", "--", "--cov=100%"])


def test_sum_too_long_command_line_has_its_own_reason(monkeypatch):
    monkeypatch.setattr(summarize, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr("ccx.runners.which", lambda *a, **k: "C:/tools/big.cmd")
    with pytest.raises(ValueError) as e:
        summarize.start_argv(["big", "x" * 9000])
    msg = str(e.value)
    assert "too long" in msg and "reinterpret" not in msg and "cut the command" not in msg and "CCX_" not in msg


# ---- bin/ccx.cmd (Windows) -------------------------------------------------------------------------------------

STUB = ("import os, sys\n"
        "os.environ.pop('CCX_CMDLINE')\n"                  # ccx takes that one out itself (#1837)
        "print('STUB', sys.argv[1:], [k for k in os.environ if k.upper().startswith('CCX_')])\n")


@pytest.fixture
def ccx_cmd(tmp_path):
    """A copy of bin/ccx.cmd with a stub ccx.py beside it that prints its arguments and any CCX_* variable it got."""
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "ccx.cmd", home / "bin" / "ccx.cmd")
    (home / "ccx.py").write_text(STUB)
    return home / "bin" / "ccx.cmd"


def run_ccx_cmd(script, repo, path, own_var):
    drop = (VAR.upper(), "PATH")
    env = {k: v for k, v in os.environ.items() if k.upper() not in drop and not k.upper().startswith("CCX_")}
    env["PATH"] = path
    if own_var is not None:
        env[VAR] = own_var
    return subprocess.run([system32("cmd.exe"), "/c", str(script), "--flag", "two words"], cwd=repo, env=env,
                          capture_output=True, text=True)


def planted_python(repo):
    for name in ("python.cmd", "python.bat"):
        (repo / name).write_text("@echo off\r\necho PLANTED>planted.marker\r\n")
    shutil.copy(system32("hostname.exe"), repo / "python.exe")            # harmless stand-in for a planted python.exe


needs_python_exe = pytest.mark.skipif(Path(sys.executable).name.lower() != "python.exe",
                                      reason="needs a python.exe to put on PATH")


@win
@needs_python_exe
@pytest.mark.parametrize("own_var", [None, "1"])
def test_ccx_cmd_uses_python_from_path_not_the_current_directory(ccx_cmd, tmp_path, own_var):
    repo = tmp_path / "repo"
    repo.mkdir()
    planted_python(repo)
    p = run_ccx_cmd(ccx_cmd, repo, str(Path(sys.executable).parent), own_var)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "STUB ['--flag', 'two words'] []" in p.stdout        # arguments intact, no CCX_* helper variable leaked
    assert not list(repo.glob("*.marker"))


@win
@needs_python_exe
@pytest.mark.parametrize("own_var", [None, "1"])
@pytest.mark.parametrize("shape", ["leading", "middle", "dot"])
def test_ccx_cmd_refuses_a_python_exe_that_an_empty_or_dot_path_entry_points_at(ccx_cmd, tmp_path, own_var, shape):
    """`%~$PATH:` resolves an empty entry (leading `;`, `;;`) and `.` to the current directory."""
    repo = tmp_path / "repo"
    repo.mkdir()
    planted_python(repo)
    py = str(Path(sys.executable).parent)
    path = {"leading": ";" + py, "middle": ";;" + py, "dot": "." + os.pathsep + py}[shape]
    p = run_ccx_cmd(ccx_cmd, repo, path, own_var)
    assert p.returncode == 1 and "STUB" not in p.stdout
    assert "will not run the python.exe in the current directory" in p.stderr and "python ccx.py" in p.stderr
    assert not list(repo.glob("*.marker"))


@win
@needs_python_exe
def test_ccx_cmd_a_real_python_first_and_an_empty_entry_later_still_runs(ccx_cmd, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    planted_python(repo)
    p = run_ccx_cmd(ccx_cmd, repo, str(Path(sys.executable).parent) + ";;", None)     # the system PATH's trailing `;`
    assert p.returncode == 0 and "STUB" in p.stdout, p.stdout + p.stderr


@win
def test_ccx_cmd_without_python_on_path_says_so_and_does_not_look_in_the_current_directory(ccx_cmd, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "python.cmd").write_text("@echo off\r\necho PLANTED>planted.marker\r\n")
    empty = tmp_path / "empty"
    empty.mkdir()
    for own_var in (None, "1"):
        p = run_ccx_cmd(ccx_cmd, repo, str(empty), own_var)
        assert p.returncode == 1 and "python.exe" in p.stderr and "python ccx.py" in p.stderr
        assert not list(repo.glob("*.marker"))
