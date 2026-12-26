"""What lies in the project folder and git does not have, where a merge is about to put something. Git takes a file that it is
told to ignore for worthless and writes over it, and in a merge that makes a commit `--no-overwrite-ignore` does not change
that; so ccx looks before it lets git write. Whatever cannot be told is None here, and then nothing is to be written."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from .runners import git_exe, real_objects
from .untracked import blocked_parents, undo_path

FOLDER = "160000"                           # the mode of a repository of its own: a folder that is there already stays as it is


class _Unknown(Exception):
    """Git, or the disk, does not say."""


def by_merge(repo: Path, theirs: str) -> list[str] | None:
    """The files and folders that merging the commit `theirs` into what is checked out would write over and that git could not
    give back."""
    def look(top):
        try:                                                   # 1: with conflicts, and the merge writes those files too
            tree = _z(top, "merge-tree", "--write-tree", "-z", "--name-only", "--no-messages", "HEAD", theirs, fine=(0, 1))[0]
        except (_Unknown, IndexError):
            return _by_hand(top, theirs)                       # git before 2.38
        return _added(top, "HEAD", tree)
    return _told(repo, look)


def by_tree(repo: Path, ours: str, new: str) -> list[str] | None:
    """The same for a checkout that goes from the tree `ours` to the tree `new`."""
    return _told(repo, lambda top: _added(top, ours, new))


def _told(repo: Path, look) -> list[str] | None:
    try:                                                       # the project may be a folder of a bigger repository
        top = Path(_run(repo, "rev-parse", "--show-toplevel").removesuffix("\n"))
        return [os.fsencode(n).decode("utf-8", "replace") for n in _there(top, look(top))]
    except (_Unknown, OSError):
        return None


def _run(at: Path, *args: str, fine=(0,)) -> str:
    r = subprocess.run([git_exe(at), *args], cwd=at, capture_output=True, stdin=subprocess.DEVNULL, env=real_objects())
    if r.returncode not in fine:
        raise _Unknown
    return os.fsdecode(r.stdout)                               # names that are no UTF-8 too


def _z(at: Path, *args: str, fine=(0,)) -> list[str]:
    return [x for x in _run(at, *args, fine=fine).split("\0") if x]


def _changed(top: Path, a: str, b: str, *how: str) -> dict[str, str]:
    """{name: its mode in b} of what differs."""
    rows = _z(top, "diff-tree", "-r", "-z", "--raw", *(how or ("--no-renames",)), a, b)
    return {name: said.split()[1] for said, name in zip(rows[::2], rows[1::2])}


def _added(top: Path, ours: str, new: str) -> dict[str, str]:
    return _changed(top, ours, new, "--no-renames", "--diff-filter=A")


def _by_hand(top: Path, theirs: str) -> dict[str, str]:
    """Where a merge may put a file that is not in HEAD, for a git that does not work the merge out beforehand: rather a place
    too many, as only one where something lies counts."""
    base = _z(top, "merge-base", "HEAD", theirs)[0].strip()
    names, had = _changed(top, base, theirs, "--no-renames", "--diff-filter=d"), set(_z(top, "ls-tree", "-r", "-z", "--name-only", "HEAD"))
    moved, rows = set(), _z(top, "diff-tree", "-r", "-z", "--name-status", "-M", "--diff-filter=R", base, "HEAD")
    for old, new in zip(rows[1::3], rows[2::3]):               # git puts what is new in a folder into the one that this became
        a, b = old.split("/")[:-1], new.split("/")[:-1]
        while a and a != b:
            moved.add(("/".join(a) + "/", "/".join([*b, ""])))
            if not b or a[-1] != b[-1]:
                break
            a, b = a[:-1], b[:-1]
    for n, mode in list(names.items()):
        names.update({new + n[len(old):]: mode for old, new in moved if n.startswith(old)})
    for n in {*names, *(p.as_posix() for n in names for p in Path(n).parents if p.name)}:      # the two sides of a conflict
        names.update({f"{n}~HEAD": "", f"{n}~{theirs}": ""})
    return {n: mode for n, mode in names.items() if n not in had}


def _there(top: Path, new: dict[str, str]) -> list[str]:
    """What is on disk where these files are to go, and is not git's."""
    above = blocked_parents(top, [*new], strict=True)
    found = {n: _folder(top, n) for n in new if not any(n.startswith(b + "/") for b in above) and _look(top / n)}
    found = {n: folder for n, folder in found.items() if not (folder and new[n] == FOLDER)}
    if not above and not found:
        return []
    exact, spelled = set(_z(top, "ls-files", "-z")), {}
    for n in exact:
        spelled.setdefault(n.casefold(), []).append(n)

    def its(n: str) -> bool:                                   # also a.txt for A.txt, where the disk takes the two for one
        return n in exact or any((a := _look(top / n)) and (b := _look(top / x)) and os.path.samestat(a, b)
                                 for x in spelled.get(n.casefold(), ()))
    out = {b for b in above if not its(b)}
    for n, folder in found.items():
        out |= _first_not(top, n, its) if folder else set() if its(n) else {n}
    return sorted(out)


def _look(f: Path) -> os.stat_result | None:
    try:
        return os.lstat(undo_path(f))
    except (FileNotFoundError, NotADirectoryError):
        return None


def _folder(top: Path, n: str) -> bool:
    """Is this a real folder, no link and no Windows junction?"""
    st = _look(top / n)
    return bool(st) and stat.S_ISDIR(st.st_mode) and not blocked_parents(top, [n + "/."], strict=True)


def _first_not(top: Path, folder: str, its) -> set[str]:
    """One file in this folder that is not git's, or none: the folder goes when a file is to take its place."""
    for x in sorted(os.listdir(undo_path(top / folder))):
        n = f"{folder}/{x}"
        if other := _first_not(top, n, its) if _folder(top, n) else set() if its(n) else {n}:
            return other
    return set()
