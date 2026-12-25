"""The bytes of the files that git tracks. With `core.autocrlf` or `eol=` in a .gitattributes git writes a file with other line
ends than the project may have it with, and calls the two the same: a `git status` stays clean. So a write run's start says
how the files were (`ends.json` in its folder), and `ccx undo` puts them back by that, whatever git's settings are by then."""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from .jsonfile import read_json
from .logfile import replace
from .osproc import git_exe
from .runners import real_objects
from .untracked import blocked_parents, undo_path

FILE = "ends.json"
LOOK_S = 4.0                    # seconds to read files for this before a run; of those after that only the size is kept,
LOOK_BYTES = 20_000_000         # and of a file above this
NO_FILTER = (b"unspecified", b"unset")


def _crlf(data: bytes) -> bytes:
    return data.replace(b"\n", b"\r\n")


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def look(top: Path, rows: list[bytes], tree: str) -> tuple[dict, list[bytes]]:
    """How the tracked files are on disk, from the `rows` of `git ls-tree -r -l -z` of what git keeps of them now -> (what goes
    into FILE, the files that are neither as git has them nor that with CRLF throughout: their text has to be kept too).
    A file is read only when its size is not the one git has."""
    same, crlf, sizes, other, unread, differ = [], [], {}, [], [], []
    for row in rows:
        said, _, name = row.partition(b"\t")
        mode, _, _, size = said.split()
        if mode not in (b"100644", b"100755"):
            continue
        rel = os.fsdecode(name)
        try:
            st = os.lstat(f := undo_path(top / rel))
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size == int(size):
                same.append(rel)
            else:
                differ.append((name, rel, f, st.st_size, int(size)))
        except (OSError, ValueError):
            unread.append(rel)
    own, until = _own(top, [rel for _, rel, *_ in differ]), time.monotonic() + LOOK_S
    for name, rel, f, there, size in differ:
        if rel in own:                              # git-lfs, git-crypt: what is in git is not its text
            unread.append(rel)
        elif there > LOOK_BYTES or time.monotonic() > until:
            sizes[rel] = there
        else:
            try:
                ends = (data := f.read_bytes()).count(b"\r\n")
            except OSError:
                unread.append(rel)
                continue
            if ends == data.count(b"\n") and len(data) - ends == size:
                crlf.append(rel)
            else:
                other.append(name)
    most, less = ("crlf", same) if len(crlf) > len(same) else ("same", crlf)
    return {"tree": tree, "most": most, "less": less, "sizes": sizes, "other": [os.fsdecode(n) for n in other], "unread": unread}, other


def _git(repo: Path, *args: str, data: bytes = b"") -> bytes:
    r = subprocess.run([git_exe(repo), "-c", "core.quotepath=off", "--literal-pathspecs", *args], cwd=repo, input=data,
                       capture_output=True, env=real_objects(), check=True)
    return r.stdout


def _own(repo: Path, names: list[str]) -> set[str]:
    """Those that a program of the project's writes: a filter in .gitattributes."""
    if not names:
        return set()
    said = _git(repo, "check-attr", "-z", "--stdin", "filter", data=b"".join(os.fsencode(n) + b"\0" for n in names)).split(b"\0")
    return {os.fsdecode(n) for n, x in zip(said[::3], said[2::3]) if x not in NO_FILTER}


def _ids(repo: Path, tree: str, names: list[str]) -> dict[str, bytes]:
    """{name: git's id of its text in that tree}, of the plain files."""
    out = {}
    for i in range(0, len(names), 100):             # a command line on Windows has room for 32,767 characters
        for row in _git(repo, "ls-tree", "-r", "-z", "--full-tree", tree, "--", *names[i:i + 100]).split(b"\0"):
            said, _, name = row.partition(b"\t")
            if said.startswith((b"100644 ", b"100755 ")):
                out[os.fsdecode(name)] = said.split()[2]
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


def put_back(repo: Path, base: str, names: list[str], run_dir: Path) -> list[str]:
    """After git wrote these files as they are in `base`: make them what they were on disk when the run of `run_dir` began, byte
    for byte. -> those of which that cannot be said: their text is back, their line ends are as git writes them."""
    if not names:
        return []
    ends, kept, unknown, wrote = read_json(run_dir / FILE)[0] or {}, {}, [], []
    ids = _ids(repo, base, names)
    try:                                            # what ccx looked at then has to be what git puts back now
        then = _ids(repo, ends["tree"], names)
        less, other, sizes = set(ends["less"]), set(ends["other"]), dict(ends["sizes"])
        known = {n for n in names if then.get(n) == ids.get(n) and n not in ends["unread"]}
        kept = _ids(repo, ends["exact"], [n for n in names if n in other]) if ends.get("exact") else {}
    except (subprocess.CalledProcessError, KeyError, TypeError, ValueError):
        less, other, sizes, known = set(), set(), {}, set()
    own = _own(repo, list(ids))

    def one(rel: str, text: bytes) -> bool:
        f = undo_path(repo / rel)
        if rel in own or blocked_parents(repo, [rel]) or not stat.S_ISREG(os.lstat(f).st_mode):
            return False
        now = f.read_bytes()
        if rel not in known:                        # nobody looked: is there only one way that git would call the same?
            return now == text and all(_git(repo, "hash-object", "--stdin", f"--path={rel}", data=x).strip() != ids[rel]
                                       for x in {_lf(text), _crlf(_lf(text))} - {text})
        if rel in sizes:
            was = next((x for x in (text, _crlf(text)) if len(x) == sizes[rel]), None)
        elif rel in other:
            was = texts.get(kept.get(rel))
        else:
            was = _crlf(text) if (rel in less) == (ends["most"] == "same") else text
        if was is None or _lf(was) != _lf(text) or _lf(now) != _lf(text):       # the last: somebody wrote it meanwhile
            return False
        if now != was:
            _write(f, was)
            wrote.append(rel)
        return f.read_bytes() == was

    plain = [n for n in names if n in ids]          # a link or a repository has no text that git would change
    for i in range(0, len(plain), 100):
        some = plain[i:i + 100]
        texts = _texts(repo, [x for n in some for x in (ids[n], kept.get(n)) if x])
        for rel in some:
            try:
                if not one(rel, texts[ids[rel]]):
                    unknown.append(rel)
            except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
                unknown.append(rel)
    _look_again(repo, wrote, ids)
    return unknown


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
        with suppress(subprocess.CalledProcessError):                             # the index is in use: only `git status` is off
            _git(repo, "update-index", "-z", "--index-info", data=b"".join(rows))


def _write(f: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".ccx-", dir=f.parent)
    try:
        with os.fdopen(fd, "wb") as h:
            h.write(data)
        os.chmod(tmp, stat.S_IMODE(os.lstat(f).st_mode))
        replace(Path(tmp), f)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
