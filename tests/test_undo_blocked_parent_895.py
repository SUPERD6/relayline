"""#895: when a folder above a tracked file to put back is not a real folder now (a file, a symlink, a Windows
junction), `git checkout` would delete what is in the way without a copy, or write outside the repository. `ccx undo`
refuses as a whole: nothing is touched, nothing is recorded. Real git in a temp folder."""
import json
import os
import subprocess
import time

import pytest

from ccx import ledger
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
