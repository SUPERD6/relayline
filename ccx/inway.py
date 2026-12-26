"""What lies in the project folder and git does not have, where a merge is about to put something. Git takes a file that it is
told to ignore for worthless and writes over it, and in a merge that makes a commit `--no-overwrite-ignore` does not change
that; so ccx looks before it lets git write. Whatever cannot be told is None here, and then nothing is to be written."""
from __future__ import annotations

import errno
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
    except (_Unknown, OSError, ValueError):                    # ValueError: a name that Windows cannot have
        return None


def _run(at: Path, *args: str, fine=(0,)) -> str:
    r = subprocess.run([git_exe(at), *args], cwd=at, capture_output=True, stdin=subprocess.DEVNULL, env=real_objects())
    if r.returncode not in fine:
        raise _Unknown
    return os.fsdecode(r.stdout)                               # names that are no UTF-8 too


def _z(at: Path, *args: str, fine=(0,)) -> list[str]:
    return [x for x in _run(at, *args, fine=fine).split("\0") if x]


def _changed(top: Path, a: str, b: str) -> dict[str, tuple[str, str]]:
    """{name: (its mode in a, its mode in b)} of what differs and is in b."""
    rows = _z(top, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--diff-filter=d", a, b)
    return {name: (said.split()[0][1:], said.split()[1]) for said, name in zip(rows[::2], rows[1::2])}


def _added(top: Path, ours: str, new: str) -> dict[str, str]:
    """{name: mode} of what is new, and of what takes the place of a submodule: git deletes that folder with all that is in it."""
    return {n: mode for n, (was, mode) in _changed(top, ours, new).items() if was in ("000000", FOLDER) and was != mode}


def _by_hand(top: Path, theirs: str) -> dict[str, str]:
    """Where a merge may put a file that is not in HEAD, for a git that does not work the merge out beforehand: rather a place
    too many, as only one where something lies counts."""
    had = {n: said.split()[0] for said, _, n in (x.partition("\t") for x in _z(top, "ls-tree", "-r", "-z", "HEAD"))}
    names: dict[str, str] = {}
    for base in _run(top, "merge-base", "--all", "HEAD", theirs, fine=(0, 1)).split():        # none: git does not merge the two
        new = {n: mode for n, (_, mode) in _changed(top, base, theirs).items()}
        names |= new | _moved(top, base, "HEAD", new) | _moved(top, base, theirs, had)
    for n in {*names, *(p.as_posix() for n in names for p in Path(n).parents if p.name)}:      # the two sides of a conflict
        names.update({f"{n}~HEAD": "", f"{n}~{theirs}": ""})
    return {n: mode for n, mode in names.items() if had.get(n, FOLDER) == FOLDER and had.get(n) != mode}


def _moved(top: Path, base: str, side: str, names: dict[str, str]) -> dict[str, str]:
    """Where git puts these files when `side` gave their folder another name: what is new in it goes there too."""
    out, rows = {}, _z(top, "diff-tree", "-r", "-z", "--name-status", "-M", "-l0", "--diff-filter=R", base, side)
    folders = set()
    for old, new in zip(rows[1::3], rows[2::3]):
        a, b = old.split("/")[:-1], new.split("/")[:-1]
        while a and a != b:
            folders.add(("/".join(a) + "/", "/".join([*b, ""])))
            if not b or a[-1] != b[-1]:
                break
            a, b = a[:-1], b[:-1]
    for old, new in folders:
        out.update({new + n[len(old):]: mode for n, mode in names.items() if n.startswith(old)})
    return out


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
        out |= _not_gits(top, n, its) or set() if folder else set() if its(n) else {n}
    return sorted(out)


def _look(f: Path) -> os.stat_result | None:
    try:
        return os.lstat(undo_path(f))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        if e.errno == errno.ENAMETOOLONG:                      # then nothing has that name
            return None
        raise


def _folder(top: Path, n: str) -> bool:
    """Is this a real folder, no link and no Windows junction?"""
    st = _look(top / n)
    return bool(st) and stat.S_ISDIR(st.st_mode) and not blocked_parents(top, [n + "/."], strict=True)


def _not_gits(top: Path, folder: str, its) -> set[str] | None:
    """All in this folder that is not git's, which goes when a file is to take the folder's place. Nothing there is git's: "folder/".
    None: there is no file in it at all."""
    out, whole, some = set(), True, False
    for x in sorted(os.listdir(undo_path(top / folder))):
        n = f"{folder}/{x}"
        if (got := _not_gits(top, n, its) if _folder(top, n) else set() if its(n) else {n}) is not None:
            out, some = out | got, True
            whole = whole and bool(got) and got <= {n, n + "/"}
    return None if not some else {folder + "/"} if whole else out
