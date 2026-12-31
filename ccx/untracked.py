"""Which files git does not track are not as they were before a run: a mark of each at the start (its hash, or size and
write time), compared with what is there now (#1558). Reads only, and never a text through a link."""
from __future__ import annotations

import errno
import hashlib
import io
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from . import keptgit
from .gitpaths import _readable, unquoted, z_names
from .runners import git_exe, real_objects

MARKS_MAX = 5000                # untracked files that are read for their mark; the rest are marked by size and write time
MARK_HASH_BYTES = 1 << 20       # a longer file is marked by size and write time
MARK_HASH_TOTAL = 32 << 20      # bytes read for all marks together, then size and write time too


def _git_z(cwd: Path, *args: str) -> tuple[int, list[str]]:
    """Like _git for a command that lists paths: real (unquoted) names, split on NUL.

    Decoded as UTF-8 (git on Windows and macOS always emits UTF-8). A POSIX name that is not valid UTF-8 still
    cannot be restored; it failed before too (it was quoted), so this is a known limit, not a regression."""
    r = subprocess.run([git_exe(cwd), "-c", "core.quotepath=off", args[0], "-z", *args[1:]], cwd=cwd, capture_output=True,
                       stdin=subprocess.DEVNULL, env=real_objects())
    return r.returncode, z_names(r.stdout)


def blobs(repo: Path, raw: list[str], keep: bool = False, exact: bool = False, every: bool = False) -> dict[str, str]:
    """{name: the id git would give its text now} of these untracked files, to tell later which were committed as they
    are; without those that are links or behind one, not there, too many or too long, and those after one that git
    cannot read. `exact`: the id of its bytes as they are, line ends too; `keep`: git keeps these; `every`: none
    is too long or too many."""
    left, names, real = float("inf") if every else MARK_HASH_TOTAL, [], [unquoted(x) for x in (raw if every else raw[:MARKS_MAX]) if _readable(x)]
    outside = behind_link(repo, real)
    for n in real:
        if n in outside or n.startswith('"') or "\n" in n or "\r" in n:      # git takes one name a line, "..." as quoted
            continue
        try:
            st = os.lstat(undo_path(repo / n))
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size <= left:
            left -= st.st_size
            names.append(n)
    if not names:
        return {}
    r = subprocess.run([git_exe(repo), "hash-object", *(("-w",) if keep else ()), *(("--no-filters",) if keep or exact else ()), "--stdin-paths"], cwd=repo, capture_output=True, env=real_objects(),
                       input="".join(f"{n}\n" for n in names).encode())
    return dict(zip(names, r.stdout.decode("ascii", "replace").split()))


def undo_path(path: Path) -> Path:
    """#1467: use extended Windows names only for filesystem calls, never in Git or the undo result.
    Prefix the absolute spelling as-is: resolving it first would follow the very links we need to check."""
    if os.name != "nt" or not path.is_absolute():
        return path
    name = str(path)
    # Directory creation can hit the limit before a file does. Windows counts UTF-16 code units.
    if name.startswith(("\\\\?\\", "\\\\.\\")) or len(name.encode("utf-16-le", "surrogatepass")) < 2 * 248:
        return path
    if name.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + name[2:])
    return Path("\\\\?\\" + name)


def _real_folder(st: os.stat_result) -> bool:
    # On Windows a junction (and a container's WCI link, ...) looks like a folder to S_ISDIR. What they share is the
    # "name surrogate" bit of lstat's st_reparse_tag: the entry stands for another place. A plain folder has tag 0,
    # a cloud placeholder has a tag without the bit. (os.path.isjunction is 3.12+ and knows junctions only.)
    name_surrogate = 0x20000000
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_reparse_tag", 0) & name_surrogate


def file_bytes(f: Path) -> bytes:
    """What is in this file. An OSError too when it is none that can be read to its end: a run may have put a named pipe
    in its place, and opening one waits for somebody to write into it, for ever (#1695)."""
    fd = os.open(f, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(f))
        with open(fd, "rb", closefd=False) as h:
            return h.read()
    finally:
        os.close(fd)


def file_text(f: Path, encoding: str = "utf-8", errors: str = "replace") -> str:
    """The same as text, as `read_text` gives it."""
    return io.TextIOWrapper(io.BytesIO(file_bytes(f)), encoding=encoding, errors=errors).read()


def blocked_parents(repo: Path, rels: list[str], *, strict: bool = False) -> list[str]:
    """#895: what is in the way above these paths: folders that exist but are not real folders now (a file, a
    symlink, a Windows junction or other link-like reparse point). `git checkout` would delete such a file without a
    copy, or write through the link, outside the repository. Every level from the repository down, with lstat, so no
    link is followed; a level that is not there at all is fine (the checkout makes it)."""
    blocked: set[str] = set()
    for rel in rels:
        parts = rel.split("/")
        for i in range(1, len(parts)):
            above = "/".join(parts[:i])
            try:
                st = os.lstat(undo_path(repo / above))
            except OSError as exc:
                if strict and not isinstance(exc, FileNotFoundError):
                    raise
                break
            if not _real_folder(st):
                blocked.add(above)
                break
    return sorted(blocked)


def _mark(f: Path, hashed: bool) -> str | list[int] | None:
    """What tells whether a file is still the same: a hash of its bytes (of a link: where it points), or its size and
    write time. None for a folder (a nested repository) and the like. OSError when it is gone."""
    f = undo_path(f)
    st = os.lstat(f)
    if stat.S_ISLNK(st.st_mode):
        return "link " + hashlib.sha256(os.fsencode(os.readlink(f))).hexdigest()
    if not stat.S_ISREG(st.st_mode):
        return None
    if hashed and st.st_size <= MARK_HASH_BYTES:
        try:
            return "sha256 " + hashlib.sha256(f.read_bytes()).hexdigest()
        except PermissionError:                     # e.g. held by another program on Windows
            pass
    return [st.st_size, st.st_mtime_ns]


def behind_link(repo: Path, names: list[str]) -> set[str]:
    """Those of these paths that lie below a folder that is a link (or a file) now: what is there is not the
    repository's, and is never read."""
    folders = {n.rstrip("/").rpartition("/")[0] for n in names} - {""}
    blocked = tuple(b + "/" for b in blocked_parents(repo, [d + "/." for d in folders]))
    return {n for n in names if blocked and n.startswith(blocked)}


BEHIND = "behind a link"


def _mark_behind(f: Path) -> list | None:
    """#1654: the mark of a file that git lists behind a folder that is a link (a Windows junction): its size and write
    time, never its text."""
    st = os.lstat(undo_path(f))
    return [BEHIND, st.st_size, st.st_mtime_ns] if stat.S_ISREG(st.st_mode) else None


def _was_behind(mark) -> bool:
    return isinstance(mark, list) and mark[:1] == [BEHIND]


def real_names(names: list[str]) -> dict[str, str]:
    """{name as the record writes it: the real one} of those that can be read."""
    return {n: unquoted(n) for n in names if _readable(n)}


def marks_of_changed(marks: dict, names: list[str]) -> dict[str, str]:
    """{name: a mark no file has}, so that `untracked_changed` says of them in a copy that they changed. Not of one whose folder was a link."""
    return {n: "changed" for n in names if not _was_behind(marks.get(n))}


def untracked_marks(repo: Path, names: list[str]) -> dict[str, str | list | None]:
    """{name as the record writes it: its _mark, None when nothing can be told about it}. Of more than MARKS_MAX files the rest are
    not read. (An older ccx left those out: they are told by a later write time alone.)"""
    left, real = MARK_HASH_TOTAL, real_names(names)
    outside = behind_link(repo, list(real.values()))
    out = {n: None for n, r in real.items() if r in outside}
    for i, n in enumerate(names):
        if n not in real or real[n].startswith(".ccx/"):
            continue
        out[n] = None
        try:
            f = repo / real[n]
            if real[n] in outside:
                out[n] = _mark_behind(f)
                continue
            size = os.lstat(undo_path(f)).st_size
            out[n] = _mark(f, i < MARKS_MAX and size <= left)
        except (OSError, ValueError):
            continue
        left -= size if isinstance(out[n], str) else 0
    return out


def changed_commit(repo: Path, head: str) -> tuple[int, str, dict[str, list[int]]]:
    """For a folder without git (ccx/folders.py), in place of `git stash create`: (git's exit code, a commit on `head` of
    the copied files as they are now, "" when nothing changed, {file: [size, write time]} of those that have grown over
    the size a copy may have). The commit has such a file as it was in `head`: its text is not taken in."""
    big: dict[str, list[int]] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="ccx-tree-") as tmp:
            def git(*args: str, data: bytes = b"", **env: str) -> bytes:
                return subprocess.run([git_exe(repo), *args], cwd=repo, capture_output=True, input=data, check=True,
                                      env=real_objects({**os.environ, **env})).stdout
            names = dict.fromkeys(x for x in git("ls-files", "-z", "--modified").split(b"\0") if x)
            linked = {os.fsencode(n) for n in behind_link(repo, [os.fsdecode(x) for x in names])}
            for raw in names.keys() - linked:
                try:
                    st = os.lstat(undo_path(repo / os.fsdecode(raw)))
                except (OSError, ValueError):       # deleted
                    continue
                if st.st_size > keptgit.BIG_BYTES and stat.S_ISREG(st.st_mode):
                    big[os.fsdecode(raw)] = [st.st_size, st.st_mtime_ns]
            its = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            git("read-tree", head, **its)
            git("update-index", "--force-remove", "-z", "--stdin", **its, data=b"".join(x + b"\0" for x in linked))
            git("update-index", "--add", "--remove", "-z", "--stdin", **its,
                data=b"".join(x + b"\0" for x in names if x not in linked and os.fsdecode(x) not in big))
            tree = git("write-tree", **its).decode().strip()
            if tree == git("rev-parse", f"{head}^{{tree}}").decode().strip():
                return 0, "", big
            return 0, git("commit-tree", tree, "-p", head, "-m", "ccx: the files as they were").decode().strip(), big
    except subprocess.CalledProcessError as e:
        return e.returncode, "", big


def marks_of(repo: Path, marks: dict) -> dict[str, str | list]:
    """The marks of the same files as they are now, each of the same kind as before; a file that is gone is left out."""
    out = {}
    outside = behind_link(repo, [unquoted(n) for n in marks])
    for n, was in marks.items():
        try:
            if was is not None and unquoted(n) not in outside:
                out[n] = _mark(repo / unquoted(n), isinstance(was, str))
            elif _was_behind(was):
                out[n] = _mark_behind(repo / unquoted(n))
        except (OSError, ValueError):
            pass
    return out


def _marks_for_next(snap: dict, ended: dict | None) -> None:
    """A run that goes on from another one inherits its marks. A file that run left alone and someone changed after it
    ended (`ended`: the marks at its end) gets the mark it has now: that edit is not the sub-agent's."""
    start = snap.get("untracked_marks")
    if isinstance(start, dict) and isinstance(ended, dict):
        left_alone = {n: m for n, m in start.items() if m is not None and ended.get(n) == m}
        now = marks_of(Path(snap["repo"]), left_alone)
        snap["untracked_marks"] = {**start, **{n: now.get(n) for n in left_alone}}


def untracked_changed(snap: dict) -> dict[str, str]:
    """{path: "changed" | "gone"} of the files that were untracked at the start, are not in git's index now either and
    are not as they were (#1558). Empty for a snapshot of an older ccx, which kept only their names. One the run left
    alone (its mark at the end is the one at the start) is not in it, whoever changed it since."""
    marks, taken = snap.get("untracked_marks"), snap.get("taken")
    if not isinstance(marks, dict) or not isinstance(taken, (int, float)):
        return {}
    repo, out = Path(snap["repo"]), {}
    ended = snap.get("end_marks")
    left_alone = {n for n, m in marks.items() if m is not None and isinstance(ended, dict) and ended.get(n) == m}
    names = {raw: unquoted(raw) for raw in snap.get("untracked") or [] if _readable(raw) and raw not in left_alone}
    outside = behind_link(repo, list(names.values()))
    for raw, n in names.items():
        if n.startswith(".ccx/"):
            continue
        was = marks.get(raw)
        if was is None and raw in marks:
            continue
        if n in outside and not _was_behind(was):   # its folder is a link now: the file that was there is gone
            out[n] = "gone"
            continue
        try:
            if n in outside:
                if _mark_behind(repo / n) != was:
                    out[n] = "changed"
            elif was is None:
                st = os.lstat(undo_path(repo / n))
                if stat.S_ISREG(st.st_mode) and st.st_mtime > taken:
                    out[n] = "changed"
            elif _mark(repo / n, isinstance(was, str)) != was:
                out[n] = "changed"
        except (FileNotFoundError, NotADirectoryError):
            out[n] = "gone"
        except (OSError, ValueError):
            out[n] = "changed"                      # it could be read at the start
    if out:                                         # one in the index now is told by git's own diff
        rc, tracked = _git_z(repo, "ls-files", "--cached", "--full-name")
        if rc == 0:
            for n in tracked:                       # but not of one that was added and then deleted
                if out.get(n) == "changed":
                    del out[n]
    return out


def left_as_it_was(snap: dict, names: set[str]) -> set[str]:
    """Those of `names`, which git did not track at the start, that have the text they had then: the run did no more than
    add them to git, and what somebody changed after it is not the run's. One of which nothing can be told is not in it."""
    marks, ended, repo = snap.get("untracked_marks"), snap.get("end_marks"), Path(snap["repo"])
    if not isinstance(marks, dict):
        return set()
    out, outside = set(), behind_link(repo, list(names))
    for raw, was in marks.items():
        if was is None or not _readable(raw) or (n := unquoted(raw)) not in names or n in outside:
            continue
        try:
            if isinstance(ended, dict) and ended.get(raw) == was or _mark(repo / n, isinstance(was, str)) == was:
                out.add(n)
        except (OSError, ValueError):
            pass
    return out


def untracked_by_run(snap: dict) -> dict[str, bool]:
    """{path: is it still as the run left it} of the files untracked before a finished run that it changed or removed,
    by the marks at its start and at its end. One without a mark is not in it: nothing can be told about it."""
    start, ended = snap.get("untracked_marks"), snap.get("end_marks")
    if not isinstance(start, dict) or not isinstance(ended, dict):
        return {}
    ours = {n: m for n, m in start.items() if m is not None and _readable(n) and ended.get(n) != m}
    now = marks_of(Path(snap["repo"]), ours) if ours else {}
    return {unquoted(n): now.get(n) == ended.get(n) for n in ours}
