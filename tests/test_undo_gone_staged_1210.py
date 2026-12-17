"""#1210: a file the run put into the git index (`git add`) and then deleted from the disk (`git status`: `AD`) is
in no `git diff <base>` listing (neither side has the file), so `ccx undo` never saw it: the preview did not list it
and --apply left its entry in the index, which the next `git commit` would take along. Real git in a temp folder; no
model, no real CLI."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx.workspace import undo, undo_snapshot  # noqa: E402
from test_undo_shared_dir_833 import RID, end, env, start  # noqa: E402,F401  (env is a fixture)
from test_undo_staged_896 import git, index, status, trash, write  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")
NAMES = ["gone.txt", "sub dir/新 文件.txt"]          # plain; a folder with a space and a Chinese name


def stage_and_delete(repo, name, text="from the run\n"):
    write(repo / name, text)
    git(repo, "add", "--", name)
    (repo / name).unlink()


@pytest.mark.parametrize("name", NAMES)
def test_a_file_staged_and_deleted_by_the_run_is_listed_and_taken_out_of_the_index(env, name):
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, name)
    assert name in index(repo)                           # what the run left: `AD`
    end(repo, p, run_dir, [name])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([], [], [name])
    assert "nothing_to_undo" not in dry and "already gone from the disk" in dry["warning"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and out["moved_to"] is None and not trash(repo).exists()      # nothing on disk to move
    assert name not in index(repo) and status(repo) == []


def test_the_rest_of_the_run_is_undone_with_it(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    write(repo / "mine.py", "by the run\n")
    write(repo / "new.txt", "new file\n")
    end(repo, p, run_dir, ["gone.txt", "mine.py", "new.txt"])
    out = undo(p, RID, apply=True)
    assert (out["restore"], out["move_aside"], out["unstage"]) == (["mine.py"], ["new.txt"], ["gone.txt"])
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n" and not (repo / "new.txt").exists()
    assert "gone.txt" not in index(repo) and status(repo) == []


def test_an_entry_that_was_in_the_index_before_the_run_stays(env):
    """`AD` already when the run started: not the run's, so it is not taken out of the index. (The stash the snapshot
    is has the file, so the checkout puts it back on the disk: as before this change, and as the start's index held.)"""
    repo, p, run_dir = env
    write(repo / "mine.py", "my edit before the run\n")                      # a dirty start: the snapshot is a stash
    stage_and_delete(repo, "mine too.txt", "mine\n")
    start(repo, run_dir)
    write(repo / "other.txt", "by the run\n")
    end(repo, p, run_dir, ["other.txt"])
    dry = undo(p, RID)
    assert ("mine too.txt" in dry["restore"], dry["move_aside"], dry.get("unstage")) == (True, [], None)
    undo(p, RID, apply=True)
    assert "mine too.txt" in index(repo) and (repo / "mine.py").read_text(encoding="utf-8") == "my edit before the run\n"


def test_an_entry_from_before_the_run_stays_when_the_start_was_clean_in_the_work_tree(env):
    """Only the index differed from HEAD at the start (a staged new file, deleted from the disk)."""
    repo, p, run_dir = env
    stage_and_delete(repo, "early.txt", "mine\n")
    start(repo, run_dir)
    write(repo / "mine.py", "by the run\n")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert ("early.txt" in dry["restore"], dry.get("unstage")) == (True, None)
    undo(p, RID, apply=True)
    assert "early.txt" in index(repo)


def test_a_stash_that_lacks_what_the_index_held_still_tells_the_start_apart(env):
    """This git's `stash create` keeps an index-only file in the stash's tree; another git may not. Then the second
    parent (the index at the start) is what says the entry was there before the run."""
    repo, p, run_dir = env
    stage_and_delete(repo, "early.txt", "mine\n")
    snap = undo_snapshot(repo)
    head = snap["head"]
    idx = git(repo, "commit-tree", git(repo, "write-tree").strip(), "-p", head, "-m", "index").strip()
    work = git(repo, "commit-tree", git(repo, "rev-parse", "HEAD^{tree}").strip(), "-p", head, "-p", idx,
               "-m", "work tree").strip()
    (run_dir / "undo.json").write_text(json.dumps({**snap, "base": work}), encoding="utf-8")
    stage_and_delete(repo, "gone.txt")
    end(repo, p, run_dir, ["gone.txt"])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([], [], ["gone.txt"])
    undo(p, RID, apply=True)
    assert "early.txt" in index(repo) and "gone.txt" not in index(repo)


def test_a_merge_commit_as_head_does_not_pass_for_the_index_before_the_run(env):
    """A clean start has no stash: the snapshot's base is HEAD itself, and the second parent of a merge commit
    is not the index. A name the other side of the merge had, and the merge did not keep, is still the run's."""
    repo, p, run_dir = env
    git(repo, "checkout", "-q", "-b", "side")
    write(repo / "gone.txt", "on the side\n")
    git(repo, "add", "gone.txt")
    git(repo, "commit", "-qm", "side")
    git(repo, "checkout", "-q", "-")
    git(repo, "merge", "--no-commit", "--no-ff", "side")
    git(repo, "rm", "-q", "-f", "gone.txt")
    git(repo, "commit", "-qm", "merge, without gone.txt")
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    end(repo, p, run_dir, ["gone.txt"])
    assert undo(p, RID)["unstage"] == ["gone.txt"]
    undo(p, RID, apply=True)
    assert "gone.txt" not in index(repo) and status(repo) == []


def test_a_file_the_run_staged_and_deleted_that_was_tracked_is_put_back(env):
    """Not the new-file case: the file is in the base, so it is listed as deleted and checked out (as before)."""
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "rm", "-q", "other.txt")
    end(repo, p, run_dir, ["other.txt"])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry.get("unstage")) == (["other.txt"], [], None)
    undo(p, RID, apply=True)
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n" and status(repo) == []


def test_undoing_one_piece_leaves_the_other_pieces_entries(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "a.txt")
    stage_and_delete(repo, "b.txt")
    end(repo, p, run_dir, ["a.txt", "b.txt"])
    from ccx import merge
    monkeypatch.setattr(merge, "piece_files", lambda rec, piece: ["a.txt"])
    out = undo(p, RID, apply=True, piece="a")
    assert out["unstage"] == ["a.txt"] and index(repo).count("b.txt") == 1 and "a.txt" not in index(repo)


def test_git_failing_to_say_what_is_in_the_index_adds_nothing_and_does_not_hide_the_rest(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    write(repo / "mine.py", "by the run\n")
    end(repo, p, run_dir, ["mine.py"])
    from ccx import workspace
    real = workspace._git_z
    monkeypatch.setattr(workspace, "_git_z",
                        lambda cwd, *a: (128, []) if a[:2] == ("diff", "--cached") else real(cwd, *a))
    dry = undo(p, RID)
    assert dry["restore"] == ["mine.py"] and "gone.txt" not in dry.get("unstage", [])


def test_a_staged_new_file_that_is_still_on_disk_is_unchanged_by_this(env):
    """The #896 case: listed by git already, moved aside and taken out of the index, once."""
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "new.txt", "from the run\n")
    git(repo, "add", "new.txt")
    end(repo, p, run_dir, ["new.txt"])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([], ["new.txt"], ["new.txt"])
    assert "already gone from the disk" not in dry["warning"]
