"""What `ccx undo` has to tell about single files before it touches any, and what it writes back itself. git puts back the files
it tracks; of those it does not track, the copy from before the run (ccx/snapshots.py) has the text."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from . import notkept, swap
from .gitpaths import _readable, unquoted
from .osproc import git_exe
from .runners import real_objects
from .untracked import blobs, marks_of, undo_path

NO_FILTER = (b"unspecified", b"unset")
_UNKNOWN = object()


def _git(repo: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run([git_exe(repo), "-c", "core.quotepath=off", "--literal-pathspecs", *args], cwd=repo, input=data,
                          capture_output=True, env=real_objects(), check=True).stdout


def far(repo: Path) -> Path:
    """The folder in the spelling in which Windows takes paths of any length."""
    if os.name != "nt" or str(repo).startswith("\\\\"):
        return repo
    return Path("\\\\?\\" + str(repo.absolute()))


# ---- files the run made ----

def written_since(repo: Path, names: list[str], ends: list[dict]) -> list[str]:
    """Those of these files, which the run made and git did not track when it ended, that somebody wrote in since. `ends`: the
    undo.json of the runs that ended last."""
    was = [(e.get("end_blobs") or {}, e.get("end_ts")) for e in ends]
    now = blobs(repo, [n for n in names if any(n in b for b, _ in was)])
    out = []
    for n in names:
        known = [b[n] for b, _ in was if n in b]
        if known:
            if now.get(n) not in known:
                out.append(n)
            continue
        stamps = [ts for _, ts in was if isinstance(ts, (int, float))]       # too big to be read then, or a link: by its time
        try:
            if stamps and not n.endswith("/") and os.lstat(undo_path(repo / n)).st_mtime > max(stamps):
                out.append(n)
        except OSError:
            continue
    return out


# ---- files that were there before the run, which git does not track ----

def touched(repo: Path, rounds: list[tuple[Path, dict]]) -> tuple[dict[str, tuple[Path, str | list]], list[str]]:
    """Of the files that were untracked when these runs began (first to last, all undone together): ({name: (the folder of the
    run that found it as it is to be again, its mark then)} of those that they changed or deleted, those that somebody else
    changed after that or in between)."""
    start, end, clash = {}, {}, set()
    for run_dir, snap in rounds:
        marks, ended = snap.get("untracked_marks"), snap.get("end_marks")
        for raw, mark in marks.items() if isinstance(marks, dict) else ():
            if mark is None or not _readable(raw) or (n := unquoted(raw)).startswith(".ccx/"):
                continue
            left = ended.get(raw) if isinstance(ended, dict) else _UNKNOWN
            if n in start:
                if mark not in (start[n][1], end[n]):
                    clash.add(n)
            elif left != mark:
                start[n] = (run_dir, mark)
            if n in start:
                end[n] = left
    now = marks_of(repo, {n: mark for n, (_, mark) in start.items()})
    ours = {n: x for n, x in start.items() if now.get(n) != x[1]}
    return ({n: x for n, x in ours.items() if n not in clash and end[n] in (_UNKNOWN, now.get(n))},
            sorted(n for n in ours if n in clash or end[n] is not _UNKNOWN and end[n] != now.get(n)))


def _rows(repo: Path, tree: str, names: list[str]) -> dict[str, tuple[bytes, bytes]]:
    """{name: (its mode, git's id of its text)} in this tree."""
    out = {}
    for i in range(0, len(names), 100):             # a command line on Windows has room for 32,767 characters
        for row in _git(repo, "ls-tree", "-r", "-z", "--full-tree", tree, "--", *names[i:i + 100]).split(b"\0"):
            said, _, name = row.partition(b"\t")
            if name:
                mode, _, blob = said.split()
                out[os.fsdecode(name)] = (mode, blob)
    return out


def _where(repo: Path, ours: dict[str, tuple[Path, str | list]]) -> dict[str, tuple[bytes, bytes]]:
    """{name: (its mode, git's id of its text)} in the copy that the run it is to be had from made at its start."""
    out, by_run = {}, {}
    for n, (run_dir, _) in ours.items():
        by_run.setdefault(run_dir, []).append(n)
    for run_dir, names in by_run.items():
        first = notkept.copies(run_dir)[0] or {}
        if not first.get("tree"):
            continue
        try:
            rows = _rows(repo, first["tree"], names)
            said = _git(repo, "check-attr", "-z", "--stdin", "filter", data=b"".join(os.fsencode(n) + b"\0" for n in rows)).split(b"\0")
            own = {os.fsdecode(n) for n, x in zip(said[::3], said[2::3]) if x not in NO_FILTER}       # not its text then
            exact = _rows(repo, first["exact"], list(rows)) if first.get("exact") else {}
        except subprocess.CalledProcessError:       # git has cleaned up
            continue
        out |= {n: (mode, exact.get(n, (mode, blob))[1]) for n, (mode, blob) in rows.items() if n not in own}
    return out


def fetch(repo: Path, ours: dict[str, tuple[Path, str | list]], to: Path | None = None) -> tuple[dict[str, str], list[str]]:
    """({name: what ccx/swap.py calls its text}, those that cannot be had) of these files as they were; put into the folder `to`
    under their number in `ours`. None is said to be had before its text was compared with the mark from the start."""
    where, got, buf = _where(repo, ours), {}, 1 << 20
    order = [n for n in ours if n in where]
    if not order:
        return {}, list(ours)
    number = {n: i for i, n in enumerate(ours)}
    with tempfile.TemporaryFile() as ask:
        ask.write(b"".join(where[n][1] + b"\n" for n in order))
        ask.seek(0)
        with subprocess.Popen([git_exe(repo), "cat-file", "--batch"], cwd=repo, stdin=ask, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=real_objects()) as git:
            for n in order:
                head = git.stdout.readline().split()
                if len(head) != 3:                  # "<id> missing"
                    continue
                mode, mark, left, sha, link = where[n][0], ours[n][1], int(head[2]), hashlib.sha256(), b""
                size, target = left, None if to is None else to / str(number[n])
                with open(target if target and mode != b"120000" else os.devnull, "wb") as f:
                    while left:
                        part = git.stdout.read(min(buf, left))
                        if not part:
                            raise OSError("git stopped while it read a file")
                        left -= len(part)
                        sha.update(part)
                        f.write(part)
                        link += part if mode == b"120000" else b""
                git.stdout.read(1)
                said = f"{'link' if mode == b'120000' else 'sha256'} {sha.hexdigest()}"
                if mark != said and not (isinstance(mark, list) and mode != b"120000" and mark[0] == size):
                    continue
                if mode == b"120000":
                    got[n] = "link " + os.fsdecode(link)
                    if target:
                        os.symlink(os.fsdecode(link), target)
                    continue
                got[n] = sha.hexdigest() + ("+x" if os.name != "nt" and mode == b"100755" else "")
                if target:
                    _mode(target, repo / n, mode == b"100755")
    return got, [n for n in ours if n not in got]


def _mode(new: Path, old: Path, runs: bool) -> None:
    """Who may read it is as the file that is there now has it; whether it can be run, as it was."""
    try:
        mode = stat.S_IMODE(os.lstat(undo_path(old)).st_mode) & ~0o111 if not old.is_symlink() else 0o644
    except OSError:
        mode = stat.S_IMODE(new.stat().st_mode) & ~0o111
    os.chmod(new, mode | ((mode & 0o444) >> 2 if runs else 0))


class Back:
    """Files that undo writes back itself, all or none, before git does its part; `undo_it` when git then does not."""

    def __init__(self, repo: Path, ours: dict[str, tuple[Path, str | list]], work: Path, copies: Path):
        self.repo, self.copies = repo, copies
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        got, lost = fetch(repo, ours, work)
        if lost:
            raise swap.Cannot(f"the copies of these files from before the run cannot be read any more: {swap.few(lost)}")
        self.moves = [(n, swap.print_of(far(repo) / n) or None, far(copies) / n, got[n], work / str(i)) for i, n in enumerate(ours)]

    def do(self) -> None:
        swap.swap(far(self.repo), self.moves, f"in {self.copies}")

    def undo_it(self) -> None:
        swap.swap(far(self.repo), [(n, to, new, was, old) for n, was, old, to, new in self.moves], f"in {self.copies}")

