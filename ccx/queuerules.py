"""What the queue commands and a person's one-time grants must decide the same way: which project's queue is meant, whether
a piece reads or writes, whether it may be started again, what is written down when a person settles it and what is said
after."""
from __future__ import annotations

import os
from pathlib import Path

from . import decisions, ledger, project, queue as wq
from .config import paths
from .modes import resolve_mode


def _root(a) -> Path:
    root = project.find_root(Path(a.cwd) if getattr(a, "cwd", None) else None)
    if root:
        return root
    return Path(getattr(a, "cwd", None) or os.getcwd())


def _mode(it: dict) -> dict:
    """An item's read/write mode, decided the same way when `q run` counts its writers and when it runs: from its
    own words (task-split's title for a piece without a brief), never from SPLIT_HINT, whose "JSON list" read as
    analysis and made a plain "Disk backend" piece read-only."""
    return resolve_mode(it.get("mode"), it.get("mode_from") or it.get("brief", ""))


def _check_retry_options(retry, force, reason) -> None:
    if retry is not None:
        if not force or not (reason or "").strip() or len(reason.splitlines()) != 1:
            raise ValueError("retry needs --force and --reason with one non-empty line")
    elif reason is not None:
        raise ValueError("--reason requires --retry ID")


def _check_retry(q: dict, i: str, gate: bool) -> None:
    it = q["items"].get(i)
    if it:
        decisions.require_answered(it)
    if not it or it["status"] != "failed" or it.get("verdict") is False:
        raise ValueError(f"{i} is not a failed dispatch")
    if wq.children(q, i):
        raise ValueError(f"{i} is a split parent; retry its failed child instead (see ccx q tree)")
    candidate = {**it, "status": "todo"}
    view = {**q, "items": {**q["items"], i: candidate}}
    if candidate not in wq.ready(view, gate):
        raise ValueError(f"{i} is not ready to retry")


def settlement(root: Path, it: dict, ok: bool, loose: list[str]) -> dict:
    i = it["id"]
    settled = wq.verdict_fields(it, ok)
    if ok and it.get("worktree") and not it.get("merged"):
        from .accept import _top, branch_landed, landed_head
        from .landing import landing_busy
        if it["status"] == "unverified" or wq.awaiting_merge(it):
            head = landed_head(root, it)
            if head:
                settled["merged"] = head
            else:
                loose.append(i)
        elif landing_busy(paths(), _top(root)) or not branch_landed(root, it):
            loose.append(i)             # in the branch now, but a running accept may still take it back
    return settled


def _note_for(note: str, i: str, items: dict) -> bool:
    """Does `q1: tests pass` (or `1: ...`) speak of piece i?"""
    head, sep, _ = note.partition(":")
    return bool(sep) and wq.norm_id(head, items) == i


def _run_record(p, run_id: str) -> dict | None:
    """The record ccx wrote for run_id, if any (None when it was never written or cannot be read)."""
    try:
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except Exception:  # noqa: BLE001
        return None


def done_notes(p, q: dict, ids: list[str], ok: bool, notes: list[str]) -> dict[str, str]:
    """{id: the note kept with its verdict}. One id: every --note, joined (as before). Several ids accepted at
    once: each needs evidence of its own, its run's passed check or review, or a `--note "<id>: why"` naming it;
    otherwise nothing is recorded and the ones without are named."""
    from .accept import evidence
    items = q["items"]
    unknown = [i for i in ids if i not in items]
    if unknown:
        raise ValueError(f"no piece {', '.join(unknown)} in this queue (`ccx q ls` lists them)")
    for i in ids:  # Check the whole batch before recording any verdict.
        decisions.require_answered(items[i])
    if len(ids) == 1:
        return {ids[0]: " ".join(notes)}
    out, lacking = {}, []
    for i in ids:
        own = [n.partition(":")[2].strip() for n in notes if _note_for(n, i, items)]
        run_id = items[i].get("latest_run") or items[i].get("run")
        rec = _run_record(p, run_id) if run_id else None
        ev = evidence(rec) if rec else None
        if ok and not own and not ev:
            lacking.append(i)
        out[i] = "; ".join(own) or (ev or "")
    if lacking:
        raise ValueError(f"accepting several pieces at once needs evidence for each: {', '.join(lacking)} had no "
                         "passed check or review; add --note \"<id>: what you checked\" for each (nothing was "
                         "recorded)")
    return out


def finish_done(root: Path, ids: list[str], loose: list[str]) -> dict:
    out = {"id": ids[0]} if len(ids) == 1 else {"ids": ids}
    if loose:   # recorded as asked; but their work is still only on their branches
        from .accept import merge_running
        out["not_merged"] = {"ids": loose, "next": merge_running(root, loose) or (
            "their branches are not in the checked-out branch: land them with `ccx q accept " + " ".join(loose) + "`")}
    out.update(wq.settle(root))
    from .ability import after_verdict
    after_verdict(paths())
    return out
