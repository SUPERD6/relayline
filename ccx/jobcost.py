"""What a job has cost so far, all of its runs together: the first one, its reviews' fix rounds, every `ccx resume`, and the
legs other agents did (`ccx run --after`, `--carry-on`). The caps `--max-usd` and `--max-tokens` hold for the whole job, so
a run that goes on with one starts from here."""
from __future__ import annotations

import bisect
import math
import sys
import time

from . import daymoney, happened, ledger, livecap, onlyperson, readscope, subagents
from .config import LimitWrong, job_cap, load_config, usual_cap
from .joblimits import PLACES
from .metering import of_reviews
from .piececost import money_gone, pieces_of
from .printed import is_run_id
from .receipt import _spent, _tokens, _unknown, _unread
from .request import Request
from .runroot import in_folder, queue_piece
from .wholejob import is_side

CAPS = ("max_usd", "max_tokens")
CONNECTION_USD = 2.0          # of a job that a connection starts, where neither its entry nor `[run] max_usd` says
NEXT = "give a higher cap for the whole job, or do the rest yourself"


class JobSpent(ValueError):
    """The job has used up its cap: nothing is started. The text says how much and how to go on; `used` is that without
    the way on, for a caller with another one, `flag` the cap's, `hit` what livecap.reached says of it. `how`: the way on when
    no cap of the job is used up but the budget of the list it is from."""
    def __init__(self, used: str, flag: str, hit: dict, how: str = ""):
        super().__init__(f"{used} {how or f'To go on, give more than it has used: {flag} N (0 = no limit)'}")
        self.used, self.flag, self.hit, self.how = used, flag, hit, how


def usual(req, cfg: dict) -> None:
    """The one place where a job nobody gave a cap gets `[run] max_usd`, whichever command or connection started it. A
    review is held by the run it belongs to."""
    if "max_usd" not in req.caps_given and req.max_usd is None and req.caller not in ("ccx-review", "ccx-test-review"):
        req.max_usd = from_settings(cfg)


def from_settings(cfg: dict, *, connection: bool = False) -> float | None:
    """`[run] max_usd`; a connection still has a ceiling when the general setting means no limit."""
    amount = usual_cap(cfg, "max_usd")
    return amount or (CONNECTION_USD if connection else None)


def usd(v) -> float | None:
    """A cap as typed or set: 0 = no limit (None). One that is no amount is an error (config.job_cap)."""
    return job_cap("max_usd", v)


def fields(req) -> dict:
    """What a run's record says of its caps. `max_usd_chain`: what the job had cost before this run and how many of those
    attempts have no price (#1060, receipt.unpriced_cap); `cap_chain`: the same for the receipt, with either cap (#1616)."""
    usd, tokens = req.max_usd is not None, req.max_tokens is not None
    out = {}
    if req.caps_named:
        out["caps_named"] = list(req.caps_named)
    if req.usual_cap:
        out["usual_cap"] = True
    if req.legacy_max_usd is not None:
        out["legacy_max_usd"] = req.legacy_max_usd
    if req.budget_usd is not None:
        out["budget_usd"] = req.budget_usd
    if req.caps_given or usd or tokens:
        out["caps_given"] = list(req.caps_given)
    if tokens:
        out["max_tokens_cap"] = req.max_tokens
    if usd:
        out.update(max_usd_cap=req.max_usd, max_usd_chain=[req.chain_usd, req.chain_unknown])
    if usd or tokens:
        out["cap_chain"] = {"usd": req.chain_usd, "tokens": req.chain_tokens, "cache_reads": req.chain_cache_reads,
                            **({"unknown_attempts": req.chain_unread} if req.chain_unread else {})}
    return out


def stopped_at(hit: dict, req, record: dict) -> dict:
    """record["max_usd"] of a run stopped while it worked (#1616), by the cap `hit` (livecap.Cap): with what it came to."""
    spent = (req.chain_tokens + _tokens(record)["tokens"] if hit.get("unit")
             else round(daymoney.used(record), 4) if hit.get("day")
             else round(req.chain_usd + _spent(record), 4))
    return {**hit, "spent": max(spent, hit["spent"]), "stopped_before": livecap.REST}


def _up(rec: dict) -> tuple[str | None, bool]:
    """(previous run, broken link). A bad link is not an invitation to guess from the session."""
    if rec.get("continued"):   # a new task in an old session
        return None, False
    before = rec.get("resumed_from")
    if before is None or before == "":
        before = rec.get("review_of")
    if is_run_id(before):
        return before, False
    return None, before is not None and before != ""


def _carried(rec: dict) -> str | None:
    """The conversation it took over by `--carry-on`."""
    route = rec.get("route")
    on = route.get("carried_on") if isinstance(route, dict) else None
    return on.get("session") if isinstance(on, dict) else None


def _load(p, rid) -> dict | None:
    if not is_run_id(rid):
        return None
    try:
        rec = ledger.load_run(p, rid)
    except (OSError, ValueError, RecursionError):
        return None
    return {**rec, "run_id": rid} if isinstance(rec, dict) else None


def when(r: dict) -> tuple:
    """Which of a job's runs began first. By `ts`: an id says it by the clock on the wall, which goes back an hour once a year,
    and one of an older ccx only to the second."""
    ts = r.get("ts")
    if not ledger.is_finite_num(ts):
        try:
            ts = time.mktime(time.strptime(r["run_id"][:15], "%Y%m%d-%H%M%S"))
        except (ValueError, OverflowError):
            ts = 0
    return ts, r["run_id"]


def _day_before(found: dict) -> str:
    """How the id of a run that began after the first of these can begin at the earliest, wherever the clock was set since."""
    first = min(when({**(rec or {}), "run_id": rid})[0] for rid, rec in found.items())
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(first - 86400)) if first > 86400 else ""


def _talked_in(row: dict) -> list:
    """The conversations that a run of this ledger row worked in; of one that was cut off early only the one it went on with is known."""
    return [*(row["sessions"] if isinstance(row.get("sessions"), list) else ()), row.get("session_id")]


def last_id(p, session: str | None, until: dict | None = None) -> str | None:
    """The last run of ccx's in this conversation, begun before the run `until`: what `--carry-on` goes on with."""
    rows = [r for r in ledger.rows(p) if not r.get("type") and r.get("run_id") and session in _talked_in(r)
            and (until is None or when(r) < when(until))] if session else []
    return max(rows, key=when)["run_id"] if rows else None


def carried_from(p, rec: dict) -> str | None:
    """The run in whose conversation this one began with `--carry-on`."""
    return last_id(p, _carried(rec), rec)


def carried_sources(rows: list[dict], records: list[dict]) -> list[tuple[str, str]]:
    """Bulk carried_from for statistics. Look up the last run in the entire ledger before filtering by the report's
    date range: a newer run outside the report must not make an older one look like the one carried on."""
    queries = [(r, sid) for r in records if (sid := _carried(r))]
    if not queries:
        return []
    talks: dict[str, list[tuple]] = {sid: [] for _, sid in queries if isinstance(sid, str)}
    # A damaged session id can be a list or dict. Match it by equality as last_id does, without hashing it.
    odd = [(sid, []) for _, sid in queries if not isinstance(sid, str)]

    def history(sid):
        if isinstance(sid, str):
            return talks.get(sid)
        return next((dates for key, dates in odd if key is sid or key == sid), None) if sid and odd else None

    for row in rows:
        if row.get("type") or not row.get("run_id"):
            continue
        for sid in _talked_in(row):
            if (dates := history(sid)) is not None:
                dates.append(when(row))
    for dates in talks.values():
        dates.sort()
    for _, dates in odd:
        dates.sort()
    found = []
    for rec, sid in queries:
        dates = history(sid)
        if not dates:
            continue
        at = bisect.bisect_left(dates, when(rec))
        if at:
            found.append((rec["run_id"], dates[at - 1][-1]))
    return found


def _before(p, rec: dict) -> tuple[str | None, dict | None]:
    """(the run this one is said to go on from, its record when there is one)."""
    up, broken = _up(rec)
    if not up and not broken:
        up = last_id(p, _carried(rec), rec)
    return (up, _load(p, up)) if is_run_id(up) else (None, None)


def _on_the_job(rec: dict) -> bool:
    """Work that went on from another run's; a message answered in its session is none."""
    return bool(rec.get("resume_chain") or rec.get("review_of") or _carried(rec))


def _from(p, rid: str, rec: dict | None) -> str | None:
    """The run this one went on from: by its record, or by events.jsonl and its row when that is gone or cannot be read."""
    if rec is not None:
        return _before(p, rec)[0]
    row = next((r for r in ledger.rows(p) if r.get("run_id") == rid and not r.get("type")), {})
    return happened.after(p.runs / rid) or last_id(p, row.get("carried_on"), {"run_id": rid, "ts": row.get("ts")})


def root(p, rec: dict) -> str | None:
    """The first run of the job this one belongs to, as far back as records go."""
    seen: dict[str, dict] = {}
    while rec and rec.get("run_id") and rec["run_id"] not in seen:
        seen[rec["run_id"]] = rec
        up, rec = _before(p, rec)
    return min(seen.values(), key=when)["run_id"] if seen else None


def runs(p, prev: dict, *, for_merge: bool = False) -> tuple[dict[str, dict], dict[str, str | None]]:
    """({run id: record} of the job `prev` belongs to, {those with no record before them: the run they went on from, if any,
    whose record is gone}). A message answered in a session (resume_chain 0) is not work on the job.
    For an automatic merge, a failed scan or a lost decision in this copy cannot count as an empty history."""
    rows = {r["run_id"]: r for r in ledger.rows(p) if not r.get("type") and r.get("run_id")}
    found, first_ones, todo = {}, {}, [prev]
    while todo:                                                # back to where it began
        rec = todo.pop()
        if rec["run_id"] in found:
            continue
        found[rec["run_id"]] = rec
        up, old = _before(p, rec)
        if old:
            todo.append(old)
        else:
            first_ones[rec["run_id"]] = up
    first, others, up = _day_before(found), {}, {}
    try:
        names = [d.name for d in p.runs.iterdir() if d.name[:15] >= first and d.name not in found]
    except OSError:
        if for_merge:
            raise
        names = []
    damaged = set()
    for name in names:                    # what else went on from one of them: a run that has ended says so in its row
        if name in rows and not rows[name].get("resume_chain") and not rows[name].get("carried_on"):
            continue
        rec = _load(p, name) or {}
        if _on_the_job(rec):
            others[name], up[name] = rec, _from(p, name, rec)
        elif for_merge and not rec.get("mode") and not is_side(rec):
            # The slim ledger keeps the copy and mode, the start event keeps the parent. Follow that link
            # even through a read run, but never use a partial record to decide what the person wanted.
            row, start = rows.get(name, {}), happened.began(p.runs / name)
            if start.get("new_task"):
                continue
            if not row and not start:
                there, rec = (p.runs / name / "run.json").is_file(), _load(p, name) or {}    # again: written meanwhile?
                if there and not rec:                            # it may hold a decision on this very work: nothing else tells
                    raise ValueError(ledger.cannot_read(name))
                if _on_the_job(rec):
                    others[name], up[name] = rec, _from(p, name, rec)
                continue                                         # not written yet, or never: copy_lock keeps those out
            parent = start.get("after") or row.get("resumed_from") or last_id(p, row.get("carried_on"), row)
            if isinstance(parent, str):
                others[name], up[name] = {"run_id": name}, parent
            if (row.get("mode") or start.get("mode")) != "read" and row.get("cwd", prev.get("cwd")) == prev.get("cwd"):
                if not parent and row.get("resume_chain") and row.get("cwd") == prev.get("cwd"):
                    raise ValueError(ledger.cannot_read(name))
                damaged.add(name)
    while more := {n: r for n, r in others.items() if n not in found and up[n] in found}:
        found.update(more)
    if lost := damaged.intersection(found):
        raise ValueError(ledger.cannot_read(min(lost)))
    return found, first_ones


def _answered(rec: dict) -> bool:
    """A message answered in a session of the job, by an AI that may change files: no work on the job, but in its folder."""
    return is_side(rec) and rec.get("mode") == "write"


def whole(p, rows: list[dict]) -> dict[str, list[dict]]:
    """{the run a job began with: the ledger rows of all of it, its reviews too}, in the order they began. For looking at many
    jobs that are over: it reads a record only of a run that goes on with another, once."""
    by_id, came, talks = ledger.runs_by_id(rows), {}, {}
    for r in sorted(by_id.values(), key=when):
        for sid in dict.fromkeys(x for x in _talked_in(r) if isinstance(x, str)):
            if sid:
                talks.setdefault(sid, []).append(when(r))
    for rid, r in by_id.items():
        def last(session) -> str | None:            # as last_id, without going through the ledger for each
            before = talks.get(session, []) if isinstance(session, str) else []
            at = bisect.bisect_left(before, when(r))        # noqa: B023 — used in this round only
            return before[at - 1][-1] if at else None
        if str(r.get("label") or "").startswith("review:"):
            came[rid] = r["label"][7:]
        elif r.get("resume_chain") or r.get("carried_on"):
            try:
                rec = _load(p, rid)
                if rec:
                    up, broken = _up(rec)
                    if broken:
                        continue
                    came[rid] = up or last(_carried(rec))
                elif is_run_id(rid):
                    came[rid] = happened.after(p.runs / rid) or last(r.get("carried_on"))
                else:
                    continue
            except Exception:  # noqa: BLE001 — an odd old record: its conversation tells
                came[rid] = None
            came[rid] = came[rid] or last(r.get("session_id"))
    out: dict[str, list[dict]] = {}
    for r in sorted(by_id.values(), key=when):
        rid = r["run_id"]
        at, seen = rid, set()
        while came.get(at) in by_id and at not in seen:
            seen.add(at)
            at = came[at]
        out.setdefault(at, []).append(r)
    return out


@readscope.once
def past_damaged(p, found: dict, up: list[str], answers: bool = False) -> dict:
    """The runs of a job, {id: record}, with those that records do not lead to: one whose own is gone or damaged is None,
    and events.jsonl says what it went on from. up: what the first ones went on from. `answers`: with those `_answered`."""
    found = dict(found)
    while up:
        rid = up.pop()
        if is_run_id(rid) and rid not in found:
            found[rid] = _load(p, rid)
            up += [x for x in [_from(p, rid, found[rid])] if x]
    first, rows = _day_before(found), {r.get("run_id"): r for r in ledger.rows(p) if not r.get("type")}
    talks = {a.get("session_id") for rec in found.values() for a in ledger.attempts_of(rec or {})} - {None} if answers else set()
    recs = {d.name: _load(p, d.name) for d in p.runs.iterdir() if d.name[:15] >= first and d.name not in found
            and ((row := rows.get(d.name)) is None or row.get("resume_chain") or row.get("carried_on")
                 or row.get("mode") == "write" and not talks.isdisjoint(row.get("sessions") or ()))}
    later = {rid: _from(p, rid, rec) for rid, rec in recs.items() if rec is None or _on_the_job(rec) or answers and _answered(rec)}
    while more := [rid for rid, came in later.items() if came in found and rid not in found]:
        found.update({rid: recs[rid] for rid in more})
    return found


@readscope.once
def in_its_folder(p, prev: dict) -> dict[str, dict | None]:
    """`runs`, with all others that may have changed files for it: one whose record is there and cannot be read (None), and a
    message answered in its session."""
    found, first_ones = runs(p, prev)
    return {rid: rec for rid, rec in past_damaged(p, found, [up for up in first_ones.values() if up], answers=True).items()
            if rec or (p.runs / rid / "run.json").exists()}


def before(p, prev: dict, job=None) -> dict:
    """The five `chain_*` of a Request: what the job cost up to now. job: `runs`, when the caller has it."""
    out = {"chain_usd": 0.0, "chain_tokens": 0, "chain_cache_reads": 0, "chain_unknown": 0, "chain_unread": 0}
    found, first_ones = job or runs(p, prev)
    reviews: dict[str, list[dict]] = {}
    chained: set[str] = set()
    for r in ledger.rows(p):
        if r.get("type"):
            continue
        if str(r.get("label") or "").startswith("review:"):
            reviews.setdefault(str(r["label"])[7:], []).append(r)
        elif r.get("resume_chain") or r.get("carried_on"):
            chained.add(r.get("run_id"))

    def add(usd, tokens, reads, unknown, unread):
        for k, v in zip(out, (usd, tokens, reads, unknown, unread)):
            out[k] += v
    for rid, rec in found.items():
        if rows := reviews.get(rid):       # every review there was: the record has the last one, and none that was dropped
            rec = {**rec, "review": None, "review_dropped": None}
            for row in rows:
                u = row.get("usage") or {}
                add(row.get("ae_usd") or 0, sum(u.get(k) or 0 for k in ("input", "cached", "output")), u.get("cached") or 0,
                    int(ledger.row_cost_unknown(row)), int(ledger.row_usage_unread(row)))
        mine = _tokens(rec)
        add(_spent(rec), mine["tokens"], mine["cache_reads"], _unknown(rec), _unread(rec) + int(of_reviews(rec, "used_unknown")))
        if rid in first_ones:              # what came before it: a pipeline's earlier stages, a run that was cleaned up
            up = first_ones[rid]
            was, usd = rec.get("cap_chain") or {}, rec.get("max_usd_chain") or [0, 0]
            if was or not up:
                # Keep recorded totals as a lower bound. A broken link cannot certify that they are complete.
                _, broken = _up(rec)
                subtotal = was.get("usd")
                if broken and subtotal is None:  # before cap_chain, only max_usd_chain kept the amount
                    subtotal = usd[0]
                add(subtotal or 0, was.get("tokens") or 0, was.get("cache_reads") or 0,
                    max(usd[1], int(broken)), max(was.get("unknown_attempts") or 0, int(broken)))
            else:
                c = ledger.chain_cost(p, [up])
                t = c["tokens"]
                add(c["ae_usd"] or 0, sum(t[k] or 0 for k in ("input", "cached", "output")), t["cached"] or 0,
                    (c.get("cost_unknown_runs") or int(c["ae_usd"] is None)) + (up in chained), c.get("usage_unread_runs") or 0)
    # a later stage of a pipeline was told of stages that no record ties to it
    out["chain_usd"] = max(out["chain_usd"], ((prev.get("cap_chain") or {}).get("usd") or 0) + _spent(prev))
    return out


def named_last(found: dict[str, dict], cap: str) -> dict | None:
    """The run of the job on whose command this cap was named last (0 = no limit counts, too)."""
    return max((r for r in found.values() if cap in (r.get("caps_named") or ())), key=when, default=None)


def _legacy_usd(records) -> float | None:
    """The old dollar ceiling, separate from any tighter default applied since. Older versions kept only the amount."""
    amounts = (r.get("max_usd_cap") if r.get("caps_given") is None else r.get("legacy_max_usd") for r in records)
    return min((v for v in amounts if ledger.is_finite_num(v) and v > 0), default=None)


def _connection_default(prev: dict) -> bool:
    """Queues and pipelines also mark a usual cap, but only a connection has a fallback when [run] says 0."""
    return bool(prev.get("usual_cap") and not queue_piece(prev) and not prev.get("pipeline"))


def of_connection(job: tuple | None, legacy: float | None) -> bool:
    """Did an MCP connection begin this job, and is the connection's cap all it ever had, in each of its runs? Then a higher one,
    which only the person can write into the connection's entry, counts for it as well. A first run whose record is gone may have
    had another, and the page and the API have no entry: what they give is `[run]`'s."""
    if not job or legacy or any(job[1].values()):
        return False
    return all(_connection_default(r) and r.get("asked_by") not in PLACES for r in job[0].values())


def caps_now(p, prev: dict) -> tuple:
    """The job, the records that set its caps, the limits to compare against, and any old ceiling of unknown origin.
    Only a named cap (including 0) takes precedence over today's settings."""
    try:
        job = runs(p, prev)
    except Exception:  # noqa: BLE001 — `before` meets it again, and says so
        job = None
    given = prev.get("caps_given") or ()
    kept, limits = {}, {}
    cfg = legacy = None
    for k in CAPS:
        source = named_last(job[0], k) if job else None
        if not source and k in (prev.get("caps_named") or ()):
            source = prev
        if k == "max_usd" and not source:
            legacy = _legacy_usd(job[0].values() if job else [prev])
        if source or (k in given and not (k == "max_usd" and legacy)):
            kept[k] = source or prev
            limits[k] = kept[k].get(k + "_cap")
            continue
        if cfg is None:
            cfg = load_config(p)
        if k == "max_usd":
            limit = from_settings(cfg, connection=_connection_default(prev))
            if legacy and (not limit or legacy < limit):
                limit = legacy
        else:
            limit = usual_cap(cfg, k)
        limits[k] = limit
    return job, kept, limits, legacy


def look(p, prev: dict | None, caps: dict, *, ask: bool = False, after: bool = False) -> None:
    """Before `--bg` detaches: raise JobSpent as the run itself would. A pipeline's stage counts as one there too. `ask`: this is
    the last look before it starts, so the person is asked about a raised cap here, where they are. `after`: it is `ccx run --after`."""
    take_over(p, Request(to="", brief="", handover=after, **caps), prev, ask=ask)


def take_over(p, req, prev: dict | None, *, ask: bool = False) -> None:
    """Tell a run that goes on with a job what that cost, and keep the caps last named for the job when none is named
    now. Raises JobSpent when one is used up."""
    if not prev:
        if (req.to or ask) and (over := over_usual(p, req)):
            _raise(p, req, "run", over)
        return
    piece = None if req.queue_run else _refuse_if_spent(p, prev)       # `ccx q run` has looked, and adds up what its pieces cost
    job, kept, limits, legacy = caps_now(p, prev)
    part = piece if piece and piece[1].get("part") else None
    if part:
        work = job[0] if job else {prev["run_id"]: prev}
        limits["max_usd"] = now_for(p, part, work)
    req.legacy_max_usd = None if "max_usd" in req.caps_named else legacy
    # A connection can carry on with its own cap. Its flag alone cannot lift the limit of a job inherited from elsewhere.
    usual = req.usual_cap and of_connection(job, legacy)
    raised = []
    for k in CAPS:
        had, now = limits[k], getattr(req, k)
        if part and k == "max_usd" and (req.usual_cap or k not in req.caps_named):
            # a connection's cap is a ceiling: it asks for no more than there is. What was not named is what the part may cost now.
            req.max_usd = min(filter(None, (now, had)), default=None) if req.usual_cap else had
            if req.usual_cap or not had or _named_for_part(work):      # a share is nobody's `--max-usd` (daymoney.start)
                req.caps_given = tuple(dict.fromkeys((*req.caps_given, k)))
            continue
        if k in req.caps_named and had and (not now or now > had) and not (usual and k == "max_usd"):
            raised.append(f"--{k.replace('_', '-')} {now or 0}")
        if k in req.caps_given or k in req.caps_named:
            continue
        if k in kept:
            # A connection using today's default also observes a lower cap the person named. Its own previous
            # default does not bind it, and a higher job cap (including unlimited) cannot lift this connection's.
            if k == "max_usd" and req.usual_cap and (usual or not had or now and now < had):
                continue
            setattr(req, k, had)
            req.caps_given = (*req.caps_given, k)
            if k == "max_usd":
                req.usual_cap = bool(kept[k].get("usual_cap"))
        else:
            if k == "max_usd" and _connection_default(prev):
                req.usual_cap = True
            if had and (not now or now > had):   # the setting may have tightened since this request was made
                setattr(req, k, had)
    budget = (job and named_last(job[0], "budget_usd") or prev).get("budget_usd")
    if budget is None and isinstance(held := prev.get("held_to"), dict):  # older records kept it only here
        if ledger.is_finite_num(old := held.get("budget_usd")) and old >= 0:
            budget = old
    if "budget_usd" in req.caps_named and req.budget_usd > subagents.cap_usd(budget, load_config(p)):
        raised.append(f"--budget {req.budget_usd:g}")
    elif req.budget_usd is None:           # kept, as the others are
        req.budget_usd = budget
    if req.max_usd is None and req.max_tokens is None:
        return _tell(p, req, prev, raised, ask)
    try:
        cost = before(p, prev, job)
    except Exception as e:  # noqa: BLE001 — an odd old record never fails the run; its receipt says the cap may not hold
        print(f"ccx: what this job cost so far could not be read in full ({type(e).__name__}: {str(e)[:120]}): the cap "
              "counts the last run only", file=sys.stderr, flush=True)
        cost = {"chain_usd": _spent(prev), "chain_tokens": _tokens(prev)["tokens"], "chain_unknown": 1, "chain_unread": 1}
    for k, v in cost.items():
        setattr(req, k, v)
    if hit := livecap.reached(req, {}, 0.0, 0):
        name = livecap.flag(hit)
        more = f", plus {req.chain_unknown} attempt(s) whose cost is unknown" if req.chain_unknown and not hit.get("unit") else ""
        raise JobSpent(
            f"nothing was started: this job has used {livecap.amount(hit, 'spent', '.4f')}{more}, and its cap is "
            f"{livecap.amount(hit)}. The cap ({name}, or [run] {name[2:].replace('-', '_')}) counts the whole job, whoever works "
            "on it.", name, hit)
    _tell(p, req, prev, raised, ask)


def _refuse_if_spent(p, prev: dict) -> tuple[dict, dict] | None:
    """Before a run goes on by itself with the work of a piece: raises JobSpent when what its list or the piece may cost is used
    up. (the queue, the item), None when it is no piece's."""
    found = None
    for root, q, it in pieces_of(p, prev):
        found = found or (q, it)
        if gone := money_gone(q, it):
            whose, most, used = gone
            raise JobSpent(f"nothing was started: this is work on piece {it['id']} of a list (`ccx q ls`), and the budget of the {whose}, "
                           f"${most:g}, is used up (${used:.4f} spent).", "--max-usd", {"cap": most, "spent": used},
                           how=f"`ccx q{in_folder(root)} budget N` raises it" if whose == "list" else
                           "Do the rest yourself, or add it as a piece of its own")
    return found


def part_of(p, rec: dict) -> tuple[dict, dict] | None:
    """(the queue, the item) when this run is work on a part of a split piece."""
    piece = next(pieces_of(p, rec), None)
    return piece[1:] if piece and piece[2].get("part") else None


def _named_for_part(job: dict[str, dict]) -> dict | None:
    """The run on whose command a person named a cap last for the work on a part itself: not for its list, not by a connection."""
    named = named_last({rid: r for rid, r in job.items() if queue_piece(r) or not r.get("usual_cap")}, "max_usd")
    return None if named and queue_piece(named) else named


def now_for(p, part: tuple[dict, dict], job: dict[str, dict]) -> float | None:
    """What may be spent in all on this part now, by the runs of its job: the cap that a person named last for the work itself
    (`ccx resume ... --max-usd N`), else its share, not what that was once or the cap of the whole. What an MCP connection passes
    is a ceiling for the run it starts, and no cap of the part."""
    named = _named_for_part(job)
    return named.get("max_usd_cap") if named else _share(p, *part)


def _share(p, q: dict, it: dict) -> float | None:
    """What a part of a split piece may cost in all now, as `ccx q run` would start it (0 typed there: no limit)."""
    from .queue import may_cost
    return usd(may_cost(q, it, from_settings(load_config(p))))


def over_usual(p, req) -> list[str]:
    """What was typed for a job that begins and lies above the caps that every job has here (`[run]`); 0: none at all."""
    cfg, out = load_config(p), []
    for k in CAPS:
        now = getattr(req, k)
        try:
            have = usual_cap(cfg, k)
        except LimitWrong:                 # nobody can tell whether this one is above it: it counts as above
            have = -1
        if k in req.caps_named and have and (not now or now > have) and not (req.usual_cap and k == "max_usd"):
            out.append(f"--{k.replace('_', '-')} {now or 0}")
    return out


def _tell(p, req, prev: dict, raised: list[str], ask: bool = False) -> None:
    """A cap is raised: the person is asked, where that is switched on, and the next session's start says it when the AI in
    the lead did it; not for a mere look (no `to`)."""
    if raised and (req.to or ask):
        how = "run --carry-on" if req.to and not req.resume_run else f"{'run --after' if req.handover else 'resume'} {prev['run_id']}"
        _raise(p, req, how, raised)


def _raise(p, req, how: str, raised: list[str]) -> None:
    if req.caps_agreed:
        return
    line, amounts = " ".join(["ccx", how, *raised]), " ".join(raised)
    if req.to:
        onlyperson.raised_cap(p, line, amounts, how != "run")
    else:                                  # before it detaches: the half that does the work tells
        onlyperson.ask_cap(line, amounts, how != "run")


def more(spent: float, cap: float) -> float:
    """What to name so that a job at its cap can go on: as much again on top, and no step too small to get anywhere."""
    return math.ceil(round((spent + max(cap, 0.5)) * 100, 6)) / 100


def later(p, req, rec: dict, counted: dict) -> None:
    """For a review of `rec`, or the fix round after it, that comes when the job may have gone on (ccx/latereview.py): the
    caps last named for the job, and in the `chain_*` what all of it cost but `counted`, which whoever runs `req` adds
    before asking whether a cap is reached. A piece of the queue has the queue's own budget."""
    if queue_piece(rec):
        req.caps_given = tuple(rec.get("caps_given") or ())         # no limit was named, too: `usual` leaves it alone
        if part := part_of(p, rec):                                 # the others may have used up what it was given then
            req.max_usd = _share(p, *part)
        return
    if rec.get("usual_cap") and part_of(p, rec):
        req.usual_cap = True                                        # what its connection allowed holds for its review, too
    try:
        take_over(p, req, rec)
    except JobSpent:
        pass                               # the caller's own look finds the same, and writes it down
    if req.max_usd is None and req.max_tokens is None:
        return
    mine = _tokens(counted)
    for k, own in (("chain_usd", _spent(counted)), ("chain_tokens", mine["tokens"]), ("chain_cache_reads", mine["cache_reads"]),
                   ("chain_unknown", _unknown(counted)),
                   ("chain_unread", _unread(counted) + int(of_reviews(counted, "used_unknown")))):
        setattr(req, k, max(0, getattr(req, k) - own))


def raised(rec: dict) -> list[str]:
    """The option a resume of this run needs because its job has used up its cap: as much again on top. [] when there is
    something left, or no cap."""
    was = rec.get("cap_chain") or {}
    usd = (was.get("usd") or 0) + _spent(rec)
    tokens = (was.get("tokens") or 0) + _tokens(rec)["tokens"]
    out = []
    for flag, cap, spent in (("--max-usd", rec.get("max_usd_cap"), usd), ("--max-tokens", rec.get("max_tokens_cap"), tokens)):
        if cap and spent >= cap:
            out += [flag, str(more(spent, cap) if flag == "--max-usd" else spent + cap)]
    return out


def raised_for_answer(rec: dict) -> list[str]:
    """Only suggest a higher cap when it can be calculated from the record."""
    try:
        return raised(rec)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return []


def answer_line(rec: dict) -> str:
    """The resume command shared by the project, command line and page."""
    return " ".join([f'ccx resume {rec["run_id"]} --brief-file FILE', *raised_for_answer(rec)])
