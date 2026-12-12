"""The L2 merge takes only a branch without merge commits: what comes in with one is not easy to review in a diff, so
such a branch goes to the person. Ordinary merge commits only, git in temp folders, no CLI needed."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401

from ccx import autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree, make_worktree  # noqa: E402

WHY = "the automatic merge only takes a branch without any"


def commit_file(d, name, message):
    (d / name).write_text("n = 1\n", encoding="utf-8")
    git(d, "add", name)
    git(d, "commit", "-qm", message)
    return git(d, "rev-parse", "HEAD")


def edit_record(run_id, **fields):
    f = paths().runs / run_id / "run.json"
    f.write_text(json.dumps({**record_of(run_id), **fields}), encoding="utf-8")


def merge_side_branch(d, name="side.py"):
    """An ordinary merge commit on the branch `d` has checked out: a side branch with one new file, merged back."""
    here = git(d, "symbolic-ref", "--short", "HEAD")
    side = f"side-{name.split('.')[0]}"
    git(d, "checkout", "-qb", side)
    commit_file(d, name, f"add {name}")
    git(d, "checkout", "-q", here)
    git(d, "merge", "-q", "--no-ff", "-m", f"Merge {side}", side)


def nothing_recorded(run_id):
    p = paths()
    rows = p.ledger.read_text(encoding="utf-8").splitlines() if p.ledger.exists() else []
    return (not any(json.loads(x).get("type") == "auto_merge" for x in rows)
            and not (p.runs / run_id / "merge.json").exists())


def merge_target(repo, wt):
    commit_file(repo, "later.py", "a later commit on the target branch")
    git(wt, "merge", "-q", "--no-ff", "-m", "Merge work", "work")


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("into_branch", [lambda repo, wt: merge_side_branch(wt), merge_target],
                         ids=["a side branch", "the target branch"])
def test_a_branch_with_a_merge_commit_goes_to_the_person(tmp_path, into_branch, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the work")
    into_branch(repo, wt)
    edit_record(run_id, checked_tree=full_tree(wt))
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1, out                                # nothing else is wrong with this run
    why = out["why_not"][0]
    assert "1 merge commit(s)" in why and WHY in why and "自动合并只接受不带合并提交的分支" in why, out
    assert f"merge --no-ff --no-commit ccx/{run_id}" in why, out           # how to merge it by hand
    assert git(repo, "rev-parse", "HEAD") == before                     # the target branch did not move
    assert git(repo, "rev-parse", f"ccx/{run_id}") == tip               # the branch and its commits stay
    assert nothing_recorded(run_id)


def test_the_steps_in_the_refusal_merge_the_branch_by_hand(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the work")
    merge_side_branch(wt)
    git(repo, "merge", "--no-ff", "--no-commit", f"ccx/{run_id}")
    assert git(repo, "diff", "--cached", "--name-only").split() == ["a.py", "side.py"]
    git(repo, "commit", "-q", "--no-edit")
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8") and (repo / "side.py").exists()


@pytest.mark.parametrize("committed", [False, True])
def test_a_branch_without_merge_commits_is_merged_as_before(tmp_path, committed):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    if committed:
        git(wt, "commit", "-qam", "the work")
    commit_file(repo, "later.py", "a later commit on the target branch")
    assert autonomy.merge(paths(), run_id, L2)["can_merge"] is True
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    assert "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8") and (repo / "later.py").exists()
    assert not nothing_recorded(run_id)


def test_merge_commits_the_target_already_has_do_not_count(tmp_path):
    repo, first = repo_with_run(tmp_path)
    merge_side_branch(repo)                             # part of the target's history before the worktree starts
    run_id = "20261025-000001-abcd"
    wt = make_worktree(repo, run_id)
    (wt / "a.py").write_text("x = 1\ny = 1\n", encoding="utf-8")
    (paths().runs / run_id).mkdir(parents=True)
    rec = {**record_of(first), "run_id": run_id, "cwd": str(wt), "checked_tree": full_tree(wt)}
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    assert autonomy.merge(paths(), run_id, L2)["can_merge"] is True
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]


def test_merge_commits_of_an_upstream_the_target_lacks_are_not_called_the_runs(tmp_path):
    """A --base upstream run on a target that is behind: the reason stays "pull first", and after the pull it merges."""
    repo, run_id = repo_with_run(tmp_path)
    git(repo, "checkout", "-qb", "upstream")
    merge_side_branch(repo)
    start = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "work")
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "merge", "-q", "--ff-only", "upstream")     # the worktree starts at the upstream's tip
    edit_record(run_id, worktree_base="upstream", base_sha=start, base_ref="origin/work", checked_tree=full_tree(wt))
    out = autonomy.merge(paths(), run_id, L2)
    assert out["can_merge"] is False and len(out["why_not"]) == 1 and "pull first" in out["why_not"][0], out
    git(repo, "merge", "-q", "--ff-only", "upstream")
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("answer", [(128, "fatal: bad revision"), (0, "")], ids=["git fails", "no number"])
def test_git_that_cannot_count_them_is_a_refusal(tmp_path, monkeypatch, answer, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, hit = autonomy._git, []

    def fake(cwd, *args, **kw):
        if args[:2] == ("rev-list", "--min-parents=2"):
            hit.append(args)
            return answer
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", fake)
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert hit, "the failure was not injected"
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1 and "cannot tell whether" in out["why_not"][0], out
    assert answer[1] in out["why_not"][0] and "无法确认" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip   # nothing committed
    assert nothing_recorded(run_id)


def test_the_commit_that_gets_merged_is_the_one_looked_at(tmp_path, monkeypatch):
    """A merge commit that lands on the branch after the first look, with the content the check saw."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    real, injected = autonomy.commit_sha, []

    def late(w, *a, **kw):
        git(wt, "checkout", "-qb", "side")
        git(wt, "commit", "-qam", "the checked content, on a side branch")
        git(wt, "checkout", "-q", f"ccx/{run_id}")
        git(wt, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        injected.append(1)
        return real(w, *a, **kw)

    monkeypatch.setattr(autonomy, "commit_sha", late)
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert injected, "the late merge commit was not injected"
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1 and WHY in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(run_id)
