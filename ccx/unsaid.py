"""The files a run changed and its agent did not say so."""
from __future__ import annotations

import os
import subprocess
from collections import Counter

from .folders import LEFT_OUT
from .review import _norm, _unclaimed, own_words
from .timeouts import _ask, key, unnamed
from .workspace import git_base

READ, READ_ALL = 1_000_000, 20_000_000        # bytes of one file, and of all that are gone, looked at to see what was renamed
ALIKE = 30              # so many files that are gone are held against as many new ones, when none is the very same


def left_unsaid(p, record: dict, snap: dict | None) -> list[str]:
    """What git sees changed that the agent's own, finished list leaves out, nor do the lists of the runs it goes on from, as far
    as their changes are in the same diffstat. `not_said` is for a list that cannot be the whole one. Not what a tool makes again
    by itself (`__pycache__/`), nor the old name of a file whose new one it gave. Who wrote such a file is not known: the check,
    or somebody else in the same folder, can have."""
    if not snap or record.get("kind") == "timeout" or record.get("files_by_git"):
        return []
    try:
        said, alone, listed = own_words(p, record, snap.get("chain_from") or record.get("run_id"))
        if not (alone and listed):
            return []
        top = str(snap["repo"])
        cwd = str(record.get("cwd") or top)
        files, named, idle = unnamed(snap, cwd, sorted(said))
        files = [f for f in files if not any(f"/{made}" in f"/{f}" for made in LEFT_OUT)]
        around = {key(at, x) for x in idle for at in (cwd, top)} - {key(top, "."), key(cwd, ".")}
        files = [f for f in files if not any(_holds(x, k) or _holds(k, x) for k in [key(top, f)] for x in around)]
        idle = [x for x in idle if not _is_here(x, cwd, top)]
        files = _unclaimed(files, {_norm(x) for x in idle})     # a name given from another folder
        gone = [f for f in files if not os.path.lexists(os.path.join(top, f))]
        try:
            moved = _renamed(snap, gone, named) if gone and named else set()
        except (OSError, ValueError, subprocess.SubprocessError):       # a file that is held, a git that takes too long: both names then
            moved = set()
        return [f for f in files if f not in moved]
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        return []


def _holds(folder: str, name: str) -> bool:
    """It named the whole folder; or a file in a repository inside this one, of which git only says the folder."""
    return name.startswith(folder.rstrip(os.sep) + os.sep)


def _is_here(name: str, *folders: str) -> bool:
    """Is that a file of this work, which did not change? Then it stands for no other. A whole path is not opened."""
    return not name.startswith(("/", "\\")) and not os.path.isabs(name) and any(
        os.path.lexists(os.path.join(f, name)) for f in folders)


def _renamed(snap: dict, gone: list[str], named: list[str]) -> set[str]:
    """Those of `gone` that are there again under a new name the agent gave: the same text, else most of its lines. Only these
    files are read, and nothing is written."""
    repo, base = str(snap["repo"]), git_base(snap)
    was = _texts(repo, base, gone)
    there = _sizes(repo, base, named) if was else {}
    new = {f: text for f in named if f not in there and (text := _text_now(os.path.join(repo, f))) is not None}
    found, by_text = set(), {}
    for f, text in new.items():
        by_text.setdefault(text, []).append(f)
    for f, text in was.items():
        if by_text.get(text):
            del new[by_text[text].pop()]
            found.add(f)
    left = [f for f in was if f not in found]
    if len(left) <= ALIKE and len(new) <= ALIKE:
        for f in left:
            best = max(new, key=lambda n: _alike(was[f], new[n]), default=None)
            if best is not None and _alike(was[f], new[best]) >= 0.5:
                del new[best]
                found.add(f)
    return found


def _alike(a: tuple[bytes, ...], b: tuple[bytes, ...]) -> float:
    return (Counter(a) & Counter(b)).total() / max(len(a), len(b), 1)


def _text_now(path: str) -> tuple[bytes, ...] | None:
    if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > READ:
        return None
    with open(path, "rb") as f:
        return tuple(f.read(READ + 1).splitlines())


def _sizes(repo: str, base: str, names: list[str]) -> dict[str, int]:
    """{name: its size} of those that were there at `base`."""
    names = [n for n in names if "\n" not in n]
    said = _ask(repo, "cat-file", "--batch-check=%(objectsize)", said="".join(f"{base}:{n}\n" for n in names)).stdout
    return {n: int(x) for n, x in zip(names, said.splitlines()) if x.isdigit()}


def _texts(repo: str, base: str, names: list[str]) -> dict[str, tuple[bytes, ...]]:
    """{name: its lines} at `base`; not of a big file, nor of more than READ_ALL together."""
    ask, total = {}, 0
    for n, size in _sizes(repo, base, names).items():
        if size <= READ and total + size <= READ_ALL:
            ask[n], total = size, total + size
    out = _ask(repo, "cat-file", "--batch=%(objectsize)", said="".join(f"{base}:{n}\n" for n in ask)).stdout if ask else b""
    found, at = {}, 0
    for n, size in ask.items():                     # "<size>\n<text>\n" for each
        at = out.index(b"\n", at) + 1
        found[n] = tuple(out[at:at + size].splitlines())
        at += size + 1
    return found
