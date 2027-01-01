"""The files a run changed and its agent did not say so."""
from __future__ import annotations

import os

from .folders import LEFT_OUT
from .review import _norm, _unclaimed, own_words
from .timeouts import _names, unnamed
from .workspace import full_tree, git_base


def left_unsaid(p, record: dict, snap: dict | None) -> list[str]:
    """What git sees changed that the agent's own, finished list leaves out, nor do the lists of the runs it goes on from, as far
    as their changes are in the same diffstat. `not_said` is for a list that cannot be the whole one. Not what a tool makes again
    by itself (`__pycache__/`), nor the old name of a file whose new one it gave. Who wrote such a file is not known: the check,
    or somebody else in the same folder, can have."""
    if not snap or record.get("kind") == "timeout" or record.get("files_by_git"):
        return []
    try:
        said, alone, listed = own_words(p, record if snap.get("chain_from") else {**record, "resumed_from": None})
        if not (alone and listed):
            return []
        files, idle = unnamed(snap, str(record.get("cwd") or snap["repo"]), sorted(said))
        files = [f for f in files if not any(f"/{made}" in f"/{f}" for made in LEFT_OUT)]
        idle = [x for x in idle if not _is_here(x, str(record.get("cwd") or ""), str(snap["repo"]))]
        files = _unclaimed(files, {_norm(x) for x in idle})     # a name given from another folder
        gone = {f for f in files if not os.path.lexists(os.path.join(snap["repo"], f))}
        moved = {old for old, new in (_renamed(snap) if gone else {}).items() if old in gone and new not in files}
        return [f for f in files if f not in moved]
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        return []


def _is_here(name: str, *folders: str) -> bool:
    """Is that a file of this work, which did not change? Then it stands for no other. A whole path is not opened."""
    return not name.startswith(("/", "\\")) and not os.path.isabs(name) and any(
        os.path.lexists(os.path.join(f, name)) for f in folders if f)


def _renamed(snap: dict) -> dict[str, str]:
    """{old name: new name} since the snapshot, a new file nobody told git of included."""
    tree = full_tree(snap["repo"], timeout=30)
    at = _names(snap, "diff", "--name-status", "-z", "-M", "--diff-filter=R", git_base(snap), tree, "--", ".", ":(exclude).ccx") if tree else []
    return dict(zip(at[1::3], at[2::3]))
