"""#1077: the L2 merge brings in the commit it just made, and only if that commit holds what the check and review
saw. The window between the last comparison and `git commit` is closed by comparing the committed tree. Fake
CLIs only (none needed here), git in temp folders."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401

from ccx import automerge, autonomy, ledger, verdicts  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree, undo_snapshot  # noqa: E402


def write_during(monkeypatch, wt, before_step, action):
    """Run `action()` once, right before the worktree's first git call that starts with `before_step`."""
    real, done = autonomy._git, []

    def wrapper(cwd, *args, **kw):
        # not the throwaway-index calls of `_numstat` (they carry an env)
        if not done and not kw.get("env") and Path(cwd) == wt and tuple(args[:len(before_step)]) == before_step:
            done.append(1)
            action()
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", wrapper)
    return done


def test_a_write_between_the_comparison_and_the_commit_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("add", "-A"), lambda: (wt / "late.py").write_text("z = 1\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any("提交的内容和检查过的不一致" in x and "what was committed is not what the check" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before                       # the target branch did not move
    tip = git(wt, "rev-parse", "HEAD")
    assert tip[:12] in " ".join(out["why_not"])                           # the commit stays, and it is named
    assert "late.py" in git(wt, "show", "--name-only", "--format=", tip)  # nothing rolled back or deleted
    assert not (repo / "late.py").exists()


def changed_record(run_id, **fields):
    (paths().runs / run_id / "run.json").write_text(json.dumps({**record_of(run_id), **fields}), encoding="utf-8")


@pytest.mark.parametrize("meanwhile, why", [
    (lambda i: verdicts.verify(paths(), i, False, "it is wrong"), "you rejected this run"),
    (lambda i: changed_record(i, review={"verdict": "issues", "issues": ["[must] a.py:1"]}), "the independent review did not pass"),
    (lambda i: changed_record(i, dismissed={"ts": 1}), "it was put aside"),
    (lambda i: changed_record(i, checked_tree="0" * 40), "it was checked again"),
    (lambda i: (paths().runs / i / "stop.request").write_text("", encoding="utf-8"), "a stop was requested"),
    (lambda i: (paths().runs / i / "run.json").unlink(), "cannot be read"),
], ids=["rejected", "problems found", "put aside", "checked again", "stopped", "gone"])
def test_what_is_said_against_the_run_while_it_is_committed_counts(tmp_path, monkeypatch, meanwhile, why):
    """A commit hook can take minutes."""
    repo, run_id = repo_with_run(tmp_path)
    wt, before = Path(record_of(run_id)["cwd"]), git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("commit",), lambda: meanwhile(run_id))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any(why in x for x in out["why_not"]), out
    tip = git(wt, "rev-parse", "HEAD")
    assert tip != before and tip[:12] in out["why_not"][-1]                  # the work is on its branch still
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("when", ["before", "while it is committed", "while the project is looked at"])
@pytest.mark.parametrize("judged", [True, False], ids=["judged right", "not judged"])
def test_work_that_the_person_put_aside_is_not_merged_by_itself(tmp_path, monkeypatch, judged, when):
    """The button on the page. A run judged right keeps its yes: `left_out` says that its change is not wanted."""
    repo, run_id = repo_with_run(tmp_path)
    p, wt, before = paths(), Path(record_of(run_id)["cwd"]), git(repo, "rev-parse", "HEAD")
    changed_record(run_id, mode="write")
    (p.runs / run_id / "events.jsonl").write_text("", encoding="utf-8")
    if judged:
        verdicts.verify(p, run_id, True, "looks right")

    def aside():
        assert verdicts.dismiss(p, run_id, "not after all")["left_out" if judged else "dismissed"]
    if when == "before":
        aside()
        done = True
    elif when == "while it is committed":
        done = write_during(monkeypatch, wt, ("commit",), aside)
    else:
        real, done = autonomy.merges_of, []
        monkeypatch.setattr(autonomy, "merges_of", lambda *a: (done.append(1), aside(), real(*a))[2])
    out = automerge.merge(p, run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any("it was put aside" in x and f"ccx q accept {run_id}" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""
    assert (record_of(run_id).get("verdict") or {}).get("ok") is (True if judged else None)


@pytest.mark.parametrize("since", ["nothing", "a yes", "another folder"])
def test_work_put_aside_and_gone_on_with_is_not_merged_by_itself(tmp_path, since):
    repo, run_id = repo_with_run(tmp_path)
    p, before = paths(), git(repo, "rev-parse", "HEAD")
    cwd = record_of(run_id)["cwd"]
    ledger.write_record(p.runs / "earlier", {"run_id": "earlier", "mode": "write", "state": "finished", "ok": True, "ts": 1,
                                             "cwd": cwd if since != "another folder" else str(repo), "dismissed": {"ts": 2}})
    changed_record(run_id, mode="write", resumed_from="earlier", resume_chain=1)
    if since == "a yes":
        verdicts.verify(p, run_id, True, "that is good")
    out = automerge.merge(p, run_id, L2, apply=True)
    said = any("run earlier, whose work it goes on with, was put aside" in x for x in out["why_not"])
    assert said == (since == "nothing"), out                              # (no review saw all of the job here, which is said too)
    assert git(repo, "rev-parse", "HEAD") == before


def test_nor_when_the_one_put_aside_changed_nothing(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    p, cwd = paths(), record_of(run_id)["cwd"]
    same = {"mode": "write", "state": "finished", "ok": True, "cwd": cwd, "result": {"status": "done"}}
    ledger.write_record(p.runs / "earlier", {**same, "run_id": "earlier", "ts": 1})
    ledger.write_record(p.runs / "between", {**same, "run_id": "between", "ts": 2, "resumed_from": "earlier", "resume_chain": 1, "dismissed": {"ts": 3}})
    changed_record(run_id, mode="write", resumed_from="between", resume_chain=2)
    for rid in ("between", run_id):
        (p.runs / rid / "undo.json").write_text(json.dumps({"began": "h t", "ended": "h t"}), encoding="utf-8")
    out = automerge.merge(p, run_id, L2, apply=True)
    assert not out["merged"] and any("run between, whose work it goes on with, was put aside" in x for x in out["why_not"]), out


def test_a_yes_said_again_tells_that_it_stays_out(tmp_path):
    _, run_id = repo_with_run(tmp_path)
    p = paths()
    changed_record(run_id, mode="write")
    (p.runs / run_id / "events.jsonl").write_text("", encoding="utf-8")
    assert "note" not in verdicts.verify(p, run_id, True, "looks right")
    verdicts.dismiss(p, run_id, "not after all")
    assert f"ccx q accept {run_id}" in verdicts.verify(p, run_id, True, "it is right")["note"] and record_of(run_id)["left_out"]


def test_a_verdict_and_the_merge_wait_for_each_other(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    with ledger.verdict_lock(paths(), run_id):
        out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and "somebody is giving a verdict" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before
    real, told = autonomy.merge_branch, []

    def slow(*a, **k):
        try:
            verdicts.verify(paths(), run_id, False, "too late")
        except ValueError as e:
            told.append(str(e))
        return real(*a, **k)
    monkeypatch.setattr(autonomy, "merge_branch", slow)
    keep = autonomy.keep_merge                                               # nor before it is written down that it is in
    monkeypatch.setattr(autonomy, "keep_merge", lambda *a: (slow_word(), keep(*a)))

    def slow_word():
        with pytest.raises(ValueError, match="retry"):
            verdicts.verify(paths(), run_id, False, "too late")
        told.append("")
    assert automerge.merge(paths(), run_id, L2, apply=True)["merged"]
    assert "retry" in told[0] and len(told) == 2                             # the person hears that it was not written
    verdicts.verify(paths(), run_id, False, "it is wrong")                    # and can say it once the merge is done


def test_a_write_after_the_add_stays_out_of_the_commit_and_the_merge_is_of_the_checked_content(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def edit():
        with (wt / "a.py").open("a", encoding="utf-8") as f:
            f.write("z = 1\n")
    done = write_during(monkeypatch, wt, ("commit",), edit)     # after `git add -A`: committed only if it was staged
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    # the edit came after the add, so the commit still holds the checked content: merged without it
    assert out["merged"], out
    assert "z = 1" not in git(repo, "show", "HEAD:a.py")
    assert git(repo, "rev-parse", "HEAD") != before


def test_a_failed_git_add_is_not_committed_or_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, seen = autonomy._git, []

    def failing(cwd, *args, **kw):
        if not kw.get("env") and Path(cwd) == wt and args[:2] == ("add", "-A"):
            seen.append(1)
            return 1, "fatal: unable to create index.lock"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", failing)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen, "the failure was not injected"
    assert not out["merged"] and not out["can_merge"], out
    assert any("could not commit the worktree" in x and "git add -A failed" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_only_untracked_files_are_committed_and_merged_even_when_git_hides_them(tmp_path):
    repo, run_id = repo_with_run(tmp_path, lines=0)
    wt = Path(record_of(run_id)["cwd"])
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")
    (wt / "new.py").write_text("n = 1\n" * 5, encoding="utf-8")
    from ccx.workspace import full_tree
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    import json
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    git(repo, "config", "status.showUntrackedFiles", "no")   # shared with the worktree through the common config
    assert git(wt, "status", "--porcelain") == ""             # what the old check looked at: nothing to commit
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    assert (repo / "new.py").read_text(encoding="utf-8") == "n = 1\n" * 5


def test_work_committed_already_is_merged_at_the_commit_that_was_checked(tmp_path, monkeypatch):
    """A commit that lands on the branch after the one being merged was picked is not carried along."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the checked content, committed")
    picked = git(wt, "rev-parse", "HEAD")
    real, injected = autonomy.committed_matches, []

    def late_commit(w, sha, checked, *left_out):
        ok = real(w, sha, checked, *left_out)
        injected.append(1)
        (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
        git(wt, "add", "later.py")
        git(wt, "commit", "-qm", "someone adds a commit right after")
        return ok

    monkeypatch.setattr(autonomy, "committed_matches", late_commit)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert injected, "the later commit was not injected"
    assert out["merged"], out
    assert not (repo / "later.py").exists()                                      # not merged
    assert git(repo, "rev-parse", "HEAD^2") == picked                              # the merge's second parent
    assert (wt / "later.py").exists() and git(wt, "rev-parse", "HEAD") != picked   # and it stays on the branch


def test_work_committed_already_but_changed_by_a_later_commit_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the checked content, committed")
    # a later commit before the merge is started: the first comparison already refuses it (#1054), and nothing moves
    (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
    git(wt, "add", "later.py")
    git(wt, "commit", "-qm", "after the check")
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"], out
    assert git(repo, "rev-parse", "HEAD") == before


def track_ccx_file(repo, run_id, wt):
    """A `.ccx/notes.md` tracked on the project's branch (`git add -f`) and in the worktree, with the run's
    fingerprint and start record taken again after it (the run is meant to have started from there)."""
    (repo / ".ccx").mkdir(exist_ok=True)
    (repo / ".ccx" / "notes.md").write_text("n\n", encoding="utf-8")
    git(repo, "add", "-f", ".ccx/notes.md")
    git(repo, "commit", "-qm", "tracked .ccx")
    git(wt, "merge", "-q", "--ff-only", git(repo, "rev-parse", "HEAD"))
    (paths().runs / run_id / "undo.json").write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")


@pytest.mark.parametrize("tracked", [False, True])
def test_a_ccx_folder_the_run_did_not_touch_does_not_stop_the_merge(tmp_path, tracked):
    """The whole-tree comparison takes a tracked `.ccx/` file as indexed, so an untouched one is no difference."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    if tracked:
        track_ccx_file(repo, run_id, wt)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out


def test_a_write_to_a_tracked_ccx_file_in_the_window_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    track_ccx_file(repo, run_id, wt)
    before = git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("add", "-A"),
                        lambda: (wt / ".ccx" / "notes.md").write_text("changed in the window\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    assert not out["merged"] and any("not what the check and review saw" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "show", "HEAD:.ccx/notes.md") == "n"


def test_a_new_ccx_file_in_the_window_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def write():
        (wt / ".ccx").mkdir(exist_ok=True)
        (wt / ".ccx" / "autonomy.toml").write_text('level = "L2"\n', encoding="utf-8")
    done = write_during(monkeypatch, wt, ("add", "-A"), write)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    assert not out["merged"] and any("not what the check and review saw" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and not (repo / ".ccx").exists()


def test_a_commit_that_fails_without_a_word_is_an_error_not_a_success(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, seen = autonomy._git, []

    def silent(cwd, *args, **kw):
        if not kw.get("env") and Path(cwd) == wt and "commit" in args:
            seen.append(1)
            return 1, ""                   # a hook that prints nothing and exits 1
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", silent)
    err = autonomy.commit_sha(wt, "x")[1]                # what `ccx q accept` calls
    assert seen and err and "git commit failed" in err, err
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert len(seen) == 2, "the commit was not stubbed in the merge"
    assert not out["merged"] and any("could not commit the worktree" in x and "git commit failed" in x
                                     for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_a_commit_that_came_and_went_on_the_branch_while_committing_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def other_commit():     # plumbing, so the staged files stay staged: an empty commit on top of HEAD
        git(wt, "update-ref", "HEAD", git(wt, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "someone else's"))
    done = write_during(monkeypatch, wt, ("commit",), other_commit)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the commit was not injected"
    assert not out["merged"] and any("the branch moved while the worktree was being committed" in x
                                     for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_commit_with_two_parents_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    (repo / "later-on-target.txt").write_text("t\n", encoding="utf-8")      # on the target branch after the worktree
    git(repo, "add", "later-on-target.txt")
    git(repo, "commit", "-qm", "added to the target branch")
    before = git(repo, "rev-parse", "HEAD")
    git(wt, "merge", "-s", "ours", "--no-commit", "work")                 # an unfinished merge state in the worktree
    assert git(wt, "status", "--porcelain") == "M a.py"                    # status still shows only the one change
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("parents" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before
    assert (repo / "later-on-target.txt").exists()


def test_the_next_step_after_a_mismatch_keeps_the_reminder_that_a_resume_does_not_review_it(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    done = write_during(monkeypatch, wt, ("add", "-A"), lambda: (wt / "late.py").write_text("z = 1\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    why = " ".join(out["why_not"])
    assert done and "#1071" in why and "show " in why and " diff " in why and "commit hook" in why, out


def test_git_that_cannot_read_the_commit_is_not_reported_as_a_change(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    real = autonomy.committed_matches                                # kept before the stand-in goes in
    monkeypatch.setattr(autonomy, "committed_matches", lambda *a: None)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    why = " ".join(out["why_not"])
    assert not out["merged"] and "cannot tell what was committed" in why and "changed while" not in why, out
    assert " diff " not in why                                       # no diff to point at when nothing was read
    wt = Path(record_of(run_id)["cwd"])
    assert real(wt, "0" * 40, "x") is None                           # the real function: unreadable -> None
