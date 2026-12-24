"""#1471: Windows recovery copies in disposable repositories. Link metadata is simulated without privileges."""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import workspace
from ccx.config import Paths
from test_undo_chain_gap_890 import FIRST, SECOND, env, run  # noqa: F401 (env is a fixture)
from test_undo_long_paths_1467 import RID, _extended, _units
from test_undo_staged_896 import commit, git, index

windows = pytest.mark.skipif(os.name != "nt", reason="what Windows itself holds and refuses")
both = pytest.mark.parametrize("index_only", [False, True], ids=["tracked", "index-only"])
NAME = "sub dir/文件.bin"
WORK = b"\x00working\r\n\xff"
STAGED = b"staged version"


def _edit(repo, rel, index_only):
    src = repo / rel
    src.write_bytes(STAGED)
    git(repo, "add", "--", rel)
    if index_only:
        src.unlink()
    else:
        src.write_bytes(WORK)


def _prepare(repo, p, index_only, rel=NAME, *, other=False):
    (repo / rel).parent.mkdir()
    if not index_only:
        commit(repo, rel, "base")

    def work():
        _edit(repo, rel, index_only)
        if other:
            (repo / "mine.py").write_bytes(b"another edit")

    run(repo, p, RID, work)
    dry = workspace.undo(p, RID)
    assert not dry["applied"] and not dry["move_aside"]
    assert rel in dry["unstage" if index_only else "restore"]
    trash = repo / ".ccx" / "undo" / RID
    assert not trash.exists()
    return trash


def _unchanged(repo, index_only):
    src = repo / NAME
    if index_only:
        assert not src.exists()
    else:
        assert src.read_bytes() == WORK
    assert git(repo, "show", f":0:{NAME}").encode() == STAGED


@pytest.mark.parametrize("error,parent,other", [(PermissionError, False, False), (OSError, False, True),
                                               (PermissionError, True, True)])
def test_a_failed_stat_after_preview_keeps_the_file_and_index(env, monkeypatch, error, parent, other):
    repo, p = env
    trash = _prepare(repo, p, False, other=other)
    target = (repo / NAME).parent if parent else repo / NAME
    lstat = os.lstat
    failed = []

    def once(path, *args, **kwargs):
        if path == target and not failed:
            failed.append(path)
            raise error("cannot inspect working file")
        return lstat(path, *args, **kwargs)

    # Only the backup pass sees the failure. A subsequent checkout would still succeed.
    with monkeypatch.context() as patch:
        out = workspace._undo(p, RID, apply=True, check_plan=lambda plan: patch.setattr(os, "lstat", once))
    assert failed == [target]
    _unchanged(repo, False)
    assert out["applied"] and out["not_restored"] == [NAME] and NAME in out["warning"]
    assert json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))["not_restored"] == [NAME]
    assert not (trash / NAME).exists()
    if other:
        assert out["backed_up"] == ["mine.py"] and out["moved_to"] == str(trash)
        assert (trash / "mine.py").read_bytes() == b"another edit"
        assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"
    else:
        assert "backed_up" not in out and out["moved_to"] is None


@both
def test_stat_failure_is_not_a_deletion_in_preview_or_apply(env, monkeypatch, index_only):
    repo, p = env
    _prepare(repo, p, index_only)
    lstat = os.lstat

    def denied(path, *args, **kwargs):
        if path == repo / NAME:
            raise PermissionError("cannot inspect working file")
        return lstat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", denied)
        warning = workspace.undo(p, RID)["warning"]
        out = workspace.undo(p, RID, apply=True)
    _unchanged(repo, index_only)
    assert "gone" not in warning and "cannot inspect" in warning and NAME in warning
    assert out["not_restored"] == [NAME] and out["moved_to"] is None
    assert json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))["not_restored"] == [NAME]


@windows
@pytest.mark.parametrize("replacement", [None, "ordinary", "hardlink", "locked", "old-backup"])
def test_read_only_copy_at_publication_conflict(env, monkeypatch, replacement):
    repo, p = env
    trash = _prepare(repo, p, False)
    src, dst = repo / NAME, trash / NAME
    src.chmod(stat.S_IREAD)
    rename = os.rename
    copies, locks = [], []

    def conflict(old, new):
        if Path(new) == dst:
            tmp = Path(old)
            copies.append(tmp)
            assert tmp.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
            dst.write_bytes(b"earlier backup")
            dst.chmod(stat.S_IREAD)
            if replacement == "locked":
                locks.append(tmp.open("rb"))
            elif replacement:
                rename(tmp, repo.parent / "saved")
                if replacement == "hardlink":
                    os.link(src, tmp)
                elif replacement == "old-backup":
                    # Windows can report a successful rename when both names refer to the old backup.
                    os.link(dst, tmp)
                else:
                    tmp.write_bytes(b"not ours")
        return rename(old, new)

    monkeypatch.setattr(os, "rename", conflict)
    try:
        out = workspace.undo(p, RID, apply=True)
    finally:
        for lock in locks:
            lock.close()
    tmp, = copies
    _unchanged(repo, False)
    assert src.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    assert dst.read_bytes() == b"earlier backup" and dst.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    assert out["not_restored"] == [NAME] and "backed_up" not in out and out["moved_to"] is None
    if replacement is None:
        assert list(dst.parent.iterdir()) == [dst]
    elif replacement == "old-backup":
        assert (repo.parent / "saved").read_bytes() == WORK
        if os.path.lexists(tmp):
            assert tmp.samefile(dst) and tmp.parent.name in out["warning"]
    else:
        assert tmp.read_bytes() == (b"not ours" if replacement == "ordinary" else WORK)
        assert tmp.parent.name in out["warning"]
        if replacement == "hardlink":
            assert tmp.samefile(src)


@windows
@pytest.mark.parametrize("result", ["ok", "earlier-link", "wrong-text", "changed-at-publication"])
def test_link_backup_verifies_the_published_link_itself(env, monkeypatch, result):
    """Model symlinks with regular files for real file IDs and a table for their link text."""
    repo, p = env
    trash = _prepare(repo, p, False)
    src, dst = repo / NAME, trash / NAME
    links = {src: "relative-target"}
    published = []
    lstat, rename, readlink = os.lstat, os.rename, os.readlink

    def link_stat(path, *args, **kwargs):
        st = lstat(path, *args, **kwargs)
        if path in links:
            return SimpleNamespace(st_mode=stat.S_IFLNK, st_dev=st.st_dev, st_ino=st.st_ino, st_size=st.st_size,
                                   st_mtime_ns=st.st_mtime_ns, st_ctime_ns=st.st_ctime_ns)
        return st

    def copy_link(source, tmp, *, follow_symlinks):
        assert source == src and not follow_symlinks
        tmp.write_bytes(WORK)
        links[tmp] = "different-target" if result == "wrong-text" else links[src]

    def publish(tmp, target):
        assert target == dst
        published.append(links[tmp])
        if result == "earlier-link":
            dst.write_bytes(b"earlier backup")
            links[dst] = links[tmp]              # same text, different link, rename reports success
            return
        rename(tmp, target)
        links[target] = links.pop(tmp)
        if result == "changed-at-publication":
            links[target] = "different-target"

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", link_stat)
        patch.setattr(os.path, "islink", lambda path: path in links)
        patch.setattr(os, "readlink", lambda path: links[path] if path in links else readlink(path))
        patch.setattr(shutil, "copy2", copy_link)
        patch.setattr(os, "rename", publish)
        out = workspace.undo(p, RID, apply=True)
    if result == "ok":
        assert out["backed_up"] == [NAME] and links[dst] == links[src] and src.read_bytes() == b"base"
    else:
        _unchanged(repo, False)
        assert out["not_restored"] == [NAME] and "backed_up" not in out and out["moved_to"] is None
        if result == "earlier-link":
            assert dst.read_bytes() == b"earlier backup"
        elif result == "wrong-text":
            assert not published and not os.path.lexists(dst)
        else:
            assert published == [links[src]] and links[dst] != links[src]


@windows
@both
def test_source_beyond_max_path(env, index_only):
    repo, p = env
    git(repo, "config", "core.longpaths", "true")
    padding = 280 - _units(repo) - _units("//file.bin")
    if not 1 <= padding <= 255:
        pytest.skip("cannot construct a 280-unit source with one subfolder here")
    rel = "x" * padding + "/file.bin"
    src = _extended(repo / rel)
    trash = repo / ".ccx" / "undo" / RID
    assert _units(repo / rel) == 280 and _units(trash / rel) == 311
    src.parent.mkdir()

    def stage(data):
        src.write_bytes(data)
        try:
            git(repo, "add", "--", rel)
        except subprocess.CalledProcessError as exc:
            if b"filename too long" in exc.stderr.lower():
                pytest.skip("Git cannot stage the 280-unit source on this machine")
            raise

    if not index_only:
        stage(b"base")
        git(repo, "commit", "-qm", "long path")

    def work():
        stage(STAGED)
        if index_only:
            src.unlink()
        else:
            src.write_bytes(WORK)

    run(repo, p, RID, work)
    assert workspace.undo(p, RID)["unstage" if index_only else "restore"] == [rel]
    out = workspace.undo(p, RID, apply=True)
    assert out["backed_up"] == [rel] and out["moved_to"] == str(trash)
    assert _extended(trash / rel).read_bytes() == (STAGED if index_only else WORK)
    if index_only:
        assert rel not in index(repo) and not src.exists()
    else:
        assert src.read_bytes() == b"base"


@both
def test_a_blocked_recovery_root_refuses_before_any_restore(env, index_only):
    repo, p = env
    trash = _prepare(repo, p, index_only)
    trash.parent.mkdir(parents=True)
    trash.write_bytes(b"keep")
    out = workspace.undo(p, RID, apply=True)
    assert not out["applied"] and "recovery path" in out["refused"]
    assert trash.read_bytes() == b"keep" and not (p.runs / RID / "undone.json").exists()
    _unchanged(repo, index_only)


@both
def test_unverified_subfolder_receives_no_data_even_after_root_selection(env, monkeypatch, index_only):
    repo, p = env
    trash = _prepare(repo, p, index_only)
    folder = (trash / NAME).parent
    folder.mkdir(parents=True)
    choose, lstat = workspace._free_root, os.lstat

    def unverified(path, *args, **kwargs):
        st = lstat(path, *args, **kwargs)
        if path == folder:
            return SimpleNamespace(st_mode=st.st_mode, st_reparse_tag=0xA0000003)
        return st

    def after_choice(root, rels):
        chosen = choose(root, rels)
        # Model the folder check with a tag, without creating any links.
        patch.setattr(os, "lstat", unverified)
        return chosen

    with monkeypatch.context() as patch:
        patch.setattr(workspace, "_free_root", after_choice)
        out = workspace.undo(p, RID, apply=True)
    assert not out["applied"] and "refused" in out and not list(folder.iterdir())
    assert not (p.runs / RID / "undone.json").exists()
    _unchanged(repo, index_only)


@both
def test_a_copy_arriving_at_publication_survives_and_only_that_file_stays(env, monkeypatch, index_only):
    repo, p = env
    trash = _prepare(repo, p, index_only, other=True)
    dst = trash / NAME

    def arrive_before(publish):
        def publish_copy(old, new, *args, **kwargs):
            if Path(new) == dst:
                dst.write_bytes(b"earlier backup")
            return publish(old, new, *args, **kwargs)
        return publish_copy

    monkeypatch.setattr(os, "rename", arrive_before(os.rename))
    monkeypatch.setattr(os, "replace", arrive_before(os.replace))
    monkeypatch.setattr(workspace, "rename_new", arrive_before(workspace.rename_new))
    out = workspace.undo(p, RID, apply=True)
    assert dst.read_bytes() == b"earlier backup" and list(dst.parent.iterdir()) == [dst]
    _unchanged(repo, index_only)
    assert out["applied"] and out["not_restored"] == [NAME] and out["backed_up"] == ["mine.py"]
    assert out["moved_to"] == str(trash) and NAME in out["warning"].partition("NOT put back")[2]
    if index_only:
        assert f"Kept in the git index: {NAME}" in out["warning"]
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"
    assert (trash / "mine.py").read_bytes() == b"another edit"
    assert json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))["not_restored"] == [NAME]


@windows
@both
@pytest.mark.parametrize("fail", [False, True], ids=["success", "interrupted"])
def test_parent_folders_stay_in_place_during_the_write_and_are_released(env, monkeypatch, index_only, fail):
    repo, p = env
    trash = _prepare(repo, p, index_only)
    dst = trash / NAME
    parents = [dst.parent, trash, trash.parent, trash.parent.parent]
    if not index_only:
        parents.append((repo / NAME).parent)
    held = []
    write_bytes, copy2 = Path.write_bytes, shutil.copy2

    def check(tmp):
        for parent in parents:
            alternate = parent.with_name("alternate")
            try:
                parent.rename(alternate)
            except PermissionError:
                held.append(parent)
            else:
                alternate.rename(parent)
        if fail:
            write_bytes(tmp, b"partial")
            raise OSError("copy interrupted")

    def write(path, data):
        if data == STAGED:
            check(path)
        return write_bytes(path, data)

    def copy(src, tmp, **kwargs):
        assert kwargs["follow_symlinks"] is False
        check(Path(tmp))
        return copy2(src, tmp, **kwargs)

    monkeypatch.setattr(Path, "write_bytes", write)
    monkeypatch.setattr(shutil, "copy2", copy)
    out = workspace.undo(p, RID, apply=True)
    if fail:
        _unchanged(repo, index_only)
        assert out["not_restored"] == [NAME] and "backed_up" not in out and out["moved_to"] is None
        assert not list(dst.parent.iterdir())
    else:
        assert out["backed_up"] == [NAME] and dst.read_bytes() == (STAGED if index_only else WORK)
        if index_only:
            assert NAME not in index(repo)
        else:
            assert (repo / NAME).read_bytes() == b"base"
    assert held == parents
    for parent in parents:
        parent.rename(parent.with_name(parent.name + "-released"))


@both
@pytest.mark.parametrize("long", [False, True], ids=["short", "long"])
def test_existing_temp_name_and_each_repeated_copy_survive(env, index_only, long):
    repo, p = env
    rel = NAME
    if long:
        padding = 239 - _units(repo) - len("//a.bin")
        if padding < 1:
            pytest.skip("temporary repository too deep for the short source path")
        rel = "x" * padding + "/a.bin"
    trash = _prepare(repo, p, index_only, rel)
    dst = _extended(trash / rel)
    assert (_units((trash / rel).parent) >= 260) == long
    dst.parent.mkdir(parents=True)
    older = dst.with_name(dst.name + ".ccx-tmp")
    older.write_bytes(b"existing file")
    for root in (trash, trash / "apply-2"):
        if root != trash:
            _edit(repo, rel, index_only)
        out = workspace.undo(p, RID, apply=True)
        assert older.read_bytes() == b"existing file"
        assert out["backed_up"] == [rel] and out["moved_to"] == str(root)
        assert _extended(root / rel).read_bytes() == dst.read_bytes() == (STAGED if index_only else WORK)
        if index_only:
            assert rel not in index(repo) and not (repo / rel).exists()
        else:
            assert (repo / rel).read_bytes() == b"base"


@both
@pytest.mark.parametrize("length", ["short", "equal"])
def test_backup_requires_the_expected_bytes(env, monkeypatch, index_only, length):
    repo, p = env
    dst = _prepare(repo, p, index_only) / NAME
    write = Path.write_bytes
    original = STAGED if index_only else WORK
    partial = b"?" * (len(original) - (length == "short"))

    def incomplete(path, data):
        if data == original:
            write(path, partial)
            return len(data)
        return write(path, data)

    def copy(src, tmp, **kwargs):
        incomplete(Path(tmp), Path(src).read_bytes())
        return tmp

    monkeypatch.setattr(Path, "write_bytes", incomplete)
    monkeypatch.setattr(shutil, "copy2", copy)
    out = workspace.undo(p, RID, apply=True)
    _unchanged(repo, index_only)
    assert out["not_restored"] == [NAME] and "backed_up" not in out
    assert not os.path.lexists(dst)


@windows
@both
def test_ready_copy_has_no_writers_at_publication(env, monkeypatch, index_only):
    repo, p = env
    dst = _prepare(repo, p, index_only) / NAME
    rename = os.rename
    checked = []

    def publish(src, target):
        if Path(target) == dst:
            with pytest.raises(PermissionError):
                with Path(src).open("r+b"):
                    pass
            checked.append(True)
        return rename(src, target)

    monkeypatch.setattr(os, "rename", publish)
    out = workspace.undo(p, RID, apply=True)
    assert checked == [True] and out["backed_up"] == [NAME]
    assert dst.read_bytes() == (STAGED if index_only else WORK)


def test_file_moved_after_preview_must_not_cost_its_staged_version(env):
    repo, p = env
    _prepare(repo, p, False, other=True)

    def move(plan):
        assert NAME in plan["restore"]
        (repo / NAME).rename(repo.parent / "saved-work")

    out = workspace._undo(p, RID, apply=True, check_plan=move)
    assert git(repo, "show", f":0:{NAME}").encode() == STAGED
    assert not (repo / NAME).exists() and (repo.parent / "saved-work").read_bytes() == WORK
    assert out["not_restored"] == [NAME] and out["backed_up"] == ["mine.py"]


@windows
@both
def test_copy_is_verified_through_the_open_file(env, monkeypatch, index_only):
    repo, p = env
    dst = _prepare(repo, p, index_only) / NAME
    opens = []
    original = Path.open

    def opened(file, mode="r", *args, **kwargs):
        if file.name == "copy" and mode.startswith("r") and file.parent.parent == dst.parent:
            opens.append(mode)
        return original(file, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    out = workspace.undo(p, RID, apply=True)
    assert out["backed_up"] == [NAME] and dst.read_bytes() == (STAGED if index_only else WORK)
    assert not opens, "the open recovery file should supply the bytes as well as its identity"


def test_a_partial_undo_only_reports_the_entries_actually_unstaged(env, monkeypatch):
    repo, p = env
    _prepare(repo, p, True)
    original = Path.write_bytes

    def full(path, data):
        if data == STAGED:
            raise OSError("missing space")
        return original(path, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    out = workspace.undo(p, RID, apply=True)
    _unchanged(repo, True)
    assert out["not_restored"] == [NAME] and "Kept in the git index" in out["warning"]
    assert "takes them out of the index" not in out["warning"]
    assert "then takes the entry out of the index" not in out["warning"]


def test_a_tracked_deletion_reappearing_during_another_copy_is_not_overwritten(env, monkeypatch):
    repo, p = env
    missing = repo / "helpers.py"

    def work():
        missing.rename(repo.parent / "original")
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)
    copy = workspace._copy_aside

    def during_backup(src, target):
        copy(src, target)
        missing.write_bytes(b"returned")

    monkeypatch.setattr(workspace, "_copy_aside", during_backup)
    out = workspace.undo(p, RID, apply=True)
    assert missing.read_bytes() == b"returned"
    assert out["not_restored"] == ["helpers.py"] and out["backed_up"] == ["mine.py"]
    assert (repo / "mine.py").read_text() == "orig\n"


def test_reviewing_another_copy_cannot_lose_a_new_edit_to_the_first(env, monkeypatch):
    repo, p = env
    paths = [repo / "mine.py", repo / "helpers.py"]
    run(repo, p, RID, lambda: [s.write_bytes(WORK) for s in paths])
    checked = []
    edit = []
    verify = workspace._still_saved

    def during_check(src, dst):
        if checked:
            first = checked[0]
            try:
                first.write_bytes(b"replacement")
                edit.append("written")
            except PermissionError:
                edit.append("busy")
        checked.append(src)
        return verify(src, dst)

    monkeypatch.setattr(workspace, "_still_saved", during_check)
    out = workspace.undo(p, RID, apply=True)
    assert len(checked) == 2 and len(edit) == 1
    first, second = checked
    if edit[0] == "written":
        assert first.read_bytes() == b"replacement" and first.name in out["not_restored"]
    else:
        assert first.read_text() == "orig\n"
    assert second.read_text() == "orig\n"
    assert (repo / ".ccx" / "undo" / RID / first.name).read_bytes() == WORK
    first.rename(repo.parent / "after-apply")  # no handle remains held


@pytest.mark.parametrize("when", ["after-copy", "after-checkout"])
def test_a_newer_index_entry_survives_the_old_backup(env, monkeypatch, when):
    repo, p = env
    trash = _prepare(repo, p, True, other=True)
    staged = []

    def change_index():
        path = repo / NAME
        path.write_bytes(b"updated")
        git(repo, "add", "--", NAME)
        path.rename(repo.parent / "aside")
        staged.append(True)

    save = workspace._save_index_entry
    act = workspace._git_said

    def after_copy(*args):
        ok = save(*args)
        if when == "after-copy":
            change_index()
        return ok

    def after_checkout(*args):
        result = act(*args)
        if when == "after-checkout" and "checkout" in args:
            change_index()
        return result

    monkeypatch.setattr(workspace, "_save_index_entry", after_copy)
    monkeypatch.setattr(workspace, "_git_said", after_checkout)
    out = workspace.undo(p, RID, apply=True)
    assert staged == [True] and (trash / NAME).read_bytes() == STAGED
    assert NAME in index(repo) and git(repo, "show", f":0:{NAME}") == "updated"
    assert out["not_restored"] == [NAME] and "Kept in the git index" in out["warning"]
    assert (repo / "mine.py").read_text() == "orig\n"


def test_an_index_backup_edited_during_the_other_checks_leaves_the_index_intact(env, monkeypatch):
    repo, p = env
    trash = _prepare(repo, p, True, other=True)
    verify = workspace._still_saved
    edit = []

    def edit_recovery_copy(src, dst):
        try:
            (trash / NAME).write_bytes(b"changed")
            edit.append("changed")
        except PermissionError:
            edit.append("busy")
        return verify(src, dst)

    monkeypatch.setattr(workspace, "_still_saved", edit_recovery_copy)
    out = workspace.undo(p, RID, apply=True)
    assert len(edit) == 1 and (repo / "mine.py").read_text() == "orig\n"
    if edit == ["changed"]:
        _unchanged(repo, True)
        assert out["not_restored"] == [NAME]
    else:
        assert (trash / NAME).read_bytes() == STAGED
        assert NAME not in index(repo)


def test_a_staged_file_lost_during_checkout_stays_in_the_index(env, monkeypatch):
    repo, p = env
    path = repo / "staged.txt"

    def work():
        path.write_bytes(STAGED)
        git(repo, "add", "--", path.name)
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)
    act = workspace._git_said

    def during_checkout(*args):
        result = act(*args)
        if "checkout" in args:
            path.rename(repo.parent / "moved-out")
        return result

    monkeypatch.setattr(workspace, "_git_said", during_checkout)
    out = workspace.undo(p, RID, apply=True)
    assert (repo.parent / "moved-out").read_bytes() == STAGED
    assert path.name in index(repo) and git(repo, "show", f":0:{path.name}").encode() == STAGED
    assert out["not_restored"] == [path.name] and not out["move_aside"]


def test_missing_tracked_file_with_distinct_staged_data_is_preserved(env):
    repo, p = env

    def work():
        _edit(repo, "helpers.py", True)
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)
    out = workspace.undo(p, RID, apply=True)
    assert "helpers.py" in out["not_restored"]
    assert not (repo / "helpers.py").exists()
    assert git(repo, "show", ":0:helpers.py").encode() == STAGED
    assert (repo / "mine.py").read_text() == "orig\n"


@pytest.mark.parametrize("staged_too", [False, True], ids=["unstaged", "staged-and-unstaged"])
def test_a_deleted_file_with_unstaged_edits_at_the_start_comes_back(env, staged_too):
    repo, p = env
    path = repo / "mine.py"
    if staged_too:
        path.write_bytes(STAGED)
        git(repo, "add", "--", path.name)
    path.write_bytes(WORK)
    before = git(repo, "ls-files", "-s"), git(repo, "status", "--porcelain", "-uno")

    def work():
        path.unlink()
        (repo / "helpers.py").write_bytes(b"from the run")

    run(repo, p, RID, work)
    assert sorted(workspace.undo(p, RID)["restore"]) == ["helpers.py", "mine.py"]
    out = workspace.undo(p, RID, apply=True)
    assert out["applied"] and "not_restored" not in out and "NOT put back" not in out["warning"]
    assert path.read_bytes() == WORK and (repo / "helpers.py").read_text(encoding="utf-8") == "orig\n"
    assert (git(repo, "ls-files", "-s"), git(repo, "status", "--porcelain", "-uno")) == before
    assert "not_restored" not in json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))


def test_unstaged_edits_come_back_in_a_repository_with_no_commit(tmp_path):
    repo, p = tmp_path / "repo", Paths(hub=tmp_path / "hub")
    repo.mkdir()
    git(repo, "init", "-q")
    path = repo / "mine.py"
    path.write_bytes(STAGED)
    git(repo, "add", "--", path.name)
    path.write_bytes(WORK)
    before = git(repo, "ls-files", "-s")
    snap = run(repo, p, RID, path.unlink)
    assert snap["base"] == "HEAD" and snap["start_index"]
    out = workspace.undo(p, RID, apply=True)
    assert out["applied"] and "not_restored" not in out
    assert path.read_bytes() == WORK and git(repo, "ls-files", "-s") == before


def test_unstaged_edits_come_back_when_a_resumed_run_deleted_the_file(env):
    repo, p = env
    path = repo / "mine.py"
    path.write_bytes(WORK)
    before = git(repo, "ls-files", "-s")
    run(repo, p, FIRST, lambda: path.write_bytes(b"from the first run"))
    snap = run(repo, p, SECOND, path.unlink, prev=FIRST)
    assert snap["chain_from"] == FIRST
    out = workspace.undo(p, SECOND, apply=True)
    assert out["applied"] and "not_restored" not in out
    assert path.read_bytes() == WORK and git(repo, "ls-files", "-s") == before


def test_a_git_that_cannot_put_the_working_file_back_changes_nothing_and_undo_can_be_tried_again(env, monkeypatch):
    repo, p = env
    path, other = repo / "mine.py", repo / "helpers.py"
    path.write_bytes(WORK)

    def work():
        path.unlink()
        other.write_bytes(b"from the run")

    run(repo, p, RID, work)
    act = workspace._git_said
    with monkeypatch.context() as m:
        m.setattr(workspace, "_git_said",
                  lambda *a: (1, "git: 'restore' is not a git command") if "restore" in a else act(*a))
        with pytest.raises(RuntimeError, match="git restore failed"):
            workspace.undo(p, RID, apply=True)
    assert other.read_bytes() == b"from the run" and not path.exists()
    assert not (p.runs / RID / "undone.json").exists()
    assert workspace.undo(p, RID, apply=True)["applied"]
    assert path.read_bytes() == WORK and other.read_text(encoding="utf-8") == "orig\n"


def test_edits_staged_by_the_run_on_a_file_that_was_dirty_at_the_start_are_kept(env):
    repo, p = env
    path = repo / "mine.py"
    path.write_bytes(WORK)

    def work():
        path.write_bytes(STAGED)
        git(repo, "add", "--", path.name)
        path.unlink()

    run(repo, p, RID, work)
    out = workspace.undo(p, RID, apply=True)
    assert out["not_restored"] == [path.name] and "staged edits have no working copy" in out["warning"]
    assert git(repo, "show", f":0:{path.name}").encode() == STAGED


def test_an_in_place_change_to_a_staged_file_during_checkout_preserves_both_versions(env, monkeypatch):
    repo, p = env
    path = repo / "staged.txt"

    def work():
        path.write_bytes(STAGED)
        git(repo, "add", "--", path.name)
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)
    act = workspace._git_said

    def during_checkout(*args):
        result = act(*args)
        if "checkout" in args:
            old = path.stat()
            path.write_bytes(b"x" * len(STAGED))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        return result

    monkeypatch.setattr(workspace, "_git_said", during_checkout)
    out = workspace.undo(p, RID, apply=True)
    assert path.read_bytes() == b"x" * len(STAGED)
    assert git(repo, "show", f":0:{path.name}").encode() == STAGED
    assert out["not_restored"] == [path.name] and not out["move_aside"]


def test_unstaging_a_separate_file_during_checkout_keeps_the_file(env, monkeypatch):
    repo, p = env
    path = repo / "separate.txt"

    def work():
        path.write_bytes(STAGED)
        git(repo, "add", "--", path.name)
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)
    act = workspace._git_said

    def after_checkout(*args):
        result = act(*args)
        if "checkout" in args:
            git(repo, "restore", "--staged", "--", path.name)
        return result

    monkeypatch.setattr(workspace, "_git_said", after_checkout)
    out = workspace.undo(p, RID, apply=True)
    assert path.name not in index(repo)
    assert path.read_bytes() == STAGED and (repo / "mine.py").read_text() == "orig\n"
    assert out["not_restored"] == [path.name] and not out["move_aside"]
    assert "Kept in the git index" not in out["warning"]


@pytest.mark.parametrize("when", ["first-index-read", "during-backup", "final-file-check"])
@pytest.mark.parametrize("base,added", [("d/a", "d"), ("d", "d/a")])
def test_a_new_parent_or_child_index_entry_is_left_alone(env, monkeypatch, base, added, when):
    repo, p = env
    (repo / base).parent.mkdir(exist_ok=True)
    commit(repo, base, "base")

    def work():
        git(repo, "rm", "-q", "--", base)
        (repo / "mine.py").write_bytes(WORK)

    run(repo, p, RID, work)

    def stage_only():
        (repo / added).parent.mkdir(exist_ok=True)
        _edit(repo, added, True)
        if added == "d/a":
            (repo / "d").rmdir()

    if when == "first-index-read":
        read = workspace._undo_index

        def before_read(*args):
            monkeypatch.setattr(workspace, "_undo_index", read)
            stage_only()
            return read(*args)

        monkeypatch.setattr(workspace, "_undo_index", before_read)
    elif when == "final-file-check":
        inspect = workspace._kinds
        copy = workspace._copy_aside

        def check(repo, names):
            result = inspect(repo, names)
            if base in names:
                monkeypatch.setattr(workspace, "_kinds", inspect)
                stage_only()
            return result

        def after_copy(src, target):
            copy(src, target)
            monkeypatch.setattr(workspace, "_kinds", check)

        monkeypatch.setattr(workspace, "_copy_aside", after_copy)
    else:
        copy = workspace._copy_aside

        def during_backup(src, target):
            copy(src, target)
            stage_only()

        monkeypatch.setattr(workspace, "_copy_aside", during_backup)
    out = workspace.undo(p, RID, apply=True)
    assert added in index(repo)
    assert out["not_restored"] == [base]
    assert git(repo, "show", f":0:{added}").encode() == STAGED
    assert not (repo / "d").exists() and (repo / "mine.py").read_text() == "orig\n"


def test_an_entry_already_unstaged_is_not_reported_as_kept(env, monkeypatch):
    repo, p = env
    trash = _prepare(repo, p, True)
    save = workspace._save_index_entry

    def unstage(*args):
        ok = save(*args)
        git(repo, "restore", "--staged", "--", NAME)
        return ok

    monkeypatch.setattr(workspace, "_save_index_entry", unstage)
    out = workspace.undo(p, RID, apply=True)
    assert NAME not in index(repo) and (trash / NAME).read_bytes() == STAGED
    assert "Kept in the git index" not in out["warning"]
    assert NAME in out["warning"]
    assert "staged version changed or could not be read" in out["warning"]
    assert "working file or backup changed" not in out["warning"]


@pytest.mark.parametrize("change", ["unreadable", "replaced"])
def test_index_issue_with_intact_backup_reports_only_the_index(env, monkeypatch, change):
    repo, p = env
    trash = _prepare(repo, p, True)
    save = workspace._save_index_entry

    def unreadable(*args):
        raise OSError("simulated index read error")

    def after_save(*args):
        ok = save(*args)
        if change == "unreadable":
            monkeypatch.setattr(workspace, "_index_bytes", unreadable)
        else:
            path = repo / NAME
            path.write_bytes(b"later")
            git(repo, "add", "--", NAME)
            path.unlink()
        return ok

    monkeypatch.setattr(workspace, "_save_index_entry", after_save)
    out = workspace.undo(p, RID, apply=True)
    assert (trash / NAME).read_bytes() == STAGED
    assert git(repo, "show", f":0:{NAME}").encode() == (STAGED if change == "unreadable" else b"later")
    assert out["not_restored"] == [NAME]
    assert "staged version changed or could not be read" in out["warning"]
    assert "working file or backup changed" not in out["warning"]
