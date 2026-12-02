"""#774: when the check's first word is a bare program name and the task directory holds a same-named file that is
new, changed or git-ignored since the run began, the receipt's check carries `program_from_task_dir` (a label; passed,
exit and tail are untouched). A committed, unchanged file (a repo's own `gradlew.bat`) is not labelled.

The real-launch tests control NoDefaultCurrentDirectoryInExePath explicitly in the `env=` handed to run_check (cmd.exe
reads that one, not ccx's own; a Claude Code desktop shell has it set to 1, a person's terminal does not), with
throw-away .cmd files that only write a marker. The Windows cases are skipped elsewhere."""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from ccx import workspace
from ccx.delegate import compact, recap
from ccx.leadview import receipt_notes

win = pytest.mark.skipif(os.name != "nt", reason="cmd.exe searches the current directory first on Windows only")
VAR = "NoDefaultCurrentDirectoryInExePath"
CMD = "@echo off\r\necho x>ran774.marker\r\n"


def git(cwd, *args):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True,
                       text=True, check=True)
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "core.autocrlf", "false")
    (r / "gradlew774.bat").write_text(CMD)
    (r / ".gitignore").write_text("ignored774.cmd\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "init")
    return r


def label(repo, word, env=None, run_dir=None):
    return workspace._program_from_task_dir(word + " arg", repo, env if env is not None else {}, run_dir)


def test_committed_unchanged_program_is_not_labelled(repo):
    assert label(repo, "gradlew774") == ""
    assert label(repo, "gradlew774.bat") == ""


def test_new_untracked_program_is_labelled(repo):
    (repo / "ruff774.cmd").write_text(CMD)
    assert label(repo, "ruff774") == "ruff774.cmd"


def test_changed_program_is_labelled(repo):
    (repo / "gradlew774.bat").write_text(CMD + "rem planted\r\n")
    assert label(repo, "gradlew774") == "gradlew774.bat"


def test_git_ignored_program_is_labelled(repo):
    (repo / "ignored774.cmd").write_text(CMD)
    assert label(repo, "ignored774") == "ignored774.cmd"


def test_name_is_shown_as_on_disk_and_pathext_comes_from_the_env(repo):
    (repo / "Tool774.CMD").write_text(CMD)
    assert label(repo, "tool774") == "Tool774.CMD"
    assert label(repo, "tool774", {"PATHEXT": ".EXE"}) == ""


def test_nothing_to_label_for_paths_missing_files_or_a_variable_that_stops_the_search(repo):
    (repo / "ruff774.cmd").write_text(CMD)
    assert label(repo, ".\\ruff774") == "" and label(repo, "./ruff774") == "" and label(repo, "C:\\x\\ruff774") == ""
    assert label(repo, "nothere774") == ""
    # cmd.exe was told to skip the current directory (the variable, any value, any case): the file was not run
    assert label(repo, "ruff774", {VAR: "1"}) == "" and label(repo, "ruff774", {VAR.lower(): "0"}) == ""


def test_not_a_git_repo_is_labelled_to_be_safe(tmp_path):
    (tmp_path / "ruff774.cmd").write_text(CMD)
    assert label(tmp_path, "ruff774") == "ruff774.cmd"


def test_run_start_snapshot_catches_a_program_the_sub_agent_committed(repo, tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "undo.json").write_text(json.dumps({"base": git(repo, "rev-parse", "HEAD")}))
    (repo / "ruff774.cmd").write_text(CMD)
    git(repo, "add", "ruff774.cmd")
    git(repo, "commit", "-q", "-m", "sub-agent commit")
    assert label(repo, "ruff774", run_dir=run_dir) == "ruff774.cmd"          # new since the run began
    assert label(repo, "gradlew774", run_dir=run_dir) == ""                  # was there at the start, unchanged


def test_without_a_run_snapshot_head_is_the_base_so_a_committed_fake_is_missed(repo):
    # Known limit (docs/threat-model.md): callers with no undo.json (read mode, ccx accept, relay) compare with HEAD.
    (repo / "ruff774.cmd").write_text(CMD)
    git(repo, "add", "ruff774.cmd")
    git(repo, "commit", "-q", "-m", "sub-agent commit")
    assert label(repo, "ruff774") == ""


def test_receipt_carries_the_field_and_says_so_in_words():
    chk = {"cmd": "ruff check", "passed": True, "exit": 0, "program_from_task_dir": "ruff.cmd"}
    rec = {"run_id": "r1", "to": "codex", "tier": "T1", "attempts": [{"model": "m", "effort": "low"}],
           "result": {"status": "done", "summary": "did it"}, "ok": True, "state": "finished", "cwd": "/w",
           "kind": "ok", "check": chk}
    res = compact(rec)
    assert res["check"]["program_from_task_dir"] == "ruff.cmd" and res["ok"] and res["check"]["passed"] is True
    assert any("ruff.cmd" in n for n in receipt_notes(res))
    assert "ruff.cmd" in recap(rec, res)
    del chk["program_from_task_dir"]
    assert "program_from_task_dir" not in compact(rec)["check"] and receipt_notes(compact(rec)) == []


@pytest.fixture
def planted(repo, tmp_path):
    real = tmp_path / "realbin"
    real.mkdir()
    (repo / "tool774.cmd").write_text("@echo off\r\necho PLANTED>planted.marker\r\n")      # untracked
    (real / "tool774.cmd").write_text("@echo off\r\necho REAL>real.marker\r\n")
    return repo, real


def run_in(repo, real, parent_var):
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    env["PATH"] = str(real) + os.pathsep + env["PATH"]
    if parent_var is not None:
        env[VAR] = parent_var
    out = workspace.run_check("tool774", repo, env=env)
    return out, sorted(p.name for p in repo.glob("*.marker"))


@win
def test_real_launch_variable_unset_the_planted_program_ran_and_is_labelled(planted):
    repo, real = planted
    out, markers = run_in(repo, real, None)
    assert markers == ["planted.marker"] and out["passed"] and out["exit"] == 0
    assert out["program_from_task_dir"] == "tool774.cmd"


@win
def test_real_launch_variable_set_the_program_on_path_ran_and_nothing_is_labelled(planted):
    repo, real = planted
    out, markers = run_in(repo, real, "1")
    assert markers == ["real.marker"] and out["passed"]
    assert "program_from_task_dir" not in out


@win
@pytest.mark.parametrize("parent_var", [None, "1"])
def test_real_launch_the_label_changes_no_verdict_field(planted, parent_var, monkeypatch):
    repo, real = planted
    with_label, _ = run_in(repo, real, parent_var)
    for m in repo.glob("*.marker"):
        m.unlink()
    monkeypatch.setattr(workspace, "_program_from_task_dir", lambda *a, **k: "")
    without, _ = run_in(repo, real, parent_var)
    assert ("program_from_task_dir" in with_label) == (parent_var is None) and "program_from_task_dir" not in without
    for out in (with_label, without):
        out.pop("seconds"), out.pop("program_from_task_dir", None)
    assert with_label == without


@win
def test_real_launch_a_program_that_deletes_itself_is_still_labelled(repo):
    (repo / "gone774.cmd").write_bytes(b"@echo off\r\n(goto) 2>nul & del \"%~f0\"\r\n")
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    out = workspace.run_check("gone774", repo, env=env)
    assert out["passed"] and not (repo / "gone774.cmd").exists()
    assert out["program_from_task_dir"] == "gone774.cmd"


def test_crlf_program_committed_under_autocrlf_false_is_unchanged_under_true(repo):
    (repo / "crlf774.bat").write_bytes(b"@echo off\r\necho hi\r\n")
    git(repo, "add", "crlf774.bat")
    git(repo, "commit", "-q", "-m", "crlf")
    git(repo, "config", "core.autocrlf", "true")           # Git for Windows' default; hash-object would now differ
    assert label(repo, "crlf774") == ""
    (repo / "crlf774.bat").write_bytes(b"@echo off\r\necho changed\r\n")
    assert label(repo, "crlf774") == "crlf774.bat"


@win
def test_real_launch_committed_unchanged_program_runs_but_is_not_labelled(repo):
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    out = workspace.run_check("gradlew774", repo, env=env)
    assert out["passed"] and (repo / "ran774.marker").exists()
    assert "program_from_task_dir" not in out


@win
def test_real_launch_failed_check_is_labelled_too(repo):
    (repo / "bad774.cmd").write_text("@echo off\r\nexit /b 3\r\n")
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    out = workspace.run_check("bad774", repo, env=env)
    assert not out["passed"] and out["exit"] == 3 and out["program_from_task_dir"] == "bad774.cmd"


@pytest.mark.skipif(os.name == "nt", reason="the non-Windows behavior")
def test_off_windows_nothing_is_labelled_even_for_a_same_named_new_file(repo):
    (repo / "true").write_text("#!/bin/sh\nexit 1\n")
    os.chmod(repo / "true", 0o755)
    out = workspace.run_check("true", repo)
    assert out["passed"] and "program_from_task_dir" not in out          # the shell used PATH, not the directory
    assert "program_from_task_dir" not in workspace.run_check("./true || true", repo)
