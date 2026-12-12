"""The L2 merge takes only a branch that grew straight from where its run started: no merge commits (what comes in with
one is not easy to review in a diff), and not moved onto another commit since (what was reviewed and what a merge would
bring in are then not the same changes). Anything else goes to the person. Git in temp folders, no CLI needed."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import (L2, _git_identity, git, record_of, repo_behind_upstream, repo_with_run,  # noqa: E402,F401
                           resume_of, run_ccx, run_env, work_repo, worktree_run)

from ccx import autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import chain_snapshot, full_tree, make_worktree, mark_run_end, undo_snapshot  # noqa: E402

WHY = "the automatic merge only takes a branch without any"
MOVED = "does not grow straight from where its run started"


def commit_file(d, name, message):
    (d / name).write_text("n = 1\n", encoding="utf-8")
    git(d, "add", name)
    git(d, "commit", "-qm", message)
    return git(d, "rev-parse", "HEAD")


def edit_record(run_id, **fields):
    f = paths().runs / run_id / "run.json"
    f.write_text(json.dumps({**record_of(run_id), **fields}), encoding="utf-8")


def snapshot(run_id, wt):
    """The start record a write run leaves (undo.json), taken now."""
    (paths().runs / run_id / "undo.json").write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")


def second_run(repo, first, run_id="20261025-000001-abcd"):
    """Another run with its own worktree from the project's HEAD as it is now, one edit left uncommitted."""
    wt = make_worktree(repo, run_id)
    (paths().runs / run_id).mkdir(parents=True)
    snapshot(run_id, wt)
    (wt / "a.py").write_text("x = 1\ny = 1\n", encoding="utf-8")
    rec = {**record_of(first), "run_id": run_id, "cwd": str(wt), "checked_tree": full_tree(wt)}
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    return run_id, wt


def merge_side_branch(d, name="side.py"):
    """An ordinary merge commit on the branch `d` has checked out: a side branch with one new file, merged back."""
    here = git(d, "symbolic-ref", "--short", "HEAD")
    side = f"side-{name.split('.')[0]}"
    git(d, "checkout", "-qb", side)
    commit_file(d, name, f"add {name}")
    git(d, "checkout", "-q", here)
    git(d, "merge", "-q", "--no-ff", "-m", f"Merge {side}", side)


def merges_recorded():
    """The runs the ledger has an automatic merge of."""
    f = paths().ledger
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    return [r["run_id"] for r in rows if r.get("type") == "auto_merge"]


def nothing_recorded(run_id):
    return not merges_recorded() and not (paths().runs / run_id / "merge.json").exists()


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
    run_id, _ = second_run(repo, first)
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
        if args[:2] == ("rev-list", "--merges"):
            hit.append(args)
            return answer
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", fake)
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert hit, "the failure was not injected"
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1 and "cannot tell whether" in out["why_not"][0], out
    assert answer[1] in out["why_not"][0] and "无法确认" in out["why_not"][0], out
    assert "看过之后可以手动合" in out["why_not"][0] and f"--no-commit ccx/{run_id}" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip   # nothing committed
    assert nothing_recorded(run_id)


def test_the_commit_that_gets_merged_is_the_one_looked_at(tmp_path, monkeypatch):
    """The commit about to be merged is looked at once more, and refused the same way."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    real, injected = autonomy.commit_sha, []

    def late(w, *a, **kw):
        git(wt, "checkout", "-qb", "side")
        git(wt, "commit", "-qam", "the work, on a side branch")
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


# ---- the branch was moved onto another commit since its run started ----

def refused_as_moved(repo, run_id, before, apply):
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1, out                                # nothing else is wrong with this run
    why = out["why_not"][0]
    assert MOVED in why and "运行分支不是从记录的起点直接往前长出来的" in why, out
    assert f"merge --no-ff --no-commit {out['branch']}" in why, out        # how to merge it by hand
    assert git(repo, "rev-parse", "HEAD") == before                     # the target branch did not move
    return why


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("committed", [True, False], ids=["committed", "uncommitted"])
def test_a_branch_moved_onto_a_later_commit_goes_to_the_person(tmp_path, committed, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    start = git(wt, "rev-parse", "HEAD")
    before = commit_file(repo, "later.py", "a later commit on the target branch")
    if committed:
        git(wt, "commit", "-qam", "the work")
        git(wt, "rebase", "-q", "work")
    else:
        git(wt, "rebase", "-q", "--autostash", "work")
    edit_record(run_id, checked_tree=full_tree(wt))
    tip = git(wt, "rev-parse", "HEAD")
    why = refused_as_moved(repo, run_id, before, apply)
    assert start[:12] in why and before[:12] in why
    assert git(repo, "rev-parse", f"ccx/{run_id}") == tip and nothing_recorded(run_id)      # nothing committed either


@pytest.mark.parametrize("apply", [False, True])
def test_a_branch_moved_onto_an_earlier_commit_goes_to_the_person(tmp_path, apply):
    repo, first = repo_with_run(tmp_path)
    earlier = git(repo, "rev-parse", "HEAD")
    before = commit_file(repo, "later.py", "the commit the run starts from")
    run_id, wt = second_run(repo, first)
    git(wt, "commit", "-qam", "the work")
    git(wt, "rebase", "-q", "--onto", earlier, before)
    edit_record(run_id, checked_tree=full_tree(wt))
    refused_as_moved(repo, run_id, before, apply)
    assert nothing_recorded(run_id)


def test_a_project_on_a_branch_without_the_runs_start_goes_to_the_person(tmp_path):
    repo, first = repo_with_run(tmp_path)
    git(repo, "branch", "elsewhere")
    commit_file(repo, "later.py", "the commit the run starts from")
    run_id, _ = second_run(repo, first)
    git(repo, "checkout", "-q", "elsewhere")
    refused_as_moved(repo, run_id, git(repo, "rev-parse", "HEAD"), True)
    git(repo, "checkout", "-q", "work")                 # back on a branch that has it: merged as usual
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]


def test_a_branch_moved_after_the_first_look_is_not_merged(tmp_path, monkeypatch):
    """The commit about to be merged is looked at once more, and refused the same way."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(repo, "commit", "-q", "--allow-empty", "-m", "a later commit on the target branch")
    before = git(repo, "rev-parse", "HEAD")
    real, injected = autonomy.commit_sha, []

    def late(w, *a, **kw):
        git(wt, "rebase", "-q", "--autostash", "work")
        injected.append(1)
        return real(w, *a, **kw)

    monkeypatch.setattr(autonomy, "commit_sha", late)
    refused_as_moved(repo, run_id, before, True)
    assert injected and nothing_recorded(run_id)


def test_a_run_resumed_after_its_branch_was_merged_is_merged_again(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]
    last = resume_of(run_id, "20261025-000100-r1")["run_id"]
    snapshot(last, wt)
    (wt / "more.py").write_text("m = 1\n", encoding="utf-8")
    edit_record(last, checked_tree=full_tree(wt))
    assert autonomy.merge(paths(), last, L2)["can_merge"] is True
    out = autonomy.merge(paths(), last, L2, apply=True)
    assert out["merged"] and out["files"] == ["more.py"] and (repo / "more.py").exists(), out


def test_a_real_run_and_its_resume_keep_their_start(tmp_path):
    """Through `ccx run` and `ccx resume` (fake CLIs): the records they write are the ones looked at here."""
    repo = work_repo(tmp_path)
    env = {**run_env(tmp_path), "FAKE_TOUCH": "1"}
    code, out = run_ccx(env, *worktree_run(repo))
    assert code == 0, out
    commit_file(repo, "later.py", "a later commit on the target branch")
    assert autonomy.merge(paths(), out["run_id"], L2, apply=True)["merged"]
    code, more = run_ccx(env, "resume", out["run_id"], "one more thing", "--check", "python -c pass", "--review", "on")
    assert code == 0, more
    assert autonomy.merge(paths(), more["run_id"], L2)["can_merge"] is True
    got = autonomy.merge(paths(), more["run_id"], L2, apply=True)
    assert got["merged"] and len(got["files"]) == 1, got         # only what the resume added


def test_a_merge_ccx_did_not_make_is_no_new_start(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the work")
    git(repo, "merge", "-q", "--no-ff", "-m", "by hand", f"ccx/{run_id}")
    before = git(repo, "rev-parse", "HEAD")
    last = resume_of(run_id, "20261025-000100-r1")["run_id"]
    (wt / "more.py").write_text("m = 1\n", encoding="utf-8")
    edit_record(last, checked_tree=full_tree(wt))
    refused_as_moved(repo, last, before, True)


def test_a_branch_the_project_already_has_is_nothing_changed_not_moved(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]
    assert autonomy.merge(paths(), run_id, L2)["why_not"] == ["nothing changed"]


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("record", [None, "{not json", "[]", "{}"], ids=["missing", "unreadable", "a list", "no head"])
def test_a_run_without_a_record_of_its_start_is_a_refusal(tmp_path, record, apply):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    f = paths().runs / run_id / "undo.json"
    f.unlink() if record is None else f.write_text(record, encoding="utf-8")
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert out["can_merge"] is False and len(out["why_not"]) == 1, out
    assert "no record of where" in out["why_not"][0] and "找不到运行起点的记录" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(run_id)


@pytest.mark.parametrize("apply", [False, True])
def test_git_that_cannot_say_where_the_branch_joins_is_a_refusal(tmp_path, monkeypatch, apply):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    real, hit = autonomy._git, []

    def fake(cwd, *args, **kw):
        if args[:2] == ("merge-base", "HEAD"):
            hit.append(args)
            return 128, "fatal: bad object"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", fake)
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert hit, "the failure was not injected"
    assert out["can_merge"] is False and len(out["why_not"]) == 1, out
    assert "cannot tell whether" in out["why_not"][0] and "bad object" in out["why_not"][0], out
    assert "看过之后可以手动合" in out["why_not"][0] and f"--no-commit ccx/{run_id}" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(run_id)


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("with_merge", [False, True])
def test_a_branch_with_no_commit_in_common_gets_no_steps_that_cannot_work(tmp_path, with_merge, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    git(wt, "checkout", "-q", "--orphan", "fresh")
    git(wt, "commit", "-qam", "a history of its own")
    if with_merge:
        merge_side_branch(wt)
    git(wt, "checkout", "-q", "-B", f"ccx/{run_id}")
    edit_record(run_id, checked_tree=full_tree(wt))
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert out["can_merge"] is False and out["merged"] is False, out
    why = " ".join(out["why_not"])
    assert "have no commit in common" in why and "没有共同的提交" in why, out
    assert "--no-commit" not in why, out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(run_id)


@pytest.mark.parametrize("apply", [False, True])
def test_an_upstream_run_whose_branch_was_moved_goes_to_the_person(tmp_path, apply):
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "merge", "-q", "--ff-only", "origin/work")                 # the project has pulled
    wt, start = Path(record_of(run_id)["cwd"]), record_of(run_id)["base_sha"]
    before = commit_file(repo, "later.py", "a later commit on the target branch")
    git(wt, "commit", "-qam", "the work")
    git(wt, "rebase", "-q", "work")
    edit_record(run_id, checked_tree=full_tree(wt))
    why = refused_as_moved(repo, run_id, before, apply)
    assert start[:12] in why and before[:12] in why and nothing_recorded(run_id)


@pytest.mark.parametrize("record", ["{not json", "[]", "{}", "not a merge commit"])
def test_an_earlier_merge_that_cannot_be_read_back_is_no_new_start(tmp_path, record):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    start = git(repo, "rev-parse", "HEAD")
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]
    before = git(repo, "rev-parse", "HEAD")
    if record == "not a merge commit":
        record = json.dumps({"head": start})
    (paths().runs / run_id / "merge.json").write_text(record, encoding="utf-8")
    last = resume_of(run_id, "20261025-000100-r1")["run_id"]
    (wt / "more.py").write_text("m = 1\n", encoding="utf-8")
    edit_record(last, checked_tree=full_tree(wt))
    refused_as_moved(repo, last, before, True)


@pytest.mark.parametrize("own_branch", [False, True])
@pytest.mark.parametrize("broken", ["missing", "{not json", "[]", "loop"])
def test_a_resume_chain_that_breaks_is_a_refusal(tmp_path, broken, own_branch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    resume_of(run_id, "20261025-000100-r1")
    last = resume_of("20261025-000100-r1", "20261025-000200-r2")["run_id"]
    snapshot(last, wt)
    if own_branch:
        git(wt, "checkout", "-qb", f"ccx/{last}")
    assert autonomy._run_chain(paths(), record_of(last), last) == [last, "20261025-000100-r1", run_id]
    middle = paths().runs / "20261025-000100-r1" / "run.json"
    if broken == "missing":
        middle.unlink()
    elif broken == "loop":
        edit_record("20261025-000100-r1", resumed_from=last)
    else:
        middle.write_text(broken, encoding="utf-8")
    assert autonomy._run_chain(paths(), record_of(last), last) == []
    before = git(repo, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), last, L2, apply=True)
    assert out["can_merge"] is False and out["merged"] is False, out
    reason = "cannot tell where this run started" if own_branch else "cannot tell which branch this run worked on"
    assert any(reason in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(last)


@pytest.mark.parametrize("broken", [None, "missing", "{not json", "[]", "loop"])
def test_a_chain_that_breaks_past_a_record_that_names_its_base_is_a_refusal(tmp_path, broken):
    """Only the walk back to the first run meets the break here: the branch and the base are settled before it."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    resume_of(run_id, "20261025-000100-r1", worktree_base="head")
    last = resume_of("20261025-000100-r1", "20261025-000200-r2")["run_id"]
    git(wt, "checkout", "-qb", f"ccx/{last}")
    first = paths().runs / run_id / "run.json"
    if broken == "missing":
        first.unlink()
    elif broken == "loop":
        edit_record(run_id, resumed_from=last)
    elif broken:
        first.write_text(broken, encoding="utf-8")
    before = git(repo, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), last, L2, apply=True)
    if not broken:                                      # the same chain, whole: merged
        assert out["merged"], out
        return
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1 and "no record of where" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(last)


@pytest.mark.parametrize("resumes, whole", [(0, True), (1, True), (20, True), (21, False)])
def test_a_chain_is_followed_back_over_twenty_resumes_at_most(resumes, whole):
    ids = [f"r{n}" for n in range(resumes + 1)]         # r0 is the first run
    for n, i in enumerate(ids):
        (paths().runs / i).mkdir(parents=True)
        rec = {"run_id": i, **({"resumed_from": ids[n - 1]} if n else {})}
        (paths().runs / i / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    assert autonomy._run_chain(paths(), record_of(ids[-1]), ids[-1]) == (ids[::-1] if whole else [])


def test_a_run_that_names_itself_as_the_one_it_resumed_has_no_chain():
    assert autonomy._run_chain(paths(), {"run_id": "r0", "resumed_from": "r0"}, "r0") == []


@pytest.mark.parametrize("moved", [False, True])
def test_a_resume_on_a_branch_of_its_own_counts_from_the_first_runs_start(tmp_path, moved):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = commit_file(repo, "later.py", "a later commit on the target branch")
    if moved:
        git(wt, "rebase", "-q", "--autostash", "work")
    else:
        git(wt, "commit", "-qam", "the work")
    last = resume_of(run_id, "20261025-000100-r1")["run_id"]
    snapshot(last, wt)                                  # the resume's own record: not where the branch started
    git(wt, "checkout", "-qb", f"ccx/{last}")
    (wt / "more.py").write_text("m = 1\n", encoding="utf-8")
    edit_record(last, checked_tree=full_tree(wt))
    if moved:
        refused_as_moved(repo, last, before, True)
    else:
        out = autonomy.merge(paths(), last, L2, apply=True)
        assert out["merged"] and out["branch"] == f"ccx/{last}", out


def test_a_run_in_a_worktree_another_run_made_is_a_refusal(tmp_path):
    repo, first = repo_with_run(tmp_path)
    wt, run_id = Path(record_of(first)["cwd"]), "20261025-000001-abcd"
    (paths().runs / run_id).mkdir(parents=True)
    (paths().runs / run_id / "run.json").write_text(json.dumps({**record_of(first), "run_id": run_id}), encoding="utf-8")
    snapshot(run_id, wt)
    git(wt, "checkout", "-qb", f"ccx/{run_id}")
    before = git(repo, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["can_merge"] is False and "no record of where" in " ".join(out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and nothing_recorded(run_id)


# ---- a run resumed after ccx merged its branch once: the review has to count from the merged commit ----

FROM_ELSEWHERE = "the start recorded for this run is not that commit"


def refused_after_a_merge(repo, run_id, before, apply=True):
    out = autonomy.merge(paths(), run_id, L2, apply=apply)
    assert out["can_merge"] is False and out["merged"] is False, out
    assert len(out["why_not"]) == 1, out                                # nothing else is wrong with this run
    why = out["why_not"][0]
    assert FROM_ELSEWHERE in why and "这条分支已经自动合过一次" in why and "不是同一份" in why, out
    assert f"merge --no-ff --no-commit {out['branch']}" in why, out        # how to merge it by hand
    assert git(repo, "rev-parse", "HEAD") == before and only_earlier_merges_recorded(run_id)


def only_earlier_merges_recorded(run_id):
    return (bool(merges_recorded()) and run_id not in merges_recorded()
            and not (paths().runs / run_id / "merge.json").exists())


def upstream_repo(tmp_path):
    """A project whose `work` trails origin/work by one commit."""
    repo = work_repo(tmp_path)
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "remote.git"))
    git(repo, "remote", "add", "origin", str(tmp_path / "remote.git"))
    commit_file(repo, "upstream.py", "someone else's work")
    git(repo, "push", "-qu", "origin", "work")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    return repo


def real_run_merged_then_resumed(tmp_path, upstream, own_commit, drops):
    """`ccx run`, an L2 merge and `ccx resume`, through the fake CLIs: the records are the ones they really write."""
    repo = upstream_repo(tmp_path) if upstream else work_repo(tmp_path)
    env = run_env(tmp_path)
    first = {"FAKE_WRITE": "one.py=n = 1;two.py=n = 2", **({"FAKE_COMMIT": "the work"} if own_commit else {})}
    args = worktree_run(repo)
    code, out = run_ccx({**env, **first}, *args[:-1], *(["--base", "upstream"] if upstream else []), args[-1])
    assert code == 0, out
    if upstream:
        assert record_of(out["run_id"])["base_sha"] == git(repo, "rev-parse", "origin/work")
        git(repo, "merge", "-q", "--ff-only", "origin/work")            # the project has pulled
    assert autonomy.merge(paths(), out["run_id"], L2, apply=True)["merged"]
    assert (repo / "one.py").exists() and (repo / "two.py").exists()
    _, more = run_ccx({**env, "FAKE_DELETE": drops}, "resume", out["run_id"], "one more thing",
                      "--check", "python -c pass", "--review", "on")
    return repo, more["run_id"]


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("upstream", [False, True], ids=["from HEAD", "from the upstream"])
def test_a_real_resume_reviewed_from_before_the_merged_commit_goes_to_the_person(tmp_path, upstream, apply):
    repo, last = real_run_merged_then_resumed(tmp_path, upstream, own_commit=True, drops="two.py")
    assert record_of(last)["review"]["verdict"] == "pass"
    refused_after_a_merge(repo, last, git(repo, "rev-parse", "HEAD"), apply)
    assert (repo / "two.py").exists()


@pytest.mark.parametrize("upstream, drops", [(False, "two.py"), (False, "one.py;two.py"), (True, "two.py")],
                         ids=["from HEAD", "from HEAD, all of it", "from the upstream"])
def test_a_real_resume_reviewed_from_the_merged_commit_is_merged_again(tmp_path, upstream, drops):
    repo, last = real_run_merged_then_resumed(tmp_path, upstream, own_commit=False, drops=drops)
    assert record_of(last)["review"]["verdict"] == "pass"
    assert autonomy.merge(paths(), last, L2)["can_merge"] is True
    out = autonomy.merge(paths(), last, L2, apply=True)
    assert out["merged"], out
    assert not any((repo / n).exists() for n in drops.split(";")) and (repo / "a.py").exists()


@pytest.mark.parametrize("upstream", [False, True], ids=["from HEAD", "from the upstream"])
def test_a_real_resume_that_leaves_nothing_to_review_goes_to_the_person(tmp_path, upstream):
    """Back where the first run started: there is no diff, so no review runs, and that alone is a refusal already."""
    repo, last = real_run_merged_then_resumed(tmp_path, upstream, own_commit=True, drops="one.py;two.py")
    before = git(repo, "rev-parse", "HEAD")
    assert not record_of(last).get("review")
    for apply in (False, True):
        out = autonomy.merge(paths(), last, L2, apply=apply)
        assert out["can_merge"] is False and out["merged"] is False, out
        why = " ".join(out["why_not"])
        assert "the independent review did not pass (none ran)" in why and FROM_ELSEWHERE in why, out
    assert git(repo, "rev-parse", "HEAD") == before and only_earlier_merges_recorded(last)


def merged_once(tmp_path, own_commit=False):
    """(project, first run, its worktree): the run's branch merged by ccx once, records as real runs leave them."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    if own_commit:
        git(wt, "commit", "-qam", "the work")
    mark_run_end(paths().runs / run_id, wt)
    assert autonomy.merge(paths(), run_id, L2, apply=True)["merged"]
    return repo, run_id, wt


def resumed(prev, n, wt, name=None, commit=False):
    """Resume `n` of `prev` as `ccx resume` records it: its start (its predecessor's while nothing changed in
    between), one new file `name`, its end."""
    rid = resume_of(prev, f"20261025-00{n:02d}00-r{n}")["run_id"]
    f = paths().runs / rid / "undo.json"
    f.write_text(json.dumps(chain_snapshot(paths(), record_of(rid), wt, prev)), encoding="utf-8")
    if name:
        (wt / name).write_text("n = 1\n", encoding="utf-8")
    if commit:
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", f"resume {n}")
    mark_run_end(f.parent, wt)
    edit_record(rid, checked_tree=full_tree(wt))
    return rid


def test_several_resumes_after_a_merge_count_from_it_together(tmp_path):
    """The run that gets merged is the one asked: its own record, which carries on the start of the ones before it."""
    repo, first, wt = merged_once(tmp_path)
    one = resumed(first, 1, wt, "one.py")
    last = resumed(one, 2, wt, "two.py")
    out = autonomy.merge(paths(), last, L2, apply=True)
    assert out["merged"] and out["files"] == ["one.py", "two.py"], out


def test_a_resume_counts_from_the_last_merge_not_an_earlier_one(tmp_path):
    repo, first, wt = merged_once(tmp_path)
    one = resumed(first, 1, wt, "one.py", commit=True)
    assert autonomy.merge(paths(), one, L2, apply=True)["merged"]
    last = resumed(one, 2, wt, "two.py")                # carries on resume 1's start: the first merge
    refused_after_a_merge(repo, last, git(repo, "rev-parse", "HEAD"))


@pytest.mark.parametrize("left", ["nothing", "an edit", "a new file", "a commit"])
def test_a_start_missing_in_the_middle_counts_only_when_nothing_was_left_there(tmp_path, left):
    """Resume 1 has no record of its start, so resume 2 counts from where it found the worktree itself: the merged
    commit, or that plus what resume 1 left, which the review of resume 2 was then not given."""
    repo, first, wt = merged_once(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    one = resumed(first, 1, wt)
    (paths().runs / one / "undo.json").unlink()
    if left == "an edit":
        (wt / "a.py").write_text("x = 2\n", encoding="utf-8")
    elif left != "nothing":
        (wt / "one.py").write_text("n = 1\n", encoding="utf-8")
    if left == "a commit":
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", "resume 1")
    last = resumed(one, 2, wt, "two.py")
    if left == "nothing":
        assert autonomy.merge(paths(), last, L2, apply=True)["merged"]
    else:
        refused_after_a_merge(repo, last, before)


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("record", [None, "{not json", "[]", "{}", "no list of untracked files"])
def test_a_resume_after_a_merge_without_its_own_start_is_a_refusal(tmp_path, record, apply):
    """Never read from another run of the chain, also when that one has a good record."""
    repo, first, wt = merged_once(tmp_path)
    one = resumed(first, 1, wt, "one.py")
    last = resumed(one, 2, wt, "two.py")
    f = paths().runs / last / "undo.json"
    if record is None:
        f.unlink()
    elif record.startswith("no list"):
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "untracked": None}), encoding="utf-8")
    else:
        f.write_text(record, encoding="utf-8")
    refused_after_a_merge(repo, last, git(repo, "rev-parse", "HEAD"), apply)
