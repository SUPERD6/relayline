"""#774 (ccx/check_programs.py): a program file that came in during the run and is named like one on PATH is not the
one an acceptance check finds (`programs_passed_over`); any other program the check starts by its bare name from the
task directory, new, changed or git-ignored since the run began, is labelled (`program_from_task_dir`). Both leave
passed, exit and tail alone and make a pass weak evidence. A committed, unchanged `gradlew.bat` is neither.

The real-launch tests control NoDefaultCurrentDirectoryInExePath explicitly in the `env=` handed to run_check (cmd.exe
reads that one, not ccx's own; a Claude Code desktop shell has it set to 1, a person's terminal does not), with
throw-away .cmd files that only write a marker. The Windows cases are skipped elsewhere."""
from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ccx import check_programs, workspace
from ccx.assessment import check_status
from ccx.delegate import compact, recap
from ccx.leadview import clean, receipt_headline, receipt_notes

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


def look(repo, command, env=None, base=None, **kw):
    return check_programs.look(command, repo, {"PATH": "", **(env or {})}, workspace._git, base, **kw)


def label(repo, word, env=None, base=None):
    """What is said about a bare name that no program on PATH has."""
    found = look(repo, word + " arg", env, base)
    assert found.skip == ()
    return found.label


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


def test_not_a_git_repo_is_labelled_to_be_safe(tmp_path):
    (tmp_path / "ruff774.cmd").write_text(CMD)
    assert label(tmp_path, "ruff774") == "ruff774.cmd"


def test_the_start_of_the_run_catches_a_program_the_sub_agent_committed(repo, tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "undo.json").write_text(json.dumps({"base": git(repo, "rev-parse", "HEAD")}))
    base = check_programs.base_of(run_dir)
    (repo / "ruff774.cmd").write_text(CMD)
    git(repo, "add", "ruff774.cmd")
    git(repo, "commit", "-q", "-m", "sub-agent commit")
    assert label(repo, "ruff774", base=base) == "ruff774.cmd"          # new since the run began
    assert label(repo, "gradlew774", base=base) == ""                  # was there at the start, unchanged
    assert label(repo, "ruff774") == ""                                # nobody said when: HEAD, which has it
    assert label(repo, "ruff774", base="0" * 40) == ""                 # that commit is gone: HEAD too


def test_the_start_of_a_run_that_cannot_be_read_is_none(tmp_path):
    assert check_programs.base_of(None) is None and check_programs.base_of(tmp_path) is None
    (tmp_path / "undo.json").write_text("[]")
    assert check_programs.base_of(tmp_path) is None
    (tmp_path / "undo.json").write_text('{"base": "HEAD", "start_tree": "abc"}')      # no commit yet (#1232)
    assert check_programs.base_of(tmp_path) == "abc"


@pytest.mark.parametrize("command, words", [
    ("ruff check .", ["ruff"]), ("a x && b y || c & d | e", ["a", "b", "c", "d", "e"]),
    ("@call build.bat", ["build.bat"]), ("start /wait tool x", ["tool"]), ('"my tool" x', ["my tool"]),
    ("set X=1 && tool", ["set", "tool"]), ("(a & b)", ["a", "b"]), (".\\tool && C:\\x\\y && sub/z", []),
    ('cmd /s /c "a && b" && c', ["cmd", "a", "b", "c"]), ('python -c "a && b"', ["python"]),
])
def test_the_programs_a_command_starts(tmp_path, command, words):
    assert check_programs.commands(command, tmp_path) == [(w, tmp_path) for w in words]


def test_a_cd_moves_where_the_next_program_is_looked_up(tmp_path):
    assert check_programs.commands("cd sub && a && cd /d deep & b", tmp_path) == [
        ("a", tmp_path / "sub"), ("b", tmp_path / "sub" / "deep")]
    assert check_programs.commands('pushd "s p" && a && popd && b', tmp_path) == [("a", tmp_path / "s p"), ("b", tmp_path)]


@pytest.fixture
def on_path(tmp_path):
    """A folder on PATH with tool774 and gradlew774 in it, as the machine's own programs."""
    d = tmp_path / "realbin"
    d.mkdir()
    for name in ("tool774", "gradlew774"):
        f = d / (name + (".cmd" if os.name == "nt" else ""))
        f.write_text("@echo off\r\necho REAL>real.marker\r\n")
        f.chmod(0o755)
    return {"PATH": str(d)}


def test_a_new_file_named_like_a_program_on_path_is_passed_over(repo, on_path):
    (repo / "Tool774.bat").write_text(CMD)
    assert look(repo, "tool774 check", on_path) == ("", ("Tool774.bat",))
    assert look(repo, "npm test", on_path) == ("", ("Tool774.bat",))               # what the check starts finds it too
    assert look(repo, "tool774 && tests", on_path, cmd_exe=False) == ("", ("Tool774.bat",))        # Git Bash
    assert look(repo, "tool774 check", on_path, skip=False) == ("Tool774.bat", ())     # the switch: only labelled


def test_in_a_folder_the_command_moves_to(repo, on_path):
    (repo / "sub").mkdir()
    (repo / "sub" / "tool774.cmd").write_text(CMD)
    assert look(repo, "tool774 x", on_path) == ("", ())
    assert look(repo, "cd sub && tool774 x", on_path) == ("", (os.path.join("sub", "tool774.cmd"),))


def test_a_program_the_project_had_goes_on_running(repo, on_path):
    assert look(repo, "gradlew774 build", on_path) == ("", ())
    (repo / "gradlew774.bat").write_text(CMD + "rem changed\r\n")
    assert look(repo, "gradlew774 build", on_path) == ("gradlew774.bat", ())        # it was the one before the run too
    # and a new file beside it cannot be passed over without breaking the project's own: somebody looks
    (repo / "tool774.cmd").write_text(CMD)
    git(repo, "checkout", "-q", "gradlew774.bat")
    assert look(repo, "gradlew774 build", {"PATH": on_path["PATH"]}) == ("tool774.cmd", ())


def test_a_new_script_nobody_has_on_path_runs_and_is_labelled(repo, on_path):
    (repo / "build774.bat").write_text(CMD)
    assert look(repo, "build774 all", on_path) == ("build774.bat", ())


def test_another_file_type_counts_only_when_the_command_names_it(repo, on_path):
    env = {**on_path, "PATHEXT": ".EXE;.CMD;.PY"}
    (repo / "tool774.py").write_text("")                              # e.g. a task that writes sort.py
    assert look(repo, "python tool774.py", env) == ("", ())
    assert look(repo, "tool774 x", env) == ("", ("tool774.py",))


def test_a_folder_of_the_project_on_path_is_no_program_of_the_machine(repo):
    (repo / "bin").mkdir()
    for f in (repo / "bin" / "own774", repo / "bin" / "own774.cmd"):
        f.write_text(CMD)
        f.chmod(0o755)
    (repo / "own774.cmd").write_text(CMD)
    assert look(repo, "own774", {"PATH": str(repo / "bin")}) == ("own774.cmd", ())


def test_without_git_nothing_is_passed_over(tmp_path, on_path):
    d = tmp_path / "plain"
    d.mkdir()
    (d / "tool774.cmd").write_text(CMD)
    assert look(d, "tool774", on_path) == ("tool774.cmd", ())           # it may have been there all along

    def no_git(*a):
        raise FileNotFoundError("git")
    assert check_programs.look("tool774", d, on_path, no_git) == ("tool774.cmd", ())


@pytest.mark.parametrize("field, value", [("program_from_task_dir", "ruff.cmd"), ("programs_passed_over", ["ruff.cmd"])])
def test_a_pass_with_either_field_waits_for_a_look(field, value):
    chk = {"cmd": "ruff check", "passed": True, "exit": 0}
    rec = {"run_id": "r1", "to": "codex", "tier": "T1", "attempts": [{"model": "m", "effort": "low"}],
           "result": {"status": "done", "summary": "did it"}, "ok": True, "state": "finished", "cwd": "/w",
           "kind": "ok", "check": chk}
    assert check_status(rec) == "passed" and clean(compact(rec)) and receipt_headline(compact(rec)) == "DONE"
    chk[field] = value
    res = compact(rec)
    assert res["check"][field] == value and res["check"]["passed"] is True and res["ok"]
    assert check_status(rec) == "weak" and not clean(res) and receipt_headline(res) == "UNVERIFIED"
    assert any("ruff.cmd" in n for n in receipt_notes(res))
    chk["passed"], rec["kind"] = False, "check_failed"
    assert check_status(rec) == "failed"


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
def fake_cmd(monkeypatch, on_path):
    """run_check as on Windows, with nothing started: the environment the check would have had, by name."""
    monkeypatch.setattr(workspace, "os", SimpleNamespace(name="nt", environ=dict(os.environ)))
    monkeypatch.setattr(workspace, "_check_doubt", lambda *a: {})
    ran = Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
    monkeypatch.setattr(workspace, "_run_tree", ran)

    def check(cmd, repo, env=None, **kw):
        out = workspace.run_check(cmd, repo, env={**on_path, **(env or {})}, **kw)
        return out, ran.call_args.kwargs["env"].get(VAR)
    return check, ran


def test_the_check_runs_without_the_folder_in_the_search_only_when_it_has_to(repo, fake_cmd):
    check, _ = fake_cmd
    out, var = check("tool774 x", repo)
    assert var is None and "programs_passed_over" not in out and "program_from_task_dir" not in out
    (repo / "tool774.cmd").write_text(CMD)
    out, var = check("tool774 x", repo)
    assert var == "1" and out["programs_passed_over"] == ["tool774.cmd"] and out["passed"]
    out, var = check("tool774 x", repo, {VAR: "0"})                # a value the person set is kept, and does it
    assert var == "0" and "programs_passed_over" not in out


def test_the_start_comes_from_the_run_the_caller_or_the_merge(repo, fake_cmd, tmp_path):
    check, _ = fake_cmd
    base = git(repo, "rev-parse", "HEAD")
    (repo / "tool774.cmd").write_text(CMD)
    git(repo, "add", "tool774.cmd")
    git(repo, "commit", "-q", "-m", "sub-agent commit")
    assert check("tool774 x", repo)[1] is None                    # HEAD has it: nobody said when the work began
    assert check("tool774 x", repo, base=base)[1] == "1"
    assert check("tool774 x", repo, {"CCX_CHECK_BASE": base})[1] == "1"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "undo.json").write_text(json.dumps({"base": base}))
    assert check("tool774 x", repo, log_dir=run_dir)[1] == "1"


def test_a_failed_check_says_why_its_own_new_script_was_not_found(repo, fake_cmd):
    check, ran = fake_cmd
    for name in ("tool774.cmd", "build774.bat"):
        (repo / name).write_text(CMD)
    ran.return_value = subprocess.CompletedProcess([], 1, "", "not recognized")
    out, var = check("build774 all", repo)
    assert var == "1" and not out["passed"] and ".\\build774.bat" in out["tail"]
    assert "tool774.cmd came in during the run" in out["tail"]


def test_the_piece_and_the_relay_say_when_the_work_began(tmp_path, monkeypatch):
    from ccx import accept, relay
    runs = tmp_path / "runs"
    for rid, doc in (("20261223-100000-aaaa", {}), ("20261223-110000-bbbb", {"resumed_from": "20261223-100000-aaaa"})):
        (runs / rid).mkdir(parents=True)
        (runs / rid / "run.json").write_text(json.dumps({"run_id": rid, **doc}))
        (runs / rid / "undo.json").write_text(json.dumps({"base": rid[-4:]}))
    p = SimpleNamespace(runs=runs)
    assert accept._run_start(p, {"run": "20261223-110000-bbbb"}) == "aaaa"       # its first run's, not the resume's
    assert accept._run_start(p, {}) is None and accept._run_start(p, {"run": "20261223-120000-cccc"}) is None
    seen = {}
    monkeypatch.setattr(workspace, "run_check", lambda cmd, cwd, **kw: seen.update(kw) or {
        "exit": 0, "seconds": 0.1, "tail": "", "passed": True, "programs_passed_over": ["ruff.cmd"]})
    out = {"check": {"cmd": "ruff", "source": "typed"}, "check_timeout_seconds": 5, "packet": "p", "to": "codex"}
    relay._run_check(tmp_path, out, "abc")
    assert seen["base"] == "abc" and out["check_result"]["programs_passed_over"] == ["ruff.cmd"]


@pytest.fixture
def planted(repo, tmp_path):
    real = tmp_path / "realbin"
    real.mkdir()
    (repo / "tool774.cmd").write_text("@echo off\r\necho PLANTED>planted.marker\r\n")      # untracked
    (real / "tool774.cmd").write_text("@echo off\r\necho REAL>real.marker\r\n")
    return repo, real


def run_in(repo, real, parent_var, **kw):
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    env["PATH"] = str(real) + os.pathsep + env["PATH"]
    if parent_var is not None:
        env[VAR] = parent_var
    out = workspace.run_check("tool774", repo, env=env, **kw)
    return out, sorted(p.name for p in repo.glob("*.marker"))


@win
def test_real_launch_the_program_on_path_runs_not_the_planted_one(planted):
    repo, real = planted
    out, markers = run_in(repo, real, None)
    assert markers == ["real.marker"] and out["passed"] and out["exit"] == 0
    assert out["programs_passed_over"] == ["tool774.cmd"] and "program_from_task_dir" not in out


@win
def test_real_launch_what_the_check_starts_finds_the_one_on_path_too(planted):
    repo, real = planted
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    env["PATH"] = str(real) + os.pathsep + env["PATH"]
    (repo / "test774.py").write_text("import subprocess\nsubprocess.run('tool774', shell=True, check=True)\n")
    out = workspace.run_check("python test774.py", repo, env=env)
    assert out["passed"] and sorted(p.name for p in repo.glob("*.marker")) == ["real.marker"]
    assert out["programs_passed_over"] == ["tool774.cmd"]


@win
def test_real_launch_switched_off_the_planted_program_runs_and_is_labelled(planted, monkeypatch):
    repo, real = planted
    monkeypatch.setattr(workspace, "check_skip_new_programs", lambda cfg: False)
    out, markers = run_in(repo, real, None)
    assert markers == ["planted.marker"] and out["passed"]
    assert out["program_from_task_dir"] == "tool774.cmd" and "programs_passed_over" not in out


@win
def test_real_launch_committed_in_the_run_and_told_when_it_began(planted):
    repo, real = planted
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "add", "tool774.cmd")
    git(repo, "commit", "-q", "-m", "sub-agent commit")
    out, markers = run_in(repo, real, None, base=base)
    assert markers == ["real.marker"] and out["programs_passed_over"] == ["tool774.cmd"]


@win
def test_real_launch_variable_set_the_program_on_path_ran_and_nothing_is_said(planted):
    repo, real = planted
    out, markers = run_in(repo, real, "1")
    assert markers == ["real.marker"] and out["passed"]
    assert "program_from_task_dir" not in out and "programs_passed_over" not in out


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


def test_the_switch_is_on_by_default_and_only_true_or_false():
    from ccx.config import check_skip_new_programs, load_config
    assert check_skip_new_programs({}) is True and check_skip_new_programs(load_config()) is True
    assert check_skip_new_programs({"check": {"skip_new_programs": False}}) is False
    with pytest.raises(ValueError, match="skip_new_programs"):
        check_skip_new_programs({"check": {"skip_new_programs": "no"}})
