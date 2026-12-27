"""#1210: a file the run put into the git index (`git add`) and then deleted from the disk (`git status`: `AD`) is
in no `git diff <base>` listing (neither side has the file), so `ccx undo` never saw it: the preview did not list it
and --apply left its entry in the index, which the next `git commit` would take along. Real git in a temp folder; no
model, no real CLI."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import undoback  # noqa: E402
from ccx.workspace import undo, undo_snapshot  # noqa: E402
from test_undo_shared_dir_833 import RID, end, env, start  # noqa: E402,F401  (env is a fixture)
from test_undo_staged_896 import commit, git, index, read, status, trash, write  # noqa: E402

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
    assert "saves what the index holds" in dry["warning"]
    out = undo(p, RID, apply=True)
    # nothing on disk to move, but the index held the only copy of the content: it is kept before the entry goes
    assert out["applied"] and out["backed_up"] == [name] and out["moved_to"] == str(trash(repo))
    assert read(trash(repo) / name) == "from the run\n"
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
    from ccx import pieces
    monkeypatch.setattr(pieces, "piece_files", lambda rec, piece: ["a.txt"])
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


def test_an_entry_whose_content_cannot_be_saved_stays_in_the_index(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    write(repo / "mine.py", "by the run\n")
    end(repo, p, run_dir, ["gone.txt", "mine.py"])
    from ccx import workspace

    def refuse(*a):
        raise OSError("disk full")
    monkeypatch.setattr(workspace, "_save_index_entry", refuse)
    out = undo(p, RID, apply=True)
    assert out["not_restored"] == ["gone.txt"] and "NOT put back" in out["refused"]
    assert "gone.txt" in index(repo) and read(repo / "mine.py") == "by the run\n"       # then the rest is not undone either


@pytest.mark.parametrize("base, staged", [("d/a", "d"), ("d", "d/a")])
@pytest.mark.parametrize("fail", [True, False], ids=["failed-copy", "saved"])
def test_checkout_only_replaces_a_conflicting_index_entry_after_backup(env, monkeypatch, base, staged, fail):
    """#1471: checkout alone can evict an index entry above or below the path being restored."""
    repo, p, run_dir = env
    commit(repo, base)
    commit(repo, "d-other")
    start(repo, run_dir)
    git(repo, "rm", "-q", "--", base)
    stage_and_delete(repo, staged, "only in the index")
    if staged == "d/a":
        (repo / "d").rmdir()
    write(repo / "d-other", "independent")
    stage_and_delete(repo, "ok.txt", "other staged file")
    end(repo, p, run_dir, [base, staged, "d-other", "ok.txt"])

    write_bytes = Path.write_bytes

    def save(path, data):
        if fail and data == b"only in the index":
            raise OSError("cannot save this copy")
        return write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", save)
    out = undo(p, RID, apply=True)
    assert read(trash(repo) / "d-other") == "independent" and read(trash(repo) / "ok.txt") == "other staged file"
    if fail:
        assert not out["applied"] and read(repo / "d-other") == "independent" and "ok.txt" in index(repo)
        assert staged in index(repo) and git(repo, "show", f":0:{staged}") == "only in the index"
        assert base not in index(repo) and not (repo / "d").exists()
        assert set(out["not_restored"]) == {base, staged}
        assert base in out["refused"].partition("NOT put back")[2] and not (run_dir / "undone.json").exists()
    else:
        assert out["applied"], out["refused"]
        assert read(repo / "d-other") == "orig\n" and "ok.txt" not in index(repo)
        assert "not_restored" not in out and read(repo / base) == "orig\n" and status(repo) == []
        assert staged not in index(repo) and read(trash(repo) / staged) == "only in the index"


def test_somebody_makes_a_file_of_that_name_while_the_others_go_back(env, monkeypatch):
    """Undo takes the entry out of the index; the file is theirs."""
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    write(repo / "mine.py", "by the run\n")
    end(repo, p, run_dir, ["gone.txt", "mine.py"])
    real = undoback.Back.do

    def meanwhile(back):
        real(back)
        write(repo / "gone.txt", "theirs\n")
    monkeypatch.setattr(undoback.Back, "do", meanwhile)
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / "gone.txt") == "theirs\n" and "gone.txt" not in index(repo) and read(repo / "mine.py") == "orig\n"


def test_a_name_in_other_case_that_only_the_index_has(env):
    repo, p, run_dir = env
    commit(repo, "case.txt")
    if not (repo / "CASE.txt").exists():
        pytest.skip("a disk that tells them apart")
    start(repo, run_dir)
    git(repo, "mv", "case.txt", "CASE.txt")
    (repo / "CASE.txt").unlink()
    end(repo, p, run_dir, ["case.txt", "CASE.txt"])
    out = undo(p, RID, apply=True)
    assert out["applied"], out["refused"]
    assert read(repo / "case.txt") == "orig\n" and "case.txt" in index(repo) and "CASE.txt" not in index(repo)


@pytest.mark.parametrize("when", ["after-run", "other-piece"])
def test_checkout_respects_a_conflicting_index_entry_outside_the_undo(env, monkeypatch, when):
    from ccx import pieces
    repo, p, run_dir = env
    commit(repo, "d/a")
    start(repo, run_dir)
    git(repo, "rm", "-q", "--", "d/a")
    write(repo / "mine.py", "independent")
    piece = None
    if when == "other-piece":
        piece = "one"
        monkeypatch.setattr(pieces, "piece_files", lambda rec, piece: ["d/a", "mine.py"])
        stage_and_delete(repo, "d", "another piece")
    end(repo, p, run_dir, [])
    if when == "after-run":
        stage_and_delete(repo, "d", "later entry")
    entry = git(repo, "ls-files", "-s", "--", "d")
    dry = undo(p, RID, piece=piece)
    out = undo(p, RID, apply=True, piece=piece)
    assert "d" in index(repo) and git(repo, "ls-files", "-s", "--", "d") == entry
    assert out["not_restored"] == ["d/a"] and not (repo / "d").exists() and "d/a" in out["refused"]
    assert not out["applied"] and read(repo / "mine.py") == "independent"            # all of it or nothing
    assert "d/a" in dry["warning"] and "--apply restores them: d/a" not in dry["warning"]


# ---- after the run ended: not the run's ---------------------------------------------------------------------------

def test_an_entry_staged_and_deleted_after_the_run_ended_is_left_as_it_is(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "mine.py", "by the run\n")
    stage_and_delete(repo, "mine too.txt")                 # the run's own
    end(repo, p, run_dir, ["mine.py", "mine too.txt"])
    stage_and_delete(repo, "late.txt")                     # someone else's, after the end
    dry = undo(p, RID)
    assert dry["unstage"] == ["mine too.txt"] and dry["left_alone"] == ["late.txt"]
    assert "late.txt" in dry["warning"] and "new since the run ended" in dry["warning"]
    undo(p, RID, apply=True)
    assert "late.txt" in index(repo) and "mine too.txt" not in index(repo)
    assert read(trash(repo) / "mine too.txt") == "from the run\n"


def test_an_end_record_without_the_end_index_leaves_every_such_entry(env):
    """Written by a ccx that did not record it: none of them is known to be the run's, so none is touched."""
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    write(repo / "mine.py", "by the run\n")
    end(repo, p, run_dir, ["gone.txt", "mine.py"])
    f = run_dir / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    assert rec.pop("end_index")
    f.write_text(json.dumps(rec), encoding="utf-8")
    dry = undo(p, RID)
    assert dry["left_alone"] == ["gone.txt"] and dry["restore"] == ["mine.py"] and "unstage" not in dry
    undo(p, RID, apply=True)
    assert "gone.txt" in index(repo)


def test_a_run_with_no_end_record_is_undone_as_every_listed_file_is(env):
    """A killed run: nothing can be told apart, so what is listed is undone (the rule for every file)."""
    repo, p, run_dir = env
    start(repo, run_dir)
    stage_and_delete(repo, "gone.txt")
    dry = undo(p, RID)
    assert dry["unstage"] == ["gone.txt"] and "left_alone" not in dry
    undo(p, RID, apply=True)
    assert "gone.txt" not in index(repo)


def test_a_base_that_is_not_the_stash_of_a_dirty_start_adds_nothing(env):
    """Nothing says what the index held, so no entry is told for the run's: undo does less, never more."""
    repo, p, run_dir = env
    write(repo / "mine.py", "second commit\n")
    git(repo, "commit", "-qam", "second")
    snap = undo_snapshot(repo)
    (run_dir / "undo.json").write_text(json.dumps({**snap, "base": git(repo, "rev-parse", "HEAD~1").strip()}),
                                       encoding="utf-8")
    stage_and_delete(repo, "gone.txt")
    end(repo, p, run_dir, ["gone.txt"])
    assert "gone.txt" not in undo(p, RID).get("unstage", [])


def test_a_nested_repository_the_run_added_and_deleted_has_no_content_to_save(env):
    """Its index entry is a commit id: nothing is written aside, and the entry still goes."""
    repo, p, run_dir = env
    start(repo, run_dir)
    inner = repo / "inner"
    inner.mkdir()
    for args in (["init", "-q"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=inner, check=True, capture_output=True)
    git(repo, "add", "inner")
    shutil.rmtree(inner, onerror=lambda f, path, e: (os.chmod(path, 0o700), f(path)))     # read-only files of .git
    assert "inner" in index(repo)
    end(repo, p, run_dir, ["inner"])
    assert undo(p, RID)["unstage"] == ["inner"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and "not_restored" not in out and "backed_up" not in out
    assert "inner" not in index(repo)
