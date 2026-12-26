"""What `ccx undo` has to tell about single files before it touches any, and what it writes back itself. git puts back the files
it tracks; of those it does not track, the copy from before the run (ccx/snapshots.py) has the text."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from . import notkept, swap
from .gitpaths import _readable, remove_tree, unquoted
from .osproc import git_exe
from .runners import real_objects
from .untracked import behind_link, blobs, marks_of, undo_path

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
        if n.endswith("/"):                         # a repository of its own: git has only its name
            if stamps := [ts for _, ts in was if isinstance(ts, (int, float))]:
                out += [n] if _written_inside(far(repo) / n, max(stamps)) else []
            continue
        known = [b[n] for b, _ in was if n in b]
        if known:
            if now.get(n) not in known:
                out.append(n)
            continue
        stamps = [ts for _, ts in was if isinstance(ts, (int, float))]       # too big to be read then, or a link: by its time
        try:
            if stamps and os.lstat(undo_path(repo / n)).st_mtime > max(stamps):
                out.append(n)
        except OSError:
            continue
    return out


def _written_inside(folder: Path, ts: float) -> bool:
    """Is there a file in it that was written, put there or committed after that moment? True when that cannot be told."""
    def bad(e: OSError):
        raise e
    try:
        for top, dirs, files in os.walk(folder, onerror=bad):
            if ".git" in dirs:                      # `git status` alone writes in there
                dirs.remove(".git")
                files += [x for x in (os.path.join(".git", "logs", "HEAD"),) if os.path.lexists(os.path.join(top, x))]
            for x in files:
                st = os.lstat(os.path.join(top, x))
                if max(st.st_mtime, st.st_ctime) > ts:
                    return True
    except OSError:
        return True
    return False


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


def unmarked(repo: Path, rounds: list[tuple[Path, dict]]) -> tuple[dict[str, tuple[Path, None]], list[str], list[str]]:
    """The files past the number that are marked one by one (ccx/untracked.py), by their write time and the list from the end of
    the run: ({name: (the folder of the run that found it as it is to be again, no mark)} of those that a run changed or deleted,
    those of which it cannot be told how they were before the first run, those that somebody may have changed since instead)."""
    ours, lost, unsure, names = {}, [], [], {}
    for run_dir, snap in rounds:
        if isinstance(snap.get("untracked_marks"), dict) and isinstance(snap.get("taken"), (int, float)):
            for raw in snap.get("untracked") or []:
                if raw not in snap["untracked_marks"] and _readable(raw) and not (n := unquoted(raw)).startswith(".ccx/") and n[-1:] != "/":
                    names.setdefault(n, []).append((run_dir, snap))
    outside = behind_link(repo, list(names))
    lists = {id(s): {unquoted(x) for x in s["after"].get("untracked") or [] if _readable(x)} if names and isinstance(s.get("after"), dict) else set()
             for _, s in rounds}
    for n, at in names.items():
        try:
            st = None if n in outside else os.lstat(undo_path(repo / n))
        except OSError:
            st = None
        (run_dir, snap), end = at[0], at[-1][1].get("end_ts") or float("inf")
        if st and (not stat.S_ISREG(st.st_mode) or st.st_mtime <= snap["taken"]):
            continue
        if st and st.st_mtime > end or not st and n in lists[id(at[-1][1])]:
            unsure.append(n)
        elif st and st.st_mtime > (snap.get("end_ts") or end) or not st and n in lists[id(snap)]:       # by a later one of them
            lost.append(n)
        else:
            ours[n] = (run_dir, None)
    return ours, lost, unsure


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
    under their number in `ours`. None that has a mark from the start is said to be had before its text was compared with that."""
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
                if mark is not None and mark != said and not (isinstance(mark, list) and mode != b"120000" and mark[0] == size):
                    continue
                if mode == b"120000":
                    got[n] = "link " + os.fsdecode(link)
                    if target:
                        os.symlink(os.fsdecode(link), target)
                    continue
                got[n] = sha.hexdigest() + ("+x" if os.name != "nt" and mode == b"100755" else "")
                if target:
                    _mode(target, repo / n, mode == b"100755")
                    if isinstance(mark, list):      # an earlier run knows it by that time
                        os.utime(target, ns=(mark[1], mark[1]))
    return got, [n for n in ours if n not in got]


def _mode(new: Path, old: Path, runs: bool) -> None:
    """Who may read it is as the file that is there now has it; whether it can be run, as it was."""
    try:
        mode = stat.S_IMODE(os.lstat(undo_path(old)).st_mode) & ~0o111 if not old.is_symlink() else 0o644
    except OSError:
        mode = stat.S_IMODE(new.stat().st_mode) & ~0o111
    os.chmod(new, mode | ((mode & 0o444) >> 2 if runs else 0))


class Back:
    """Files that undo writes back itself, all or none, before git does its part."""

    def __init__(self, repo: Path, ours: dict[str, tuple[Path, str | list]], work: Path, copies: Path):
        self.repo, self.copies, self.done = repo, copies, False
        clear(work)
        work.mkdir()
        got, lost = fetch(repo, ours, work)
        if lost:
            raise swap.Cannot(f"the copies of these files from before the run cannot be read any more: {swap.few(lost)}")
        self.moves = [(n, swap.print_of(far(repo) / n) or None, far(copies) / n, got[n], work / str(i)) for i, n in enumerate(ours)]

    def do(self) -> None:
        swap.swap(far(self.repo), self.moves, f"in {self.copies}")
        self.done = True


def clear(work: Path) -> None:
    """Away with the folder that `Back` wrote its files in; on Windows one that is read-only goes too."""
    if os.path.lexists(work):
        remove_tree(work)


# ---- all or nothing ----

class Stop(Exception):
    """An undo cannot go on; the words say why. `names`: {what the answer calls them: files}."""

    def __init__(self, why: str, **names):
        super().__init__(why)
        self.names = names


class Steps:
    """How everything was just before undo wrote anything, but for the files of `Back`; `back` makes it so again."""

    def __init__(self, repo: Path, base: str, copies: Path, tracked: list[str], unstage: list[str], index, loose: Back | None):
        """`tracked`: what git puts back, `unstage`: what goes out of the index; `index()`: {name: its entries} now."""
        self.repo, self.base, self.copies, self.index, self.loose = repo, base, copies, index, loose
        self.was = {n: swap.print_of(far(repo) / n) or None for n in tracked}
        self.to = {n: b"%s %s 0" % row for n, row in _rows(repo, base, tracked).items()}       # their entries after a checkout
        self.entries, self.unstage, self.moved = index(), unstage, []
        self.git_wrote = self.unstaged = False                     # or was about to

    def back(self, move) -> list[str]:
        """-> what is not as it was; what somebody else changed meanwhile stays as they have it. `move(from, to)`: for the new
        files, which were moved aside."""
        left, repo, copies = [], far(self.repo), far(self.copies)
        for n in self.moved:
            try:
                if os.path.lexists(undo_path(self.copies / n)):        # else it did not get that far
                    move(self.copies / n, self.repo / n)
            except OSError:
                left.append(n)
        for n, was in self.was.items() if self.git_wrote else ():
            f = repo / n
            try:
                if (swap.print_of(f) or None) == was:
                    continue
                if os.path.lexists(f) and not self._gits(n):
                    left.append(n)
                elif was is None:
                    swap.remove(repo, f)
                elif swap.print_of(copies / n) == was:
                    swap.place(copies / n, f)
                else:
                    left.append(n)
            except OSError:
                left.append(n)
        if self.loose and self.loose.done:
            left += swap.put_back(repo, self.loose.moves)
        return left if self._index_back() else [*left, "the git index"]

    def _gits(self, n: str) -> bool:
        """Is what is there what git wrote, or a part of that where it stopped (a full disk)?"""
        try:
            mode, blob, _ = self.to[n].split()
            f, text = far(self.repo) / n, None
            if mode == b"120000" or f.is_symlink():
                return mode == b"120000" and f.is_symlink() and os.fsencode(os.readlink(f)) == _git(self.repo, "cat-file", "blob", blob.decode())
            if _git(self.repo, "hash-object", "--", n).strip() == blob:
                return True
            text = _git(self.repo, "cat-file", "blob", blob.decode()).replace(b"\r\n", b"\n")
            return text.startswith(f.read_bytes().replace(b"\r\n", b"\n").removesuffix(b"\r"))
        except (KeyError, OSError, subprocess.CalledProcessError):
            return False

    def _index_back(self) -> bool:
        def ours() -> list[str] | None:
            """The entries that are as undo made them, and were not so before."""
            now = self.index()
            return None if now is None else [n for n in (*self.to, *out) if now.get(n) != self.entries.get(n)
                                             and now.get(n) == ([os.fsdecode(self.to[n])] if n in self.to else None)]
        if not self.git_wrote:
            return True
        above = {up.as_posix() for n in self.to for up in Path(n).parents}       # the checkout of `d/a` takes `d` out by itself
        out = [n for n in self.unstage if self.unstaged or n in above or any(up.as_posix() in self.to for up in Path(n).parents)]
        if self.entries is None or (names := ours()) is None:
            return False
        if not names:
            return True
        rows, size = [], max((len(x.split()[1]) for each in self.entries.values() for x in each), default=40)
        rows += [f"0 {'0' * size}\t{n}\0" for n in names]                # all of them out first: `d` cannot come in beside `d/a`
        rows += [f"{x}\t{n}\0" for n in names for x in self.entries.get(n) or []]
        try:
            _git(self.repo, "update-index", "-z", "--index-info", data=b"".join(map(os.fsencode, rows)))
        except (OSError, subprocess.CalledProcessError):
            return False
        return ours() == []
