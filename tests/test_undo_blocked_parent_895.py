"""#895: when a folder above a tracked file to put back is not a real folder now (a file, a symlink, a Windows
junction), `git checkout` would delete what is in the way without a copy, or write outside the repository. `ccx undo`
refuses as a whole: nothing is touched, nothing is recorded. Real git in a temp folder."""
import json
import os
import stat
import subprocess
import time
import types

import pytest

from ccx import ledger, workspace
from ccx.config import Paths
from ccx.workspace import mark_run_end, undo, undo_snapshot

RID = "r895"
TRACKED = ("d/x.txt", "a/b/c.txt", "mine.py")


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    for n in TRACKED:
        (repo / n).parent.mkdir(parents=True, exist_ok=True)
        (repo / n).write_text("orig\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    p = Paths(hub=tmp_path / "hub")
    run_dir = p.runs / RID
    run_dir.mkdir(parents=True)
    (run_dir / "undo.json").write_text(json.dumps(undo_snapshot(repo)), encoding="utf-8")
    return repo, p, run_dir


def end(repo, run_dir, **extra):
    mark_run_end(run_dir, repo)
    ledger.write_record(run_dir, {"run_id": RID, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
                                  "result": {"status": "done", "files_changed": []}, **extra})


def text(path):
    return path.read_text(encoding="utf-8")


def replace_with_file(repo, folder, content):
    """The folder (holding one tracked file) is now a plain file."""
    for f in (repo / folder).iterdir():
        f.unlink()
    (repo / folder).rmdir()
    (repo / folder).write_text(content, encoding="utf-8")


def assert_refused(repo, p, run_dir, blocker, **kw):
    """The preview names the blocker; --apply (with --wrong) refuses and touches and records nothing."""
    said = f"not real folders now: {blocker}."
    run_edit = text(repo / "mine.py")
    dry = undo(p, RID, **kw)
    assert dry["applied"] is False and "refused" not in dry
    assert said in dry["warning"]
    for n in ("d/x.txt", "a/b/c.txt"):                 # #899 review: no "--apply restores / copies" for what is blocked
        assert n not in dry["warning"]
    out = undo(p, RID, apply=True, **kw)
    assert out["applied"] is False
    assert "not applied, nothing was changed" in out["refused"] and said in out["refused"]
    assert f"ccx undo {RID} --apply" in out["refused"] and "out of the repository" in out["refused"]
    assert "moved_to" not in out and "backed_up" not in out and "verdict" not in out
    assert text(repo / "mine.py") == run_edit                      # no other file put back either
    assert not (repo / ".ccx").exists()
    assert not (run_dir / "undone.json").exists()
    rows = p.ledger.read_text(encoding="utf-8").splitlines() if p.ledger.exists() else []
    assert not [r for r in rows if '"undo"' in r]
    return out


def test_a_folder_the_run_turned_into_a_file(env):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    replace_with_file(repo, "d", "only copy\n")
    end(repo, run_dir)
    assert_refused(repo, p, run_dir, "d", wrong=True)
    assert text(repo / "d") == "only copy\n"


def test_the_file_in_the_way_is_ignored_by_git(env):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    replace_with_file(repo, "d", "ignored, only copy\n")
    (repo / ".git" / "info" / "exclude").write_text("/d\n", encoding="utf-8")
    end(repo, run_dir)
    assert_refused(repo, p, run_dir, "d")
    assert text(repo / "d") == "ignored, only copy\n"


def test_a_deeper_level_is_a_file(env):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    replace_with_file(repo, "a/b", "deep, only copy\n")
    end(repo, run_dir)
    assert_refused(repo, p, run_dir, "a/b")
    assert text(repo / "a" / "b") == "deep, only copy\n"


def test_a_file_someone_made_after_the_run_deleted_the_folder(env):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    end(repo, run_dir)
    (repo / "d").write_text("somebody else's, after the run\n", encoding="utf-8")
    out = assert_refused(repo, p, run_dir, "d")
    assert out["left_alone"] == ["d"]
    assert text(repo / "d") == "somebody else's, after the run\n"


def test_a_piece_that_does_not_declare_the_blocker_is_refused_too(env):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    replace_with_file(repo, "d", "only copy\n")
    end(repo, run_dir, pieces=[{"id": "one", "paths": ["d/x.txt", "mine.py"]}])
    assert_refused(repo, p, run_dir, "d", piece="one")
    assert text(repo / "d") == "only copy\n"


def _link_folder(link, target):
    """A folder link at `link` pointing to `target`: a junction on Windows (no admin rights needed), else a
    directory symlink."""
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            pytest.skip(f"cannot make a junction here (mklink /J exit {r.returncode})")
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as e:
        pytest.skip(f"cannot make a directory symlink here ({e})")


@pytest.mark.parametrize("outside_has_it", [True, False], ids=["outside-file-exists", "outside-file-missing"])
def test_a_folder_replaced_by_a_link_that_leaves_the_repository(env, outside_has_it):
    repo, p, run_dir = env
    outside = repo.parent / "outside895"
    outside.mkdir()
    if outside_has_it:
        (outside / "x.txt").write_text("not part of the repository\n", encoding="utf-8")
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    _link_folder(repo / "d", outside)
    end(repo, run_dir)
    assert_refused(repo, p, run_dir, "d")
    if outside_has_it:
        assert text(outside / "x.txt") == "not part of the repository\n"          # not rewritten
    assert sorted(f.name for f in outside.iterdir()) == (["x.txt"] if outside_has_it else [])    # nothing made there
    assert os.path.samefile(repo / "d", outside)                                  # the link is still there


def test_a_file_seen_through_a_link_is_not_taken_for_one_changed_since_the_run(env):
    """lstat follows the levels above the last one, so the file behind the link looked like a changed tracked file:
    left alone, dropped from what is put back, and so never checked (Linux CI, the symlink made during the run)."""
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, run_dir)
    outside = repo.parent / "outside895"
    outside.mkdir()
    (outside / "x.txt").write_text("not part of the repository\n", encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    _link_folder(repo / "d", outside)
    out = assert_refused(repo, p, run_dir, "d")
    assert "d/x.txt" in out["restore"] and "d/x.txt" not in out.get("left_alone", [])
    assert text(outside / "x.txt") == "not part of the repository\n"


def test_with_real_folders_above_undo_is_as_before(env):
    repo, p, run_dir = env
    (repo / "d" / "x.txt").write_text("by agent\n", encoding="utf-8")
    (repo / "a" / "b" / "c.txt").unlink()
    (repo / "a" / "b").rmdir()                                   # gone altogether: nothing is in the way
    (repo / "a").rmdir()
    end(repo, run_dir)
    dry = undo(p, RID)
    assert "not real folders" not in dry["warning"]
    out = undo(p, RID, apply=True)
    assert "refused" not in out and out["applied"] is True
    assert out["restore"] == ["a/b/c.txt", "d/x.txt"] and out["backed_up"] == ["d/x.txt"]
    assert text(repo / "d" / "x.txt") == "orig\n" and text(repo / "a" / "b" / "c.txt") == "orig\n"


@pytest.mark.parametrize("tag, blocked", [
    (0xA0000003, ["d"]),     # mount point (junction)
    (0xA0000027, ["d"]),     # WCI link (containers): another name surrogate on something that looks like a folder
    (0xA0000019, ["d"]),     # global reparse
    (0x9000001A, []),        # cloud placeholder: a reparse point, but not one that points elsewhere
    (0, []),                 # a plain folder
])
def test_a_folder_that_points_elsewhere_by_any_name_surrogate_tag_is_in_the_way(tmp_path, monkeypatch, tag, blocked):
    """Only a junction can be made without admin rights, so the other tags are given by a stand-in lstat."""
    found = types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o777, st_reparse_tag=tag)
    with monkeypatch.context() as m:
        m.setattr(os, "lstat", lambda path: found)
        got = workspace.blocked_parents(tmp_path, ["d/x.txt"])
    assert got == blocked


def _appears_while_copying(monkeypatch, make, before):
    """Something gets in the way after the first check, while --apply copies the files it will put back."""
    real, done = workspace._copy_aside, []

    def copy(src, dst):
        if before and not done:
            done.append(make())
        real(src, dst)
        if not done:
            done.append(make())
    monkeypatch.setattr(workspace, "_copy_aside", copy)


def _assert_late_refusal(repo, p, run_dir, out, copies=None):
    copies = copies or repo / ".ccx" / "undo" / RID
    assert out["applied"] is False
    assert out["refused"].startswith("not applied, no file was put back or moved: ")
    assert "nothing was changed" not in out["refused"] and "not real folders now: d." in out["refused"]
    assert f"ccx undo {RID} --apply" in out["refused"]
    assert out["refused"].endswith(f"The copies already made are in {copies}")      # the real folder, not a guess
    assert "moved_to" not in out and "verdict" not in out and "backed_up" not in out
    assert text(repo / "mine.py") == "by agent\n"                      # copied, not put back
    assert text(repo / "new.txt") == "a new file\n"                    # not moved aside
    assert not (run_dir / "undone.json").exists()
    rows = p.ledger.read_text(encoding="utf-8").splitlines() if p.ledger.exists() else []
    assert not [r for r in rows if '"undo"' in r]
    assert text(copies / "mine.py") == "by agent\n"


@pytest.mark.parametrize("applied_before", [False, True], ids=["first-apply", "copies-go-to-apply-2"])
def test_something_that_gets_in_the_way_during_the_copies_refuses_before_the_checkout(env, monkeypatch,
                                                                                      applied_before):
    repo, p, run_dir = env
    copies = repo / ".ccx" / "undo" / RID
    if applied_before:                          # an earlier apply of this run left its copy under the usual name
        copies.mkdir(parents=True)
        (copies / "mine.py").write_text("earlier\n", encoding="utf-8")
        copies = copies / "apply-2"
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new.txt").write_text("a new file\n", encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    end(repo, run_dir)
    _appears_while_copying(monkeypatch, lambda: (repo / "d").write_text("appeared late\n", encoding="utf-8"),
                           before=False)
    out = undo(p, RID, apply=True, wrong=True)
    _assert_late_refusal(repo, p, run_dir, out, copies)
    assert text(repo / "d") == "appeared late\n"


def test_a_blocker_that_makes_a_copy_fail_still_refuses_as_a_whole(env, monkeypatch):
    repo, p, run_dir = env
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new.txt").write_text("a new file\n", encoding="utf-8")
    (repo / "d" / "x.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, run_dir)
    _appears_while_copying(monkeypatch, lambda: replace_with_file(repo, "d", "appeared late\n"), before=True)
    out = undo(p, RID, apply=True)
    _assert_late_refusal(repo, p, run_dir, out)
    assert text(repo / "d") == "appeared late\n"


def test_the_folder_refusal_names_the_piece_in_its_rerun_command(env):
    repo, p, run_dir = env
    (repo / "mine.py").unlink()
    (repo / "mine.py").mkdir()
    (repo / "mine.py" / "inner.txt").write_text("inside\n", encoding="utf-8")
    end(repo, run_dir, pieces=[{"id": "one", "paths": ["mine.py"]}])
    out = undo(p, RID, apply=True, piece="one")
    assert "folders now" in out["refused"]
    assert f"`ccx undo {RID} --apply --piece one` again" in out["refused"]


# ---- #900: the new files to move aside go through their folders too ------------------------------------------------
ONLY_JUNCTION = pytest.mark.skipif(os.name != "nt", reason="git lists the files behind a Windows junction; behind a "
                                                           "symlink it lists only the link")


def link_with_new_file(repo):
    """The #900 issue's run: `d/` is now a link out of the repository, where x.txt has the same content (so git sees
    the tracked file unchanged) and a file nobody tracks was written."""
    outside = repo.parent / "outside900"
    outside.mkdir()
    (outside / "x.txt").write_text("orig\n", encoding="utf-8")
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    _link_folder(repo / "d", outside)
    (outside / "extra.txt").write_text("outside the repository\n", encoding="utf-8")
    return outside


def assert_outside_kept(repo, outside):
    assert sorted(f.name for f in outside.iterdir()) == ["extra.txt", "x.txt"]
    assert text(outside / "extra.txt") == "outside the repository\n"
    assert os.path.samefile(repo / "d", outside)


@ONLY_JUNCTION
def test_new_files_behind_a_junction_are_not_moved_out_of_it(env):
    repo, p, run_dir = env
    outside = link_with_new_file(repo)
    end(repo, run_dir)
    dry = undo(p, RID)
    assert dry["move_aside"] == ["d/extra.txt"] and dry["restore"] == ["mine.py"]
    assert "new files to move aside that are not real folders now: d." in dry["warning"]
    out = assert_refused(repo, p, run_dir, "d", wrong=True)
    assert "new files to move aside" in out["refused"] and "tracked files to put back" not in out["refused"]
    assert_outside_kept(repo, outside)                      # (assert_refused: no .ccx/, so no copy of it either)


@ONLY_JUNCTION
def test_a_piece_with_a_new_file_behind_a_junction_is_refused_too(env):
    repo, p, run_dir = env
    outside = link_with_new_file(repo)
    end(repo, run_dir, pieces=[{"id": "one", "paths": ["d/extra.txt", "mine.py"]}])
    out = assert_refused(repo, p, run_dir, "d", piece="one")
    assert f"`ccx undo {RID} --apply --piece one` again" in out["refused"]
    assert_outside_kept(repo, outside)


@pytest.mark.parametrize("kind", ["file", "link"])
def test_a_new_files_folder_replaced_during_the_copies_refuses_before_anything_moves(env, monkeypatch, kind):
    repo, p, run_dir = env
    outside = repo.parent / "outside900"
    outside.mkdir()
    (outside / "made.txt").write_text("not part of the repository\n", encoding="utf-8")
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "made.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, run_dir)

    def replace_sub():
        (repo / "sub" / "made.txt").unlink()
        (repo / "sub").rmdir()
        if kind == "file":
            (repo / "sub").write_text("appeared late\n", encoding="utf-8")
        else:
            _link_folder(repo / "sub", outside)
    _appears_while_copying(monkeypatch, replace_sub, before=False)
    out = undo(p, RID, apply=True, wrong=True)
    assert out["applied"] is False
    assert out["refused"].startswith("not applied, no file was put back or moved: ")
    assert "new files to move aside that are not real folders now: sub." in out["refused"]
    assert f"ccx undo {RID} --apply" in out["refused"]
    assert out["refused"].endswith(f"The copies already made are in {repo / '.ccx' / 'undo' / RID}")
    assert text(repo / "mine.py") == "by agent\n"                      # copied, not put back
    assert text(outside / "made.txt") == "not part of the repository\n"          # not moved out of there
    assert not (repo / ".ccx" / "undo" / RID / "sub").exists()
    assert not (run_dir / "undone.json").exists()


def test_new_files_in_real_folders_are_moved_aside_as_before(env):
    repo, p, run_dir = env
    (repo / "d" / "new.txt").write_text("beside a tracked file\n", encoding="utf-8")
    (repo / "e" / "f").mkdir(parents=True)
    (repo / "e" / "f" / "deep.txt").write_text("in new folders\n", encoding="utf-8")
    end(repo, run_dir)
    dry = undo(p, RID)
    assert "not real folders" not in dry["warning"]
    out = undo(p, RID, apply=True)
    assert "refused" not in out and out["applied"] is True
    assert out["move_aside"] == ["d/new.txt", "e/f/deep.txt"]
    trash = repo / ".ccx" / "undo" / RID
    assert text(trash / "d" / "new.txt") == "beside a tracked file\n"
    assert text(trash / "e" / "f" / "deep.txt") == "in new folders\n"
    assert not (repo / "d" / "new.txt").exists() and not (repo / "e" / "f" / "deep.txt").exists()


@ONLY_JUNCTION
def test_a_new_link_that_is_itself_what_gets_moved_is_not_refused(env):
    """git lists a junction to a repository as `name/`: the junction is moved, nothing behind it."""
    repo, p, run_dir = env
    outside = repo.parent / "outside900"
    outside.mkdir()
    _git(outside, "init", "-q")
    (outside / "x.txt").write_text("another repository\n", encoding="utf-8")
    _link_folder(repo / "lnk", outside)
    end(repo, run_dir)
    assert undo(p, RID)["move_aside"] == ["lnk/"]
    out = undo(p, RID, apply=True)
    assert "refused" not in out and out["applied"] is True
    assert not os.path.lexists(repo / "lnk") and (outside / "x.txt").is_file()


# ---- #902: the folder the copies go into may hold a link an earlier apply moved there -------------------------------
@pytest.mark.parametrize("dangling", [False, True], ids=["link-to-a-folder", "link-to-nothing"])
def test_a_second_apply_does_not_move_a_file_through_a_link_an_earlier_one_moved_aside(env, dangling):
    """No end record (a killed run), so the second apply takes what appeared after the first one too."""
    repo, p, run_dir = env
    target = repo.parent / "target902"
    target.mkdir()
    _git(target, "init", "-q")                   # git lists a junction to a repository as `lnk/`, a symlink as `lnk`
    (target / "x.txt").write_text("another repository\n", encoding="utf-8")
    _link_folder(repo / "lnk", target)
    trash = repo / ".ccx" / "undo" / RID
    assert undo(p, RID, apply=True)["applied"] is True
    assert os.path.lexists(trash / "lnk") and not os.path.lexists(repo / "lnk")
    if dangling:
        target = target.rename(repo.parent / "gone902")           # the link in the trash now points at nothing
    (repo / "lnk").mkdir()
    (repo / "lnk" / "f.txt").write_text("a new file\n", encoding="utf-8")
    out = undo(p, RID, apply=True)
    assert out["applied"] is True and out["moved_to"] == str(trash / "apply-2")
    assert text(trash / "apply-2" / "lnk" / "f.txt") == "a new file\n"
    assert sorted(f.name for f in target.iterdir()) == [".git", "x.txt"]           # nothing moved through the link
    assert os.path.lexists(trash / "lnk")                                           # the earlier link is still there


def test_a_second_apply_with_a_nested_repository_where_an_earlier_link_went(env):
    """The new entry is `lnk/` (a nested repository, which is never moved) and the trash already holds the link `lnk`."""
    repo, p, run_dir = env
    target = repo.parent / "target902"
    target.mkdir()
    _git(target, "init", "-q")
    (target / "x.txt").write_text("another repository\n", encoding="utf-8")
    _link_folder(repo / "lnk", target)
    trash = repo / ".ccx" / "undo" / RID
    assert undo(p, RID, apply=True)["applied"] is True
    (repo / "lnk").mkdir()
    _git(repo / "lnk", "init", "-q")
    (repo / "lnk" / "f.txt").write_text("a new file\n", encoding="utf-8")
    out = undo(p, RID, apply=True)
    assert out["move_aside"] == [] and out["left_ignored"] == ["lnk/"] and not (trash / "apply-2").exists()
    assert text(repo / "lnk" / "f.txt") == "a new file\n" and not (repo / "lnk").is_symlink()
    assert sorted(f.name for f in target.iterdir()) == [".git", "x.txt"]


def test_a_link_that_appears_in_the_copies_folder_during_the_copies_refuses_before_anything_moves(env, monkeypatch):
    repo, p, run_dir = env
    outside = repo.parent / "outside902"
    outside.mkdir()
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "made.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, run_dir)
    trash = repo / ".ccx" / "undo" / RID
    _appears_while_copying(monkeypatch, lambda: _link_folder(trash / "sub", outside), before=False)
    out = undo(p, RID, apply=True, wrong=True)
    assert out["applied"] is False
    assert out["refused"].startswith("not applied, no file was put back or moved: paths under ")
    assert "not real folders now: sub." in out["refused"] and "it picks another folder" in out["refused"]
    assert out["refused"].endswith(f"The copies already made are in {trash}")
    assert text(repo / "mine.py") == "by agent\n" and text(repo / "sub" / "made.txt") == "by agent\n"
    assert list(outside.iterdir()) == []
    assert not (run_dir / "undone.json").exists()
