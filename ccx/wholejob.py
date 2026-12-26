"""How far a whole job is checked and reviewed, where the record of its last run does not say it.

A job is a run with those that went on from it. Two of them say too much when they are read alone:
  - one that only read, a question about the work. It has no change, so no review: read alone, a job whose review found
    problems looks done, and one that was reviewed looks as if nobody had. `whole` gives its record with what the last run that
    changed files came to. What it said, who did it and what it cost stay its own.
  - one that began after somebody had edited or committed: its review has its own part only. What was open before that is
    written into its record when it begins (`open_before`, by `note_before`), and assessment.review_status goes by it.
Whoever shows or settles a job asks here, or assessment, so that no two places say different things of it."""
from __future__ import annotations

from . import ledger, notin
from .assessment import check_status, open_issues, review_status
from .fixrounds import NOTHING_RAN, last_that_ran
from .happened import UNDO_LISTS

# what a record says of the work, not of who was asked about it
OF_THE_WORK = ("mode", "ok", "kind", "error", "review", "review_skip", "review_mode", "reviewer", "risk", "fix_round_not_started",
               "max_usd", "files_before", "files_before_error", "open_before", "stop_requested", "namecheck", "edited_tests", "verdict")
OF_THE_CHECK = ("check", "check_not_run", "check_baseline", "checked_tree")
CHECK_KINDS = (None, "ok", "ok_self_checked", "check_failed", "check_broken", "check_baseline_failed")
SPENT = ("usd", "used", "usd_unknown", "used_unknown")


def is_side(rec: dict) -> bool:
    """A fresh job in a reused session has its own settings. A board follow-up can inherit the old task, step, and write
    access, but its answer is never the work product."""
    return bool(rec.get("resumed_from") and not rec.get("continued") and rec.get("resume_chain") == 0)


def parent(rec: dict) -> str | None:
    if rec.get("continued") or is_side(rec):
        return None
    return rec.get("resumed_from") or rec.get("review_of")


def said(rec: dict) -> bool | None:
    """What a person or the lead said of this run; None also when only ccx has drawn its own conclusion."""
    v = rec.get("verdict")
    return v["ok"] if isinstance(v, dict) and type(v.get("ok")) is bool and not v.get("soft") else None


def only_looked(rec: dict) -> bool:
    """It read, came to its end and nobody judged it: there is nothing about it that needs anybody."""
    result = rec.get("result")
    return (rec.get("mode") == "read" and rec.get("state") == "finished" and rec.get("ok") is True and said(rec) is None
            and rec.get("kind") in (None, "ok", "ok_self_checked")
            and isinstance(result, dict) and result.get("status") in ("done", "partial"))


def _worked(rec: dict) -> bool:
    return rec.get("mode") == "write" and rec.get("kind") not in NOTHING_RAN


def _closed(work: dict, rec: dict) -> bool:
    """Was `work` accepted before `rec` was asked for? Then nothing about it is open, and `rec` speaks for itself."""
    try:
        return said(work) is True and work["verdict"]["ts"] <= rec["ts"]
    except (KeyError, TypeError):
        return False


def _ids(runs) -> list[str]:
    return [r["run_id"] for r in runs if isinstance(r.get("run_id"), str)]


def _gone(p, run: dict, among: list[str]) -> bool:
    """Was all that it changed taken back? `among`: the runs of the job, as an undo is noted at one of a chain."""
    by = notin.taken_back(p.runs, run, among)
    return bool(by) and not any((notin.undone(p.runs / by) or {"left": 1}).get(k) for k in (*UNDO_LISTS, "left"))


def _last_work(before, rec: dict) -> dict | None:
    """Of the runs before `rec`, newest first: the last that changed files. None also when the job was settled between the two."""
    for run in before:
        if _closed(run, rec):
            return None
        if _worked(run):
            return run
    return None


def _earlier(p, rec: dict, up=parent):
    """The runs that `rec` goes on from, newest first, as far as their records can be read."""
    seen, before = {rec.get("run_id")}, up(rec)
    while isinstance(before, str) and before not in seen and len(seen) < 50:
        seen.add(before)
        try:
            run = ledger.load_run(p, before)
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(run, dict):
            return
        yield run
        before = up(run)


def speaks(runs: list[dict]) -> dict | None:
    """Of the runs of one job, oldest first: the one its state is read from when that is not the last. None: the last."""
    return _last_work(reversed(runs[:-1]), runs[-1]) if runs and only_looked(runs[-1]) else None


def asked_of(runs: list[dict]) -> dict:
    """Of the runs of one job, oldest first: whose time says how new the last is. For one that only read, the work it was about."""
    return next((r for r in reversed(runs[:-1]) if _worked(r)), runs[-1]) if only_looked(runs[-1]) else runs[-1]


def _work(p, rec: dict) -> dict | None:
    if rec.get("mode") != "read" or rec.get("state") == "running":
        return None
    try:
        before = list(_earlier(p, rec))
        run = _last_work(before, rec)
        run = run and last_that_ran(p, run)
        return None if run is None or _closed(run, rec) or _gone(p, run, _ids(before)) else run
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):     # a damaged record
        return None


def work_before(p, rec: dict) -> dict | None:
    """The same for one record: the run that changed files last before this one, which only read."""
    return _work(p, rec) if only_looked(rec) else None


def mode_of_job(p, rec: dict) -> str | None:
    """What going on with it means when nobody says: a question about work that changes files does not turn it into reading."""
    return "write" if any(map(_worked, (rec, *_earlier(p, rec)))) else rec.get("mode")


def about_open_work(p, rec: dict) -> bool:
    """Is it a question about work that nobody has settled? Then the work waits for the person, not the question too."""
    work = work_before(p, rec)
    return work is not None and said(work) is None and not work.get("dismissed")


def left_in(rec: dict) -> list[dict]:
    """What the receipt of a later run of the same work names as well (`work_left`): what this one's agents left running."""
    before = rec.get("work_left")
    return [{"left_running": a["left_running"]} for a in (*ledger.attempts_of(rec), *(before if isinstance(before, list) else ()))
            if isinstance(a, dict) and a.get("left_running")]


def carried(rec: dict, work: dict) -> dict:
    """`rec`, which only read, with what `work` came to. `work_run` names that one. Never written back."""
    out = {k: v for k, v in rec.items() if k not in OF_THE_WORK}
    out |= {k: work[k] for k in OF_THE_WORK if k in work}
    out.setdefault("ok", False)
    if isinstance(work.get("review"), dict):               # what it cost is in that run's own account
        out["review"] = {k: v for k, v in work["review"].items() if k not in SPENT}
    result, did = rec.get("result") or {}, work.get("result")
    did = did if isinstance(did, dict) else {}
    if did.get("status") != "done":
        out["result"] = {**result, "status": did.get("status") or "failed", "open_questions": did.get("open_questions") or []}
    had, own, was = check_status(work), rec.get("check"), work.get("check")
    same = isinstance(own, dict) and isinstance(was, dict) and own.get("cmd") == was.get("cmd")
    if work.get("kind") in CHECK_KINDS and own and (had == "missing" or same and had in ("failed", "broken", "unknown")):
        out |= {"kind": rec.get("kind"), "ok": True}       # its own check is the newer word on the same files
        out.pop("error", None)
    else:
        for k in OF_THE_CHECK:
            out.pop(k, None)
        out |= {k: work[k] for k in OF_THE_CHECK if k in work}
    left = left_in(work)
    return {**out, "work_run": work.get("run_id"), **({"work_left": left} if left else {})}     # `attempts` stay its own


def with_work(rec: dict, work: dict | None) -> dict:
    """What to show for a run that came after `work`, which is what its job has changed (None: nothing that is open): a question
    that was answered gives way to it (`carried`). One that failed, or was judged itself, stays what it is; the problems that a
    review found in the work are still open."""
    if work is None or rec.get("mode") != "read" or rec.get("state") == "running":
        return rec
    if only_looked(rec):
        return carried(rec, work)
    left = None if said(work) is True else found_in(work)
    return {**rec, "open_before": {**left, "joined": False}} if left else rec


def whole_of(p, runs: list[dict]) -> dict:
    """`whole` for a job whose records are at hand, oldest first."""
    work = _last_work(reversed(runs[:-1]), runs[-1])
    return with_work(runs[-1], None if work and _gone(p, work, _ids(runs)) else work)


def whole(p, rec: dict) -> dict:
    """What to show for a run, or to settle its job by."""
    return with_work(rec, _work(p, rec)) if isinstance(rec, dict) else rec


def found_in(work: dict) -> dict | None:
    """The problems a review found in the work of this run, or of those before it, that are open as far as it knows."""
    if left := open_issues(work):
        return left
    if review_status(work) != "issues":
        return None
    review = work.get("review") if isinstance(work.get("review"), dict) else {}
    found = review.get("issues_full") or review.get("issues")
    return {"run": work.get("run_id"), "by": review.get("by"), "issues": found if isinstance(found, list) else [], "joined": True}


def _open_before(p, runs: list[dict], joined: bool, fix: bool, snapshot_of, fixed) -> dict | None:
    """The problems a review found in the work before a run, when nobody has settled them. `runs`: that work, newest first.
    `fixed`: did the review after this fix of a pipeline pass? `joined`: does the change of that run, and so its review, begin where that work did? `fix`: ccx sent it to put right what the
    review of the newest found, and the review of the fix is about just that. What was taken back (`ccx undo`) has no problems left."""
    for run in runs:
        aside = is_side(run)                               # a message that was answered: it settles nothing but itself
        if said(run) is True and not aside:
            return None
        if run.get("mode") != "write":
            continue
        if said(run) is not True and not _gone(p, run, _ids(runs)):
            if (left := found_in(run)) and (not fix or left.get("run") != run.get("run_id")):
                return {**left, "joined": bool(left.get("joined") and joined)}
            if not aside and (fix or its_own(run) and fixed(p, run) or review_status(run) in ("passed", "part", "not-independent", "mutual")):
                return None
        if (p.runs / str(run.get("run_id")) / "undo.json").exists():
            joined = joined and bool((snapshot_of(p, run) or {}).get("chain_from"))
        else:
            joined = joined and not run.get("attempts")    # without either it ended before it began to work
    return None


def its_own(record: dict) -> bool:
    """Is it the fix that a preset pipeline sent, and has its next stage review? Whoever goes on from it has its `pipeline` too."""
    stage = record.get("pipeline") or {}
    return stage.get("stage") == "build (fix)" and stage.get("run") == record.get("run_id")


def before(rec: dict) -> str | None:
    """The run whose work this one goes on with, by its record; one that took over a conversation (`--carry-on`) has none."""
    return None if rec.get("continued") else rec.get("resumed_from") or rec.get("review_of")


def work_so_far(p, record: dict, prev: dict, job: list[dict]) -> list[dict]:
    """What `record` finds when it goes on from `prev`, newest first: that run, those before it, and of `job` (all the runs of the
    job, newest first) what was done here since, as whoever goes on may name an earlier one. A fix round begins with the run it fixes."""
    up = [prev, *_earlier(p, prev, before)]
    place = {r["run_id"]: i for i, r in enumerate(job)}
    known = {record.get("run_id"), *_ids(up)}
    oldest = place.get(prev.get("run_id"), 0) if record.get("review_round") else 0
    # (one that is said to be running was killed: ccx sends no second one of a job to a folder where one is at work)
    since = [r for r in job[oldest:] if r["run_id"] not in known and r.get("mode") == "write" and r.get("cwd") == record.get("cwd")]
    return sorted([*since, *up], key=lambda r: place.get(r.get("run_id"), len(place))) if since else up


def apart(p, record: dict, prev: dict, job: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """Of `job` (jobcost.in_its_folder, newest first) without the messages answered in its sessions, and what went on from those;
    and these, each message with what came of it, as far as they may have changed files where `record` works. That one was reviewed
    or accepted says nothing of the job. Those that `record` itself goes on from are of the job."""
    own, by_id = {r.get("run_id") for r in (prev, *_earlier(p, prev, before))}, {r["run_id"]: r for r in job}
    of_the_job, groups = [], {}
    for run in job:
        seen, at = set(), run
        while at and not is_side(at) and at["run_id"] not in seen:
            seen.add(at["run_id"])
            at = by_id.get(before(at))
        if run["run_id"] in own or not at or not is_side(at):
            of_the_job.append(run)
        elif run.get("mode") == "write" and run.get("cwd") == record.get("cwd"):
            groups.setdefault(at["run_id"], []).append(run)
    return of_the_job, [*groups.values()]


def note_before(p, record: dict, runs: list[dict], snap: dict, snapshot_of, fixed, asides=()) -> None:
    """Into the record of a run that begins: problems found in the work before it (`runs`: work_so_far) that are still open (no key:
    none). `snapshot_of`: workspace.run_snapshot; `fixed`: review.fix_passed; `asides`: apart. A damaged record never fails the run: then its review is taken for one of its own part."""
    try:
        if left := _open_before(p, runs, bool(snap.get("chain_from")), bool(record.get("review_round") or its_own(record)), snapshot_of, fixed):
            record["open_before"] = left
        elif left := next(filter(None, (_open_before(p, group, False, False, snapshot_of, fixed) for group in asides)), None):
            record["open_before"] = left
    except Exception as e:  # noqa: BLE001 — as said above
        record["files_before_error"] = f"{type(e).__name__}: {str(e)[:200]}"
