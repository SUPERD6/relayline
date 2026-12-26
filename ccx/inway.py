"""What lies in the project folder and git does not have, where a merge is about to put something. Git takes a file that it is
told to ignore for worthless and writes over it, and in a merge that makes a commit `--no-overwrite-ignore` does not change
that; so ccx looks before it lets git write."""
from __future__ import annotations

import os
from pathlib import Path

from . import autonomy
from .untracked import _git_z, _real_folder, blocked_parents, undo_path


def by_merge(repo: Path, ours: str, theirs: str) -> list[str] | None:
    """The files and folders that merging the commit `theirs` into `ours`, which is checked out, would write over and that git
    could not give back; None when git cannot tell what it would write."""
    rc, out = _git_z(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs)
    if rc in (0, 1) and out:                                   # 1: with conflicts, and the merge writes those files too
        return by_tree(repo, ours, out[0])
    rc, out = _git_z(repo, "diff", "--name-only", "--no-renames", "--diff-filter=A", f"{ours}...{theirs}")      # git before 2.38
    return _there(repo, out) if rc == 0 else None


def by_tree(repo: Path, ours: str, new: str) -> list[str] | None:
    """The same for a checkout that goes from the tree `ours` to the tree `new`."""
    rc, out = _git_z(repo, "diff-tree", "-r", "--name-only", "--no-renames", "--diff-filter=A", ours, new)
    return _there(repo, out) if rc == 0 else None


def _there(repo: Path, new: list[str]) -> list[str] | None:
    """What is on disk where these files are to go, and is not git's."""
    if not new:
        return []
    rc, top = autonomy._git(repo, "rev-parse", "--show-toplevel")     # the project may be a folder of a bigger repository
    if rc or not top:
        return None
    repo = Path(top)
    above = blocked_parents(repo, new)
    found = [n for n in new if not any(n.startswith(b + "/") for b in above) and os.path.lexists(undo_path(repo / n))]
    if not above and not found:
        return []
    rc, tracked = _git_z(repo, "ls-files")
    if rc:
        return None
    exact, spelled = set(tracked), {}
    for n in tracked:
        spelled.setdefault(n.casefold(), []).append(n)

    def its(n: str) -> bool:                                   # also a.txt for A.txt, where the disk takes the two for one
        return n in exact or any(_same(repo / n, repo / x) for x in spelled.get(n.casefold(), ()))
    out = [b for b in above if not its(b)]
    for n in found:
        if _real_folder(os.lstat(undo_path(repo / n))):
            out += _first_not(repo, n, its)
        elif not its(n):
            out.append(n)
    return sorted(set(out))


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samestat(os.lstat(undo_path(a)), os.lstat(undo_path(b)))
    except OSError:
        return False


def _first_not(repo: Path, folder: str, its) -> list[str]:
    """One file in this folder that is not git's, or none: the folder goes when a file is to take its place."""
    top = undo_path(repo / folder)

    def stop(e: OSError):
        raise e
    try:
        for at, folders, files in os.walk(top, onerror=stop):
            rel = Path(folder, os.path.relpath(at, top)).as_posix()
            links = [x for x in folders if not _real_folder(os.lstat(os.path.join(at, x)))]
            if other := [n for x in (*files, *links) if not its(n := f"{rel}/{x}")]:
                return other[:1]
    except OSError:
        return [folder]                                        # what is in it cannot be told
    return []
