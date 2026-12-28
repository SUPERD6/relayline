"""The bytes of the files that git tracks. With `core.autocrlf` or `eol=` in a .gitattributes git writes a file with other line
ends than the project may have it with, and calls the two the same: `git status` and `git diff` do not show it. So a write
run's start says how the files were (`ends.json` in its folder), its end which of them it wrote (`wrote` in undo.json), and
`ccx undo` puts them back by that, whatever git's settings are by then."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
import time
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from . import keptgit, swap
from .jsonfile import read_json
from .keyfiles import is_key
from .logfile import to_disk
from .osproc import git_exe
from .runners import real_objects
from .untracked import blocked_parents, undo_path

FILE = "ends.json"
LOOK_S = 4.0                    # seconds to read files for this before a run; of those after that only the size is kept,
LOOK_BYTES = 20_000_000         # and of a file above this; and as many bytes are read from git at once
READ_S, GIT_S = 20.0, 120.0     # seconds to read what a run may have written; for one call of git
CLOUD = 0x1000 | 0x40000 | 0x400000             # Windows: OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS: reading fetches it
NO_FILTER = (b"unspecified", b"unset")
FAILS = (OSError, ValueError, KeyError, TypeError, MemoryError, subprocess.SubprocessError)


def _crlf(data: bytes) -> bytes:
    return data.replace(b"\n", b"\r\n")


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _git(repo: Path, *args: str, data: bytes = b"") -> bytes:
    r = subprocess.run([git_exe(repo), "-c", "core.quotepath=off", "--literal-pathspecs", *args], cwd=repo, input=data,
                       capture_output=True, env={**real_objects(), "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"},
                       check=True, timeout=GIT_S)
    return r.stdout


def look(top: Path, rows: list[bytes], tree: str, git) -> tuple[dict, list[bytes]]:
    """How the tracked files are on disk, from the `rows` of `git ls-tree -r -l -z` of what git keeps of them now -> (what goes
    into FILE, the files that are neither as git has them nor that with CRLF throughout: their text has to be kept too).
    A file is read only when its size is not the one git has. `git(*args, data=)`: a call that sees `tree`."""
    began, same, crlf, sizes, other, unread, absent, differ, blobs = time.time(), [], [], {}, [], [], [], [], {}
    stamps, hidden = {}, _hidden(top)               # what is on disk may be another text, a key that was put in for one
    for row in rows:
        said, _, name = row.partition(b"\t")
        mode, _, blob, size = said.split()
        if mode not in (b"100644", b"100755"):
            continue
        rel = os.fsdecode(name)
        try:
            st = os.lstat(f := undo_path(top / rel))
            if rel in hidden or not stat.S_ISREG(st.st_mode) or not size.isdigit():       # its text is not here (a partial clone)
                unread.append(rel)
                if rel in hidden:
                    stamps[rel] = [st.st_size, st.st_mtime_ns]
            elif st.st_size == int(size):
                same.append(rel)
            elif st.st_size > LOOK_BYTES or getattr(st, "st_file_attributes", 0) & CLOUD:
                sizes[rel] = st.st_size
            else:
                differ.append((name, rel, f, st.st_size, int(size)))
                blobs[rel] = blob
        except FileNotFoundError:
            absent.append(rel)
        except (OSError, ValueError):
            unread.append(rel)
    own, until = _own(top, list(blobs)), time.monotonic() + LOOK_S
    for name, rel, f, there, size in differ:
        if rel in own:                              # git-lfs, git-crypt: what is in git is not its text
            unread.append(rel)
        elif time.monotonic() > until:
            sizes[rel] = there
        else:
            try:
                ends = (data := f.read_bytes()).count(b"\r\n")
            except OSError:
                unread.append(rel)
                continue
            if ends == data.count(b"\n") and len(data) - ends == size:
                crlf.append(rel)
            # kept only when git has the same text already, and never of a file that looks like it holds a key
            elif size <= LOOK_BYTES and not is_key(rel) and _lf(git("cat-file", "blob", blobs[rel].decode("ascii"))) == _lf(data):
                other.append(name)
            else:
                unread.append(rel)
    most, less = ("crlf", same) if len(crlf) > len(same) else ("same", crlf)
    return {"ts": began, "tree": tree, "most": most, "less": less, "sizes": sizes, "other": [os.fsdecode(n) for n in other],
            "unread": unread, "stamps": stamps, "absent": absent}, other


def _own(repo: Path, names: list[str]) -> set[str]:
    """Those that a program of the project's writes: a filter in .gitattributes."""
    if not names:
        return set()
    said = _git(repo, "check-attr", "-z", "--stdin", "filter", data=b"".join(os.fsencode(n) + b"\0" for n in names)).split(b"\0")
    return {os.fsdecode(n) for n, x in zip(said[::3], said[2::3]) if x not in NO_FILTER}


def _tree(repo: Path, tree: str, names: list[str] | None = None) -> dict[str, tuple[bytes, int]]:
    """{name: (git's id of its text in that tree, its size there)} of the plain files; `names`: of these alone."""
    out = {}
    for i in range(0, 1 if names is None else len(names), 100):       # a command line on Windows has room for 32,767 characters
        for row in _git(repo, "ls-tree", "-r", "-l", "-z", "--full-tree", tree, *(["--", *names[i:i + 100]] if names else [])).split(b"\0"):
            said, _, name = row.partition(b"\t")
            if said.startswith((b"100644 ", b"100755 ")) and (size := said.split()[3]).isdigit():
                out[os.fsdecode(name)] = (said.split()[2], int(size))
    return out


def _texts(repo: Path, ids: list[bytes]) -> dict[bytes, bytes]:
    out, said, at = {}, _git(repo, "cat-file", "--batch", data=b"".join(i + b"\n" for i in ids)), 0
    while at < len(said):                           # "<id> blob <size>", a line end, the text, a line end
        end = said.index(b"\n", at)
        row = said[at:end].split()
        if len(row) != 3:                           # "<id> missing"
            at = end + 1
            continue
        out[row[0]] = said[end + 1:(at := end + 1 + int(row[2]))]
        at += 1
    return out


class _Then:
    """How the files `names` of `base` (None: of what ccx looked at then) were on disk when the run of `run_dir` began."""

    def __init__(self, repo: Path, base: str | None, names: list[str] | None, run_dir: Path):
        ends = read_json(run_dir / FILE)[0] or {}
        self.repo, self.now = repo, _tree(repo, base or ends["tree"], names)
        try:                                        # what ccx looked at then has to be what `base` has
            same = base is None or _git(repo, "rev-parse", "--verify", f"{base}^{{tree}}").decode().strip() == ends["tree"]
            then = self.now if same else _tree(repo, ends["tree"], names)
            self.less, self.crlf, self.sizes, self.ts = set(ends["less"]), ends["most"] == "crlf", dict(ends["sizes"]), float(ends["ts"])
            self.other = set(ends["other"]).intersection(self.now)
            self.kept = _tree(repo, ends["exact"], sorted(self.other)) if ends.get("exact") and self.other else {}
            self.unread, self.absent, self.stamps = set(ends["unread"]), set(ends["absent"]), dict(ends["stamps"])
            self.known = {n for n, x in self.now.items() if then.get(n) == x} - self.unread - self.absent
        except (subprocess.CalledProcessError, KeyError, TypeError, ValueError):
            self.less, self.crlf, self.sizes, self.ts, self.other, self.kept, self.known = set(), False, {}, None, set(), {}, set()
            self.unread, self.absent, self.stamps = set(), set(), {}

    def was(self, rel: str, text: bytes, texts: dict) -> bytes | None:
        """The bytes of a file in `known`; None: not known after all."""
        if rel in self.sizes:
            out = next((x for x in (text, _crlf(text)) if len(x) == self.sizes[rel]), None)
        elif rel in self.other:
            out = texts.get(self.kept.get(rel, (None,))[0])
        else:
            out = _crlf(text) if self.crlf != (rel in self.less) else text
        return out if out is not None and _lf(out) == _lf(text) else None

    def each(self, names: list[str]):
        """(name, its text in git, `texts`) of each; None for a text that is too big to be read. Not all are in memory at once."""
        some, size = [], 0
        for n in [*names, None]:
            if some and (n is None or len(some) == 100 or size + self.now[n][1] > LOOK_BYTES):
                texts = _texts(self.repo, [x for m in some for x in (self.now[m][0], self.kept.get(m, (None,))[0]) if x])
                for m in some:
                    yield m, texts.get(self.now[m][0]), texts
                some, size = [], 0
            if n is not None and self.now[n][1] > LOOK_BYTES:
                yield n, None, {}
            elif n is not None:
                some.append(n)
                size += self.now[n][1]


def _links(repo: Path, base: str, names: list[str]) -> list[str]:
    """Those that are a link in `base`, and lead where they did."""
    out = []
    for i in range(0, len(names), 100):
        for row in _git(repo, "ls-tree", "-r", "-z", "--full-tree", base, "--", *names[i:i + 100]).split(b"\0"):
            said, _, name = row.partition(b"\t")
            if said.startswith(b"120000 "):
                f, text = undo_path(repo / os.fsdecode(name)), _git(repo, "cat-file", "blob", said.split()[2].decode("ascii"))
                with suppress(OSError):             # without links (Windows) git writes a file with that text
                    now = os.fsencode(os.readlink(f)) if stat.S_ISLNK(os.lstat(f).st_mode) else f.read_bytes()
                    if now.replace(b"\\", b"/") == text.replace(b"\\", b"/"):
                        out.append(os.fsdecode(name))
    return out


def _written(then: _Then) -> tuple[list[tuple[str, list[int], str | None]], set[str], bool]:
    """([(name, its stamp, "same" | "ends" | "text": what is other than then (of a file hidden from git, "text": it was written);
    None: cannot be told)] of the files that may not
    be as they were, those that are gone or no file any more, whether every other one could be looked at). Only a file written
    since is read."""
    look_at, out, gone, sure, until = {}, [], set(), True, time.monotonic() + READ_S
    for rel, (_, size) in then.now.items():
        try:
            st = os.lstat(undo_path(then.repo / rel))
        except FileNotFoundError:
            st = None
        except (OSError, ValueError):
            sure = False
            continue
        if st is None or not stat.S_ISREG(st.st_mode):
            if rel not in then.absent:
                gone.add(rel)
            continue
        if then.stamps.get(rel, now := [st.st_size, st.st_mtime_ns]) != now or rel in then.absent:
            out.append((rel, now, "text"))
            continue
        if rel in then.sizes:
            other_size = st.st_size != then.sizes[rel]
        elif rel in then.other:
            other_size = st.st_size != then.kept.get(rel, (None, -1))[1]
        else:                                       # with CRLF it is bigger than in git
            other_size = rel in then.known and size and (then.crlf == (rel in then.less)) != (st.st_size == size)
        if other_size or max(st.st_mtime, st.st_ctime) >= then.ts - 2:     # 2: a disk may keep even seconds
            look_at[rel] = st
    own, seen = _own(then.repo, list(look_at)), set()
    for rel, text, texts in then.each(list(look_at)):
        if time.monotonic() > until:
            break
        f, st, state = undo_path(then.repo / rel), look_at[rel], None
        with suppress(OSError):
            if text is not None and rel not in own and rel in then.known and st.st_size <= 2 * LOOK_BYTES \
                    and not getattr(st, "st_file_attributes", 0) & CLOUD and (was := then.was(rel, text, texts)) is not None:
                now = f.read_bytes()
                state = "same" if now == was else "ends" if _lf(now) == _lf(was) else "text"
        seen.add(rel)
        out.append((rel, [st.st_size, st.st_mtime_ns], state))
    return out + [(rel, [st.st_size, st.st_mtime_ns], None) for rel, st in look_at.items() if rel not in seen], gone, sure


def wrote(repo: Path, run_dir: Path, first: Path) -> dict[str, list[int]] | None:
    """{name: its stamp} of the files that the run of `run_dir`, which ends now, left with other bytes than it found; no stamp
    for one that is gone. `first`: the run that this one goes on from began it: what was there then, and was gone when this one
    began, is its work too."""
    if keptgit.active() or not (run_dir / FILE).is_file():
        return None
    try:
        rows, gone, _ = _written(then := _Then(repo, None, None, run_dir))
        back, began = {}, read_json(first / FILE)[0] if first != run_dir else None
        with suppress(*FAILS):
            for rel in _tree(repo, began["tree"]).keys() - then.now.keys() if began else ():
                with suppress(OSError, ValueError):
                    st = os.lstat(undo_path(repo / rel))
                    back[rel] = [st.st_size, st.st_mtime_ns]
        return {**dict.fromkeys(gone, []), **back, **{rel: mark for rel, mark, state in rows if state != "same" and (state or rel not in then.stamps)}}
    except FAILS:
        return None


def flipped(repo: Path, base: str, run_dir: Path) -> tuple[dict[str, list[int]], set[str], bool]:
    """({name: its stamp} of the files that have the text they had when the run of `run_dir` began, but other line ends; those
    that are gone or have another text; is that all of them). git does not show the first, nor any that it was told to take for
    unchanged."""
    if keptgit.active():                            # that git keeps every byte, and shows every change
        return {}, set(), True
    try:
        then = _Then(repo, base, None, run_dir)
        if then.ts is None:
            return {}, set(), False
        rows, gone, sure = _written(then)
    except FAILS:
        return {}, set(), False
    return ({rel: mark for rel, mark, state in rows if state == "ends"}, gone | {rel for rel, _, state in rows if state == "text"},
            sure and all(state for *_, state in rows))


def were(repo: Path, base: str, names: list[str], run_dir: Path) -> dict[str, bytes]:
    """{name: its bytes on disk when the run of `run_dir` began} of those files of `base` of which that is known."""
    if keptgit.active() or not names:
        return {}
    try:
        then = _Then(repo, base, names, run_dir)
        return {rel: was for rel, text, texts in then.each([n for n in names if n in then.known])
                if text is not None and (was := then.was(rel, text, texts)) is not None}
    except FAILS:
        return {}


def _hidden(repo: Path) -> set[str]:
    """The files that git was told to take for unchanged, without a look (assume-unchanged, skip-worktree)."""
    return {os.fsdecode(row[2:]) for row in _git(repo, "ls-files", "-v", "-z", "--full-name").split(b"\0")
            if row and (row[:1] == b"S" or row[:1].islower())}


def hidden(repo: Path, names: set[str]) -> list[str]:
    """Those of these files that git shows no change of because it was told not to look."""
    try:
        return sorted(names & _hidden(repo)) if names else []
    except FAILS:
        return []


def put_back(repo: Path, base: str, names: list[str], run_dir: Path, wrote: dict[str, str] | None = None, fresh: Iterable[str] = ()) -> list[str]:
    """After these files were written as they are in `base`: make them what they were on disk when the run of `run_dir` began, byte
    for byte. -> those of which that cannot be said: their text is back, their line ends are as git writes them.
    A change of checkout stops the undo even when a failed comparison would not.
    `wrote`: gets the print of each that is written again. `fresh`: those that git did not write itself, so its index has another size of them."""
    wrote = {} if wrote is None else wrote
    left, done, ids = dict.fromkeys(names), [], {}
    try:
        then = _Then(repo, base, names, run_dir) if names else None
        ids = {n: x for n, (x, _) in then.now.items()} if then else {}
        for n in _links(repo, base, [n for n in names if n not in ids]):       # what is in a repository of its own is not looked at
            del left[n]
        own = _own(repo, list(ids))
        for rel, text, texts in then.each(list(ids)) if then else ():
            with suppress(*FAILS):
                if text is not None and rel not in own and _one(then, rel, text, texts, done, wrote):
                    del left[rel]
    except FAILS:                                   # those not looked at yet are among the names that are said
        pass
    with suppress(*FAILS):                          # the index is in use: only `git status` is off
        _look_again(repo, [n for n in dict.fromkeys([*done, *fresh]) if n in ids], ids)
    return list(left)


def _one(then: _Then, rel: str, text: bytes, texts: dict, done: list[str], wrote: dict[str, str]) -> bool:
    repo, f = then.repo, undo_path(then.repo / rel)
    st = os.lstat(f)
    if blocked_parents(repo, [rel]) or not stat.S_ISREG(st.st_mode):
        return False
    now = f.read_bytes()
    if keptgit.active():
        return now == text
    if rel in then.unread or rel in then.absent:    # it was seen that it could not be told
        return False
    if rel not in then.known:                       # nobody looked: is there only one way that git would call the same?
        return now == text and all(_git(repo, "hash-object", "--stdin", f"--path={rel}", data=x).strip() != then.now[rel][0]
                                   for x in {_lf(text), _crlf(_lf(text))} - {text})
    was = then.was(rel, text, texts)
    if was is None or _lf(now) != _lf(text):        # the last: somebody wrote it meanwhile
        return False
    if now != was:
        wrote[rel] = hashlib.sha256(was).hexdigest()                      # before it is: a Ctrl+C may come right after
        _write(f, was, st, now)
        done.append(rel)
    return f.read_bytes() == was


def _look_again(repo: Path, names: list[str], ids: dict[str, bytes]) -> None:
    """git notes the size of a file it writes, and calls one of another size changed without reading it. The entries of these
    files, where they have the same text, are written without that note, so that `git status` reads the files."""
    rows = []
    for i in range(0, len(names), 100):
        for row in _git(repo, "ls-files", "-s", "-v", "-z", "--full-name", "--", *names[i:i + 100]).split(b"\0"):
            said, _, name = row.partition(b"\t")
            tag, mode, x, stage = (said.split() + [b""] * 4)[:4]
            if (tag, stage) == (b"H", b"0") and x == ids[os.fsdecode(name)]:       # not one marked "take it for unchanged"
                rows.append(mode + b" " + x + b"\t" + name + b"\0")
    if rows:
        data = b"".join(rows)
        swap.check()  # the rows came from this checkout's index, possibly several Git calls ago
        _git(repo, "update-index", "-z", "--index-info", data=data)


def _write(f: Path, data: bytes, was: os.stat_result, now: bytes) -> None:
    """`now`: what is in it, as `was` says it was when that was read."""
    swap.check()
    fd, tmp = tempfile.mkstemp(prefix=".ccx-", dir=f.parent)
    try:
        with os.fdopen(fd, "wb") as h:
            h.write(data)
            to_disk(h)
        swap.check()
        os.chmod(tmp, stat.S_IMODE(was.st_mode))
        try:
            swap.switch(Path(tmp), f, hashlib.sha256(now).hexdigest() + ("+x" if os.name != "nt" and was.st_mode & 0o100 else ""))
        except swap.Cannot as exc:
            raise OSError(str(exc)) from exc
    except BaseException:
        with suppress(OSError):
            swap.check()
            os.unlink(tmp)
        raise
