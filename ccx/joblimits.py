"""What the person said of a whole job at the page: who takes no part in it, who reviews it or that nobody does, and what
checks it. The page notes it before the job begins (hold in ccx/apistart.py). It holds for whatever goes on with that job,
also from a terminal (`ccx run --after`, `ccx run --carry-on`, `ccx resume`) or through an AI's tool (`ccx_run`), and stays in the record of each
such run (`job_limits`). What is named anew there counts from then on: an agent named to do the work takes part again."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing

from . import happened, ledger
from .config import load_config
from .handoff_store import DATABASE, open_db
from .printed import is_run_id
from .rungs import split_spec
from .tiermodels import whose

WISHES = ("not_these", "reviewer", "no_review", "check", "check_cmd", "check_means")
PLACES = ("page", "line")                    # where a call of the person's comes from, as the records name who asked
ROOMS, SEEN = "api-jobs", "api.db"           # in the state folder: the jobs begun at the page, and what was wished of them


class UnknownLimits(ValueError):
    """The job cannot safely go on. No attempt has started."""

    @classmethod
    def of(cls, why: str) -> UnknownLimits:
        return cls(f"the job limits cannot be checked because {why}. Nothing was started: a person looks at what is there, and gives "
                   "what is left as a new task")


def asked(p, run: str) -> dict | None:
    """What was said of the job at the page when it began this run. None: the page did not begin it, or noted nothing."""
    rooms = p.state / ROOMS
    if not run or not (rooms / DATABASE).is_file():
        return None
    try:
        with closing(open_db(rooms, "ro")) as db:
            row = db.execute("SELECT sender, request_id FROM jobs WHERE run_id=?", (run,)).fetchone()
        if not row:
            return None
        if not (p.state / SEEN).is_file():
            raise ValueError(f"{SEEN} is gone")
        with closing(sqlite3.connect((p.state / SEEN).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            found = db.execute("SELECT wish FROM wished WHERE caller=? AND request=?", tuple(row)).fetchone()
        wish = json.loads(found[0]) if found else None
    except (sqlite3.Error, ValueError) as e:
        if "no such table" in str(e):
            return None
        raise UnknownLimits(f"what was said at the page of the job of run {run} cannot be read ({e}), so it may not go on as if nothing "
                            "had been said; try again, or give the work as a new task") from None
    return wish if isinstance(wish, dict) else None


def noted(p, runs: Iterable[dict]) -> dict | None:
    """What holds for the job of these runs, newest first: what the last of them that has something on record says. None: nothing is."""
    for rec in runs:
        if isinstance(rec.get("job_limits"), dict):
            return rec["job_limits"]
        if (wish := asked(p, str(rec.get("run_id") or ""))) is not None:
            return wish
    return None


def of(p, rec: dict) -> dict | None:
    """`noted` for the job of this run, back to where it began."""
    return noted(p, _back(p, rec))


def last_of(p, run: str) -> dict:
    """The record of the run that a job goes on from. What was said of the job at a terminal is nowhere else, so without it nothing goes on."""
    rec = ledger.look_run(p, run)[0] if is_run_id(run) else None
    if not rec:
        raise UnknownLimits.of(f"the record of run {run} is missing or unreadable")
    return {**rec, "run_id": run}


def saved(req, checked: dict | None) -> dict:
    """After go_on: distinguish no page wishes from an explicit empty wish, and from an unknown history."""
    if req.job_limits is not None:
        return {"job_limits": req.job_limits}
    if checked and req.resume_run and checked.get("run_id") == req.resume_run:
        return {"no_limits_from": req.resume_run}
    return {}


def _back(p, rec: dict) -> Iterator[dict]:
    """Check each run and the page's wishes first. A missing record can still have a start event or a page entry."""
    seen = set()
    checked_missing = False
    while True:
        rid = rec.get("run_id")
        if rid is not None and not is_run_id(rid):
            raise UnknownLimits.of("the run id is invalid")
        seen.add(rid)
        yield rec
        if rec.get("continued"):                         # a new task in an old session
            return
        up = rec.get("resumed_from")
        if rid and len(rec) == 1:                         # only its id survived. No start event is not proof of a new job.
            start = happened.began(p.runs / rid)
            if not start:
                if checked_missing:                       # the page was checked above; only this exact missing hop was verified
                    return
                raise UnknownLimits.of(f"the record of run {rid} is missing or unreadable")
            if start.get("new_task"):
                return
            up = start.get("after")
            if up in (None, "") and checked_missing:      # looked at when that was noted, and nothing came before it
                return
            if up in (None, ""):                          # it may have begun on another conversation, or as the same piece begun anew
                raise UnknownLimits.of(f"the record of run {rid} is missing or unreadable, and nothing says which run came before it")
        if up in (None, ""):
            return
        if not is_run_id(up) or up in seen:
            raise UnknownLimits.of(f"run {rid} has an invalid resumed_from link")
        older, why = ledger.look_run(p, up)
        checked_missing = why == ledger.MISSING and rec.get("no_limits_from") == up
        rec = {**(older or {}), "run_id": up}


def stays_with(p, prev: dict, model: str | None = None) -> str | None:
    """Who goes on with the job when nobody is named for it: the one who was at it, where somebody is to take no part.
    model: named without its AI, so it is that one's; ValueError when that is one of those."""
    barred = (of(p, prev) or {}).get("not_these")
    if not barred:
        return None
    if whose_model := model and whose(p, load_config(p), model):
        if whose_model in barred:
            raise ValueError(f"{model} is a model of {whose_model}, which is to take no part in this job, as was said at the page: "
                             f"name it with --to {whose_model} if it is to come back in")
        return whose_model
    return prev.get("provider") or prev.get("agent") or prev.get("to")


def go_on(p, req, prev: dict, model_of: Callable[[str], str] | None = None) -> None:
    """Put into `req`, which goes on with the job of `prev`, what holds for that job and is not said anew in it.
    model_of: the model ccx picks for a reviewer of whom only the effort was said; ValueError when it knows none."""
    begun_here = asked(p, req.run_id or os.environ.get("CCX_RUN_ID") or "")
    held = begun_here if begun_here is not None else of(p, prev)
    if held is None:
        return
    now, who = {k: held[k] for k in WISHES if held.get(k)}, req.provider or req.to
    if barred := [x for x in now.pop("not_these", []) if x != who]:
        now["not_these"], req.fallback = barred, False
    req.job_limits = now
    if req.review_round or req.side_message:              # ccx's own fix round has all that from the run it fixes
        return
    if begun_here is None:                                # else the page has worked it out already
        if req.reviewer and not req.reviewer_kept:        # one kept from the run before is in there already, if it was named
            agent, model, effort = split_spec(req.reviewer)
            now["reviewer"] = {k: v for k, v in (("agent", agent), ("model", model), ("effort", effort)) if v}
        if req.reviewer or req.review == "on":
            now.pop("no_review", None)
        elif req.review == "off":
            now["no_review"] = True
        if req.check and not (now.get("check_means") and req.check == now.get("check_cmd")):          # the one named at the page is not asked for any more
            now.pop("check", None), now.pop("check_cmd", None), now.pop("check_means", None)
    by = now.get("reviewer") or {}
    if by.get("agent") in barred:
        raise ValueError(f"{by['agent']} is to take no part in this job, as was said at the page: name another --reviewer")
    if req.mode != "write":
        return
    if not req.check and not req.check_not_run and now.get("check_cmd"):
        req.check, req.check_origin = now["check_cmd"], "flag"          # one of those the person had listed for the page
    if now.get("no_review"):
        req.review = "off"
    elif by and by["agent"] != who and not req.reviewer and req.review != "off":             # it does not judge its own work
        req.reviewer, req.reviewer_kept, req.review = _spec(by, model_of), True, "on"           # as a name always does
    elif req.review is None and prev.get("review_mode") == "off":
        req.review = "auto"                               # nobody had said so: it was for want of one who may review


def _spec(by: dict, model_of) -> str:
    """The reviewer as a run takes it. An effort counts only beside a model."""
    model = by.get("model")
    if not model and by.get("effort") and model_of:
        try:
            model = model_of(by["agent"])
        except ValueError:                                # the review says it, when it comes to that
            pass
    return ":".join(x for x in (by["agent"], *((model, by.get("effort")) if model else ())) if x)


def reviewer_of(cfg: dict, rec: dict, limits: dict | None = None) -> str | None:
    """The reviewer that this run was given by name. In test review not the one that the page only picked to keep others out
    (`_reviewer` in ccx/apistart.py): a name overrides review.tests_model, and nobody had said one. `limits`: what holds for
    the job, where the record is of an older ccx and does not say."""
    name, held = rec.get("reviewer"), rec.get("job_limits") if isinstance(rec.get("job_limits"), dict) else limits or {}
    # Only to keep somebody out does the page pick one, and whoever is named, there or later at a terminal, is on record.
    picked = name and held.get("not_these") and split_spec(name)[0] != (held.get("reviewer") or {}).get("agent")
    return None if picked and (cfg.get("review") or {}).get("mode") == "tests" else name


def kept_out(req, cfg: dict, spec: dict) -> str | None:
    """Why this rung cannot take the job. A first read at the page has the limits only in the settings for this run."""
    barred = req.job_limits.get("not_these") if req.job_limits is not None else (cfg.get("review") or {}).get("takes_no_part")
    if spec["agent"] in (barred or ()):
        return f"{spec['rung']} left out of the plan ({spec['agent']} is to take no part in this job)"
    return None


def within(cfg: dict, limits: dict | None) -> dict:
    """The settings for this job: who may neither review it nor take over on a later rung."""
    barred = (limits or {}).get("not_these")
    return {**cfg, "review": {**(cfg.get("review") or {}), "takes_no_part": barred}} if barred else cfg
