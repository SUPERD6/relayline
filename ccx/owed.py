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
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from . import daymoney, ledger
from .assessment import given_up, late_problems, receipt_ok, review_status
from .config import Paths
from .jsonfile import atomic_json, read_json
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


def _not_fixed(record: dict) -> bool:
    """The fix round ccx began after a late review, and it is not known to have put the problems right (it broke off, changed
    nothing, failed the check, was not reviewed again ...), and nobody judged it."""
    verdict = record.get("verdict") or {}
    if not (record.get("first_review") or {}).get("late") or record.get("dismissed") or verdict and not verdict.get("soft"):
        return False
    done = record.get("ok") and receipt_ok(record) and (record.get("result") or {}).get("status") == "done"
    return record.get("state") != "running" and not (done and review_status(record) in ("passed", "mutual", "skipped"))


def unsettled(p: Paths, record: dict) -> str:
    """What is open about the review of this run: "owed", "problems" (one that came later found some, and nobody has said
    what is to become of the work), or "". Goes by the record alone, for those that look at all runs: a mark whose file is
    gone counts, and nothing is dropped."""
    try:
        return "owed" if waits(p, record) else "problems" if late_problems(record) or _not_fixed(record) else ""
    except (AttributeError, KeyError, TypeError):           # a record of another shape
        return "owed" if is_owed(record) else ""


def day_over(p: Paths, day: dict | None = None, today: float = 0) -> dict:
    """{agent billed per token: {"until", "daily_usd", "setting"}}: a late review by it used up its share of this day's
    money, so the next one waits for tomorrow; the shares that are left today are smaller. To write one down: `day`, the
    run's record of that, and `today`, the midnight before it began."""
    f = p.state / FOLDER / "day-over"
    try:
        have = json.loads(f.read_text(encoding="utf-8"))
        have = {a: x for a, x in have.items() if x["until"] > time.time()}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        have = {}
    if day:                                               # 25 hours: tomorrow, also on the day the clocks change
        have.update(dict.fromkeys(day.get("with") or [], {
            "until": int(today + 25 * 3600), "daily_usd": day.get("daily_usd"), "setting": day.get("setting") or "daily_usd"}))
        atomic_json(f, have)
    return have


def able(p: Paths, cfg: dict, cands: list[tuple[str, str, str]]) -> tuple[list, list[dict]]:
    """(those of `cands` that can work now as far as is known here, the others as [{who, why, until}]). Asks no company
    for a reading; `until` (seconds) only when it is known."""
    from . import available
    can, out, over = [], {}, day_over(p)
    for agent, model, effort in cands:
        held = over.get(agent) or {}
        by = held.get("setting") or "daily_usd"
        if held and any(key == by and cap <= (held.get("daily_usd") or 0) for cap, _, key in daymoney.limits(cfg, agent)):    # not raised since
            out.setdefault(agent, {"who": agent, "why": f"{agent}: its share of today's money was not enough for a review (a higher "
                                   f"{by} counts at once)", "until": held["until"]})
            continue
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
    """{} when there is none or it cannot be read: then nothing is written from it alone (`change`)."""
    return read_json(file_of(p, run_id))[0] or {}


def write(p: Paths, run_id: str, note: dict) -> None:
    atomic_json(file_of(p, run_id), note)


def change(p: Paths, run_id: str, note: dict, **fields) -> None:
    """Write these fields into the file of this run. `note`: what it held (`owing`), for one that cannot be read just now:
    where the files are and how the work goes on must not get lost with it."""
    write(p, run_id, {**(read(p, run_id) or note), **fields})


def _from_record(record: dict) -> dict:
    """What the run's record still knows of a file that is gone or cannot be read; not how a fix round would go on."""
    return {"run_id": record["run_id"], "cwd": record.get("cwd"), "tree": record.get("written_end"), "git": None,
            "tries": 0, "next_try": 0, "again": None}


def being_made(p: Paths, run_id: str) -> bool:
    """Is somebody at the late review of this run right now, or at what comes of it (latereview.pay)?"""
    from .runners import ccx_alive
    at = read(p, run_id).get("making")
    return isinstance(at, dict) and isinstance(at.get("ccx_pid"), int) and ccx_alive(at)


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
def making(p: Paths, run_id: str, me: dict, note: dict):
    """`me` (runners.ccx_alive's fields) is at the review of this run as long as this lasts. `note`: as in `change`."""
    _stop_file(p, run_id).unlink(missing_ok=True)
    change(p, run_id, note, making=me)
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
    change begins, from / to = git trees, `ignored`: handover_ignored of workspace.handover_border at `from`. None when a
    border between two companies is not known, which is never guessed.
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
        # the folder the work was given out in: a worktree is of the whole repository and does not say it, nor does a run
        # that goes on in one
        if (asked := (prev or {}).get("asked_in") or str(req.cwd.resolve() if req else cwd)) != str(cwd):
            record["asked_in"] = asked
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
            out.append((rec, read(p, rid) or _from_record(rec)))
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
        if (rec and rec.get("run_id") == name and rec.get("state") != "running" and waits(p, rec)
                and not os.path.lexists(file_of(p, name))):           # the run wrote it since the look above
            write(p, name, _from_record(rec))
            n += 1
    return n
