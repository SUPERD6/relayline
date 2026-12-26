"""#1467: the recovery name can exceed MAX_PATH even when Git sees a short source path."""
import os
from pathlib import Path

import pytest

from ccx import workspace
from test_undo_blocked_parent_895 import _link_folder
from test_undo_chain_gap_890 import env, run  # noqa: F401 (env is a fixture)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows recovery paths")
RID = "20261220-004700-abcd"
DATA = b"\x00new\r\n\xff"


def _extended(path):
    if os.name != "nt":
        return Path(path)
    # Inspect the actual bytes even on Windows installations with the default path limit.
    name = str(path)
    return Path("\\\\?\\UNC\\" + name[2:] if name.startswith("\\\\") else "\\\\?\\" + name)


def _units(path):
    return len(str(path).encode("utf-16-le", "surrogatepass")) // 2


def _preview(repo, p, length=239, nested=False, *, tracked=False):
    repo = workspace.canonical(repo)
    suffix = "/file.bin" if nested else ".bin"
    padding = length - _units(repo) - 1 - _units(suffix)
    if padding < 1:
        pytest.skip("temporary repository too deep for the short source path")
    rel = "x" * padding + suffix
    src = repo / rel
    trash = repo / ".ccx" / "undo" / RID
    assert _units(src) == length and _units(trash / rel) == length + 31
    src.parent.mkdir(exist_ok=True)

    def work():
        if tracked:
            (repo / "mine.py").write_bytes(b"changed\n")
        src.write_bytes(DATA)

    snap = run(repo, p, RID, work)
    assert snap["after"]["untracked"] == [rel]
    preview = workspace.undo(p, RID)
    assert preview["move_aside"] == [rel] and not preview["applied"]
    assert src.read_bytes() == DATA
    return src, rel, trash


@pytest.mark.parametrize("length,nested", [(210, False), (239, False), (239, True)],
                         ids=["short", "long-file", "long-parent"])
def test_new_file_reaches_the_previewed_recovery_path(env, length, nested):
    repo, p = env
    src, rel, trash = _preview(repo, p, length, nested)
    out = workspace.undo(p, RID, apply=True)
    assert out["applied"] and out["move_aside"] == [rel]
    assert out["moved_to"] == str(trash)
    assert not src.exists() and _extended(trash / rel).read_bytes() == DATA


@pytest.mark.parametrize("obstacle", ["copy", "junction"])
@pytest.mark.parametrize("late", [False, True], ids=["at-choice", "after-choice"])
def test_long_recovery_path_never_overwrites_or_follows_a_link(env, monkeypatch, obstacle, late):
    repo, p = env
    src, rel, trash = _preview(repo, p, nested=True)
    dst = _extended(trash / rel)
    outside = repo.parent / "outside"
    outside.mkdir()

    def insert():
        trash.mkdir(parents=True)
        if obstacle == "copy":
            dst.parent.mkdir()
            dst.write_bytes(b"earlier")
        else:
            link = repo.parent / "link"
            _link_folder(link, outside)
            link.rename(dst.parent)  # mklink itself may not accept the long name

    if late:
        choose = workspace._free_root

        def insert_after_choice(root, rels):
            chosen = choose(root, rels)
            insert()
            return chosen

        monkeypatch.setattr(workspace, "_free_root", insert_after_choice)
    else:
        insert()
    out = workspace.undo(p, RID, apply=True)
    if late:
        assert src.read_bytes() == DATA
        if obstacle == "copy":
            assert out["not_moved"] == [rel]
        else:
            assert not out["applied"] and "refused" in out
    else:
        assert out["applied"] and out["moved_to"] == str(trash / "apply-2")
        assert not src.exists() and _extended(trash / "apply-2" / rel).read_bytes() == DATA
    if obstacle == "copy":
        assert dst.read_bytes() == b"earlier"
    else:
        assert not list(outside.iterdir())


@pytest.mark.parametrize("obstacle", ["file", "junction"])
def test_recheck_recovery_parent_after_restoring_a_tracked_file(env, monkeypatch, obstacle):
    repo, p = env
    src, rel, trash = _preview(repo, p, nested=True, tracked=True)
    existing = _extended((trash / rel).parent)
    other = repo.parent / "other"
    other.mkdir()
    git, was = workspace._git_said, (repo / "mine.py").read_text(encoding="utf-8")

    def restore(*args):
        rc, msg = git(*args)
        if "checkout" in args and rc == 0:
            if obstacle == "file":
                existing.write_bytes(b"keep this file")
            else:
                link = repo.parent / "recovery-link"
                _link_folder(link, other)
                link.rename(existing)
        return rc, msg

    monkeypatch.setattr(workspace, "_git_said", restore)
    out = workspace.undo(p, RID, apply=True)
    assert out["applied"] is False and out["not_moved"] == [rel] and rel in out["refused"]
    assert (repo / "mine.py").read_text(encoding="utf-8") == was
    assert src.read_bytes() == DATA
    if obstacle == "file":
        assert existing.read_bytes() == b"keep this file"
    else:
        assert not list(other.iterdir())


def test_late_copy_at_move_preserves_both_files(env, monkeypatch):
    repo, p = env
    src, rel, trash = _preview(repo, p)
    dst = _extended(trash / rel)
    rename = os.rename

    def keep_copy(old, new, *args, **kwargs):
        if Path(new) == dst:
            dst.write_bytes(b"copy")
        return rename(old, new, *args, **kwargs)

    monkeypatch.setattr(workspace.os, "rename", keep_copy)
    out = workspace.undo(p, RID, apply=True)
    assert out["not_moved"] == [rel] and out["applied"] is False
    assert dst.read_bytes() == b"copy" and src.read_bytes() == DATA


def test_windows_keeps_both_parent_chains_in_place_until_the_move_finishes(env, monkeypatch):
    repo, p = env
    src, rel, trash = _preview(repo, p, nested=True)
    dst = _extended(trash / rel)
    rename = os.rename
    held = []

    def check_parents(old, new, *args, **kwargs):
        if Path(new) == dst:
            for parent in (src.parent, trash.parent, dst.parent):
                alternate = parent.with_name("elsewhere")
                try:
                    rename(parent, alternate)
                except PermissionError:
                    held.append(parent)
                else:
                    rename(alternate, parent)
        return rename(old, new, *args, **kwargs)

    monkeypatch.setattr(workspace.os, "rename", check_parents)
    out = workspace.undo(p, RID, apply=True)
    assert held == [src.parent, trash.parent, dst.parent]
    assert out["move_aside"] == [rel] and dst.read_bytes() == DATA
    # Release all handles before the caller gets control back.
    src.parent.rename(src.parent.with_name("released"))
    dst.parent.rename(dst.parent.with_name("released"))
    trash.parent.rename(trash.parent.with_name("released"))


def test_report_a_missing_source_folder_after_tracked_restore(env, monkeypatch):
    repo, p = env
    src, rel, trash = _preview(repo, p, nested=True, tracked=True)
    moved = repo.parent / "saved"
    git, was = workspace._git_said, (repo / "mine.py").read_text(encoding="utf-8")

    def restore(*args):
        rc, msg = git(*args)
        if "checkout" in args and rc == 0:
            src.parent.rename(moved)
        return rc, msg

    monkeypatch.setattr(workspace, "_git_said", restore)
    out = workspace.undo(p, RID, apply=True)
    assert out["applied"] is False and out["not_moved"] == [rel]
    assert "FileNotFoundError" in out["refused"] and rel in out["refused"]
    assert (repo / "mine.py").read_text(encoding="utf-8") == was
    assert (moved / src.name).read_bytes() == DATA and not _extended(trash / rel).exists()


@pytest.mark.parametrize("code", [32, 5], ids=["in-use", "access-denied"])
def test_move_warning_keeps_the_windows_error_and_releases_handles(env, monkeypatch, code):
    import ctypes

    repo, p = env
    src, rel, trash = _preview(repo, p, nested=True)
    dst = _extended(trash / rel)
    rename = os.rename

    def cannot_move(old, new, *args, **kwargs):
        if Path(new) == dst:
            raise ctypes.WinError(code)
        return rename(old, new, *args, **kwargs)

    monkeypatch.setattr(workspace.os, "rename", cannot_move)
    out = workspace.undo(p, RID, apply=True)
    assert out["not_moved"] == [rel] and out["applied"] is False
    assert src.read_bytes() == DATA and not dst.exists()
    src.parent.rename(src.parent.with_name("released"))
    dst.parent.rename(dst.parent.with_name("released"))
    assert f"{rel}: PermissionError [WinError {code}]" in out["refused"]
