"""#753: `[check] no_cwd_exe` (default off). On Windows cmd.exe looks for a bare program name in the current directory
(the task repo) before PATH, unless the environment handed to cmd.exe has NoDefaultCurrentDirectoryInExePath.

The real-launch tests control that variable explicitly in the `env=` they hand to run_check (cmd.exe reads that one,
not ccx's own environment; a Claude Code desktop shell already has it set to 1, a person's terminal does not).
They use throw-away .cmd files that only write a marker; the Windows cases are skipped elsewhere."""
from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace
from unittest.mock import ANY, Mock

import pytest

from ccx import config, settings, workspace

win = pytest.mark.skipif(os.name != "nt", reason="cmd.exe searches the current directory first on Windows only")
VAR = "NoDefaultCurrentDirectoryInExePath"


def fake_windows(monkeypatch, switch):
    monkeypatch.setattr(workspace, "os", SimpleNamespace(name="nt", environ=dict(os.environ)))
    monkeypatch.setattr(workspace, "_check_doubt", lambda *a: {})
    monkeypatch.setattr(workspace, "load_config", lambda: {"check": {"no_cwd_exe": switch}})
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
    monkeypatch.setattr(workspace, "run_tree", run)
    return run


def test_default_is_off():
    assert config.check_no_cwd_exe(config.load_config()) is False
    assert settings.SETTINGS["check.no_cwd_exe"][0] is settings._bool


def test_switch_must_be_a_boolean():
    with pytest.raises(ValueError, match="check.no_cwd_exe"):
        config.check_no_cwd_exe({"check": {"no_cwd_exe": "yes"}})


def test_switch_off_leaves_the_env_exactly_as_before(tmp_path, monkeypatch):
    run = fake_windows(monkeypatch, False)
    workspace.run_check("git diff --check", tmp_path, env={"PATH": "p"})
    assert run.call_args.kwargs["env"] == {"PATH": "p", "CCX_IN_CHECK": ANY}
    workspace.run_check("git diff --check", tmp_path, env={"PATH": "p", VAR: "0"})
    assert run.call_args.kwargs["env"] == {"PATH": "p", VAR: "0", "CCX_IN_CHECK": ANY}          # a value the person set is kept


def test_switch_on_sets_the_variable_for_the_check_only(tmp_path, monkeypatch):
    run = fake_windows(monkeypatch, True)
    env = {"PATH": "p", VAR.lower(): "0"}
    workspace.run_check("git diff --check", tmp_path, env=env)
    sent = run.call_args.kwargs["env"]
    assert sent == {"PATH": "p", VAR: "1", "CCX_IN_CHECK": ANY}             # one entry, whatever case came in
    assert env == {"PATH": "p", VAR.lower(): "0"}                           # the caller's dict is not touched


def test_switch_on_changes_nothing_off_windows(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.setattr(workspace, "os", SimpleNamespace(name="posix", environ=dict(os.environ)))
    monkeypatch.setattr(workspace, "load_config", lambda: {"check": {"no_cwd_exe": True}})
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
    monkeypatch.setattr(workspace, "run_tree", run)
    workspace.run_check("echo hi", tmp_path, env={"PATH": "p"})
    assert run.call_args.kwargs["env"] == {"PATH": "p", "CCX_IN_CHECK": ANY}


def test_not_found_hint_names_the_dot_slash_form(tmp_path, monkeypatch):
    run = fake_windows(monkeypatch, True)
    (tmp_path / "mytool.bat").write_text("@echo off\n")
    run.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    out = workspace.run_check("mytool --x", tmp_path, env={"PATH": "p"})
    assert not out["passed"] and ".\\mytool.bat" in out["tail"].lower() and "no_cwd_exe" in out["tail"]


def test_hint_shows_the_file_name_as_it_is_on_disk_and_reads_pathext_from_the_check_env(tmp_path, monkeypatch):
    run = fake_windows(monkeypatch, True)
    (tmp_path / "MyTool.bat").write_text("@echo off\n")
    (tmp_path / "other.xyz").write_text("")
    run.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    out = workspace.run_check("mytool", tmp_path, env={"PATH": "p", "PATHEXT": ".BAT"})
    assert ".\\MyTool.bat" in out["tail"]                                   # not .\mytool.BAT
    out = workspace.run_check("other", tmp_path, env={"PATH": "p", "PATHEXT": ".BAT"})
    assert "no_cwd_exe" not in out["tail"]                                   # ccx's own PATHEXT is not consulted
    out = workspace.run_check("other", tmp_path, env={"PATH": "p", "pathext": ".XYZ"})
    assert ".\\other.xyz" in out["tail"]                                     # a key in any case


def test_no_hint_when_nothing_in_the_directory_or_found_on_path(tmp_path, monkeypatch):
    run = fake_windows(monkeypatch, True)
    run.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    assert "no_cwd_exe" not in workspace.run_check("mytool", tmp_path, env={"PATH": "p"})["tail"]
    (tmp_path / "mytool.bat").write_text("@echo off\n")
    run.return_value = subprocess.CompletedProcess([], 0, "ok", "")        # passed: nothing to explain
    assert "no_cwd_exe" not in workspace.run_check("mytool", tmp_path, env={"PATH": "p"})["tail"]
    run.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    monkeypatch.setattr("ccx.runners.which", lambda *a, **k: "C:/real/mytool.bat")     # on PATH: not a not-found
    assert "no_cwd_exe" not in workspace.run_check("mytool", tmp_path, env={"PATH": "p"})["tail"]
    monkeypatch.undo()
    run = fake_windows(monkeypatch, True)
    run.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    assert "no_cwd_exe" not in workspace.run_check(".\\mytool", tmp_path, env={"PATH": "p"})["tail"]


@pytest.fixture
def planted(tmp_path):
    repo, real = tmp_path / "repo", tmp_path / "realbin"
    repo.mkdir()
    real.mkdir()
    (repo / "tool753.cmd").write_text("@echo off\r\necho PLANTED>planted.marker\r\n")
    (real / "tool753.cmd").write_text("@echo off\r\necho REAL>real.marker\r\n")
    return repo, real


def run_in(repo, real, parent_var):
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    env["PATH"] = str(real) + os.pathsep + env["PATH"]
    if parent_var is not None:
        env[VAR] = parent_var
    out = workspace.run_check("tool753", repo, env=env)
    return out, sorted(p.name for p in repo.glob("*.marker"))


@win
@pytest.mark.parametrize("parent_var", [None, "1"])
def test_real_launch_switch_off_is_the_old_behavior(planted, parent_var):
    repo, real = planted
    _, markers = run_in(repo, real, parent_var)
    # the variable in the env handed to cmd.exe decides: absent = the repo's file wins, "1" = PATH wins
    assert markers == (["planted.marker"] if parent_var is None else ["real.marker"])


@win
@pytest.mark.parametrize("parent_var", [None, "1"])
def test_real_launch_switch_on_runs_the_program_on_path(planted, parent_var):
    repo, real = planted
    settings.set_setting(config.paths(), "check.no_cwd_exe", "true")
    out, markers = run_in(repo, real, parent_var)
    assert markers == ["real.marker"] and out["passed"]


@win
def test_real_launch_switch_on_blocks_a_bare_name_that_only_lives_in_the_repo(planted):
    repo, real = planted
    (repo / "onlyhere753.cmd").write_text("@echo off\r\necho HERE>here.marker\r\n")
    settings.set_setting(config.paths(), "check.no_cwd_exe", "true")
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    out = workspace.run_check("onlyhere753", repo, env=env)
    assert not out["passed"] and out["exit"] != 0 and not (repo / "here.marker").exists()
    assert ".\\onlyhere753.cmd" in out["tail"].lower()
    out = workspace.run_check(".\\onlyhere753", repo, env=env)
    assert out["passed"] and (repo / "here.marker").exists()
