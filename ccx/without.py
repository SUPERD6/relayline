"""A file without what one piece of work did in it, when somebody has changed it since: git's own merge of three texts. What that
work left is the common one, what is there now is one side, what was there before the work the other. Changes in different lines
fit together; the same line, or the one next to it, does not, and then nobody guesses. Line ends are no change here: every line
keeps the ones it has now."""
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


def lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def ends_of(data: bytes) -> bytes | None:
    """The one line end of a text; b"" when it has no line end, None when it has both."""
    every, long = data.count(b"\n"), data.count(b"\r\n")
    return b"" if not every else b"\n" if not long else b"\r\n" if long == every else None


def _with_ends(text: bytes, now: bytes, ends: bytes | None) -> bytes:
    """`text` with these line ends; None: each line with those it has in `now`, a line that is not there with the usual ones."""
    if ends is None:
        rows, had = text.splitlines(True) if b"\r" not in text else text.split(b"\n"), now.split(b"\n")
        if b"\r" in text:                           # a lone CR is no line end here
            rows = [x + b"\n" for x in rows[:-1]] + ([rows[-1]] if rows[-1] else [])
        usual = now.count(b"\r\n") * 2 > now.count(b"\n")
        long = [x.endswith(b"\r") for x in had]
        same = difflib.SequenceMatcher(None, [x.rstrip(b"\n") for x in rows], [x.removesuffix(b"\r") for x in had], autojunk=False)
        of = {a + i: long[b + i] for a, b, n in same.get_matching_blocks() for i in range(n)}
        return b"".join(x[:-1] + b"\r\n" if x.endswith(b"\n") and of.get(i, usual) else x for i, x in enumerate(rows))
    return text.replace(b"\n", b"\r\n") if ends == b"\r\n" else text


def join(left: bytes, now: bytes, before: bytes, ends: bytes | None = None) -> bytes | None:
    """`now` with what turned `before` into `left` taken out of it; None when it was changed again right there, or is no text.
    `ends`: the line ends for the whole of it, else they stay."""
    if max(map(len, (left, now, before))) > BYTES_MAX or any(b"\0" in x for x in (left, now, before)):
        return None
    texts = [lf(x) for x in (now, left, before)]
    if texts[1] == texts[2] or texts[0] == texts[2]:         # it did nothing here, or that is out already
        out = texts[0]
    elif texts[0] == texts[1]:
        out = texts[2]
    else:
        with tempfile.TemporaryDirectory(prefix="ccx-join-") as d:
            names = [os.path.join(d, x) for x in ("now", "left", "before")]
            for f, text in zip(names, texts):
                Path(f).write_bytes(text)
            r = subprocess.run([git_exe(Path(d)), "merge-file", "-p", "-q", *names], cwd=d, stdin=subprocess.DEVNULL, capture_output=True,
                               env=real_objects())
        if r.returncode:                                      # the number of places that clash, or git could not
            return None
        out = r.stdout
    return now if out == texts[0] and not ends else _with_ends(out, now, ends or ends_of(now) or (None if ends_of(now) is None else ends_of(before)))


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
