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
        elif landing_busy(paths(), _top(root)):
            loose.append(i)             # in the branch now, but a running accept may still take it back
        elif cut := cut_off(root, it):
            settled.update(cut)
            loose.append(i)
        elif not branch_landed(root, it):
            loose.append(i)
    return settled


def cut_off(root: Path, it: dict) -> dict:
    """#1521: what a yes to a piece writes besides when a cut-off accept left its merge unchecked: the yes is to the
    work, so what waits on it goes on waiting for the merge. {} when there is no such merge."""
    from . import unfinished
    from .accept import _top
    if not it.get("worktree") or it.get("merged") or not unfinished.of_piece(paths(), root, _top(root), it):
        return {}
    return {"verified_run": it.get("run")}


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
        from .accept import merge_not_recorded
        out["not_merged"] = {"ids": loose, "next": merge_not_recorded(root, loose) or (
            "their branches are not in the checked-out branch: land them with `ccx q accept " + " ".join(loose) + "`")}
    out.update(wq.settle(root))
    from .ability import after_verdict
    after_verdict(paths())
    return out


def check_run_verdict(record: dict, p=None) -> None:
    """Call before a verdict is written: raises when `record_run_verdict` could not read the queue it has to update."""
    for root, item_id in _verdict_queues(record):
        it = wq.items_or(root, "so the verdict was not written").get(item_id, {})
        if record.get("run_id") in (it.get("run"), _settled(it)) or _redone(p, record, it)[0]:
            return


def _verdict_queues(record: dict) -> list[tuple[Path, str]]:
    """(folder, item id) of each queue that may hold the piece this run was started for."""
    from .gitpaths import worktree_repo

    label, cwd = record.get("label") or "", record.get("cwd")
    if not isinstance(label, str) or not label.startswith("q:") or not cwd or not record.get("run_id"):
        return []
    repo = worktree_repo(cwd)
    roots = dict.fromkeys((repo, Path(cwd), Path.cwd() if repo else None))
    return [(root, label[2:]) for root in roots if root is not None and wq._file(root).is_file()]


def _redo_of(p, record: dict, first: str | None) -> tuple[bool, str | None]:
    """(is this run a resume of `first`, directly or through other resumes (a fix round is one too)?, why that cannot
    be told). Not one that only goes on in the same session with a new piece (`continued`)."""
    up, left = record, 50
    while first and not up.get("continued") and left:
        parent, left = up.get("resumed_from"), left - 1
        if not isinstance(parent, str) or parent == first:
            return parent == first, None
        if not p:
            break
        up, why = ledger.look_record(p.runs / parent / "run.json")
        if up is None:
            return False, (f"there is no record of run {parent} any more" if why == ledger.MISSING
                           else ledger.cannot_read(parent))
    return False, None


def _settled(it: dict) -> str | None:
    """The run a piece was settled with; an item of an older ccx may not name it."""
    return it.get("verdict_run") or it.get("run")


def _redone(p, record: dict, it: dict) -> tuple[bool, str | None]:
    """_redo_of the run a rejected piece was settled with, or of its first run (#1652: started again from there);
    nothing else has a repair."""
    if it.get("verdict") is not False:
        return False, None
    redo, unknown = _redo_of(p, record, _settled(it))
    return (True, None) if redo or it.get("run") and _redo_of(p, record, it["run"])[0] else (False, unknown)


def _newer(p, root: Path, item_id: str, rid: str) -> str | None:
    """#1652: the run that speaks for a rejected piece when it is not `rid`, the one a yes was given to: the same
    answer as `ccx q accept`. None too when that cannot be told."""
    found = wq.judge_runs(p, wq.load(root), [item_id], dry_run=True).get(item_id) if p else None
    return found.target if found and not found.error and found.target != rid else None


def record_run_verdict(record: dict, *, granted: bool = False, p=None) -> dict | None:
    """Persist an explicit verify on the piece of that run: one still unverified, or a later change of the verdict it
    was settled with (by verify or, #1626, by `q done` / the workbench, then without calling it verified: what that
    accept said about its merge stays), or the first word on a resume of the run it was rejected with. The answer is
    None, or what the receipt adds: `not_merged`, what to do when a merge was left out because another one is running;
    `not_updated`, see settle; also when a yes may belong to a repair, but a run between cannot be read."""
    rid, unsure = record.get("run_id"), None
    for root, item_id in _verdict_queues(record):
        from .accept import landed_head
        if granted:
            before = wq.load(root)["items"].get(item_id, {})
            head = (landed_head(root, before) if before.get("run") == rid and record["verdict"]["ok"]
                    and before.get("worktree") and not before.get("merged") else None)
        with wq._lock(root):
            it = wq.load(root)["items"].get(item_id, {})
            settled, (redo, unknown) = _settled(it), _redone(p, record, it)
            if rid not in (it.get("run"), settled) and not redo:
                if unknown and it["status"] == "done" and record["verdict"]["ok"]:
                    unsure = unsure or {"not_updated": {       # `ccx q done` cannot confirm the piece either
                        "why": f"{unknown}, so ccx cannot tell whether {rid} repairs {item_id} in {root}",
                        "next": f"the verdict on the run is written; {item_id} stays rejected. If that record cannot be "
                                "brought back, queue the work again as a new piece; once it can be read, give the "
                                f"verdict again: ccx verify {rid} --ok 1"}}
                continue                                       # the piece of this run may be in the next folder's queue
            done = it["status"] == "done"
            verified = it.get("run") == rid and (it["status"] == "unverified" or done and it.get("verified_run") == rid
                                                 and it.get("verdict_run", rid) == rid)
            if not verified and not (done and it.get("verdict") is not None and (settled == rid or redo)):
                return None
            if (record["verdict"]["ok"] and it.get("verdict") is False
                    and (new := _newer(p, root, item_id, rid))):
                return {"not_updated": {
                    "why": f"{new} is a newer run of {item_id} in {root}, and that one is what the piece is now",
                    "next": f"the verdict on {rid} is written; {item_id} stays rejected until you look at {new}: "
                            f"ccx verify {new} --ok 1 if it is right"}}
            event = {"ev": "update", "id": item_id, "status": "done", "verdict_run": rid, "verdict": record["verdict"]["ok"],
                     **({"verified_run": rid} if verified else {})}
            if verified and event["verdict"] and it.get("worktree") and not it.get("merged"):
                if not granted:
                    head = landed_head(root, it)
                if head and (not granted or it == before):
                    event["merged"] = head
            wq._append(root, event)
        late = wq.settle(root).get("not_updated")
        out = {"not_updated": late} if late else {}
        if verified and event["verdict"] and it.get("worktree") and not it.get("merged") and not event.get("merged"):
            from .accept import merge_not_recorded
            if say := merge_not_recorded(root, [item_id]):
                out["not_merged"] = {"ids": [item_id], "next": say}
        return out or None
    return unsure
