"""A file that somebody saves at the very moment ccx changes it: what was saved stays, whatever way the editor writes it."""
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import subprocess  # noqa: E402

from ccx import filemoves, lineends, swap, undoback, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_filemoves import LINES as TEXT  # noqa: E402
from test_filemoves import Copy, several  # noqa: E402
from test_undo_exact import everything_of, write  # noqa: E402
from test_undo_middle import LINES, sets  # noqa: E402
from test_undo_whole import undo  # noqa: E402

MINE = b"saved by the person\n"


def in_place(f):
    f.write_bytes(MINE)


def beside_and_renamed(f):
    (tmp := f.with_name("editor~")).write_bytes(MINE)
    os.replace(tmp, f)


def moves(tmp_path, names="abc", to=True):
    """Files with `was` in them that are to have `to` in them, or to go."""
    top, kept = tmp_path / "top", tmp_path / "kept"
    top.mkdir(), kept.mkdir()
    out = []
    for n in names:
        (top / n).write_bytes(b"was " + n.encode())
        swap.copy_file(top / n, kept / f"{n}-was")
        (kept / f"{n}-to").write_bytes(b"to " + n.encode())
        out.append((n, swap.print_of(top / n), kept / f"{n}-was", swap.print_of(kept / f"{n}-to") if to else None, kept / f"{n}-to"))
    return top, out


def files(top):
    return {f.name: f.read_bytes() for f in top.iterdir() if f.is_file()}


@pytest.mark.parametrize("to", [True, False], ids=["changed", "taken away"])
@pytest.mark.parametrize("save", [in_place, beside_and_renamed])
@pytest.mark.parametrize("n", [1, 3])
def test_just_before_it_is_moved(tmp_path, save, to, n):
    top, todo = moves(tmp_path, to=to)
    real, count = swap.replace, []

    def replace(src, dst):
        count.append(1)
        if len(count) == n:
            save(src)
        real(src, dst)
    with mock.patch.object(swap, "replace", replace), pytest.raises(swap.Cannot, match="changed since: " + "abc"[n - 1]):
        swap.swap(top, todo)
    assert files(top) == {**{x: b"was " + x.encode() for x in "abc"}, "abc"[n - 1]: MINE}


@pytest.mark.parametrize("save", [in_place, beside_and_renamed])
def test_while_its_place_is_empty(tmp_path, save):
    """An editor that finds no file there makes one."""
    top, todo = moves(tmp_path)
    real = swap.put

    def put(new, target):
        if target.name == "b" and not target.exists() and not new.name.endswith("-was"):
            save(target)
        real(new, target)
    with mock.patch.object(swap, "put", put), pytest.raises(swap.Cannot, match="changed since: b"):
        swap.swap(top, todo)
    assert files(top) == {"a": b"was a", "b": MINE, "c": b"was c"}


@pytest.mark.skipif(os.name == "nt", reason="Windows does not move a file that is open like that")
def test_an_editor_that_has_the_file_open(tmp_path):
    top, todo = moves(tmp_path)
    real = swap.put
    with (top / "b").open("r+b") as h:
        def put(new, target):
            real(new, target)
            if target.name == "b":
                h.write(MINE), h.truncate(), h.flush()
        with mock.patch.object(swap, "put", put), pytest.raises(swap.Cannot, match="changed since: b"):
            swap.swap(top, todo)
    assert files(top) == {"a": b"was a", "b": MINE, "c": b"was c"}


def test_while_things_are_put_back(tmp_path):
    """The third goes wrong; the first is saved just as it is to be as before."""
    top, todo = moves(tmp_path)
    real, count = swap.replace, []

    def replace(src, dst):
        count.append(src.name)
        if count.count("c") and src.name == "c":
            raise OSError(28, "No space left on device")
        if count.count("a") == 2 and src.name == "a":
            in_place(src)
        real(src, dst)
    with mock.patch.object(swap, "replace", replace), pytest.raises(swap.Halfway, match="could not be put back: a;"):
        swap.swap(top, todo)
    assert files(top) == {"a": MINE, "b": b"was b", "c": b"was c"}


def test_what_a_kill_between_two_steps_left(tmp_path):
    top, todo = moves(tmp_path)
    os.replace(top / "a", swap.aside(top / "a"))
    swap.swap(top, todo)
    assert files(top) == {x: b"to " + x.encode() for x in "abc"}
    swap.aside(top / "b").write_bytes(b"was b")                              # it was only not taken away yet
    swap.swap(top, todo)
    assert files(top) == {x: b"to " + x.encode() for x in "abc"}
    swap.aside(top / "b").write_bytes(MINE)
    with pytest.raises(swap.Cannot, match="move it away first"):
        swap.swap(top, todo)
    assert swap.aside(top / "b").read_bytes() == MINE


def test_a_disk_without_second_names(tmp_path):
    top, todo = moves(tmp_path)
    with mock.patch.object(os, "link", side_effect=PermissionError):
        swap.swap(top, todo)
    assert files(top) == {x: b"to " + x.encode() for x in "abc"}


@pytest.mark.parametrize("save", [in_place, beside_and_renamed])
def test_as_its_line_ends_go_back(tmp_path, save):
    f = tmp_path / "a.txt"
    f.write_bytes(b"1\n2\n")
    st, real = os.lstat(f), swap.replace

    def replace(src, dst):
        save(src)
        real(src, dst)
    with mock.patch.object(swap, "replace", replace), pytest.raises(OSError, match="changed since"):
        lineends._write(f, b"1\r\n2\r\n", st, b"1\n2\n")
    assert files(tmp_path) == {"a.txt": MINE}
    f.write_bytes(b"1\n2\n")
    lineends._write(f, b"1\r\n2\r\n", os.lstat(f), b"1\n2\n")
    assert files(tmp_path) == {"a.txt": b"1\r\n2\r\n"}


@pytest.mark.parametrize("save", [in_place, beside_and_renamed])
def test_saved_again_just_as_it_goes(tmp_path, save):
    """It is moved away, and an editor makes one of that name: that one stays, and is not passed over."""
    top, todo = moves(tmp_path, to=False)
    real = swap.print_of

    def look(f):
        if f.name == swap.aside(top / "b").name and not (top / "b").exists():
            save(top / "b")
        return real(f)
    with mock.patch.object(swap, "print_of", look), pytest.raises(swap.Cannot, match="changed since: b"):
        swap.swap(top, todo)
    assert files(top) == {"a": b"was a", "b": MINE, "c": b"was c"}


def test_what_an_earlier_call_left_is_not_written_over(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"1\n2\n")
    swap.aside(f).write_bytes(MINE)
    with pytest.raises(OSError, match="move it away first"):
        lineends._write(f, b"1\r\n2\r\n", os.lstat(f), b"1\n2\n")
    assert files(tmp_path) == {"a.txt": b"1\n2\n", swap.aside(f).name: MINE}


@pytest.mark.parametrize("busy", [1, 5])
def test_a_program_that_looks_at_the_file_for_a_moment(tmp_path, busy, monkeypatch):
    top, todo = moves(tmp_path)
    monkeypatch.setattr(swap.time, "sleep", lambda s: None)
    real, left = swap._put, [busy]

    def put(new, target):
        if left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use")
        real(new, target)
    monkeypatch.setattr(swap, "_put", put)
    swap.swap(top, todo)
    assert files(top) == {x: b"to " + x.encode() for x in "abc"}


DIES = """
import os, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ccx import filemoves, swap, workspace
from ccx.config import Paths
n = []
def dies(f):
    def g(*a):
        out = f(*a)
        n.append(1)
        if len(n) == int(sys.argv[3]):
            os._exit(9)
        return out
    return g
for name in ("replace", "put", "_gone"):
    setattr(swap, name, dies(getattr(swap, name)))
p = Paths(Path(sys.argv[2]))
"""


def dies_at(at, hub, then):
    r = subprocess.run([sys.executable, "-c", DIES + then, str(Path(swap.__file__).parents[1]), str(hub), str(at)], capture_output=True, text=True)
    assert r.returncode in (0, 9), r.stderr
    return r.returncode == 9


@pytest.mark.parametrize("then", [True, False], ids=["in", "out"])
@pytest.mark.parametrize("at", [1, 2, 3, 4, 5, 6])
def test_a_kill_at_any_step_of_what_the_page_takes_in(tmp_path, at, then):
    def job(c):
        several(c)
        (c / "b.txt").unlink()
    x = Copy(tmp_path, job, lambda w: (w / "b.txt").write_text("b"))
    before = x.files()
    assert dies_at(at, x.p.hub, f"filemoves.take(p, {x.runs!r})")
    x.move(then)
    after = {"a.txt": TEXT.replace("line 3\n", "LINE 3\n").encode(), **{f"n{i}.txt": f"{i}{os.linesep}".encode() for i in range(6)}}
    assert x.files() == (after if then else before)
    assert "left" not in filemoves.taken(x.p, x.runs[-1])


@pytest.mark.parametrize("looks", [False, True])
@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_a_kill_at_any_step_of_an_undo(proj, at, looks):  # noqa: F811
    proj.put({"notes.txt": LINES, "b.txt": b"b"})
    before = everything_of(proj)
    run = write(proj, sets("notes.txt", 10, b"two\n") + "; import os; os.remove('b.txt'); open('a.txt','w').write('two\\n')")
    if not dies_at(at, proj.hub, f"workspace.undo(p, {run!r}, True)"):
        assert at > 3
        return
    if looks:                                              # the page looks first
        code, out = undo(proj, run)
        assert code == 0 and "apply_blocked" not in out, out
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "refused" not in out, out
    assert everything_of(proj) == before


@pytest.mark.parametrize("rules", ["", ".*\n!.gitignore\n"], ids=["", "ignored"])
@pytest.mark.parametrize("name", ["a.txt", "notes.txt"])
def test_what_a_killed_call_left_beside_its_place_is_found_first(proj, name, rules):  # noqa: F811
    """Also where git does not list what lies there."""
    proj.commit({".gitignore": ".ccx/\n" + rules})
    proj.put({"notes.txt": LINES})
    before = everything_of(proj)
    run = write(proj, sets("notes.txt", 10, b"two\n") + "; open('a.txt','w').write('two\\n')")
    os.replace(proj.work / name, swap.aside(proj.work / name))
    code, out = undo(proj, run, "--apply")
    assert code == 0 and everything_of(proj) == before, out


def test_of_a_file_that_came_between_two_rounds(proj):  # noqa: F811
    """The second went on with it there; both go together."""
    was = (proj.work / "a.txt").read_bytes()
    run = write(proj, "open('a.txt','w').write('two\\n')")
    proj.put({"notes.txt": LINES})
    write(proj, sets("notes.txt", 10, b"two\n"), "resume", run, "--mode", "write", "--review", "off", "go on")
    os.replace(proj.work / "notes.txt", swap.aside(proj.work / "notes.txt"))
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "notes.txt").read_bytes() == LINES and (proj.work / "a.txt").read_bytes() == was, out


@pytest.mark.parametrize("rules", ["", ".*\n!.gitignore\n"], ids=["", "ignored"])
def test_a_look_takes_nothing_away(proj, rules):  # noqa: F811
    proj.commit({".gitignore": ".ccx/\n" + rules})
    was = (proj.work / "a.txt").read_bytes()
    run = write(proj, "open('a.txt','w').write('two\\n')")
    (at := swap.aside(proj.work / "a.txt")).write_bytes(was)
    undo(proj, run)
    assert at.exists()
    code, out = undo(proj, run, "--apply")
    assert code == 0 and not at.exists() and (proj.work / "a.txt").read_bytes() == was, out


def test_what_nobody_else_has_is_not_taken_away(proj):  # noqa: F811
    was = (proj.work / "a.txt").read_bytes()
    # Git can keep LF or CRLF for the same file on disk. Compare raw bytes in each place.
    stored = subprocess.check_output(["git", "show", "HEAD:a.txt"], cwd=proj.work)
    assert stored in (b"one\n", b"one\r\n")
    run = write(proj, "open('a.txt','w').write('two\\n')")
    (at := swap.aside(proj.work / "a.txt")).write_bytes(MINE)
    assert not undoback._has(proj.work, MINE) and undoback._has(proj.work, stored)
    code, out = undo(proj, run, "--apply")
    assert at.read_bytes() == MINE and (proj.work / "a.txt").read_bytes() in (was, b"two\n", b"two\r\n"), out


TRACKED = {"a.txt": LINES, "sub/b.txt": b"b\n", ".gitattributes": b"*.crlf text eol=crlf\n", "d.crlf": b"1\r\n2\r\n", "go.txt": b"go\n"}
CHANGES = "; open('sub/b.txt','w').write('ai'); open('d.crlf','w').write('ai'); import os; os.remove('go.txt'); open('new.txt','w').write('ai')"


def committed(proj, files):  # noqa: F811
    proj.put(files)
    proj.git("add", "--", *files)
    proj.git("commit", "-qm", "files")


def tracked(proj):  # noqa: F811
    """A run that changed files git has, took one away and made one; what they were is in the last commit."""
    committed(proj, TRACKED)
    before = everything_of(proj)
    run = write(proj, sets("a.txt", 10, b"AI\n") + CHANGES)
    assert everything_of(proj) != before
    return run, before


@pytest.mark.parametrize("save", [in_place, beside_and_renamed])
@pytest.mark.parametrize("name", ["a.txt", "sub/b.txt", "d.crlf", "go.txt"])
def test_a_file_that_git_has_saved_as_undo_writes_it(proj, name, save):  # noqa: F811
    """The person's text stays, no other file is written, and the index is as it was."""
    run, before = tracked(proj)
    after, index = files_in(proj), proj.git("ls-files", "-s")
    real, done = swap.replace, []

    def it(f):
        return f.name == Path(name).name and f.parent.samefile((proj.work / name).parent)

    def replace(src, dst):
        if not done and it(src):
            done.append(1)
            save(src)
        real(src, dst)

    def put(new, target, usual=swap.put):
        if not done and it(target):                      # where nothing was: one of that name comes
            done.append(1)
            save(target)
        usual(new, target)
    with mock.patch.dict(os.environ, proj.env), mock.patch.object(swap, "replace", replace), mock.patch.object(swap, "put", put):
        out = workspace.undo(Paths(Path(proj.env["CCX_HUB"])), run, True)
    assert done and "changed since: " + name in out["refused"], out
    assert files_in(proj) == {**after, name: MINE} and proj.git("ls-files", "-s")== index
    (proj.work / name).unlink()
    if name in after:
        (proj.work / name).write_bytes(after[name])
    code, out = undo(proj, run, "--apply")
    assert code == 0 and everything_of(proj) == before, out


def files_in(proj):  # noqa: F811
    return {n: f.read_bytes() for f in proj.work.rglob("*") if f.is_file() and not (n := f.relative_to(proj.work).as_posix()).startswith((".git/", ".ccx/"))}


def test_git_makes_them_and_leaves_nothing_beside(proj):  # noqa: F811
    """The programs that the project has it run count too; when one of them fails, nothing is written."""
    up = f'"{Path(sys.executable).as_posix()}" -c "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read().%s())"'
    proj.git("config", "filter.up.smudge", was := up % "lower")
    proj.git("config", "filter.up.clean", up % "upper")
    committed(proj, {".gitattributes": b"*.up filter=up\n", "c.up": b"loud", "a.txt": LINES})
    before = everything_of(proj)
    run = write(proj, sets("a.txt", 10, b"AI\n") + "; open('c.up','w').write('ai')")
    after = files_in(proj)
    proj.git("config", "filter.up.smudge", "exit 1")
    proj.git("config", "filter.up.required", "true")
    code, out = undo(proj, run, "--apply")
    assert "git could not make these files as they were" in out["refused"] and files_in(proj) == after, (code, out)
    proj.git("config", "filter.up.smudge", was)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and everything_of(proj) == before and proj.git("status", "--porcelain") == "", out


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such bit")
def test_the_bit_that_lets_it_run_comes_back(proj):  # noqa: F811
    committed(proj, {"run.sh": b"#!/bin/sh\n"})
    proj.git("update-index", "--chmod=+x", "run.sh")
    os.chmod(proj.work / "run.sh", 0o755)
    proj.git("commit", "-qm", "x")
    before = everything_of(proj)
    run = write(proj, "import os; open('run.sh','w').write('ai'); os.chmod('run.sh', 0o644)")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and everything_of(proj) == before and os.access(proj.work / "run.sh", os.X_OK), out
