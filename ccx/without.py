"""A file without what one piece of work did in it, when somebody has changed it since: git's own merge of three texts. What that
work left is the common one, what is there now is one side, what was there before the work the other. Changes in different lines
fit together; the same line, or the one next to it, does not, and then nobody guesses. Line ends are a part of a line."""
from __future__ import annotations

import difflib
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from .osproc import git_exe
from .runners import real_objects
from .swap import copy_file, print_of

BYTES_MAX = 20_000_000
LINES_MAX = 5_000                                   # that are not the same at the start and the end
AS_IT_IS = object()


def lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def crlf(data: bytes) -> bytes:
    return lf(data).replace(b"\n", b"\r\n")


def ends_of(data: bytes) -> bytes | None:
    """The one line end of a text; b"" when it has no line end, None when it has both."""
    every, long = data.count(b"\n"), data.count(b"\r\n")
    return b"" if not every else b"\n" if not long else b"\r\n" if long == every else None


def as_it_was(text: bytes, now: bytes, before: bytes, size: int | None) -> bytes | None:
    """This text of git's with the line ends that it had on disk, where it had `size` bytes. When it had both kinds: a line that is
    still there has them as it is now, another one as before the work. None when that cannot be told."""
    for x in (text, lf(text), crlf(text)):
        if len(x) == size:
            return x
    if size is None:
        return None
    rows, short = lf(text).split(b"\n"), {}
    for other in (before, now):
        had = other.split(b"\n")
        plain, a, z = [x.removesuffix(b"\r") for x in had], 0, 0
        while a < min(len(rows), len(had)) and rows[a] == plain[a]:
            a += 1
        while z < min(len(rows), len(had)) - a and rows[-1 - z] == plain[-1 - z]:
            z += 1
        same = [(0, 0, a), (len(rows) - z, len(had) - z, z)]
        if max(len(rows), len(had)) - a - z <= LINES_MAX:
            same += [(a + i, a + j, n) for i, j, n in difflib.SequenceMatcher(None, rows[a:len(rows) - z], plain[a:len(had) - z], autojunk=False).get_matching_blocks()]
        short |= {i + k: not had[j + k].endswith(b"\r") for i, j, n in same for k in range(n)}
    out = b"\n".join(x if i == len(rows) - 1 or short.get(i, True) else x + b"\r" for i, x in enumerate(rows))
    return out if len(out) == size else None


def _merged(now: bytes, left: bytes, before: bytes) -> bytes | None:
    if left == before or now == before:                       # it did nothing here, or that is out already
        return now
    if now == left:
        return before
    with tempfile.TemporaryDirectory(prefix="ccx-join-") as d:
        names = [os.path.join(d, x) for x in ("now", "left", "before")]
        for f, text in zip(names, (now, left, before)):
            Path(f).write_bytes(text)
        r = subprocess.run([git_exe(Path(d)), "merge-file", "-p", "-q", *names], cwd=d, stdin=subprocess.DEVNULL, capture_output=True,
                           env=real_objects())
    return None if r.returncode else r.stdout                 # the number of places that clash, or git could not


def join(left: bytes, now: bytes, before: bytes, size: int | None | object = AS_IT_IS) -> bytes | None:
    """`now` with what turned `before` into `left` taken out of it; None when it was changed again right there, or is no text.
    `size`: `left` is as git has it, and this is how many bytes it had on disk (None: not known)."""
    if max(map(len, (left, now, before))) > BYTES_MAX or any(b"\0" in x for x in (left, now, before)):
        return None
    was = left if size is AS_IT_IS else as_it_was(left, now, before, size)
    if was is not None and (out := _merged(now, was, before)) is not None:
        return out
    # The work, or somebody since, gave every line other ends. The text by itself then, where it has one kind now, and that of
    # before where the work did it and that was one kind too; where nobody can say who did it, or what the lines had, it does not fit
    out, ends = _merged(*map(lf, (now, left, before))), ends_of(now)
    if out is None or ends is None:
        return None
    had = ends_of(before)
    if had != b"" and had != ends:
        if ends and was is None:
            return None
        if not ends or ends_of(was) == ends:                 # the work did, and they are still so
            if had is None:
                return None
            ends = had
    return out.replace(b"\n", b"\r\n") if ends == b"\r\n" else out


def own_way(top: Path, names: list[str], merges: bool = True) -> set[str]:
    """Those of these files that git or a program of the project's reads, or (`merges`) merges, in a way of its own: ccx does not."""
    if not names:
        return set()
    r = subprocess.run([git_exe(top), "check-attr", "-z", "--stdin", "filter", "working-tree-encoding", "ident", "merge"], cwd=top,
                       input=b"".join(os.fsencode(n) + b"\0" for n in names), capture_output=True, env=real_objects(), check=True)
    said = r.stdout.split(b"\0")
    return {os.fsdecode(n) for n, what, x in zip(said[::3], said[1::3], said[2::3])
            if x != b"unspecified" and (x != b"unset" or what == b"merge" and merges)}


def note(names: str) -> str:
    return ("changed again since the run, in other lines: only what the run did is taken out of them and the later changes "
            "stay; nobody has checked that those work without it (这些文件后来在别处又改过：只拿掉它改的，后来改的留着；"
            f"留下的还能不能用，没人检查过): {names}")


def fit(now: tuple[str | None, Path], left: tuple[str | None, Path], before: tuple[str | None, Path], work: Path) -> tuple[Path, str, Path] | None:
    """A file, each time as its print (ccx/swap.py) and where that text is: (a copy of `now`, the print of what it is to be, that
    text), both beside `work`; None when it does not fit together."""
    if not all(_plain(x) for x, _ in (now, left, before)) or print_of(left[1]) != left[0] or print_of(before[1]) != before[0]:
        return None
    mine, made = work.with_name(work.name + ".now"), work.with_name(work.name + ".to")
    mine.unlink(missing_ok=True)
    copy_file(now[1], mine)
    text = join(left[1].read_bytes(), mine.read_bytes(), before[1].read_bytes())
    if text is None or print_of(mine) != now[0]:
        return None
    made.unlink(missing_ok=True)
    made.write_bytes(text)
    runs = now[0].endswith("+x") if now[0].endswith("+x") != left[0].endswith("+x") else before[0].endswith("+x")
    mode = stat.S_IMODE(mine.stat().st_mode) & ~0o111
    os.chmod(made, mode | ((mode & 0o444) >> 2 if runs else 0))
    return mine, print_of(made), made


def _plain(said: str | None) -> bool:
    return bool(said) and not said.startswith("link ")
