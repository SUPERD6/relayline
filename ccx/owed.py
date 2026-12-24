"""Reviews ccx still owes: work that was due an independent review when nobody could give one (`[review] late`, off as
shipped). This file marks the work and keeps what a later review needs; ccx/latereview.py makes the review.

The mark that counts is in the run's own record: review = {"verdict": "not-run", "owed": true, ...}. One small file per
run under <state>/owed-reviews/ says the same and holds the rest (where the files are, who wrote which part), so asking
"is there anything to do?" costs one look into a folder. A file without the mark is a leftover and is dropped; a mark
whose file is gone is found again by `restore`.

What is kept is a git tree of the files as the run left them, not the folder: somebody may go on working there."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from . import ledger
from .assessment import given_up, review_status
from .config import Paths
from .jsonfile import atomic_json
from .writers import own_attempts

FOLDER = "owed-reviews"
# what a fix round after a late review needs of the request the run was given and its record does not say
AGAIN = ("caller", "review_round", "fallback", "stays", "escalate", "allow_subagents", "subagents", "budget_usd", "mcp",
         "step", "finish_note", "merge_of", "max_usd", "usual_cap", "chain_usd", "max_tokens", "chain_tokens", "chain_cache_reads",
         "chain_unknown", "chain_unread")


def on(cfg: dict) -> bool:
    return (cfg.get("review") or {}).get("late") is True


def is_owed(record: object) -> bool:
    return review_status(record) == "owed"


def left_to_you(record: dict) -> str:
    """Why ccx does not review this by itself any more, with what to do; "" while it does."""
    review = record.get("review") or {}
    if review.get("not_kept"):
        return "ccx cannot review it later, its files were not kept: look at the change yourself"
    return str(review.get("by_hand") or "")


def undone(p: Paths, run_id: str) -> bool:
    return (p.runs / run_id / "undone.json").exists()


def waits(p: Paths, record: dict) -> bool:
    return is_owed(record) and not given_up(record) and not undone(p, record["run_id"])


def able(p: Paths, cfg: dict, cands: list[tuple[str, str, str]]) -> tuple[list, list[dict]]:
    """(those of `cands` that can work now as far as is known here, the others as [{who, why, until}]). Asks no company
    for a reading; `until` (seconds) only when it is known."""
    from . import available
    can, out = [], {}
    for agent, model, effort in cands:
        try:
            row = available.row_for(p, cfg, agent, model)
        except Exception:  # noqa: BLE001 — a file it cannot read: ask, the tool's own answer tells
            row = {}
        if row.get("usable") != "no":
            can.append((agent, model, effort))
            continue
        ends = [q["resets_at"] for q in row.get("quota") or [] if (q.get("used") or 0) >= 1 and q.get("resets_at")]
        out.setdefault(agent, {"who": agent, "why": f"{agent}: {row.get('why')}", **({"until": max(ends)} if ends else {})})
    return can, [x for a, x in out.items() if a not in {c[0] for c in can}]


def mark(why: str | None, said: str, waiting: list[dict], **more) -> dict:
    """The review of a run that has none yet. `said`: why nobody could, in words. `waiting`: from `able`."""
    ends = [x["until"] for x in waiting if x.get("until")]
    return {"verdict": "not-run", "owed": True, "reason": why, "error": f"not reviewed yet: {said}"[:400],
            "since": int(time.time()), "waiting_for": [x["who"] for x in waiting],
            **({"until": int(min(ends))} if ends else {}), **more}


def file_of(p: Paths, run_id: str) -> Path:
    return p.state / FOLDER / f"{run_id}.json"


def ids(p: Paths) -> list[str]:
    """Runs with a file here, oldest first. Reads no file."""
    try:
        return sorted(n[:-5] for n in os.listdir(p.state / FOLDER) if n.endswith(".json"))
    except OSError:
        return []


def read(p: Paths, run_id: str) -> dict:
    try:
        d = json.loads(file_of(p, run_id).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(p: Paths, run_id: str, note: dict) -> None:
    atomic_json(file_of(p, run_id), note)


def being_made(p: Paths, run_id: str) -> bool:
    """Is somebody at the late review of this run right now, or at what comes of it (latereview.pay)?"""
    from .runners import ccx_alive
    at = read(p, run_id).get("making")
    return isinstance(at, dict) and ccx_alive(at)


def _stop_file(p: Paths, run_id: str) -> Path:
    return p.state / FOLDER / f"{run_id}.stop"


def ask_to_stop(p: Paths, run_id: str) -> bool:
    """`ccx stop` on a finished run: when its late review is being made, tell that one to end. Not the run's own
    stop.request, which would say that the work was stopped."""
    if not being_made(p, run_id):
        return False
    _stop_file(p, run_id).touch()
    return True


def asked_to_stop(p: Paths, run_id: str) -> bool:
    return _stop_file(p, run_id).exists()


@contextmanager
def making(p: Paths, run_id: str, me: dict):
    """`me` (runners.ccx_alive's fields) is at the review of this run as long as this lasts."""
    _stop_file(p, run_id).unlink(missing_ok=True)
    write(p, run_id, {**read(p, run_id), "making": me})
    try:
        yield
    finally:
        with suppress(OSError):                           # `being_made` asks whether that process is there
            if note := read(p, run_id):                   # not the one of a review that is settled
                write(p, run_id, {k: v for k, v in note.items() if k != "making"})
            _stop_file(p, run_id).unlink(missing_ok=True)


def drop(p: Paths, run_id: str) -> None:
    """The record says how it went. Windows cannot delete a file that somebody reads just then: `owing` tries again."""
    with suppress(OSError):
        file_of(p, run_id).unlink(missing_ok=True)


def border(cwd: Path, timeout: float) -> dict:
    """The files as one company's agent hands them to the next one, for its attempt's record: `handover_tree`, and as a
    git blob the names .gitignore kept out of it then (`handover_ignored`): who wrote those is not known, should they be
    in the change later. {} when something else is hidden there (workspace.handoff_visible) or git cannot tell."""
    from .runners import git_exe, real_objects
    from .workspace import _run_tree, full_tree, handoff_content_matches, handoff_visible
    names: list[str] = []
    try:
        if not handoff_visible(cwd, timeout, names):
            return {}
        tree = full_tree(cwd, timeout=timeout)
        if not tree or not handoff_content_matches(cwd, tree, timeout):
            return {}
        if not names:
            return {"handover_tree": tree}
        with tempfile.TemporaryDirectory(prefix="ccx-border-") as d:
            f = Path(d) / "ignored"
            f.write_bytes("\0".join(names).encode("utf-8", "surrogateescape"))
            r = _run_tree([git_exe(cwd), "hash-object", "-w", "--no-filters", str(f)], cwd=cwd, timeout=timeout,
                          stdin=subprocess.DEVNULL, env=real_objects())
        blob = r.stdout.decode().strip()
        return {"handover_tree": tree, "handover_ignored": blob} if r.returncode == 0 and blob else {}
    except Exception:  # noqa: BLE001 — not known, so not guessed; the run goes on
        return {}


def _wrote_last(p: Paths, run: dict | None) -> dict | None:
    """`run`, or, when it only read, the one before it that wrote."""
    for _ in range(50):
        if not run or run.get("mode") == "write":
            return run
        run = None if run.get("continued") or not run.get("resumed_from") else (
            ledger.look_record(p.runs / run["resumed_from"] / "run.json")[0])
    return None


def parts(p: Paths, record: dict, prev: dict | None, end: str) -> list[dict] | None:
    """Who wrote which stretch of the change, in order: [{agent, vendor, from, to, ignored}], `from` None = where the
    change begins, from / to = git trees, `ignored`: handover_ignored of `border` at `from`. None when a border between two companies is not known, which is never guessed.
    `prev`: the run this one goes on from. `end`: the files as this run left them."""
    from .workspace import run_snapshot
    out: list[dict] = []
    if record.get("prior_writers") or record.get("writer_history_incomplete"):
        # only when this run began with the very files that one left: undo.json compares new files by name alone, and a
        # run that was cut off never said how it left them
        last = _wrote_last(p, prev) or {}
        if ((run_snapshot(p, record) or {}).get("chain_from") and last.get("written_end")
                and last["written_end"] == record.get("began_tree")):
            out = [dict(x) for x in last.get("written") or []]
        if not out:
            return None
    if record.get("writer_history_incomplete"):
        return None
    for a in own_attempts(record):
        if out and out[-1]["vendor"] == a["vendor"]:
            out[-1]["to"] = None
            continue
        border = a.get("handover_tree")
        if out:
            if not border or out[-1]["to"] not in (None, border):
                return None
            out[-1]["to"] = border
        out.append({"agent": a["agent"], "vendor": a["vendor"], "from": border if out else None, "to": None,
                    **({"ignored": a["handover_ignored"]} if out and a.get("handover_ignored") else {})})
    earlier = {v for names in (record.get("prior_writer_vendors") or {}).values() for v in names}
    if not out or not earlier <= {x["vendor"] for x in out}:
        return None
    if out[-1]["to"] is None:
        out[-1]["to"] = end
    return out if out[-1]["to"] == end else None


def keep(p: Paths, record: dict, cwd: Path, prev: dict | None = None, req=None) -> None:
    """Called when a run ends, before its record is written: keep who wrote what, for a run that goes on from here, and
    when it owes a review the files as they are now. Never raises: without the files the run still says that it was not reviewed."""
    from .holds import repo_dirs
    from .workspace import full_tree
    rid = record["run_id"]
    try:
        end = full_tree(cwd, timeout=60)
        if end:
            # somebody changed them while it was reviewed (`written_end` is from before): whose that is, is not known
            record["written"] = parts(p, record, prev, end) if record.get("written_end", end) == end else None
            record["written_end"] = end
        if not is_owed(record):
            return
        if not end:
            record["review"]["not_kept"] = "git could not store the files as they are now"
        dirs = repo_dirs(cwd)
        write(p, rid, {"run_id": rid, "cwd": str(cwd), "tree": end, "git": str(dirs[1]) if dirs else None,
                       "tries": 0, "next_try": 0, "again": {k: getattr(req, k) for k in AGAIN} if req else None})
    except Exception as e:  # noqa: BLE001 — the mark in the record stands without it
        if is_owed(record):
            record["review"]["not_kept"] = f"{type(e).__name__}: {e}"[:200]


def owing(p: Paths) -> list[tuple[dict, dict]]:
    """(record, note) of every run whose review is still owed. Drops the files of those that are not, and of work that
    was rejected, put aside or taken back (`ccx undo`)."""
    out = []
    for rid in ids(p):
        rec, why = ledger.look_record(p.runs / rid / "run.json")
        if rec is None:
            if why == ledger.MISSING:
                drop(p, rid)
            continue                                    # it cannot be read now: the debt stays
        if rec.get("state") == "running":
            continue                                    # it is just being closed
        if waits(p, rec):
            out.append((rec, read(p, rid)))
        elif not being_made(p, rid):                    # its fix may be starting, and `ccx stop` looks here
            drop(p, rid)
    return out


def restore(p: Paths, days: float = 60) -> int:
    """Write the missing files of recent runs that say they are owed a review; how many."""
    since, have, n = time.strftime("%Y%m%d", time.localtime(time.time() - days * 86400)), set(ids(p)), 0
    try:
        names = os.listdir(p.runs)
    except OSError:
        return 0
    for name in names:
        if name in have or not name[:8].isdigit() or name[:8] < since:
            continue
        rec, _ = ledger.look_record(p.runs / name / "run.json")
        if rec and rec.get("run_id") == name and rec.get("state") != "running" and waits(p, rec):
            write(p, name, {"run_id": name, "cwd": rec.get("cwd"), "tree": rec.get("written_end"), "git": None,
                            "tries": 0, "next_try": 0, "again": None})
            n += 1
    return n


def folders(p: Paths) -> set[str]:
    """Where the work of those runs is: a worktree there is not to be cleaned away."""
    return {str(rec.get("cwd")) for rec, _ in owing(p)} if ids(p) else set()
