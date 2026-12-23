"""#1491: on macOS and Linux a recovery copy is complete, checked, and never put over an earlier one."""
import errno
import json
import os
import stat
from pathlib import Path

import pytest

from ccx import workspace
from test_undo_backup_1471 import NAME, STAGED, WORK, _prepare, _unchanged
from test_undo_chain_gap_890 import env, run  # noqa: F401 (env is a fixture)
from test_undo_long_paths_1467 import RID
from test_undo_staged_896 import commit, git, index

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows has its own tests (#1471)")
both = pytest.mark.parametrize("index_only", [False, True], ids=["tracked", "index-only"])


def _no_link(*_a, **_k):
    raise OSError(errno.EPERM, "no second names here")


def _tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


@both
def test_an_earlier_copy_with_the_temporary_name_is_kept(env, index_only):
    """`<file>.ccx-tmp` may itself be a file that an earlier undo saved."""
    repo, p = env
    dst = _prepare(repo, p, index_only) / NAME
    dst.parent.mkdir(parents=True)
    earlier = dst.with_name(dst.name + ".ccx-tmp")
    earlier.write_bytes(b"saved before")
    out = workspace.undo(p, RID, apply=True)
    assert earlier.read_bytes() == b"saved before"
    assert out["backed_up"] == [NAME] and dst.read_bytes() == (STAGED if index_only else WORK)
    assert sorted(dst.parent.iterdir()) == sorted([dst, earlier])        # nothing of this undo is left beside them


@both
def test_a_copy_that_appears_just_before_ours_is_kept(env, monkeypatch, index_only):
    repo, p = env
    dst = _prepare(repo, p, index_only, other=True) / NAME
    publish = workspace._rename_new

    def late(src, to):
        if Path(to) == dst:
            dst.write_bytes(b"another undo's copy")
        return publish(src, to)

    monkeypatch.setattr(workspace, "_rename_new", late)
    out = workspace.undo(p, RID, apply=True)
    assert dst.read_bytes() == b"another undo's copy" and list(dst.parent.iterdir()) == [dst]
    _unchanged(repo, index_only)
    assert out["not_restored"] == [NAME] and out["backed_up"] == ["mine.py"]
    assert (repo / "mine.py").read_text() == "orig\n"


@pytest.mark.parametrize("second_names", [True, False], ids=["links", "no links"])      # none on exFAT, some shares
@pytest.mark.parametrize("code", [errno.ENOSYS, errno.EINVAL, 45])      # 45: ENOTSUP on macOS, not its EOPNOTSUPP
@pytest.mark.parametrize("taken", [False, True], ids=["free", "taken"])
def test_where_the_system_has_no_such_move_a_copy_is_still_not_replaced(env, monkeypatch, code, taken, second_names):
    repo, p = env
    if code == 45:
        monkeypatch.setattr(errno, "ENOTSUP", 45)
    if not second_names:
        monkeypatch.setattr(os, "link", _no_link)
    dst = _prepare(repo, p, False) / NAME

    def cannot(src, to):
        if taken and Path(to) == dst:
            dst.write_bytes(b"earlier")
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(workspace, "rename_new", cannot)
    out = workspace.undo(p, RID, apply=True)
    assert list(dst.parent.iterdir()) == [dst]
    if taken:
        assert dst.read_bytes() == b"earlier" and out["not_restored"] == [NAME]
        _unchanged(repo, False)
    else:
        assert dst.read_bytes() == WORK and out["backed_up"] == [NAME] and (repo / NAME).read_bytes() == b"base"


@pytest.mark.parametrize("system", ["has it", "has it not", "nor links"])
@pytest.mark.parametrize("what", ["file", "link", "folder"])
def test_a_move_never_replaces(tmp_path, monkeypatch, system, what):
    if system == "nor links":
        monkeypatch.setattr(os, "link", _no_link)
    if system != "has it":
        def cannot(*_):
            raise OSError(errno.ENOSYS, "no")
        monkeypatch.setattr(workspace, "rename_new", cannot)
    src, dst = tmp_path / "a", tmp_path / "b"

    def make(at, text):
        if what == "link":
            at.symlink_to(text)
        elif what == "folder":
            at.mkdir()
            (at / text).write_text(text)
        else:
            at.write_text(text)

    make(src, "new")
    make(dst, "old")
    before = _tree(tmp_path)
    with pytest.raises(FileExistsError):
        workspace._rename_new(src, dst)
    assert _tree(tmp_path) == before
    workspace._rename_new(src, tmp_path / "c")
    assert not os.path.lexists(src) and os.path.lexists(tmp_path / "c")
    if what == "link":
        assert os.readlink(tmp_path / "c") == "new" and os.readlink(dst) == "old"


@pytest.mark.parametrize("how", ["full", "changed"])
def test_a_copy_made_without_links_that_fails_leaves_nothing(tmp_path, monkeypatch, how):
    monkeypatch.setattr(workspace, "rename_new", _no_link_nor_move)
    monkeypatch.setattr(os, "link", _no_link)
    src, dst = tmp_path / "a", tmp_path / "b"
    src.write_text("new")
    copy = workspace.shutil.copyfileobj

    def broken(old, new):
        copy(old, new)
        if how == "full":
            raise OSError(errno.ENOSPC, "disk full")
        src.write_text("newer than that")
    monkeypatch.setattr(workspace.shutil, "copyfileobj", broken)
    with pytest.raises(OSError):
        workspace._rename_new(src, dst)
    assert src.exists() and not os.path.lexists(dst)
    assert src.read_text() == ("new" if how == "full" else "newer than that")


def _no_link_nor_move(*_):
    raise OSError(errno.ENOSYS, "no")


def test_a_link_is_saved_as_a_link(env):
    repo, p = env
    commit(repo, "link", "base")

    def work():
        (repo / "link").unlink()
        (repo / "link").symlink_to("nowhere/at all")

    run(repo, p, RID, work)
    out = workspace.undo(p, RID, apply=True)
    saved = repo / ".ccx" / "undo" / RID / "link"
    assert out["backed_up"] == ["link"] and os.readlink(saved) == "nowhere/at all"
    assert (repo / "link").read_text() == "base" and not (repo / "link").is_symlink()


def test_a_recovery_folder_that_is_a_link_gets_nothing(env, tmp_path):
    repo, p = env
    _prepare(repo, p, False)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".ccx").mkdir(exist_ok=True)
    (repo / ".ccx" / "undo").symlink_to(elsewhere)
    out = workspace.undo(p, RID, apply=True)
    assert not out["applied"] and "refused" in out
    assert not _tree(elsewhere)
    _unchanged(repo, False)


@both
def test_a_save_that_fails_leaves_that_file_and_finishes_the_others(env, monkeypatch, index_only):
    repo, p = env
    trash = _prepare(repo, p, index_only, other=True)
    check = workspace._check_backup_bytes

    def full(fd, src, data):
        if (src is not None and src.name == Path(NAME).name) or data == STAGED:
            raise OSError(errno.ENOSPC, "disk full")
        return check(fd, src, data)

    monkeypatch.setattr(workspace, "_check_backup_bytes", full)
    out = workspace.undo(p, RID, apply=True)
    _unchanged(repo, index_only)
    assert out["not_restored"] == [NAME] and out["backed_up"] == ["mine.py"]
    assert (repo / "mine.py").read_text() == "orig\n" and (trash / "mine.py").read_bytes() == b"another edit"
    assert not [x for x in trash.rglob("*") if x.is_file() and x.name != "mine.py"], "no partial copy is left"
    assert json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))["not_restored"] == [NAME]


def test_an_edit_after_the_copy_is_not_overwritten(env, monkeypatch):
    repo, p = env
    dst = _prepare(repo, p, False) / NAME
    verify = workspace._checked_working_backup

    def edited(*args):
        (repo / NAME).write_bytes(b"typed just now")
        return verify(*args)

    monkeypatch.setattr(workspace, "_checked_working_backup", edited)
    out = workspace.undo(p, RID, apply=True)
    assert (repo / NAME).read_bytes() == b"typed just now" and dst.read_bytes() == WORK
    assert out["not_restored"] == [NAME] and git(repo, "show", f":0:{NAME}").encode() == STAGED


def test_a_version_staged_meanwhile_keeps_the_index(env, monkeypatch):
    repo, p = env
    _prepare(repo, p, True)
    checked = workspace._checked_index_backup

    def staged(*args):
        got = checked(*args)
        (repo / NAME).write_bytes(b"staged later")
        git(repo, "add", "--", NAME)
        (repo / NAME).unlink()
        return got

    monkeypatch.setattr(workspace, "_checked_index_backup", staged)
    out = workspace.undo(p, RID, apply=True)
    assert git(repo, "show", f":0:{NAME}") == "staged later" and out["not_restored"] == [NAME]
    assert NAME in index(repo)


def test_an_added_file_goes_aside_but_not_onto_an_earlier_one(env, monkeypatch):
    repo, p = env
    run(repo, p, RID, lambda: (repo / "new.txt").write_text("made by the run"))
    dst = repo / ".ccx" / "undo" / RID / "new.txt"
    publish = workspace._rename_new

    def late(src, to):
        dst.write_text("earlier")
        return publish(src, to)

    monkeypatch.setattr(workspace, "_rename_new", late)
    out = workspace.undo(p, RID, apply=True)
    assert dst.read_text() == "earlier" and (repo / "new.txt").read_text() == "made by the run"
    assert "new.txt" in out["warning"]


@both
def test_a_preview_writes_nothing(env, index_only):
    repo, p = env
    _prepare(repo, p, index_only)
    before, staged = _tree(repo), git(repo, "ls-files", "--stage")
    out = workspace.undo(p, RID)
    assert not out["applied"] and _tree(repo) == before and git(repo, "ls-files", "--stage") == staged


def test_the_copy_keeps_what_the_file_may_do(env):
    repo, p = env
    commit(repo, "tool.sh", "base")

    def work():
        (repo / "tool.sh").write_text("changed")
        (repo / "tool.sh").chmod(0o755)

    run(repo, p, RID, work)
    workspace.undo(p, RID, apply=True)
    saved = repo / ".ccx" / "undo" / RID / "tool.sh"
    assert saved.read_text() == "changed" and stat.S_IMODE(saved.stat().st_mode) == 0o755
