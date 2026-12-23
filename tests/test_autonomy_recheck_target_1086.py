"""#1086: the L2 merge looks at the project (branch, its tip, uncommitted changes) once more right before `git merge`,
after the worktree commit. Git in temp folders; the commit step is stubbed to do what another process would."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, git, record_of, repo_behind_upstream, repo_with_run  # noqa: E402
from test_autonomy_commit_window_1077 import write_during  # noqa: E402

from ccx import automerge, autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402


def run_with(monkeypatch, tmp_path, action):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(repo, "branch", "other")
    (repo / "b.py").write_text("b = 1\n", encoding="utf-8")    # a tracked file the merge does not touch
    git(repo, "add", "b.py")
    git(repo, "commit", "-qm", "b")
    tips = {x: git(repo, "rev-parse", x) for x in ("work", "other")}
    done = write_during(monkeypatch, wt, ("commit",), lambda: action(repo))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the change was not injected"
    return repo, wt, tips, out


def test_a_branch_switch_after_the_last_look_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: git(r, "checkout", "-q", "other"))
    assert not out["merged"] and not out["can_merge"], out
    assert any("项目检出的分支变了" in x and "branch changed" in x and "other" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"] and git(repo, "rev-parse", "other") == tips["other"]
    assert git(wt, "rev-parse", "HEAD")[:12] in " ".join(out["why_not"])      # the commit stays, and it is named


def test_a_new_commit_on_the_target_branch_is_not_merged(monkeypatch, tmp_path):
    def commit(r):
        (r / "c.py").write_text("c = 1\n", encoding="utf-8")
        git(r, "add", "c.py")
        git(r, "commit", "-qm", "someone else's")
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, commit)
    assert not out["merged"] and not out["can_merge"], out
    assert any("moved while the merge was being prepared" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") != tips["work"] and git(repo, "log", "-1", "--format=%s") == "someone else's"
    assert git(repo, "rev-parse", "other") == tips["other"]


def test_an_uncommitted_change_that_shows_up_in_the_project_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path,
                                   lambda r: (r / "b.py").write_text("b = 2\n", encoding="utf-8"))
    assert not out["merged"] and not out["can_merge"], out
    assert any("未提交的改动" in x and "uncommitted changes" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"]
    assert (repo / "b.py").read_text(encoding="utf-8") == "b = 2\n"           # the person's edit is left alone


def test_nothing_changing_merges_as_before(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: None)
    assert out["merged"] and "warning" not in out, out
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "work" and git(repo, "rev-parse", "HEAD^1") == tips["work"]
    row = ledger_rows()[-1]
    assert row["into"] == "work" and "confirmed_into" not in row and "off_target" not in row   # the usual row


def ledger_rows():
    import json
    if not paths().ledger.exists():
        return []
    rows = [json.loads(x) for x in paths().ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [x for x in rows if x.get("type") == "auto_merge"]


def around_merge(monkeypatch, repo, before=None, after=None):
    """Run `before()` once right before the project's `git merge` (after merge_branch read HEAD) and `after()` once
    right after it: what another process could do in the few git calls the second look cannot cover."""
    real, seen = autonomy._git, []

    def wrapper(cwd, *args, **kw):
        if not seen and Path(cwd) == repo and args[:1] == ("merge",) and "--abort" not in args:
            seen.append(1)
            if before:
                before()
            r = real(cwd, *args, **kw)
            if after:
                after()
            return r
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", wrapper)
    return seen


def branch_with_own_commit(repo, name):
    git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name}.txt").write_text(name + "\n", encoding="utf-8")
    git(repo, "add", f"{name}.txt")
    git(repo, "commit", "-qm", f"on {name}")
    git(repo, "checkout", "-q", "work")
    return git(repo, "rev-parse", name)


def test_a_switch_between_the_second_look_and_the_merge_is_reported_with_the_real_undo_point(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    other_tip = branch_with_own_commit(repo, "other")          # diverged: its tip is not work's
    work_tip = git(repo, "rev-parse", "work")
    seen = around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "other", out
    assert other_tip[:12] in out["warning"] and work_tip[:12] not in out["warning"].split("to undo")[1], out
    # no bare `reset --keep` to run from wherever the project is by then: each line switches to the branch first (#1125)
    assert "undo" not in out and out["warning"].split("\n")[-1] == (
        f"git -C \"{repo}\" switch --no-guess other && git -C \"{repo}\" merge-base --is-ancestor HEAD {out['head']} "
        f"&& git -C \"{repo}\" reset --keep {other_tip}"), out
    assert f"switch --no-guess other && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in out["warning"], out
    assert git(repo, "rev-parse", "HEAD^1") == other_tip and git(repo, "rev-parse", "work") == work_tip
    sha = git(Path(record_of(run_id)["cwd"]), "rev-parse", "HEAD")
    assert out["head"] == git(repo, "rev-parse", "HEAD") and git(repo, "rev-parse", out["head"] + "^2") == sha
    row = ledger_rows()[-1]
    assert row["into"] == "other" and row["confirmed_into"] == "work" and row["off_target"] is True, row
    assert row["from"] == other_tip and row["head"] == out["head"]


def test_a_switch_away_after_a_correct_merge_is_not_a_false_alarm(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    seen = around_merge(monkeypatch, repo, after=lambda: git(repo, "checkout", "-q", "other"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "work" and "warning" not in out, out
    row = ledger_rows()[-1]
    assert row["into"] == "work" and "off_target" not in row and "confirmed_into" not in row, row
    assert out["undo"].endswith(f"reset --keep {row['from']}")
    sha = git(Path(record_of(run_id)["cwd"]), "rev-parse", "HEAD")       # head is the merge, not what is out now
    assert git(repo, "rev-parse", "work") == out["head"] == row["head"] and git(repo, "rev-parse", out["head"] + "^2") == sha


def test_a_merge_that_landed_in_a_protected_branch_says_so(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    git(repo, "checkout", "-q", "main")
    (repo / "m.txt").write_text("m\n", encoding="utf-8")
    git(repo, "add", "m.txt")
    git(repo, "commit", "-qm", "main moves on")
    main_tip = git(repo, "rev-parse", "main")
    git(repo, "checkout", "-q", "work")
    seen = around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "main"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "main", out
    assert "main is protected" in out["warning"] and "受保护" in out["warning"] and "undo" not in out, out
    assert ledger_rows()[-1]["from"] == main_tip


def test_a_merge_that_landed_in_a_detached_head_has_no_branch_and_no_undo_command(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    seen = around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "--detach"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "?" and "undo" not in out, out
    assert git(repo, "rev-parse", "work") == head0                       # the branch did not move
    row = ledger_rows()[-1]
    assert row["into"] == "?" and row["from"] == head0 and row["off_target"] is True, row   # the merge's first parent
    assert row["head"] == out["head"] == git(repo, "rev-parse", "HEAD")


def test_a_merge_that_is_on_several_branches_lists_them_all(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    seen = around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"),
                        after=lambda: git(repo, "branch", "dup"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and "undo" not in out, out
    assert "dup" in out["into"] and "other" in out["into"] and "dup" in out["warning"], out
    # no single branch is picked for the undo: the text asks which one is meant
    assert "check out the one of dup, other you mean" in out["warning"], out


def test_a_commit_already_in_the_target_is_not_merged_again(tmp_path):
    """A run that started from the upstream is compared with where it started, so `nothing changed` does not stop a
    second `--apply`; `git merge` would say `Already up to date` and the old code reported a merge that was none."""
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "merge", "-q", "--ff-only", "origin/work")
    first = automerge.merge(paths(), run_id, L2, apply=True)
    assert first["merged"] and "warning" not in first, first
    tip, rows = git(repo, "rev-parse", "HEAD"), len(ledger_rows())
    merge_json = (paths().runs / run_id / "merge.json").read_text(encoding="utf-8")
    again = automerge.merge(paths(), run_id, L2, apply=True)
    assert not again["merged"] and not again["can_merge"], again
    assert any("already in work" in x and "已经在" in x for x in again["why_not"]), again
    assert git(repo, "rev-parse", "HEAD") == tip and len(ledger_rows()) == rows      # nothing merged, nothing written
    assert (paths().runs / run_id / "merge.json").read_text(encoding="utf-8") == merge_json


def test_a_merge_whose_place_git_cannot_tell_gives_no_undo_command(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    real, seen = autonomy._git, []

    def blind(cwd, *args, **kw):
        if args[:1] == ("for-each-ref",):
            seen.append(1)
            return 1, "fatal: boom"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", blind)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "?" and "cannot confirm where the merge went" in out["warning"], out
    assert "undo" not in out and "reset --keep" not in out["warning"], out   # the temp path may say "reset"
    assert ledger_rows()[-1]["off_target"] is True


def test_a_detached_head_in_the_window_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: git(r, "checkout", "-q", "--detach"))
    assert not out["merged"] and any("no branch" in x and "分支变了" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"]


def calls_in(monkeypatch, repo):
    """Record every git command, in order, as (run in the project?, *args): one in the worktree counts too."""
    real, calls = autonomy._git, []

    def spy(cwd, *args, **kw):
        calls.append((Path(cwd) == repo, *args))
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", spy)
    return calls


def test_between_the_last_look_and_the_merge_there_is_only_merge_branchs_own_read(monkeypatch, tmp_path):
    """Third review, P2: what only needs fixed values (is the commit already in the target?) is asked before the last
    look, so after the branch name is read the one git process before `git merge` is merge_branch's `rev-parse`."""
    repo, run_id = repo_with_run(tmp_path)
    calls = calls_in(monkeypatch, repo)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    at = next(i for i, a in enumerate(calls) if a[:2] == (True, "merge"))
    last_look = max(i for i, a in enumerate(calls[:at]) if a[:2] == (True, "symbolic-ref"))
    assert [a[:2] for a in calls[last_look + 1:at]] == [(True, "rev-parse")], calls[last_look:at + 1]


def spy_project_moved(monkeypatch, then=None):
    """Count the calls of project_moved (the last look); `then()` runs right after it, before merge_branch."""
    real, seen = autonomy.project_moved, []

    def wrapper(*a, **kw):
        seen.append(1)
        r = real(*a, **kw)
        if then:
            then()
        return r

    monkeypatch.setattr(autonomy, "project_moved", wrapper)
    return seen


def test_a_git_that_cannot_say_whether_the_commit_is_already_in_is_a_refusal_before_the_last_look(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    tip, real = git(repo, "rev-parse", "work"), autonomy._git
    monkeypatch.setattr(autonomy, "_git", lambda cwd, *a, **kw: (128, "fatal: boom")
                        if a[:2] == ("merge-base", "--is-ancestor") else real(cwd, *a, **kw))
    looked = spy_project_moved(monkeypatch)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("cannot tell whether the commit" in x and "无法确认" in x for x in out["why_not"]), out
    assert not looked, "asked after the last look: it widens the window"
    assert git(repo, "rev-parse", "work") == tip and not ledger_rows()


def test_a_git_that_cannot_list_earlier_merges_of_the_commit_is_a_refusal(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    tip, real, merged = git(repo, "rev-parse", "work"), autonomy._git, []

    def blind(cwd, *a, **kw):
        if Path(cwd) == repo and a[:1] == ("merge",):
            merged.append(1)
        if Path(cwd) == repo and a[:1] == ("rev-list",) and "--min-parents=2" in a and not merged:
            return 128, "fatal: boom"
        return real(cwd, *a, **kw)

    monkeypatch.setattr(autonomy, "_git", blind)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"] and not merged, out
    assert any("cannot tell whether the commit" in x and "merged before" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tip and not ledger_rows()


def run_merged_before_into_x(tmp_path):
    """The run's work is committed in the worktree and that commit was merged into a local branch `x` earlier (not
    into `work`, the project's branch): a second merge of it into x would be `Already up to date`."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the run's work")
    sha = git(wt, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "x")
    git(repo, "merge", "-q", "--no-ff", "-m", "an earlier merge", sha)
    git(repo, "checkout", "-q", "work")
    return repo, run_id, sha


@pytest.mark.parametrize("when", ["before merge_branch reads HEAD", "between that read and git merge"])
def test_a_switch_to_a_branch_that_has_the_commit_already_is_no_merge(monkeypatch, tmp_path, when):
    """Third review, P3-1: on x, `git merge --no-ff` makes no commit. The earlier merge on x is not this run's: no
    `merged`, no ledger row, no undo hint that would take that earlier merge back out."""
    repo, run_id, sha = run_merged_before_into_x(tmp_path)
    tips = {b: git(repo, "rev-parse", b) for b in ("work", "x")}
    to_x = lambda: git(repo, "checkout", "-q", "x")  # noqa: E731
    if when.startswith("before"):
        spy_project_moved(monkeypatch, then=to_x)
    else:
        around_merge(monkeypatch, repo, before=to_x)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"] and "warning" not in out and "undo" not in out, out
    assert any("no new merge commit" in x and "没有建新的合并提交" in x and sha[:12] in x for x in out["why_not"]), out
    assert "reset --keep" not in " ".join(out["why_not"]), out
    assert {b: git(repo, "rev-parse", b) for b in ("work", "x")} == tips
    assert not ledger_rows() and not (paths().runs / run_id / "merge.json").exists()


def test_two_merge_commits_of_the_run_mean_the_place_cannot_be_confirmed(monkeypatch, tmp_path):
    """Third review, P3-6 and P3-3: more than one new merge of the commit, and HEAD is not one of them: which one is
    this run's is not guessed, `head` is not what happens to be checked out, and there is no undo."""
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    wt = Path(record_of(run_id)["cwd"])

    def someone_else_merges_it_too():
        sha = git(wt, "rev-parse", "HEAD")
        git(repo, "checkout", "-q", "-b", "y", head0)
        git(repo, "merge", "-q", "--no-ff", "-m", "someone else's merge", sha)
        git(repo, "checkout", "-q", "--detach", head0)

    seen = around_merge(monkeypatch, repo, after=someone_else_merges_it_too)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "?" and "cannot confirm where the merge went" in out["warning"], out
    assert out["head"] is None and "undo" not in out and "reset --keep" not in out["warning"], out
    row = ledger_rows()[-1]
    assert row["off_target"] is True and row["head"] is None and row["from"] is None, row


def test_a_merge_reset_away_right_after_is_not_called_no_merge(monkeypatch, tmp_path):
    """The merge was made, then the branch was put back before merge_branch read HEAD: no branch has the merge commit
    now, but git did merge. That is "cannot confirm", not "nothing was merged"."""
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    seen = around_merge(monkeypatch, repo, after=lambda: git(repo, "reset", "-q", "--keep", head0))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "?" and "cannot confirm where the merge went" in out["warning"], out
    assert out["head"] is None and "undo" not in out and "reset --keep" not in out["warning"], out
    assert git(repo, "rev-parse", "work") == head0 and ledger_rows()[-1]["off_target"] is True


def test_a_switch_away_and_back_before_the_merge_takes_the_undo_point_from_the_merge_commit(monkeypatch, tmp_path):
    """Third review, P3-2: merge_branch read HEAD while the project was briefly on another branch; the merge itself
    went into work on top of the confirmed tip, so `from` and `undo` name that tip, not what was read."""
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    other_tip = branch_with_own_commit(repo, "other")
    spy_project_moved(monkeypatch, then=lambda: git(repo, "checkout", "-q", "other"))
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "work"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "work" and "warning" not in out, out
    assert git(repo, "rev-parse", "work^1") == head0 and git(repo, "rev-parse", "other") == other_tip
    row = ledger_rows()[-1]
    assert row["from"] == head0 and out["undo"].endswith(f"reset --keep {head0}"), (row, out)


def test_the_preview_refuses_a_commit_already_in_the_target_as_apply_does(tmp_path):
    """Third review, P3-4: what --apply refuses, the preview (no --apply) does not show as mergeable."""
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "merge", "-q", "--ff-only", "origin/work")
    assert automerge.merge(paths(), run_id, L2, apply=True)["merged"]
    dry = automerge.merge(paths(), run_id, L2)
    again = automerge.merge(paths(), run_id, L2, apply=True)
    for out in (dry, again):
        assert not out["can_merge"] and not out["merged"], out
        assert any("already in work" in x and "已经在" in x for x in out["why_not"]), out


@pytest.mark.parametrize("cmd", ["symbolic-ref", "rev-parse", "status"])
def test_a_git_that_cannot_answer_is_a_refusal(monkeypatch, tmp_path, cmd):
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    assert autonomy.project_moved(repo, "work", head0) is None
    real = autonomy._git
    monkeypatch.setattr(autonomy, "_git", lambda cwd, *a, **kw: (1, "fatal: boom") if a[:1] == (cmd,)
                        else real(cwd, *a, **kw))
    assert autonomy.project_moved(repo, "work", head0), cmd


