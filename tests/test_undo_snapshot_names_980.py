"""#980, #979: the names of the files that were untracked before a run, as undo_snapshot records them.

They must be the names on disk (a leading space kept, U+2028 / U+0085 inside a name kept, whatever core.quotepath is),
and every reader that compares them with a fresh listing must use one measure, so a file that was there before the run
is never counted as the run's own. Real git in a temp folder, a temp hub; no CLI is started."""
import json
import subprocess
import sys
import unicodedata

import pytest

from ccx import review, workspace
from ccx.config import Paths
from ccx.workspace import _unquote, diffstat, mark_run_end, undo, undo_snapshot, unchanged

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="Windows file names cannot hold these characters")
LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="needs a file name that is not UTF-8: Windows and macOS refuse to make one")


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _repo(tmp_path, quotepath="true"):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "core.quotepath", quotepath)
    _git(repo, "config", "gc.auto", "0")
    _git(repo, "config", "maintenance.auto", "false")
    (repo / "keep.txt").write_text("keep\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


def _start(tmp_path, repo, rid="r1"):
    """Snapshot the tree as it is and put it where `ccx undo` reads it, like a write run's start."""
    p = Paths(hub=tmp_path / "hub")
    snap = undo_snapshot(repo)
    d = p.runs / rid
    d.mkdir(parents=True)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    return p, snap


def _nfc(name):
    """macOS stores names decomposed and git lists them composed (core.precomposeunicode): compare in one form."""
    return unicodedata.normalize("NFC", name)


def _real(snap):
    return sorted(_nfc(_unquote(n)) for n in snap["untracked"])


# --- the two problems of #980 ---------------------------------------------------------------------------------

def test_a_leading_space_in_the_first_name_is_kept(tmp_path):
    repo = _repo(tmp_path)
    (repo / " notes.txt").write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    assert _real(snap) == [" notes.txt"]


def test_a_file_with_a_leading_space_is_not_moved_aside_by_undo_without_an_end_record(tmp_path):
    repo = _repo(tmp_path)
    (repo / " notes.txt").write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    out = undo(p, "r1", apply=False)
    assert out["move_aside"] == ["new.txt"]


def test_a_file_with_a_leading_space_is_not_moved_aside_by_undo_with_an_end_record(tmp_path):
    repo = _repo(tmp_path)
    (repo / " notes.txt").write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    mark_run_end(p.runs / "r1", repo)
    out = undo(p, "r1", apply=False)
    assert out["move_aside"] == ["new.txt"]


@pytest.mark.parametrize("quotepath", ["false", "true"])
@pytest.mark.parametrize("ch", ["\u2028", "\u0085"])
def test_a_name_with_a_line_separator_inside_is_one_name(tmp_path, quotepath, ch):
    repo = _repo(tmp_path, quotepath)
    name = f"a{ch}b.txt"
    try:
        (repo / name).write_text("was here\n", encoding="utf-8")
    except OSError as e:                                  # pragma: no cover - a file system that refuses the name
        pytest.skip(f"this file system cannot hold the name: {e}")
    p, snap = _start(tmp_path, repo)
    assert _real(snap) == [_nfc(name)]
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    assert undo(p, "r1", apply=False)["move_aside"] == ["new.txt"]


def test_the_run_start_list_does_not_depend_on_core_quotepath(tmp_path):
    names = ["é.txt", "中文.txt", " lead.txt", "plain.txt"]
    seen = []
    for i, qp in enumerate(("true", "false")):
        sub = tmp_path / f"t{i}"
        sub.mkdir()
        repo = _repo(sub, qp)
        for n in names:
            (repo / n).write_text("x\n", encoding="utf-8")
        seen.append(undo_snapshot(repo)["untracked"])
    assert seen[0] == seen[1]
    assert sorted(_nfc(_unquote(n)) for n in seen[0]) == sorted(_nfc(n) for n in names)


# --- #979: one measure for every reader -----------------------------------------------------------------------

@pytest.mark.parametrize("name", ["é.txt", "中文.txt"])
def test_review_does_not_count_a_non_ascii_file_that_was_there_before_as_new(tmp_path, name):
    repo = _repo(tmp_path)                               # git's default quotepath
    (repo / name).write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    names, diff = review.changes(repo, snap)
    assert names == ["new.txt"]
    assert "was here" not in diff
    assert undo(p, "r1", apply=False)["move_aside"] == ["new.txt"]       # undo: as before


@pytest.mark.parametrize("ch", ["\u2028", "\u0085"])
def test_review_keeps_a_changed_tracked_name_with_a_line_separator_in_one_piece(tmp_path, ch):
    repo = _repo(tmp_path, "false")                      # names are listed as they are, so a line end can cut one
    name = f"t{ch}x.txt"
    try:
        (repo / name).write_text("1\n", encoding="utf-8")
    except OSError as e:                                  # pragma: no cover - a file system that refuses the name
        pytest.skip(f"this file system cannot hold the name: {e}")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "t")
    p, snap = _start(tmp_path, repo)
    (repo / name).write_text("2\n", encoding="utf-8")
    assert review.changes(repo, snap)[0] == [name]


def test_review_does_not_count_a_leading_space_file_that_was_there_before_as_new(tmp_path):
    repo = _repo(tmp_path)
    (repo / " notes.txt").write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    assert review.changes(repo, snap)[0] == ["new.txt"]


def test_review_lists_a_changed_tracked_file_whose_name_starts_with_a_space(tmp_path):
    repo = _repo(tmp_path)
    (repo / " t.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", " t.txt")
    _git(repo, "commit", "-qm", "t")
    p, snap = _start(tmp_path, repo)
    (repo / " t.txt").write_text("2\n", encoding="utf-8")
    assert review.changes(repo, snap)[0] == [" t.txt"]


def test_unchanged_and_diffstat_agree_with_the_snapshot_for_hard_names(tmp_path):
    repo = _repo(tmp_path)
    for n in ("é.txt", " lead.txt", "中文.txt"):
        (repo / n).write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    assert unchanged(snap) is True
    assert diffstat(snap) == "no changes"
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    assert unchanged(snap) is False
    assert diffstat(snap) == "1 new untracked file"
    (repo / "new.txt").unlink()
    (repo / "é.txt").unlink()                           # one that was there is gone
    assert unchanged(snap) is False


# --- records written before this change keep working ----------------------------------------------------------

OLD_FORM = ['"\\303\\251.txt"', '"\\344\\270\\255\\346\\226\\207.txt"', "plain.txt"]


def _old_record(tmp_path, repo):
    p, snap = _start(tmp_path, repo)
    snap["untracked"] = list(OLD_FORM)                   # the C-quoted form the old snapshot wrote
    (p.runs / "r1" / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    return p, snap


def test_an_old_record_with_c_quoted_names_is_read_as_before(tmp_path):
    repo = _repo(tmp_path)
    for n in ("é.txt", "中文.txt", "plain.txt"):
        (repo / n).write_text("was here\n", encoding="utf-8")
    p, snap = _old_record(tmp_path, repo)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    assert undo(p, "r1", apply=False)["move_aside"] == ["new.txt"]
    assert unchanged(snap) is False
    assert diffstat(snap) == "1 new untracked file"
    assert review.changes(repo, snap)[0] == ["new.txt"]
    (repo / "new.txt").unlink()
    assert unchanged(snap) is True
    assert diffstat(snap) == "no changes"


def test_an_old_record_that_cannot_be_read_is_still_refused(tmp_path):
    repo = _repo(tmp_path)
    p, snap = _start(tmp_path, repo)
    snap["untracked"] = ['"\\377.txt"']                   # what an old ccx wrote for a name that is not UTF-8
    (p.runs / "r1" / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    with pytest.raises(workspace.UndoRecordError):
        undo(p, "r1", apply=False)


# --- the form of a recorded name -------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "plain.txt", " lead.txt", "trail ", "é.txt", "中文.txt", "a\u2028b", "a\u0085b", "line\n", "tab\tend",
    'say"hi', "back\\slash", '"quoted"', '"', '""', 'a"', '"a', '\\"', "x\\303\\251y", "\\", "tail\\", "bell\a", "\x7f",
])
def test_a_recorded_name_reads_back_as_the_real_name(name):
    assert _unquote(workspace._record_name(name.encode("utf-8"))) == name


def test_a_name_that_is_not_utf8_is_recorded_the_way_that_stays_unreadable():
    """#982: it cannot be restored, so a record holding it is refused with a reason, as before this change."""
    got = workspace._record_name(b"\xff.txt")
    assert got == '"\\377.txt"'                           # exactly what git (and the old snapshot) wrote
    assert not workspace._readable(got)
    got = workspace._record_name(b"caf\xc3\xa9\xff\n")
    assert got == '"caf\\303\\251\\377\\n"'
    assert not workspace._readable(got)


def test_a_plain_name_is_recorded_as_it_is():
    assert workspace._record_name("é.txt".encode("utf-8")) == "é.txt"
    assert workspace._record_name(b" lead.txt") == " lead.txt"


@POSIX_ONLY
def test_names_with_quote_backslash_and_a_line_end_are_kept_on_disk_and_in_the_record(tmp_path):
    repo = _repo(tmp_path)
    names = ['say"hi.txt', "back\\slash.txt", "end\n", '"both".txt', '"whole"', "tab\there"]
    for n in names:
        (repo / n).write_text("was here\n", encoding="utf-8")
    p, snap = _start(tmp_path, repo)
    assert _real(snap) == sorted(names)
    (repo / "new.txt").write_text("made by the run\n", encoding="utf-8")
    assert undo(p, "r1", apply=False)["move_aside"] == ["new.txt"]
    assert review.changes(repo, snap)[0] == ["new.txt"]


@LINUX_ONLY
def test_a_file_name_that_is_not_utf8_still_makes_undo_refuse_with_a_reason(tmp_path):
    import os
    repo = _repo(tmp_path)
    open(os.path.join(os.fsencode(str(repo)), b"\xff.txt"), "wb").close()
    p, snap = _start(tmp_path, repo)
    with pytest.raises(workspace.UndoRecordError):
        undo(p, "r1", apply=False)
