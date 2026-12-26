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


def fit(top: Path, moves: list[tuple], work: Path) -> list[tuple]:
    """`moves` as ccx/swap.py takes them, where somebody changed a file since: that change stays, and only the rest of it is
    swapped, when the two fit together. The texts for that go into `work`. A move that does not fit is left as it was, so that
    `swap` says so."""
    out = []
    for i, move in enumerate(moves):
        name, was, old, to, new = move
        there = print_of(top / name)
        if there and there not in (was, to) and _plain(was) and _plain(to) and _plain(there) and print_of(old) == was and print_of(new) == to:
            mine = work / f"{i}.now"
            work.mkdir(parents=True, exist_ok=True)
            mine.unlink(missing_ok=True)
            copy_file(top / name, mine)
            text = join(old.read_bytes(), mine.read_bytes(), new.read_bytes())
            if text is not None and print_of(mine) == there:
                (made := work / f"{i}.to").write_bytes(text)
                runs = there.endswith("+x") if there.endswith("+x") != was.endswith("+x") else to.endswith("+x")
                mode = stat.S_IMODE(mine.stat().st_mode) & ~0o111
                os.chmod(made, mode | ((mode & 0o444) >> 2 if runs else 0))
                move = (name, there, mine, print_of(made), made)
        out.append(move)
    return out


def _plain(said: str | None) -> bool:
    return bool(said) and not said.startswith("link ")
