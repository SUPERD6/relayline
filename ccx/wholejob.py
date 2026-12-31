"""How far a whole job is checked and reviewed, where the record of its last run does not say it.

A job is a run with those that went on from it. Two of them say too much when they are read alone:
  - one that only read, a question about the work. It has no change, so no review: read alone, a job whose review found
    problems looks done, and one that was reviewed looks as if nobody had. `whole` gives its record with what the last run that
    changed files came to. What it said, who did it and what it cost stay its own.
  - one that began after somebody had edited or committed: its review has its own part only. What was open before that is
    written into its record when it begins (`open_before`, by `note_before`), and assessment.review_status goes by it.
Whoever shows or settles a job asks here, or assessment, so that no two places say different things of it."""
from __future__ import annotations

import time

from . import ledger, notin
from .assessment import check_status, not_verified, open_issues, review_status
from .fixrounds import NOTHING_RAN, last_that_ran
from .happened import UNDO_LISTS

# what a record says of the work, not of who was asked about it
OF_THE_WORK = ("mode", "ok", "kind", "error", "review", "review_skip", "review_mode", "reviewer", "risk", "fix_round_not_started",
               "max_usd", "git_held", "files_before", "files_before_error", "open_before", "stop_requested", "namecheck", "edited_tests", "verdict",
               "remote_main", "main_moved_from")
OF_THE_CHECK = ("check", "pieces_not_tested", "check_not_run", "check_baseline", "checked_tree")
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


def only_an_answer(rec: dict | None, first: dict | None) -> bool:
    """Did `rec`, which goes on from the write run `first`, only read, or answer a message? Then it is no newer version of that
    work, whatever was said of it: a yes to it is a yes to what it told."""
    return is_side(rec or {}) or (rec or {}).get("mode") == "read" and (first or {}).get("mode") != "read"


def work_in(p, first: dict | None, others) -> dict | None:
    """What only_an_answer compares the runs of a piece with: `first`, or when that only read, the newest of the `others` that was
    let change files after it (#2335). From then on the piece is that change, and whatever only reads is an answer about it. Not
    one that never got to it, or that was put aside or changed nothing and left no change."""
    def changed(r):
        return is_work(r) and (r.get("state") == "running" or not ledger.never_sent(r) and not (
            (notin.aside(r) or r.get("kind") == "no_changes") and not notin.stands(p.runs / str(r.get("run_id")), r)))
    if (first or {}).get("mode") != "read":
        return first
    return max((r for r in others if r and changed(r)), key=lambda r: (r["ts"] if ledger.is_finite_num(r.get("ts")) else 0, str(r.get("run_id"))), default=first)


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


def is_work(rec: dict) -> bool:
    """Did it change files for its job? The answer to a question or to a message is no work."""
    return _worked(rec) and not is_side(rec)


def _word_before(work: dict, rec: dict) -> bool:
    """Was `work` judged before `rec` was asked for?"""
    try:
        return said(work) is not None and work["verdict"]["ts"] <= rec["ts"]
    except (KeyError, TypeError):
        return False


def _closed(work: dict, rec: dict) -> bool:
    """Was `work` accepted before `rec` was asked for? Then nothing about it is open, and `rec` speaks for itself. A yes to an
    answer is none to the work that it was about."""
    return said(work) is True and work.get("mode") != "read" and _word_before(work, rec)


def _ids(runs) -> list[str]:
    return [r["run_id"] for r in runs if isinstance(r.get("run_id"), str)]


def _by_id(runs) -> dict[str, dict]:
    return {r["run_id"]: r for r in runs if isinstance(r.get("run_id"), str)}


def _gone(p, run: dict, among: list[str]) -> bool:
    """Was all that it changed taken back? `among`: the runs of the job, as an undo is noted at one of a chain."""
    by = notin.taken_back(p.runs, run, among)
    return bool(by) and not any((notin.undone(p.runs / by) or {"left": 1}).get(k) for k in (*UNDO_LISTS, "left"))


def _last_work(before, rec: dict, waits: bool = False) -> dict | None:
    """Of the runs before `rec`, newest first: the last that changed files. None also when the job was settled between the two;
    `waits`: its files are still in a copy of their own, so what is known of them counts whatever was accepted since."""
    for run in before:
        if _closed(run, rec) and not waits:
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


def asked_about(runs: list[dict]) -> dict | None:
    """Of the runs of one job, oldest first: the work that the last one asked about."""
    return _last_work(reversed(runs[:-1]), runs[-1])


def speaks(runs: list[dict]) -> dict | None:
    """Of the runs of one job, oldest first: the one its state is read from when that is not the last. None: the last."""
    return asked_about(runs) if runs and only_looked(runs[-1]) else None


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
        return None if run is None or _closed(run, rec) or _gone(p, run, _ids(before)) else Earlier(p)(run)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):     # a damaged record
        return None


def work_before(p, rec: dict) -> dict | None:
    """The same for one record: the run that changed files last before this one, which only read."""
    return _work(p, rec) if only_looked(rec) else None


def not_tested(p, it: dict) -> str:
    """not_verified for a finished piece of a list that nobody accepted and that is not merged yet, "" for any other. After a
    rejection the newest run counts (`latest_run`, see queue.judged). What builds on such a piece goes on all the same."""
    if it.get("status") != "done" or it.get("verdict") is True or it.get("merged") or it.get("rejected") or not it.get("run"):
        return ""
    try:
        return not_verified(whole(p, ledger.load_run(p, it.get("latest_run") or it["run"])))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):     # a damaged record
        return ""


def works_of(p, rec: dict, all_of_them: bool = False) -> tuple[list[dict], str]:
    """For whoever goes on from `rec`: the runs of its job that did the work, newest first, itself included when it is one; and what
    is to be known of that beside their records: "taken back" (`ccx undo`), "not known" (the record of one before it cannot be read, and
    there is none that can) or "". The answer to a question or to a message is no work. Whether somebody judged them is not
    asked here: what they said they did not do is not done by that. `all_of_them`: also those that changed nothing in the end."""
    try:
        runs = [rec, *_earlier(p, rec, went_on_from)]
        works = [r for r in runs if is_work(r)]
        if not works:
            up = went_on_from(runs[-1])
            return [], "not known" if up is not None and up not in _ids(runs) else ""
        works = works if all_of_them else in_work(p, works)
        if works[0] is not rec:
            works[0] = last_that_ran(p, works[0])
        return works, "taken back" if _gone(p, works[0], _ids(runs)) else ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):     # a damaged record
        return [], "not known"


def mode_of_job(p, rec: dict) -> str | None:
    """What going on with it means when nobody says: a question about work that changes files does not turn it into reading."""
    return "write" if any(map(_worked, (rec, *_earlier(p, rec)))) else rec.get("mode")


def about_open_work(p, rec: dict) -> bool:
    """Is it a question about work that nobody has settled? Then the work waits for the person, not the question too. Nor does one
    that waits for an answer, or broke off, when that work was judged after it was asked."""
    work = _work(p, rec)
    if work is None or work.get("dismissed"):
        return False
    if only_looked(rec):
        return said(work) is None
    return said(rec) is None and said(work) is not None and not _word_before(work, rec)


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
        out["plain_reply"] = bool(work.get("plain_reply"))         # says how to read that status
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


def whole_of(p, runs: list[dict], waits: bool = False) -> dict:
    """`whole` for a job whose records are at hand, oldest first. `waits`: see _last_work."""
    return with_work(Earlier(p, _by_id(runs))(runs[-1]), _work_of(p, runs, waits))


def _work_of(p, runs: list[dict], waits: bool = False) -> dict | None:
    work = _last_work(reversed(runs[:-1]), runs[-1], waits)
    return None if not work or _gone(p, work, _ids(runs)) else Earlier(p, _by_id(runs))(work)


def files_of(p, runs: list[dict], waits: bool = False) -> dict | None:
    """What to say of the files of a job whose last run is a question that waits for an answer or broke off: the record of the work
    that it was about, which is open or was settled since. None: the last run is no such question. To hear its answer and to take
    those files are two things; whoever shows a button for one must not do the other."""
    rec = runs[-1]
    return None if rec.get("mode") != "read" or rec.get("state") == "running" or only_looked(rec) else _work_of(p, runs, waits)


def whole(p, rec: dict) -> dict:
    """What to show for a run, or to settle its job by."""
    return with_work(Earlier(p)(rec), _work(p, rec)) if isinstance(rec, dict) else rec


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
    review of the newest found, and the review of the fix is about just that. What was taken back (`ccx undo`) has no problems left.
    Those of the work itself come before those of a message answered on the way, which say nothing of it."""
    of_the_answer = None
    for run in runs:
        if run.get("mode") != "write":                     # a yes to an answer settles nothing of the work
            continue
        aside = is_side(run)                               # a message that was answered: it settles nothing but itself
        if said(run) is True and not aside:
            return of_the_answer
        if said(run) is not True and not _gone(p, run, _ids(runs)):
            if (left := found_in(run)) and (not fix or left.get("run") != run.get("run_id")):
                left = {**left, "joined": bool(left.get("joined") and joined)}
                if not aside:
                    return left
                of_the_answer = of_the_answer or left
            elif not aside and (fix or its_own(run) and fixed(p, run) or review_status(run) in ("passed", "part", "not-independent", "mutual")):
                return of_the_answer
        fix = fix and not aside                            # what was fixed is in the answer: the work before it is as it was
        if (p.runs / str(run.get("run_id")) / "undo.json").exists():
            joined = joined and bool((snapshot_of(p, run) or {}).get("chain_from"))
        else:
            joined = joined and not run.get("attempts")    # without either it ended before it began to work
    return of_the_answer


def _found_here(runs: list[dict]) -> list[dict]:
    """These runs without the problems they knew of from before: those are of the job, and looked at with it."""
    ids = _ids(runs)
    return [r if (r.get("open_before") or {}).get("run") in ids else {**r, "open_before": None} for r in runs]


def its_own(record: dict) -> bool:
    """Is it the fix that a preset pipeline sent, and has its next stage review? Whoever goes on from it has its `pipeline` too."""
    stage = record.get("pipeline") or {}
    return stage.get("stage") == "build (fix)" and stage.get("run") == record.get("run_id")


def before(rec: dict) -> str | None:
    """The run whose work this one goes on with, by its record; one that took over a conversation (`--carry-on`) has none."""
    return None if rec.get("continued") else rec.get("resumed_from") or rec.get("review_of")


def went_on_from(rec: dict) -> str | None:
    """The same, but one that took over a conversation of ccx's own names the run that was in it (delegate.carried_on)."""
    on = rec["route"].get("carried_on") if isinstance(rec.get("route"), dict) else None
    return before(rec) or (on.get("run") if isinstance(on, dict) else None)


def _cut_off(run: dict) -> bool:
    """Did it end before it was done, on a quota or killed for one? A check or a review comes after that. Whether nothing was left to do
    is not known from a later run that changed nothing: a question ends the same way."""
    return run.get("state") != "finished" or run.get("kind") not in (*CHECK_KINDS, "review_issues", "review_failed", "no_changes", "main_moved")


def _only_told(run: dict, work: dict) -> bool:
    """Is what `run` says, which changed no file since `work`, an answer, or a word that nothing here bears out? Not when its own
    check or review looked at the work again, unless that was said not to be done, or was turned down: then it is as it was."""
    if run.get("state") != "finished" or run.get("ok") is not True or said(run) is not None or run.get("kind") not in (None, "ok", "ok_self_checked", "no_changes"):
        return False
    word = (work.get("result") or {}).get("status")
    if word in ("partial", "blocked", "failed") or said(work) is False or run.get("kind") == "no_changes" or not word and _cut_off(work):
        return True
    looked = (run.get("review") or {}).get("verdict") not in (None, "not-run", "skipped")
    return not looked and (not (run.get("check") or {}).get("cmd") or found_in(work) is not None)


def in_work(p, works: list[dict]) -> list[dict]:
    """Of the runs that worked at one job, the newest first: without those at the front that changed nothing and only told something. A
    question asked with `ccx resume` may change files, as the work it is about. One whose changes were taken back is not left out."""
    at = next((i for i, r in enumerate(works) if not notin.only_spoke(p.runs / str(r.get("run_id")), r)), 0)
    first = next((i for i, r in enumerate(works[:at]) if not _only_told(r, works[at])), at)
    return works[first:]


def work_so_far(p, record: dict, prev: dict, job: list[dict], up: list[dict] | None = None) -> list[dict]:
    """What `record` finds when it goes on from `prev`, newest first: that run, those before it, and of `job` (all the runs of the
    job, newest first) what was done here since, as whoever goes on may name an earlier one. A fix round begins with the run it fixes. `up`: `prev` and those before it, when they are at hand."""
    up = up or [prev, *_earlier(p, prev, before)]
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


def _unlooked(rec: dict) -> bool:
    """Is it the record of an earlier ccx, which did not look for problems that were open when it went on from another run?"""
    return ("open_before" not in rec and rec.get("mode") == "write" and rec.get("state") != "running" and said(rec) is not True
            and rec.get("kind") not in NOTHING_RAN and not is_side(rec) and before(rec) is not None)


class Earlier:
    """Records of an earlier ccx, with what `note_before` would have written into them (`open_before`). Never written back. What
    was settled or taken back since is not open. When the runs before one cannot be read, nobody is known to have reviewed the
    whole of it. `records`: {id: record} at hand; without them those of the time in question are read, each once, with `load`. Make
    one for each look at the records: it keeps what it found."""

    def __init__(self, p, records: dict | None = None, load=None):
        self.p, self.found, self.after = p, {}, {}         # after: {run: [those that went on from it]}
        self.look = load or (lambda f: ledger.look_record(f)[0])
        self.records, self.names = {}, None if records is None else []          # names: of the folders nobody looked into yet
        for rid, run in (records or {}).items():
            self._keep(rid, run)

    def __call__(self, rec: dict) -> dict:
        if not _unlooked(rec):
            return rec
        rid = rec.get("run_id")
        if rid not in self.found:
            self.found[rid] = rec                          # what a circle of records comes back to
            self.found[rid] = self._look(rec)
        return self.found[rid]

    def _look(self, rec: dict) -> dict:
        rec = dict(rec)
        try:
            up, job, lost = self._job(rec)
            runs = work_so_far(self.p, rec, up[0], job, up) if up else []
            note_before(self.p, rec, [self(r) for r in reversed(runs)][::-1], _snap(self.p, rec), _snap)
            lost = None if any(said(r) is True and r.get("mode") == "write" and not is_side(r) for r in up) else lost          # what came before work that was accepted is settled
        except Exception as e:  # noqa: BLE001 — a damaged record hides no other
            lost = f"{type(e).__name__}: {str(e)[:200]}"
        if lost and not rec.get("open_before"):
            rec["files_before_error"] = rec.get("files_before_error") or lost
        return rec

    def _job(self, rec: dict) -> tuple[list[dict], list[dict], str | None]:
        """(the runs that it goes on from, all of its job that began before it, each the newest first; why some of the former are missing)"""
        up, lost, seen = [], None, {rec.get("run_id")}
        while (rid := before((up or [rec])[-1])) is not None and rid not in seen and len(seen) < 50:
            run = self._get(rid) if isinstance(rid, str) else None
            if run is None:
                lost = f"the record of run {str(rid)[:100]} cannot be read"
                break
            seen.add(rid)
            up.append(run)
        if up and self.names is None:
            self.names = {d.name for d in self.p.runs.iterdir()}
        if up and self.names:                              # ids begin with the time where they were made: this machine may have been in another time zone
            first, last = _named_at(up[-1], -26 * 3600) or "", _named_at(rec, 26 * 3600) or "~"
            for rid in [n for n in self.names if first <= n <= last]:
                self._get(rid)
        job, todo = {r["run_id"]: r for r in up}, _ids(up)
        while todo:
            for run in self.after.get(todo.pop(), ()):
                if run.get("run_id") not in job and _began(run) < _began(rec):
                    job[run["run_id"]] = run
                    todo.append(run["run_id"])
        return up, sorted(job.values(), key=_began, reverse=True), lost

    def _get(self, rid: str) -> dict | None:
        if rid not in self.records:
            run = self.look(self.p.runs / rid / "run.json")
            self._keep(rid, {**run, "run_id": rid} if isinstance(run, dict) else None)
            if self.names:
                self.names.discard(rid)
        return self.records[rid]

    def _keep(self, rid: str, run) -> None:
        self.records[rid] = run if isinstance(run, dict) else None
        if isinstance(run, dict) and isinstance(prev := before(run), str) and not is_side(run):          # a message that was answered is no work on it
            self.after.setdefault(prev, []).append(run)


def _named_at(rec: dict, seconds: float) -> str | None:
    """How the id of a run begins that started so long after this one."""
    try:
        return time.strftime("%Y%m%d-%H%M%S", time.localtime(rec["ts"] + seconds))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _began(rec: dict) -> tuple[float, str]:
    return rec["ts"] if ledger.is_finite_num(rec.get("ts")) else 0.0, str(rec.get("run_id"))


def _snap(p, rec: dict) -> dict:
    return notin.snapshot(p.runs / str(rec.get("run_id")))


def note_before(p, record: dict, runs: list[dict], snap: dict, snapshot_of, fixed=None, asides=()) -> None:
    """Into the record of a run that begins: problems found in the work before it (`runs`: work_so_far) that are still open (None:
    looked, and there are none). `snapshot_of`: workspace.run_snapshot; `fixed`: review.fix_passed (without it: what the fix's own
    record says); `asides`: apart. A damaged record never fails the run: then its review is taken for one of its own part."""
    fixed = fixed or (lambda _, fix: bool(fix["pipeline"].get("passed")))
    try:
        left = _open_before(p, runs, bool(snap.get("chain_from")), bool(record.get("review_round") or its_own(record)), snapshot_of, fixed)
        found = (_open_before(p, _found_here(group), False, False, snapshot_of, fixed) for group in asides)
        record["open_before"] = left or next(filter(None, found), None)
    except Exception as e:  # noqa: BLE001 — as said above
        record["files_before_error"] = f"{type(e).__name__}: {str(e)[:200]}"
