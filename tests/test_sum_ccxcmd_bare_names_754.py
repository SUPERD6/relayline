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
def test_sum_cmd_shim_on_path_wins_over_the_one_in_the_current_directory(planted, monkeypatch):
    repo, real = planted
    (repo / "shim754.cmd").write_text("@echo off\r\necho PLANTED\r\n")
    (real / "shim754.cmd").write_text("@echo off\r\necho SHIM %1\r\n")
    monkeypatch.delenv(VAR, raising=False)
    monkeypatch.setenv("COMSPEC", system32("cmd.exe"))
    res = summarize.run(["shim754", "arg1"], repo, "log")
    assert res["exit"] == 0 and "SHIM arg1" in res["text"] and "PLANTED" not in res["text"]


@win
@pytest.mark.parametrize("bad", ["a&b", "a|b", "100%", "a^b", "a<b", "a>b"])
def test_sum_cmd_shim_refuses_an_argument_cmd_exe_would_reinterpret(planted, monkeypatch, bad):
    repo, real = planted
    (real / "shim754.cmd").write_text("@echo off\r\necho RAN>ran.marker\r\n")
    res = summarize.run(["shim754", bad], repo, "log")
    assert res["exit"] == 127 and "cmd.exe" in res["text"] and not (repo / "ran.marker").exists()


# ---- bin/ccx.cmd (Windows) -------------------------------------------------------------------------------------

@pytest.fixture
def ccx_cmd(tmp_path):
    """A copy of bin/ccx.cmd with a stub ccx.py beside it that prints what it was given and whether CCX_PY leaked."""
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "ccx.cmd", home / "bin" / "ccx.cmd")
    (home / "ccx.py").write_text("import os, sys\nprint('STUB', sys.argv[1:], 'LEAK' if 'CCX_PY' in os.environ else 'clean')\n")
    return home / "bin" / "ccx.cmd"


def run_ccx_cmd(script, repo, path, own_var):
    env = {k: v for k, v in os.environ.items() if k.upper() not in (VAR.upper(), "PATH", "CCX_PY")}
    env["PATH"] = path
    if own_var is not None:
        env[VAR] = own_var
    return subprocess.run([system32("cmd.exe"), "/c", str(script), "--flag", "two words"], cwd=repo, env=env,
                          capture_output=True, text=True)


@win
@pytest.mark.skipif(Path(sys.executable).name.lower() != "python.exe", reason="needs a python.exe to put on PATH")
@pytest.mark.parametrize("own_var", [None, "1"])
def test_ccx_cmd_uses_python_from_path_not_the_current_directory(ccx_cmd, tmp_path, own_var):
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("python.cmd", "python.bat"):
        (repo / name).write_text("@echo off\r\necho PLANTED>planted.marker\r\n")
    p = run_ccx_cmd(ccx_cmd, repo, str(Path(sys.executable).parent), own_var)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "STUB ['--flag', 'two words'] clean" in p.stdout            # arguments intact, helper variable not leaked
    assert not list(repo.glob("*.marker"))


@win
def test_ccx_cmd_without_python_on_path_says_so_and_does_not_look_in_the_current_directory(ccx_cmd, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "python.cmd").write_text("@echo off\r\necho PLANTED>planted.marker\r\n")
    empty = tmp_path / "empty"
    empty.mkdir()
    for own_var in (None, "1"):
        p = run_ccx_cmd(ccx_cmd, repo, str(empty), own_var)
        assert p.returncode == 1 and "python.exe" in p.stderr
        assert not list(repo.glob("*.marker"))
