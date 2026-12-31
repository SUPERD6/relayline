"""What a person's approval was given for, read again before a piece lands: the queue item, its runs, and the worktree's
contents. `accept` asks this at the moment it merges; ccx/grant_actions.py takes the same reading when it asks the person."""
from __future__ import annotations

import time
from pathlib import Path

from . import autonomy, grants, ledger, queue as wq, workspace

TREE_TIMEOUT_S = 60


def _record(p, rid, *, merge=False):
    try:
        rec = ledger.load_run(p, rid)
    except FileNotFoundError:
        if merge:  # The preflight refuses a missing run. Losing one also invalidates an earlier grant.
            return {"id": rid, "missing": True}
        raise
    return {"id": rid, "state": rec.get("state"), "verdict": rec.get("verdict"),
            "hash": grants.content_hash({}, rec)}


def _tree(root, *, include_ccx=False):
    start = time.monotonic()
    tree = workspace.full_tree(root, timeout=TREE_TIMEOUT_S, include_ccx=include_ccx)
    if not tree:
        if time.monotonic() - start >= TREE_TIMEOUT_S:
            raise ValueError(f"working tree read timed out after {TREE_TIMEOUT_S}s at {root}")
        raise ValueError(f"cannot read working tree at {root} (timeout {TREE_TIMEOUT_S}s)")
    return tree


def _metadata(p, it, merge):
    if it is None:
        return {"missing": True}
    runs = dict.fromkeys(filter(None, (it.get("run"), it.get("latest_run"), it.get("newer_run"))))
    return {"title": it.get("title"), "status": it["status"], "item": grants.content_hash({}, it),
            "runs": [_record(p, rid, merge=merge) for rid in runs]}


def _source(root, it, merge):
    if not it:
        return {}
    wt = Path(it.get("worktree") or root)
    if not wt.exists():
        return {"tree": "missing"}
    # A removed linked worktree inside a repository may have left an ordinary directory.
    folders = (wt,) if it.get("worktree") else (wt, *wt.parents)
    if not any((d / ".git").exists() for d in folders):
        return {"tree": "not_git"}
    data = {"tree": _tree(wt, include_ccx=merge and bool(it.get("worktree")))}
    if merge and it.get("worktree"):
        branch, _, head = autonomy._confirmed(wt)
        rc, dirty = autonomy._git(wt, "status", "--porcelain", "--untracked-files=all")
        if rc:
            raise ValueError("cannot read worktree status")
        data.update(branch=branch, head=head, dirty=bool(dirty))
    return data


def _items(p, root, ids, merge):
    items = wq.load(root)["items"]
    named = {i: items[i].copy() for i in ids if i in items}
    return items, wq.judged(p, {"items": named}, also=() if merge else ids)["items"]


def merge_change(p, root, it, pin, *, check_source=False):
    """Compare only this piece: earlier landings advance the destination and settle dependencies."""
    i = it["id"]
    try:
        if grants.content_hash({}, it) != pin.get("item"):
            return "the planned queue item changed after approval"
        if check_source:
            source = _source(root, it, True)
            if not source.items() <= pin.items():
                return "the approved worktree contents or branch changed before landing"
        _, items = _items(p, root, [i], True)
        now = _metadata(p, items.get(i), True)
        if not now.items() <= pin.items():
            return "the approved queue item or run record changed"
    except (ValueError, OSError) as exc:
        return f"could not recheck the approved piece: {exc}"
    return None
