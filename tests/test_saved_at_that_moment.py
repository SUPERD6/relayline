"""A file that somebody saves at the very moment ccx changes it: what was saved stays, whatever way the editor writes it."""
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import lineends, swap  # noqa: E402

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
    with mock.patch.object(swap, "replace", replace), pytest.raises(OSError, match="somebody wrote it"):
        lineends._write(f, b"1\r\n2\r\n", st, b"1\n2\n")
    assert files(tmp_path) == {"a.txt": MINE}
    f.write_bytes(b"1\n2\n")
    lineends._write(f, b"1\r\n2\r\n", os.lstat(f), b"1\n2\n")
    assert files(tmp_path) == {"a.txt": b"1\r\n2\r\n"}
