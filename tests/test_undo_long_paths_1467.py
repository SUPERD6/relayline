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
    # Inspect the actual bytes even on Windows installations with the default path limit.
    name = str(path)
    return Path("\\\\?\\UNC\\" + name[2:] if name.startswith("\\\\") else "\\\\?\\" + name)


def _preview(repo, p, length=239, nested=False):
    repo = workspace.canonical(repo)
    suffix = "/file.bin" if nested else ".bin"
    padding = length - len(str(repo)) - 1 - len(suffix)
    if padding < 1:
        pytest.skip("temporary repository too deep for the short source path")
    rel = "x" * padding + suffix
    src = repo / rel
    trash = repo / ".ccx" / "undo" / RID
    assert len(str(src)) == length and len(str(trash / rel)) == length + 31
    src.parent.mkdir(exist_ok=True)
    snap = run(repo, p, RID, lambda: src.write_bytes(DATA))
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
