"""#1086: the L2 merge looks at the project (branch, its tip, uncommitted changes) once more right before `git merge`,
after the worktree commit. Git in temp folders; the commit step is stubbed to do what another process would."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, git, record_of, repo_behind_upstream, repo_with_run  # noqa: E402
from test_autonomy_commit_window_1077 import write_during  # noqa: E402

from ccx import autonomy  # noqa: E402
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "other", out
    assert other_tip[:12] in out["warning"] and work_tip[:12] not in out["warning"].split("to undo")[1], out
    # no bare `reset --keep` to run from wherever the project is by then; the text says which branch to check out
    assert "undo" not in out and f"reset --keep {other_tip}" in out["warning"] and "check other out" in out["warning"], out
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "main", out
    assert "main is protected" in out["warning"] and "受保护" in out["warning"] and "undo" not in out, out
    assert ledger_rows()[-1]["from"] == main_tip


def test_a_merge_that_landed_in_a_detached_head_has_no_branch_and_no_undo_command(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    seen = around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "--detach"))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and "undo" not in out, out
    assert "dup" in out["into"] and "other" in out["into"] and "dup" in out["warning"], out


def test_a_commit_already_in_the_target_is_not_merged_again(tmp_path):
    """A run that started from the upstream is compared with where it started, so `nothing changed` does not stop a
    second `--apply`; `git merge` would say `Already up to date` and the old code reported a merge that was none."""
    repo, run_id = repo_behind_upstream(tmp_path)
    git(repo, "merge", "-q", "--ff-only", "origin/work")
    first = autonomy.merge(paths(), run_id, L2, apply=True)
    assert first["merged"] and "warning" not in first, first
    tip, rows = git(repo, "rev-parse", "HEAD"), len(ledger_rows())
    merge_json = (paths().runs / run_id / "merge.json").read_text(encoding="utf-8")
    again = autonomy.merge(paths(), run_id, L2, apply=True)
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
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert seen and out["merged"] and out["into"] == "?" and "cannot confirm where the merge went" in out["warning"], out
    assert "undo" not in out and "reset" not in out["warning"], out
    assert ledger_rows()[-1]["off_target"] is True


def test_a_detached_head_in_the_window_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: git(r, "checkout", "-q", "--detach"))
    assert not out["merged"] and any("no branch" in x and "分支变了" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"]


@pytest.mark.parametrize("cmd", ["symbolic-ref", "rev-parse", "status"])
def test_a_git_that_cannot_answer_is_a_refusal(monkeypatch, tmp_path, cmd):
    repo, run_id = repo_with_run(tmp_path)
    head0 = git(repo, "rev-parse", "HEAD")
    assert autonomy.project_moved(repo, "work", head0) is None
    real = autonomy._git
    monkeypatch.setattr(autonomy, "_git", lambda cwd, *a, **kw: (1, "fatal: boom") if a[:1] == (cmd,)
                        else real(cwd, *a, **kw))
    assert autonomy.project_moved(repo, "work", head0), cmd


