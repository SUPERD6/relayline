"""#1007: the names git lists with -z are read as bytes, so a CR or CR LF inside a name is not turned into LF.

The first group feeds made-up `-z` bytes through a fake `subprocess.run` and runs on every system. The second group
uses a real git and real files, only where such a name can exist (Linux; Windows refuses CR, macOS is not run in the
PR's CI and treats special names differently)."""
import json
import subprocess
import sys

import pytest

from ccx import review, workspace
from ccx.config import Paths
from ccx.workspace import _git_z, undo, undo_snapshot, z_names

LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="a file name with CR: Windows refuses it, macOS is left out on purpose")

CR_NAMES = ["a\rb.txt", "c\r\nd.txt", "tail\r", "plain.txt", "café\r.txt"]
RAW = b"\0".join(n.encode("utf-8") for n in CR_NAMES) + b"\0"


def _fake_run(monkeypatch, stdout=RAW, rc=0):
    """Every `-z` git call gets the names of `stdout` as bytes (what a real one returns without text mode); any other git call is
    answered with an empty text result. Returns the list of calls."""
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        if "-z" in argv:
            if kw.get("text") or kw.get("universal_newlines") or kw.get("encoding"):
                # what a text-mode read does to the bytes: CR LF and lone CR become LF
                return subprocess.CompletedProcess(argv, rc, stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                                                   .replace("\r", "\n"), b"")
            meta = b":100644 100644 " + b"1" * 40 + b" " + b"2" * 40 + b" M\0"          # `diff --raw`: before each name
            said = b"".join(meta + n + b"\0" for n in stdout.split(b"\0") if n) if "--raw" in argv else stdout
            return subprocess.CompletedProcess(argv, rc, said, b"")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_z_names_keeps_cr_and_splits_only_on_nul():
    assert z_names(RAW) == CR_NAMES
    assert z_names(b"") == []
    assert z_names(b"\0\0a\0") == ["a"]


def test_z_names_decodes_a_name_that_is_not_utf8_with_a_replacement_character():
    assert z_names(b"\xff.txt\0ok\0") == ["�.txt", "ok"]


def test_git_z_returns_the_names_with_their_cr(monkeypatch, tmp_path):
    _fake_run(monkeypatch)
    rc, names = _git_z(tmp_path, "diff", "--name-only", "HEAD")
    assert rc == 0 and names == CR_NAMES


def test_review_changes_lists_tracked_and_new_names_with_their_cr(monkeypatch, tmp_path):
    _fake_run(monkeypatch)
    snap = {"repo": str(tmp_path), "base": "abc", "untracked": []}
    names, _diff = review.changes(tmp_path, snap)
    # the same names answer `diff --raw` and `ls-files --others`: each name shows up once from each
    assert names == CR_NAMES + CR_NAMES


def test_review_changes_does_not_count_a_name_with_cr_that_was_there_before(monkeypatch, tmp_path):
    """The snapshot (`_untracked_record`, bytes) wrote the real name; the fresh listing must read the same one."""
    _fake_run(monkeypatch, stdout=b"a\rb.txt\0new.txt\0")
    snap = {"repo": str(tmp_path), "base": "abc", "untracked": ["a\rb.txt"]}
    names, _diff = review.changes(tmp_path, snap)
    assert names == ["a\rb.txt", "new.txt", "new.txt"]       # once from `diff`; `ls-files` drops the old one


def test_review_changes_still_gives_no_names_when_git_fails(monkeypatch, tmp_path):
    _fake_run(monkeypatch, rc=1)
    assert review.changes(tmp_path, {"repo": str(tmp_path), "base": "abc", "untracked": []})[0] == []


# --- real git, real files --------------------------------------------------------------------------------------
def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _repo(tmp_path, tracked):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "gc.auto", "0")
    _git(repo, "config", "maintenance.auto", "false")
    for n in tracked:
        (repo / n).write_text("one\n", encoding="utf-8", newline="")
    (repo / "keep.txt").write_text("keep\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


@LINUX_ONLY
def test_real_git_names_with_cr_are_read_back_as_on_disk(tmp_path):
    repo = _repo(tmp_path, ["t\rracked.txt", "t\r\nwo.txt"])
    (repo / "t\rracked.txt").write_text("two\n", encoding="utf-8")
    (repo / "t\r\nwo.txt").write_text("two\n", encoding="utf-8")
    (repo / "u\rntracked.txt").write_text("x\n", encoding="utf-8")
    rc, changed = _git_z(repo, "diff", "--name-only", "HEAD")
    assert rc == 0 and sorted(changed) == ["t\r\nwo.txt", "t\rracked.txt"]
    rc, others = _git_z(repo, "ls-files", "--others", "--exclude-standard")
    assert rc == 0 and others == ["u\rntracked.txt"]


@LINUX_ONLY
def test_real_review_changes_and_undo_agree_with_the_snapshot_on_names_with_cr(tmp_path):
    repo = _repo(tmp_path, ["t\rracked.txt"])
    (repo / "was\rthere.txt").write_text("before the run\n", encoding="utf-8")
    p = Paths(hub=tmp_path / "hub")
    snap = undo_snapshot(repo)
    d = p.runs / "r1"
    d.mkdir(parents=True)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    (repo / "t\rracked.txt").write_text("changed by the run\n", encoding="utf-8")
    (repo / "new\rfile.txt").write_text("made by the run\n", encoding="utf-8")
    names, _diff = review.changes(repo, snap)
    assert sorted(names) == ["new\rfile.txt", "t\rracked.txt"]          # not "was\rthere.txt", not LF-for-CR names
    moved = undo(p, "r1", apply=False)
    assert moved["move_aside"] == ["new\rfile.txt"]
    assert workspace._known(snap["untracked"]) == {"was\rthere.txt"}
