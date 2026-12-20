"""#1471: Windows recovery copies, using only regular files in disposable repositories."""
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import workspace
from test_undo_chain_gap_890 import env, run  # noqa: F401 (env is a fixture)
from test_undo_long_paths_1467 import RID, _extended, _units
from test_undo_staged_896 import commit, git, index

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows recovery copies")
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
    out = workspace.undo(p, RID, apply=True)
    assert dst.read_bytes() == b"earlier backup" and list(dst.parent.iterdir()) == [dst]
    _unchanged(repo, index_only)
    assert out["applied"] and out["not_restored"] == [NAME] and out["backed_up"] == ["mine.py"]
    assert out["moved_to"] == str(trash) and NAME in out["warning"]
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"
    assert (trash / "mine.py").read_bytes() == b"another edit"
    assert json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))["not_restored"] == [NAME]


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
