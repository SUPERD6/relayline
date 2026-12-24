"""#1071: a run that went on in a worktree is merged by ccx only when its own review counted from where the branch
started. What the worktree already had, and this review was not given, goes to the person. Real `ccx run` and
`ccx resume` with the fake CLIs; git in temp folders."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _own_procs import noted  # noqa: E402
from test_autonomy import (L2, _git_identity, git, record_of, repo_behind_upstream, repo_with_run,  # noqa: E402,F401
                           resume_of, run_ccx, run_env, work_repo, worktree_run)

from ccx import automerge, autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree, undo_snapshot  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
UNSEEN = "had changes before this run that its review did not look at"
CHECKED = ["--check", "python -c pass", "--review", "on"]


def lead_env(tmp_path, **extra):
    """One lead conversation for every call, so a later `ccx run` in the same folder goes on from the one before."""
    return {**run_env(tmp_path), "CLAUDE_CODE_SESSION_ID": "lead-1071", "CLAUDECODE": "1", **extra}


def first_run(tmp_path, **extra):
    repo = work_repo(tmp_path)
    code, out = run_ccx(lead_env(tmp_path, FAKE_WRITE="one.py=n = 1", **extra), *worktree_run(repo))
    assert code == 0, out
    return repo, out["run_id"], Path(record_of(out["run_id"])["cwd"])


def resume(tmp_path, run_id, name="two.py"):
    code, out = run_ccx(lead_env(tmp_path, FAKE_WRITE=f"{name}=n = 2"), "resume", run_id, "one more thing", *CHECKED)
    assert code == 0, out
    return out["run_id"]


def next_task(tmp_path, wt):
    code, out = run_ccx(lead_env(tmp_path, FAKE_WRITE="two.py=n = 2"), "run", "--from", "claude", "--to", "codex",
                        "--tier", "T1", "--mode", "write", "--cwd", str(wt), *CHECKED, "another file")
    assert code == 0, out
    return out["run_id"]


def kill(pid):
    """End one process this test started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20)
    else:
        os.kill(pid, signal.SIGKILL)


def interrupted_run(tmp_path):
    """A `ccx run` that ends half-way: no end record, and what it had so far committed."""
    repo, pid_file = work_repo(tmp_path), tmp_path / "fake.pid"
    env = lead_env(tmp_path, FAKE_STATUS="hang", FAKE_HANG_S="60", FAKE_PID=str(pid_file))
    proc = subprocess.Popen([sys.executable, str(REPO / "ccx.py"), *worktree_run(repo)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rec, end = None, time.time() + 45
    try:
        while not rec and time.time() < end and proc.poll() is None:
            time.sleep(0.2)
            for f in paths().runs.glob("*/run.json"):
                try:
                    r = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):           # being replaced just now
                    continue
                if r.get("session_id") and pid_file.exists() and pid_file.read_text():
                    rec = r
    finally:
        proc.kill()
        proc.wait(timeout=20)
        for pid in noted(pid_file):
            kill(pid)
    assert rec, "the run never got going"
    wt = Path(rec["cwd"])
    add(wt, "one.py", commit=True)
    assert "after" not in json.loads((paths().runs / rec["run_id"] / "undo.json").read_text(encoding="utf-8"))
    return repo, rec["run_id"], wt


def add(wt, name, commit=False):
    (wt / name).write_text("n = 1\n", encoding="utf-8")
    if commit:
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", f"add {name}")


def goes_to_the_person(repo, run_id):
    """Both the preview and --apply: refused for this reason alone, nothing merged, committed or recorded."""
    before, branch = git(repo, "rev-parse", "HEAD"), automerge.merge(paths(), run_id, L2)["branch"]
    tip = git(repo, "rev-parse", branch)
    for apply in (False, True):
        out = automerge.merge(paths(), run_id, L2, apply=apply)
        assert out["can_merge"] is False and out["merged"] is False, out
        assert len(out["why_not"]) == 1, out
        why = out["why_not"][0]
        assert UNSEEN in why and "续跑前 worktree 里已有这一轮审查没看过的改动" in why and "#1071" in why, out
        assert "a new file git does not ignore" in why and "git 没忽略的新文件" in why, out
        assert "commit only what belongs to the work" in why and "先看一眼列出的是不是都该提交" in why, out
        assert f"merge --no-ff --no-commit {branch}" in why, out                 # how to merge it by hand
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "rev-parse", branch) == tip
    assert not (paths().runs / run_id / "merge.json").exists()


@pytest.mark.parametrize("commit", [False, True], ids=["an edit", "a commit"])
def test_a_resume_after_a_change_by_hand_goes_to_the_person(tmp_path, commit):
    repo, first, wt = first_run(tmp_path)
    add(wt, "by_hand.py", commit)
    last = resume(tmp_path, first)
    assert record_of(last)["review"]["verdict"] == "pass"
    goes_to_the_person(repo, last)
    assert not (repo / "by_hand.py").exists()


@pytest.mark.parametrize("own_commit", [False, True])
def test_a_next_task_in_the_same_worktree_goes_to_the_person(tmp_path, own_commit):
    repo, first, wt = first_run(tmp_path, **({"FAKE_COMMIT": "one"} if own_commit else {}))
    last = next_task(tmp_path, wt)
    assert record_of(last)["resumed_from"] == first and record_of(last)["review"]["verdict"] == "pass"
    goes_to_the_person(repo, last)


def test_a_resume_of_an_interrupted_run_that_had_commits_goes_to_the_person(tmp_path):
    repo, first, _ = interrupted_run(tmp_path)
    last = resume(tmp_path, first)
    assert record_of(last)["resumed_from"] == first and record_of(last)["review"]["verdict"] == "pass"
    goes_to_the_person(repo, last)


@pytest.mark.parametrize("own_commit", [False, True])
@pytest.mark.parametrize("resumes", [1, 2])
def test_resumes_with_nothing_in_between_are_merged(tmp_path, resumes, own_commit):
    repo, last, _ = first_run(tmp_path, **({"FAKE_COMMIT": "one"} if own_commit else {}))
    names = ["two.py", "three.py"][:resumes]
    for name in names:
        last = resume(tmp_path, last, name)
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] and sorted(out["files"]) == sorted(["one.py", *names]), out


def test_a_fix_round_after_the_review_is_merged(tmp_path):
    """ccx's own second round (the review named an issue, the sub-agent went on by itself) counts from the first."""
    repo, last, _ = first_run(tmp_path, FAKE_REVIEW="issues,pass")
    assert record_of(last)["resumed_from"] and record_of(last)["review"]["verdict"] == "pass"
    assert automerge.merge(paths(), last, L2, apply=True)["merged"]
    assert (repo / "one.py").exists()


def test_a_next_task_after_ccx_merged_the_branch_is_merged(tmp_path):
    repo, first, wt = first_run(tmp_path)
    assert automerge.merge(paths(), first, L2, apply=True)["merged"]
    last = next_task(tmp_path, wt)
    assert record_of(last)["resumed_from"] == first
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] and out["files"] == ["two.py"], out


def test_an_answer_to_a_board_message_in_the_worktree_goes_to_the_person(tmp_path):
    """`ccx say --resume` lets the run's session answer; a write run may edit while it does."""
    repo, first, _ = first_run(tmp_path)
    code, out = run_ccx(lead_env(tmp_path, FAKE_WRITE="two.py=n = 2"), "say", "--to", "codex", "--cwd", str(repo),
                        "--resume", first, "one more file, please")
    assert code == 0, out
    last = out["resumed"]["run_id"]
    assert record_of(last)["mode"] == "write" and record_of(last)["review"]["verdict"] == "pass"
    goes_to_the_person(repo, last)


@pytest.mark.parametrize("resume_first", [False, True])
def test_a_merge_the_project_got_in_the_way_of_is_tried_again_not_resumed(tmp_path, monkeypatch, resume_first):
    """ccx has committed the work, then finds that the project moved on: the same run merges the next time."""
    repo, first, _ = first_run(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(autonomy, "project_moved", lambda *a, **k: "the project moved on")
        out = automerge.merge(paths(), first, L2, apply=True)
    assert out["merged"] is False and len(out["why_not"]) == 1, out
    assert f"ccx autonomy merge {first} --apply" in out["why_not"][0] and "#1071" in out["why_not"][0], out
    if resume_first:
        goes_to_the_person(repo, resume(tmp_path, first))
    out = automerge.merge(paths(), first, L2, apply=True)
    if resume_first:                                    # the worktree is no longer what this run's check saw
        assert out["merged"] is False and len(out["why_not"]) == 1, out
        assert "the worktree changed after the run's check and review" in out["why_not"][0], out
    else:
        assert out["merged"], out


def test_a_commit_git_cannot_read_back_just_then_is_tried_again(tmp_path, monkeypatch):
    repo, first, _ = first_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    with monkeypatch.context() as m:
        m.setattr(autonomy, "committed_matches", lambda *a, **k: None)
        out = automerge.merge(paths(), first, L2, apply=True)
    assert out["can_merge"] is False and out["merged"] is False and len(out["why_not"]) == 1, out
    why = out["why_not"][0]
    assert "cannot tell what was committed" in why and "git 暂时读不出这次提交的内容" in why, out
    assert f"ccx autonomy merge {first} --apply" in why, out
    assert "merge it yourself" not in why and "merge --no-ff" not in why, out
    assert git(repo, "rev-parse", "HEAD") == before
    out = automerge.merge(paths(), first, L2, apply=True)
    assert out["merged"], out


def test_a_commit_that_is_not_what_was_checked_does_not_merge_the_next_time_either(tmp_path, monkeypatch):
    """So the refusal does not send the person back to the same command."""
    repo, first, wt = first_run(tmp_path)
    real = autonomy.commit_sha

    def late(w, *a, **k):
        add(wt, "late.py")
        return real(w, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(autonomy, "commit_sha", late)
        out = automerge.merge(paths(), first, L2, apply=True)
    assert out["merged"] is False and "what was committed is not what the check and review saw" in out["why_not"][0], out
    assert "autonomy merge" not in out["why_not"][0], out
    out = automerge.merge(paths(), first, L2, apply=True)
    assert out["merged"] is False and any("the worktree changed after" in x for x in out["why_not"]), out


# ---- the records alone: what counts is the start of the run that gets merged ----

@pytest.mark.parametrize("make", [repo_with_run, repo_behind_upstream], ids=["from HEAD", "from the upstream"])
@pytest.mark.parametrize("start", ["the first run's", "after a change", "missing", "unreadable"])
def test_the_resumes_own_start_decides(tmp_path, make, start):
    repo, first = make(tmp_path)
    if make is repo_behind_upstream:
        git(repo, "merge", "-q", "--ff-only", "origin/work")            # the project has pulled
    wt = Path(record_of(first)["cwd"])
    last = resume_of(first, "20261125-000100-r1")["run_id"]
    f = paths().runs / last / "undo.json"
    if start == "after a change":
        f.write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")
    elif start == "missing":
        f.unlink()
    elif start == "unreadable":
        f.write_text("{not json", encoding="utf-8")
    add(wt, "two.py")
    rec = {**record_of(last), "checked_tree": full_tree(wt)}
    (paths().runs / last / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    if start == "the first run's":
        assert automerge.merge(paths(), last, L2, apply=True)["merged"]
    else:
        goes_to_the_person(repo, last)
