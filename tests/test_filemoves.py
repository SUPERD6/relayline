"""Files that come into the project folder from a job's copy (ccx/filemoves.py), without any AI: what is there already is never
lost, whatever goes wrong half-way."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from ccx import filemoves, swap, untracked, workspace
from ccx.config import Paths

LINES = "".join(f"line {i}\n" for i in range(30))


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


class Copy:
    """A project, a copy of it, and the job that worked there."""

    def __init__(self, tmp, job, setup=None):
        self.p = Paths(tmp / "hub")
        self.p.runs.mkdir(parents=True)
        self.work = tmp / "work"
        self.work.mkdir()
        git(self.work, "init", "-q")
        git(self.work, "config", "core.autocrlf", "false")       # as here on every machine; Windows' git often has it on
        (self.work / "a.txt").write_text(LINES, encoding="utf-8", newline="")
        if setup:
            setup(self.work)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "start")
        (self.work / ".git/info").mkdir(exist_ok=True)
        (self.work / ".git/info/exclude").write_text(".ccx/\n", encoding="utf-8")
        self.copy = self.work / ".ccx/worktrees/r1"
        git(self.work, "worktree", "add", "-q", "--detach", str(self.copy))
        self.runs = []
        self.round(job)

    def round(self, job):
        rec = {"run_id": f"20261224-00000{len(self.runs)}-aaaa", "cwd": str(self.copy), "mode": "write", "state": "done"}
        d = self.p.runs / rec["run_id"]
        d.mkdir()
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        workspace.keep_snapshot(d, workspace.undo_snapshot(self.copy))
        job(self.copy)
        workspace.mark_run_end(d, self.copy)
        self.runs.append(rec)

    def take(self):
        return filemoves.take(self.p, self.runs)

    def move(self, into):
        return filemoves.move_taken(self.p, self.runs[-1], into)

    def files(self):
        return {f.relative_to(self.work).as_posix(): f.read_bytes() for f in sorted(self.work.rglob("*"))
                if f.is_file() and f.relative_to(self.work).parts[0] not in (".git", ".ccx")}


def test_a_later_round_never_goes_out_from_under_an_earlier_one(tmp_path):
    """It does not know of that round when the record of it cannot be read: then all of it stays, and it says why."""
    x = Copy(tmp_path, lambda c: (c / "b.txt").write_text("b"))
    x.take()
    x.round(lambda c: (c / "c.txt").write_text("c"))
    x.take()
    now, note = x.files(), filemoves.taken(x.p, x.runs[-1])
    with pytest.raises(filemoves.Cannot, match="would stay"):
        x.move(False)
    with pytest.raises(filemoves.Cannot, match=x.runs[0]["run_id"]):
        filemoves.also_changed(x.p, x.runs[-1], [])
    assert x.files() == now and filemoves.taken(x.p, x.runs[-1]) == note


def several(c):
    for i in range(6):
        (c / f"n{i}.txt").write_text(f"{i}\n", encoding="utf-8")
    (c / "a.txt").write_text(LINES.replace("line 3\n", "LINE 3\n"), encoding="utf-8", newline="")


def mine(x):
    """An edit of the person's that is saved nowhere else, in a file that the job changed too."""
    with (x.work / "a.txt").open("a", encoding="utf-8", newline="") as f:
        f.write("MINE\n")
    return x.files()


def breaks(at, exc, again=False):
    """`_place` that fails at the n-th file (again: and at each one after it)."""
    real, count = swap.place, []

    def place(src, target, was):
        count.append(1)
        if len(count) == at or again and len(count) > at:
            raise exc
        real(src, target, was)
    return mock.patch.object(swap, "place", place)


@pytest.mark.parametrize("exc", [OSError(28, "No space left on device"), KeyboardInterrupt()], ids=["full disk", "ctrl-c"])
def test_what_fails_half_way_is_put_back(tmp_path, exc):
    x = Copy(tmp_path, several)
    before = mine(x)
    with breaks(4, exc), pytest.raises(filemoves.Cannot if isinstance(exc, OSError) else KeyboardInterrupt):
        x.take()
    assert x.files() == before
    assert x.take() == 7
    text = x.files()["a.txt"].decode()
    assert "LINE 3\n" in text and "MINE\n" in text
    with breaks(1, exc), pytest.raises(filemoves.Cannot if isinstance(exc, OSError) else KeyboardInterrupt):
        x.move(False)
    assert len(x.files()) == 7
    assert (x.move(False), x.files()) == (7, before)


def test_line_ends_are_as_the_persons_git_makes_them(tmp_path):
    """With autocrlf git writes CRLF when it touches a file; what moves back is the file as it was, byte for byte."""
    x = Copy(tmp_path, several, lambda work: git(work, "config", "core.autocrlf", "true"))
    before = mine(x)
    assert x.take() == 7
    assert x.files()["a.txt"].replace(b"\r\n", b"\n") == before["a.txt"].replace(b"\r\n", b"\n").replace(b"line 3\n", b"LINE 3\n")
    assert b"\r\n" in x.files()["a.txt"]
    assert (x.move(False), x.files()) == (7, before)


def test_what_cannot_be_put_back_is_named(tmp_path):
    x = Copy(tmp_path, several)
    before = mine(x)
    with (breaks(4, OSError(28, "No space left on device")), mock.patch.object(swap, "remove", side_effect=OSError(13, "no")),
          pytest.raises(filemoves.Halfway, match="n0.txt")):
        x.take()
    assert filemoves.taken(x.p, x.runs[-1])["to"] is True
    assert (x.take(), x.move(False), x.files()) == (7, 7, before)


KILLED = """
import json, os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ccx import filemoves, swap
from ccx.config import Paths
real, count = swap.place, []
def place(src, target, was):
    count.append(1)
    if len(count) == 4:
        os.kill(os.getpid(), signal.SIGTERM)
        os._exit(9)
    real(src, target, was)
swap.place = place
filemoves.take(Paths(Path(sys.argv[2])), json.loads(sys.argv[3]))
"""


def test_a_kill_half_way_can_be_finished_or_undone(tmp_path):
    x = Copy(tmp_path, several)
    before = mine(x)
    subprocess.run([sys.executable, "-c", KILLED, str(Path(filemoves.__file__).parents[1]), str(x.p.hub), json.dumps(x.runs)], capture_output=True)
    assert 1 < len(x.files()) < 7
    assert (x.move(False), x.files()) == (7, before)
    assert (x.move(True), len(x.files())) == (7, 7)


def test_a_file_becomes_a_folder_and_back(tmp_path):
    def job(c):
        (c / "x").unlink()
        (c / "x").mkdir()
        (c / "x/__init__.py").write_text("1\n", encoding="utf-8")
        shutil.rmtree(c / "d")
        (c / "d").write_text("now a file\n", encoding="utf-8")

    def setup(w):
        (w / "x").write_text("f\n", encoding="utf-8")
        (w / "d").mkdir()
        (w / "d/a").write_text("a\n", encoding="utf-8")
    x = Copy(tmp_path, job, setup)
    before = x.files()
    x.take()
    assert set(x.files()) == {"a.txt", "d", "x/__init__.py"}
    x.move(False)
    assert x.files() == before
    (x.work / "d/mine").write_text("mine\n", encoding="utf-8")          # the folder is not the job's alone any more
    before = x.files()
    with pytest.raises(filemoves.Cannot, match="d"):
        x.move(True)
    assert x.files() == before


def test_rounds_of_two_ais_come_in_together(tmp_path):
    x = Copy(tmp_path, lambda c: (c / "b.txt").write_text("b\n", encoding="utf-8"))
    x.round(lambda c: (c / "c.txt").write_text("c\n", encoding="utf-8"))
    assert (x.take(), sorted(x.files())) == (2, ["a.txt", "b.txt", "c.txt"])
    x.round(lambda c: (c / "b.txt").write_text("b2\n", encoding="utf-8"))
    assert (x.take(), x.files()["b.txt"].split()) == (1, [b"b2"])


def test_the_copy_is_as_the_job_left_it(tmp_path):
    x = Copy(tmp_path, lambda c: ((c / "b.txt").write_text("b\n", encoding="utf-8"), (c / "a.txt").unlink()))
    before = x.files()
    (x.copy / "left-by-a-test.txt").write_text("x", encoding="utf-8")
    for name, text in (("b.txt", "edited"), ("b.txt", None), ("a.txt", "back")):
        old = (x.copy / name).read_text(encoding="utf-8") if (x.copy / name).exists() else None
        if text is None:
            (x.copy / name).unlink()
        else:
            (x.copy / name).write_text(text, encoding="utf-8")
        with pytest.raises(filemoves.Cannot, match=name):
            x.take()
        assert x.files() == before
        if old is None:
            (x.copy / name).unlink()
        else:
            (x.copy / name).write_text(old, encoding="utf-8")
    assert (x.take(), sorted(x.files())) == (2, ["b.txt"])            # what somebody left there since is not the job's


def test_line_ends_and_modes_stay(tmp_path):
    def setup(w):
        (w / ".gitattributes").write_text("*.txt text eol=crlf\n", encoding="utf-8", newline="")
        (w / "t.txt").write_bytes(b"one\r\ntwo\r\n")
        (w / "s.sh").write_bytes(b"1\n")

    def job(c):
        (c / "t.txt").write_bytes(b"one\r\nTWO\r\n")
        (c / "s.sh").write_bytes(b"2\n")
        (c / "s.sh").chmod(0o755)
    x = Copy(tmp_path, job, setup)
    (x.work / "s.sh").chmod(0o600)
    x.take()
    assert x.files()["t.txt"] == b"one\r\nTWO\r\n"
    if os.name != "nt":
        assert (x.work / "s.sh").stat().st_mode & 0o777 == 0o700
    x.move(False)
    assert x.files()["t.txt"] == b"one\r\ntwo\r\n"


@pytest.mark.skipif(os.name == "nt", reason="making a link needs rights there")
def test_nothing_is_written_through_a_link(tmp_path):
    x = Copy(tmp_path, lambda c: (c / "d/new.txt").write_text("n\n", encoding="utf-8"),
             lambda w: ((w / "d").mkdir(), (w / "d/f").write_text("1\n", encoding="utf-8")))
    (tmp_path / "outside").mkdir()
    shutil.rmtree(x.work / "d")
    (x.work / "d").symlink_to(tmp_path / "outside")
    with pytest.raises(filemoves.Cannot, match="d/new.txt"):
        x.take()
    assert not list((tmp_path / "outside").iterdir())


def saves(x, name, at, fails=False):
    """While the files come in, the person saves one of them just before the n-th is placed (fails: which then goes wrong)."""
    real, count = swap.place, []

    def place(src, target, was):
        count.append(1)
        if len(count) == at:
            (x.work / name).write_text("SAVED\n", encoding="utf-8")
            if fails:
                raise OSError(28, "No space left on device")
        real(src, target, was)
    return mock.patch.object(swap, "place", place)


def test_what_is_saved_meanwhile_stays(tmp_path):
    x = Copy(tmp_path, several)
    with saves(x, "n5.txt", 1), pytest.raises(filemoves.Cannot, match="n5.txt"):              # one that is still to come
        x.take()
    assert set(x.files()) == {"a.txt", "n5.txt"} and x.files()["n5.txt"].split() == [b"SAVED"]
    (x.work / "n5.txt").unlink()
    with saves(x, "a.txt", 4, fails=True), pytest.raises(filemoves.Halfway, match="a.txt"):   # one that was placed already
        x.take()
    assert x.files() == {"a.txt": (x.work / "a.txt").read_bytes()} and x.files()["a.txt"].split() == [b"SAVED"]


def test_a_kill_leaves_nothing_of_its_own(tmp_path):
    x = Copy(tmp_path, several)
    before = x.files()
    code = KILLED.replace("swap.place, []", "swap.put, []").replace("swap.place = place", "swap.put = place").replace("target, was)", "target)")
    subprocess.run([sys.executable, "-c", code, str(Path(filemoves.__file__).parents[1]), str(x.p.hub), json.dumps(x.runs)], capture_output=True)
    assert any(n.startswith(".ccx-") for n in x.files())
    x.move(False)
    assert x.files() == before


def test_the_earlier_round_was_cut_off(tmp_path):
    x = Copy(tmp_path, lambda c: (c / "b.txt").write_text("b\n", encoding="utf-8"))
    real = filemoves.atomic_json
    with (mock.patch.object(filemoves, "atomic_json", lambda f, s, **k: real(f, s, **k) if "to" in s else breaks_now()), pytest.raises(filemoves.Halfway)):
        x.take()
    x.round(lambda c: (c / "c.txt").write_text("c\n", encoding="utf-8"))
    assert (x.take(), sorted(x.files())) == (1, ["a.txt", "b.txt", "c.txt"])


def breaks_now():
    raise OSError(28, "No space left on device")


def test_a_repository_inside_is_named(tmp_path):
    def job(c):
        (c / "in").mkdir()
        git(c / "in", "init", "-q")
        git(c / "in", "commit", "-q", "--allow-empty", "-m", "x")
    x = Copy(tmp_path, job)
    with pytest.raises(filemoves.Cannot, match="a repository inside"):
        x.take()


def test_the_copies_are_gone(tmp_path):
    x = Copy(tmp_path, several)
    x.take()
    there = x.files()
    shutil.rmtree(x.p.runs / x.runs[0]["run_id"] / filemoves.WAS)
    with pytest.raises(filemoves.Cannot, match="is not there any more"):
        x.move(False)
    assert x.files() == there


def test_what_git_kept_is_gone(tmp_path):
    x = Copy(tmp_path, several)
    git(x.work, "gc", "-q", "--prune=now")
    with pytest.raises(filemoves.Cannot, match="still in its copy"):
        x.take()


def test_folders_go_with_their_last_file(tmp_path):
    def job(c):
        (c / "new/deep").mkdir(parents=True)
        (c / "new/deep/f").write_text("1\n", encoding="utf-8")
    x = Copy(tmp_path, job)
    x.take()
    x.move(False)
    assert not (x.work / "new").exists()


@pytest.mark.skipif(os.name == "nt", reason="making a link needs rights there")
def test_a_folder_becomes_a_link(tmp_path):
    def job(c):
        shutil.rmtree(c / "d")
        (c / "d").symlink_to("a.txt")
    x = Copy(tmp_path, job, lambda w: ((w / "d").mkdir(), (w / "d/f").write_text("1\n", encoding="utf-8")))
    before = x.files()
    x.take()
    assert os.readlink(x.work / "d") == "a.txt"
    x.move(False)
    assert x.files() == before


@pytest.mark.skipif(sys.platform != "linux", reason="other systems have no such names")
def test_a_name_that_is_no_text(tmp_path):
    x = Copy(tmp_path, lambda c: Path(os.fsdecode(bytes(c) + b"/\xff.txt")).write_text("n\n", encoding="utf-8"))
    with pytest.raises(filemoves.Cannot, match="cannot read the names"):          # said, not passed over as "nothing changed"
        x.take()
    assert len(x.files()) == 1


def test_what_an_older_ccx_left_out_is_forgotten_when_all_of_it_is_in(tmp_path):
    """Of two rounds it said so of the first."""
    x = Copy(tmp_path, lambda c: (c / "b.txt").write_text("b"))
    x.take()
    x.round(lambda c: (c / "c.txt").write_text("c"))
    x.take()
    f = x.p.runs / x.runs[0]["run_id"] / filemoves.TAKEN
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "left": ["b.txt"]}), encoding="utf-8")
    assert filemoves.partly(x.p, x.runs) == ["b.txt"]
    filemoves.move_taken(x.p, x.runs[-1], False, x.runs[:1])
    assert filemoves.partly(x.p, x.runs) == []
    x.take()
    assert filemoves.partly(x.p, x.runs) == [] and {"b.txt", "c.txt"} <= {*x.files()}


@pytest.mark.parametrize("came", [0, 3, 7])
def test_saved_as_it_was_cut_off(tmp_path, monkeypatch, came):
    """In comes all of it or nothing, wherever it was stopped; out it goes round what the person saved."""
    x = Copy(tmp_path, several)
    before, real = x.files(), swap.place

    def killed(top, moves):
        for name, was, _, _, new in moves[:came]:
            real(new, top / name, was)
        raise KeyboardInterrupt
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(filemoves, "swap", killed)
        x.take()
    (x.work / "a.txt").write_text(LINES.replace("line 20\n", "MINE\n"), encoding="utf-8", newline="")
    now, note = x.files(), filemoves.taken(x.p, x.runs[-1])
    for _ in "12":
        with pytest.raises(filemoves.Cannot, match="saved since it was cut off: a.txt"):
            x.take()
        assert x.files() == now and filemoves.taken(x.p, x.runs[-1]) == note
    x.move(False)
    assert x.files() == {**before, "a.txt": now["a.txt"]} and filemoves.taken(x.p, x.runs[-1])["left"] == ["a.txt"]
    assert x.take() == 7 and len(x.files()) == 7           # accepted anew, it goes round what the person saved
    assert x.files()["a.txt"].decode() == LINES.replace("line 20\n", "MINE\n").replace("line 3\n", "LINE 3\n")
    assert "left" not in filemoves.taken(x.p, x.runs[-1])


def test_edited_on_top_of_what_came_in(tmp_path, monkeypatch):
    """Undone, the person's file stays with the job's part in it; accepted anew it does not fit, until that file is out of the way."""
    x = Copy(tmp_path, several)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        real = swap.swap
        m.setattr(filemoves, "swap", lambda *a: (real(*a), (_ for _ in ()).throw(KeyboardInterrupt)))
        x.take()
    first = x.files()["a.txt"]
    (x.work / "a.txt").write_bytes(mine := first.replace(b"line 20\n", b"MINE\n"))
    x.move(False)
    now, was = x.files(), filemoves.taken(x.p, x.runs[-1])
    assert now["a.txt"] == mine
    with pytest.raises(filemoves.Cannot, match="a.txt"):
        x.take()
    assert x.files() == now and filemoves.taken(x.p, x.runs[-1]) == was
    (x.work / "a.txt").write_text(LINES, encoding="utf-8", newline="")
    assert x.take() == 7 and x.files()["a.txt"] == first


@pytest.mark.parametrize("known", [True, False], ids=["", "an older record"])
@pytest.mark.parametrize("same_size", [True, False])
@pytest.mark.parametrize("later", [0, 5_000_000_000])
def test_a_big_file_that_was_changed_after_the_job(tmp_path, monkeypatch, same_size, known, later):
    monkeypatch.setattr(untracked, "MARK_HASH_TOTAL", 10)
    x = Copy(tmp_path, lambda c: (c / "big.bin").write_bytes(b"1" * 20))
    note = x.p.runs / x.runs[0]["run_id"] / "undo.json"
    snap = json.loads(note.read_text(encoding="utf-8"))
    assert "big.bin" not in snap["end_blobs"] and "big.bin" in snap["end_big"]
    if not known:
        del snap["end_big"]
        note.write_text(json.dumps(snap), encoding="utf-8")
    was, st = x.files(), os.stat(x.copy / "big.bin")
    (x.copy / "big.bin").write_bytes(b"2" * (20 if same_size else 21))
    os.utime(x.copy / "big.bin", ns=(st.st_atime_ns, st.st_mtime_ns + later))
    with pytest.raises(filemoves.Cannot, match="changed in its copy after it ended: big.bin" if known else "no record of what was in these files .*: big.bin"):
        x.take()
    assert x.files() == was and not filemoves.taken(x.p, x.runs[-1])
    (x.copy / "big.bin").write_bytes(b"1" * 20)                       # another time, the same text
    if not known:
        with pytest.raises(filemoves.Cannot, match="big.bin"):
            x.take()
        return
    assert x.take() == 1 and x.files() == {**was, "big.bin": b"1" * 20}


@pytest.mark.skipif(os.name == "nt", reason="links and such names")
def test_a_link_and_a_strange_name_that_are_as_the_job_left_them(tmp_path):
    def job(c):
        (c / "link").symlink_to("a.txt")
        (c / "two\nlines").write_text("1")
    x = Copy(tmp_path, job)
    was = x.files()
    (x.copy / "link").unlink()
    (x.copy / "link").symlink_to("b.txt")
    with pytest.raises(filemoves.Cannot, match="changed in its copy after it ended: link"):
        x.take()
    assert x.files() == was
    (x.copy / "link").unlink()
    (x.copy / "link").symlink_to("a.txt")
    assert x.take() == 2 and (x.work / "link").is_symlink()
