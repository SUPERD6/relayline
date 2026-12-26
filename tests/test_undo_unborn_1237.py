"""#1237: in a repository with no commit yet the snapshot's base is the word HEAD, which names no tree. `ccx undo
--apply` then reported `applied: true` and put nothing back (only a `git_error` said git could not list the files),
and `tree_state` had no tree, so a resume could not tell that someone had edited a tracked file in between. Now the
snapshot's `start_tree` (the tracked files as they were at the start, #1232) is what undo and the resume compare
with; a snapshot without it (an older ccx wrote it) is refused, not reported as done. Real git in a temp folder; no
model, no real CLI."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ledger, ui, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.workspace import chain_snapshot, diffstat, mark_run_end, tree_state, undo, undo_snapshot, unchanged  # noqa: E402
from test_undo_staged_896 import git, index, read, status, write  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")
RID, SECOND = "20261217-100001-r1237a", "20261217-100002-r1237b"
NAMES = [("new.txt", "loose.txt"), ("新 文件.txt", "松 散.txt")]       # plain; with spaces and Chinese


def trash(repo) -> Path:
    return repo / ".ccx" / "undo" / RID


@pytest.fixture
def fresh(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    p = Paths(hub=tmp_path / "hub")
    return repo, p


def begin(repo, p, rid=RID):
    d = p.runs / rid
    d.mkdir(parents=True)
    snap = undo_snapshot(repo)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    return d, snap


def finish(repo, p, d, rid=RID, said=()):
    mark_run_end(d, repo)
    ledger.write_record(d, {"run_id": rid, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
                            "result": {"status": "done", "files_changed": list(said)}})


@pytest.mark.parametrize("new, loose", NAMES)
def test_undo_puts_the_start_back_in_a_repository_with_no_commit(fresh, new, loose):
    repo, p = fresh
    write(repo / "staged.py", "v1\n")
    git(repo, "add", "staged.py")
    write(repo / "mine.txt", "mine, untracked before the run\n")
    d, snap = begin(repo, p)
    assert snap["base"] == "HEAD" and snap["start_tree"]               # the record itself is as #1232 made it
    write(repo / "staged.py", "v2, by the run\n")
    write(repo / new, "staged new file\n")
    git(repo, "add", "--", new)
    write(repo / loose, "loose new file\n")
    write(repo / "mine.txt", "mine, untracked before the run\nand the run's line\n")
    finish(repo, p, d)
    dry = undo(p, RID)
    assert "git_error" not in dry
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == (["staged.py"], sorted([new, loose]), [new])
    out = undo(p, RID, apply=True)
    assert out["applied"] and "git_error" not in out
    assert read(repo / "staged.py") == "v1\n"
    assert not (repo / new).exists() and not (repo / loose).exists()
    assert read(trash(repo) / new) == "staged new file\n" and read(trash(repo) / loose) == "loose new file\n"
    assert index(repo) == ["staged.py"]
    assert status(repo) == ["?? mine.txt", "A  staged.py"]
    assert read(repo / "mine.txt").endswith("and the run's line\n")        # untracked at the start: left, as in any repo
    assert (p.runs / RID / "undone.json").exists()


def test_a_file_edited_after_the_run_ended_is_left_as_it_is_here_too(fresh):
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    write(repo / "b.py", "v1\n")
    git(repo, "add", "-A")
    d, _ = begin(repo, p)
    write(repo / "a.py", "v2, by the run\n")
    write(repo / "b.py", "v2, by the run\n")
    finish(repo, p, d)
    write(repo / "b.py", "v3, by you, after the run\n")
    dry = undo(p, RID)
    assert (dry["restore"], dry["changed_since"]) == ([], ["b.py"])
    undo(p, RID, apply=True)
    assert read(repo / "a.py") == "v2, by the run\n" and read(repo / "b.py") == "v3, by you, after the run\n"


def test_a_snapshot_without_a_start_tree_is_refused_not_reported_as_done(fresh):
    """Written by a ccx before #1232: nothing to put back from. The words, the exit and the files are all honest."""
    repo, p = fresh
    write(repo / "staged.py", "v1\n")
    git(repo, "add", "staged.py")
    d, snap = begin(repo, p)
    (d / "undo.json").write_text(json.dumps({k: v for k, v in snap.items() if k != "start_tree"}), encoding="utf-8")
    write(repo / "staged.py", "v2, by the run\n")
    write(repo / "new.txt", "new\n")
    finish(repo, p, d)
    dry = undo(p, RID)
    assert "no commit" in dry["git_error"] and dry["restore"] == []
    out = undo(p, RID, apply=True)
    assert out["applied"] is False and "nothing was changed" in out["refused"] and "no commit" in out["refused"]
    assert read(repo / "staged.py") == "v2, by the run\n" and read(repo / "new.txt") == "new\n"
    assert not (p.runs / RID / "undone.json").exists() and not (repo / ".ccx" / "undo").exists()
    with pytest.raises(LookupError, match="no commit"):                         # the page sends it to the terminal
        ui.undo_preview(p, RID)


def test_a_commit_the_run_made_does_not_turn_the_undo_into_a_revert_to_that_commit(fresh):
    """After the run's first commit `HEAD` names a tree: the old word would have meant that commit, not the start."""
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    d, _ = begin(repo, p)
    write(repo / "a.py", "v2, by the run\n")
    git(repo, "commit", "-qam", "the run's first commit")
    finish(repo, p, d)
    dry = undo(p, RID)
    assert dry["restore"] == ["a.py"]
    undo(p, RID, apply=True)
    assert read(repo / "a.py") == "v1\n"


# ---- the resume -------------------------------------------------------------------------------------------------

def test_the_tree_state_sees_an_edit_of_a_tracked_file(fresh):
    repo, _ = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    before = tree_state(repo)
    assert before["tree"]
    write(repo / "a.py", "v2\n")
    assert tree_state(repo) != before


def test_a_resume_after_someone_edited_a_tracked_file_does_not_inherit_the_chain(fresh):
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    d, _ = begin(repo, p)
    write(repo / "a.py", "v2, by the run\n")
    finish(repo, p, d)
    write(repo / "a.py", "v3, by the lead, between the runs\n")
    d2 = p.runs / SECOND
    d2.mkdir(parents=True)
    snap = chain_snapshot(p, {"run_id": SECOND, "resumed_from": RID}, repo, RID)
    assert "chain_from" not in snap and "after run" in snap["chain_broken"]
    assert snap["start_tree"] == workspace.full_tree(repo, tracked_only=True)       # it counts from its own start


def test_a_resume_when_nothing_changed_in_between_joins_the_chain(fresh):
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    d, first = begin(repo, p)
    write(repo / "a.py", "v2, by the run\n")
    finish(repo, p, d)
    snap = chain_snapshot(p, {"run_id": SECOND, "resumed_from": RID}, repo, RID)
    assert snap["chain_from"] == RID and snap["start_tree"] == first["start_tree"]


# ---- what is said about a run's changes ---------------------------------------------------------------------------

def test_diffstat_and_unchanged_say_nothing_while_there_is_no_commit(fresh):
    repo, _ = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    snap = undo_snapshot(repo)
    write(repo / "a.py", "v2\n")
    assert (diffstat(snap), unchanged(snap)) == (None, None)


def test_diffstat_does_not_read_head_as_the_start_after_the_runs_first_commit(fresh):
    """`HEAD` names the run's commit by then, and the stat would be about whatever came after it."""
    repo, _ = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    snap = undo_snapshot(repo)
    git(repo, "commit", "-qm", "the run's first commit")
    write(repo / "a.py", "v2, after the commit\n")
    assert diffstat(snap) is None
    assert unchanged(snap) is False                          # a commit of the run's own is a change: said as before


def test_a_repository_with_commits_is_read_as_before(fresh):
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    git(repo, "commit", "-qm", "init")
    d, snap = begin(repo, p)
    assert sorted(snap) == ["base", "head", "index_began", "programs", "repo", "untracked"]
    write(repo / "a.py", "v2, by the run\n")
    finish(repo, p, d)
    assert undo(p, RID)["restore"] == ["a.py"] and tree_state(repo)["tree"]
    assert diffstat(snap) == "1 file changed, 1 insertion(+), 1 deletion(-)" and unchanged(snap) is False


# ---- #1210 with no commit: what the index held at the start is the snapshot's own record -------------------------

def test_a_staged_and_deleted_file_is_taken_out_of_the_index_with_no_commit_too(fresh):
    repo, p = fresh
    write(repo / "early.txt", "mine\n")
    git(repo, "add", "early.txt")
    (repo / "early.txt").unlink()                           # `AD` already when the run started: not the run's
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    d, snap = begin(repo, p)
    assert snap["start_index"]
    write(repo / "gone.txt", "by the run\n")
    git(repo, "add", "gone.txt")
    (repo / "gone.txt").unlink()
    write(repo / "a.py", "v2\n")
    finish(repo, p, d)
    dry = undo(p, RID)
    assert dry["unstage"] == ["gone.txt"] and dry["restore"] == ["a.py"]
    undo(p, RID, apply=True)
    assert index(repo) == ["a.py", "early.txt"] and read(repo / "a.py") == "v1\n"


def test_without_the_record_of_the_index_nothing_is_taken_out_for_being_gone(fresh):
    repo, p = fresh
    write(repo / "early.txt", "mine\n")
    git(repo, "add", "early.txt")
    (repo / "early.txt").unlink()
    d, snap = begin(repo, p)
    (d / "undo.json").write_text(json.dumps({k: v for k, v in snap.items() if k != "start_index"}), encoding="utf-8")
    write(repo / "gone.txt", "by the run\n")
    git(repo, "add", "gone.txt")
    (repo / "gone.txt").unlink()
    finish(repo, p, d)
    assert "unstage" not in undo(p, RID)
    undo(p, RID, apply=True)
    assert index(repo) == ["early.txt", "gone.txt"]            # less, never more


def test_the_snapshot_still_leaves_the_index_file_as_it_was(fresh):
    repo, _ = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    before = (repo / ".git" / "index").read_bytes()
    assert undo_snapshot(repo)["start_index"]
    assert (repo / ".git" / "index").read_bytes() == before


def test_an_entry_staged_and_deleted_after_the_run_ended_is_left_with_no_commit_too(fresh):
    repo, p = fresh
    write(repo / "a.py", "v1\n")
    git(repo, "add", "a.py")
    d, _ = begin(repo, p)
    write(repo / "gone.txt", "by the run\n")
    git(repo, "add", "gone.txt")
    (repo / "gone.txt").unlink()
    write(repo / "a.py", "v2\n")
    finish(repo, p, d)
    write(repo / "late.txt", "someone else, after the run\n")
    git(repo, "add", "late.txt")
    (repo / "late.txt").unlink()
    dry = undo(p, RID)
    assert dry["unstage"] == ["gone.txt"] and dry["left_alone"] == ["late.txt"] and dry["restore"] == ["a.py"]
    undo(p, RID, apply=True)
    assert index(repo) == ["a.py", "late.txt"]
