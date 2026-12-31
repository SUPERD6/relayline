"""A formal comparison over a week (proposal H11): of the delegable tasks that come up, about half the lead does
itself and half go out through ccx, balanced by kind of work and difficulty, and both halves are measured the same
way — the lead's own tokens and spend in the task's window, what ccx spent on the task (all of its runs and their
reviews, ccx/jobcost.py), wall time, and whether the work held up. The everyday A/B sampling (`defaults.ab_self_rate`,
off by default) stays as it is; a trial sets its own share for its days and makes the halves comparable.

Windows: a self-run is measured from the moment ccx said "do this one yourself" to `ccx ab done`; a delegated task
in each of its runs and reviews, from the start to the end plus TAIL_S for the lead reading and checking the result.
Both count only the lead conversation the task belongs to when it is known. A turn in the time of two tasks counts for
the one the lead began last (a review or a fix round ccx starts begins nothing); a self-run in whose time another task
was begun is left out, as its sample has that one's turns.

A third half, "native": Claude Code doing the task with its own built-in helpers or a dynamic workflow
(ultracode). ccx does not see those, so the person tags the conversation afterwards (`ccx trial tag --arm native
--session ID`), and its whole spend — the conversation plus every helper and workflow agent it started — is read
from that conversation's own files. The report compares each half with the lead doing it itself only within the
same kind of work and difficulty, weighted by how many tasks each bucket has."""
from __future__ import annotations

import json
import random
import time

from .config import Paths
from .jsonfile import atomic_json
from .readscope import once

ARMS = ("self", "delegated", "native")
TAIL_S = 600              # the lead reads and checks a delegated result in about this long after it returns
SOON_S = 60               # a run that starts this soon after the one before it is ccx's own next round, not the lead's asking
OLD_PRICE = "priced by an older ccx: one price for all its requests, whatever their model and length"
MIN_PER_ARM = 10          # below this, the numbers are shown but not called a result


def _file(p: Paths):
    return p.state / "trial.json"


def active(p: Paths, now: float | None = None) -> dict | None:
    try:
        t = json.loads(_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    now = now or time.time()
    return t if t.get("stopped") is None and now < float(t["end"]) else None


def start(p: Paths, days: float = 7.0, rate: float = 0.5, note: str = "") -> dict:
    if not 0 < rate < 1:
        raise ValueError("--rate must be between 0 and 1")
    t = {"id": time.strftime("trial-%Y%m%d-%H%M%S"), "start": time.time(), "end": time.time() + days * 86400,
         "rate": rate, "note": note, "stopped": None}
    old = active(p)
    if old:
        raise ValueError(f"a trial is already running ({old['id']}); `ccx trial stop` first")
    _file(p).parent.mkdir(parents=True, exist_ok=True)
    prev = _last(p)
    if prev:                               # keep the ended trial (and its void reason) before it is replaced
        with (p.state / "trials.jsonl").open("a", encoding="utf-8") as h:
            h.write(json.dumps(prev) + "\n")
    atomic_json(_file(p), t)
    return t


def stop(p: Paths, void: str | None = None) -> dict:
    """End the running trial. With `void`, the trial is recorded as void with that reason — the running one, or
    the last one when it has already ended — and its report claims no result."""
    if void is not None and not void.strip():
        raise ValueError("--void needs a reason")
    t = active(p)
    if not t and void:
        t = _last(p)
        if not t:
            return {"stopped": None, "note": "no trial yet"}
        t["stopped"] = t.get("stopped") or min(time.time(), float(t["end"]))
    elif not t:
        return {"stopped": None, "note": "no trial running"}
    else:
        t["stopped"] = time.time()
    if void:
        t["void"] = void
    atomic_json(_file(p), t)
    return t


def bucket(kind: str | None, b: float | None) -> str:
    return f"{kind or 'any'}:b{round(b) if b is not None else '?'}"


def _counts(p: Paths, t: dict) -> dict[str, dict[str, int]]:
    from . import ledger
    out: dict[str, dict[str, int]] = {}
    for r in ledger.rows(p):
        if r.get("type") not in (None, "selfrun") or r.get("trial") != t["id"] or r.get("resume_chain"):
            continue                       # one that goes on with a task is no second one (older rows have its trial)
        arm = "self" if r.get("type") == "selfrun" else "delegated"
        c = out.setdefault(r.get("bucket") or bucket(r.get("kind"), r.get("b")), {"self": 0, "delegated": 0})
        c[arm] += 1
    for s in _open_samples(p):
        if s.get("trial") == t["id"]:
            out.setdefault(s.get("bucket", "?"), {"self": 0, "delegated": 0})["self"] += 1
    return out


def _open_samples(p: Paths) -> list[dict]:
    """The self-runs that `ccx ab done` has not closed."""
    out = []
    for f in (p.state / "ab").glob("*.json") if (p.state / "ab").exists() else ():
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(s, dict):
            out.append(s)
    return out


def assign(p: Paths, t: dict, kind: str | None, b: float | None, rng=random) -> str:
    """'self' or 'delegated' for the next task of this kind and difficulty: the half that is behind the chosen
    split gets it; a draw at the rate only when the bucket is exactly on it (e.g. its first task)."""
    c = _counts(p, t).get(bucket(kind, b), {"self": 0, "delegated": 0})
    n = c["self"] + c["delegated"]
    if n and abs(c["self"] - t["rate"] * n) > 1e-9:
        return "self" if c["self"] < t["rate"] * n else "delegated"
    return "self" if rng.random() < t["rate"] else "delegated"


def _lead(p: Paths, agent: str, start_ts: float, end_ts: float, session: str | None, subs: set[str],
          compressed: bool = False, memo: dict | None = None, times: list[tuple] = (), me: str = "") -> dict:
    """The lead's own usage from start to end; with `times` (task_times) only in those of the task `me`: a turn in two of
    them counts once, and one in the time of another task that began later counts there. "unmeasured"
    says why it could not be read or priced (e.g. the conversation's files are gone): such a run is shown but left out
    of the comparison."""
    from . import sessions, usage
    from .agents.codex_log import UNKNOWN_FORM
    skipped: list = []
    unread: list = []                      # compressed Codex files in the window that were not read in full (#904)
    if sessions.of(agent) is None:         # not read at all (#1199 step 4): said so, never a zero spend
        return {"tokens": 0, "usd": 0.0, "turns": 0, "unread": unread,
                "unmeasured": f"{sessions.not_read(agent)}: lead conversation {session}"}
    mine = [x for x in times if x[4] == me] or [(start_ts, end_ts, start_ts, session, me)]
    others = [x for x in times if x[4] != me and x[0] <= end_ts and x[1] >= start_ts]
    evs = sessions.events(agent, start_ts, subs, skipped=skipped, unread=unread, compressed=compressed,
                          memo=memo)[0]
    for a, b, _, own, _ in mine:
        if not own:
            continue
        why = next((r for d, r in skipped if own in str(d) and r != UNKNOWN_FORM), None)
        if why is None and sessions.lost(agent, a, b, subs, own, compressed=compressed, memo=memo):
            why = usage.CLAUDE_LOST if agent == "claude" else UNKNOWN_FORM             # in this window, by the lead or a sub-agent of its own (#1564)
        if why is None and agent == "claude" and not usage.session_files(own):
            why = "files gone"             # e.g. a temporary scratchpad's conversation, deleted with it
        if why:
            return {"tokens": 0, "usd": 0.0, "turns": 0, "unread": unread,
                    "unmeasured": f"{why}: lead conversation {own}"}
    tok, usd, n, seen = 0, 0.0, 0, set()
    from .context import request_usd, turn_tokens
    for e in evs:
        said = (None, e.get("session"), e.get("parent"))         # a conversation and its own built-in helpers
        began = max((at for a, b, at, s, _ in mine if a <= e["ts"] <= b and s in said), default=None)
        if began is None:
            continue
        seen |= {e.get("session"), e.get("parent")}
        since = [s for a, b, at, s, x in others if (began, me) < (at, x) and a <= e["ts"] <= b and s in said]
        if any(since):
            continue                       # a task begun since: it counts there
        if since:                          # `ccx ask`, `ccx batch`, a list's pieces, an older ccx: may be of this conversation
            return {"tokens": 0, "usd": 0.0, "turns": 0, "unread": unread,
                    "unmeasured": "another task was begun in its time, and its record does not say in which conversation"}
        used = turn_tokens(e["usage"]) + int(e["usage"].get("output_tokens", 0) or 0)
        price = request_usd(p, agent, e.get("model"), e["usage"])
        if price is None:                  # as $0 it would make handing over look cheaper
            return {"tokens": 0, "usd": 0.0, "turns": 0, "unread": unread,
                    "unmeasured": f"no price for {agent}:{e.get('model') or 'unknown'}: lead conversation {session}"}
        tok, usd = tok + used, usd + price
        n += 1
    if gone := next((s for s in dict.fromkeys(x[3] for x in mine)
                     if s and s not in seen and not sessions.has_session(agent, s, compressed)), None):
        # No turns and no session file of this lead at all, asked of its own reader (e.g. its Codex date folder was
        # not listed, or the file is gone): not counted as a zero spend. A lead whose own file was found and read but has no turns in the
        # window (it sat idle) is a real zero, as before; a file that could not be read is caught above.
        why = "no lead turns found and no session file for it"
        if skipped:
            why += f" ({len(skipped)} other session folder(s) or file(s) could not be read)"
        return {"tokens": 0, "usd": 0.0, "turns": 0, "unread": unread,
                "unmeasured": f"{why}: lead conversation {gone}"}
    return {"tokens": tok, "usd": round(usd, 6), "turns": n, "unread": unread}


def _at_work(job: list[dict]) -> list[tuple]:
    """When the runs and reviews of a job were at work, with what overlaps made one: [(start, end, when the lead began it,
    in which conversation, which tool that lead is)]. A review and what follows at once (a fix round) ccx began: they are
    part of what the lead began before, which another task may have come after."""
    from .ledger import is_finite_num
    out: list[tuple] = []
    for r in sorted((r for r in job if is_finite_num(r.get("ts"))), key=lambda r: r["ts"]):
        a = r["ts"]
        b = a + sum(r[k] for k in ("seconds", "check_seconds") if is_finite_num(r.get(k)))
        who = str(r.get("caller") or "claude")
        last = out[-1] if out else (a, a, a, r.get("lead_session"), who)
        same = a <= last[1] + SOON_S and who == last[4] or str(r.get("label") or "").startswith("review:")
        if out and a <= last[1]:
            out[-1] = (last[0], max(b, last[1]), *last[2:])
        else:
            own = r.get("lead_session") or (last[3] if who == last[4] else None)
            out.append((a, b, *(last[2:] if same else (a, own, who))))
    return out


def task_times(p: Paths, rows: list[dict], jobs: dict[str, list[dict]], now: float) -> dict[str, list[tuple]]:
    """By lead, when a turn of it belongs to which task: (start, end, when the lead began it, in which conversation or None
    when that is not known, the task), of every delegated task of these ledger rows, whatever it was for, of every tagged
    (part of a) conversation, and of every self-run, also one that `ccx ab done` has not closed."""
    from .ledger import is_finite_num
    out: dict[str, list[tuple]] = {}
    for rid, job in jobs.items():
        lead = next((r for r in job if r["run_id"] == rid), job[0])
        for a, b, at, own, who in _at_work(job):
            # another lead may have gone on with it; what a person carried on in a terminal is in no lead's conversation
            for tool in {who, str(lead.get("caller") or "claude") if own else who}:
                out.setdefault(tool, []).append((a, min(b + TAIL_S, now), at, own, rid))
    for r in rows:
        if r.get("type") == "selfrun":
            a, b = _self_time(r)
            out.setdefault(str(r.get("agent")), []).append((a, b, a, r.get("lead_session"), str(r.get("ab_id"))))
        elif r.get("type") == "trialtag" and is_finite_num(r.get("first")) and is_finite_num(r.get("last")):
            out.setdefault(str(r.get("agent")), []).append((r["first"], r["last"], r["first"], r.get("session"), _tag_id(r)))
    for s in _open_samples(p):
        if is_finite_num(s.get("ts")):
            out.setdefault(str(s.get("caller")), []).append((s["ts"], now, s["ts"], s.get("lead_session"), str(s.get("id"))))
    return out


def _tag_id(r: dict) -> str:
    return f"tag:{r.get('session')}:{r.get('since')}"


def _self_time(r: dict) -> tuple[float, float]:
    from .ledger import is_finite_num
    end = r["ts"] if is_finite_num(r.get("ts")) else 0.0
    return end - (r["seconds"] if is_finite_num(r.get("seconds")) else 0.0), end


def left_out(r: dict, times: dict[str, list[tuple]]) -> str | None:
    """Why a self-run is none to compare with; None: it is one."""
    from . import ledger
    from .agents.codex_log import UNKNOWN_FORM
    from .metering import used_tokens_unpriced
    u = r.get("usage4")
    if u == {} or u and not ledger._are_tokens(u):
        return UNKNOWN_FORM
    if used_tokens_unpriced({"usage": u, "ae_usd": r.get("ae_usd")}):
        return f"no price for {r.get('agent')}:{r.get('no_price') or r.get('model') or 'unknown'}"
    if not r.get("by_request"):
        return OLD_PRICE
    if not r.get("messages") or not ledger.is_finite_num(r.get("ae_usd")):
        return "no lead turns found in its time"
    return _mixed(times.get(str(r.get("agent")), ()), *_self_time(r), r.get("lead_session"), str(r.get("ab_id")))


def _mixed(times: list[tuple], start: float, end: float, session: str | None, me: str) -> str | None:
    """Said when another task was begun from start to end, maybe in this conversation: what it used has the turns of both."""
    return next(("another task was begun in its time" for _, _, at, s, x in times
                 if x != me and (start, me) < (at, x) and at <= end and (s is None or session in (None, s))), None)


def _tag_left_out(r: dict, times: dict[str, list[tuple]]) -> str | None:
    from .ledger import is_finite_num
    if not r.get("by_request"):
        return OLD_PRICE
    if is_finite_num(r.get("first")) and is_finite_num(r.get("last")):
        return _mixed(times.get(str(r.get("agent")), ()), r["first"], r["last"], r.get("session"), _tag_id(r))
    return None


def samples(p: Paths, t: dict, now: float | None = None, compressed: bool = False) -> list[dict]:
    """One row per task in the trial, both halves measured the same way."""
    from . import jobcost, ledger
    from .metering import used_tokens_unpriced
    now = now or time.time()
    rows = ledger.rows(p)
    subs = ledger.run_sessions(rows)
    verdicts = {r["run_id"]: r for r in rows if r.get("type") == "verify"}        # the last one wins
    out = []
    # Every run's window looks at the same session files: read and parse each once (#844). What counts of them is held
    # until this returns, so it grows with the history since the trial's first run.
    memo: dict = {}
    jobs = jobcost.whole(p, rows)
    times = task_times(p, rows, jobs, now)
    for r in rows:
        if r.get("type") == "selfrun" and r.get("trial") == t["id"]:
            u = r["usage4"] if ledger._are_tokens(r.get("usage4")) else {}
            from .context import turn_tokens
            why = left_out(r, times)
            out.append({"arm": "self", "bucket": r.get("bucket") or bucket(r.get("kind"), r.get("b")),
                        "lead_tokens": turn_tokens(u) + int(u.get("output_tokens", 0) or 0),
                        "lead_usd": r.get("ae_usd") or 0.0, "sub_usd": 0.0,
                        "minutes": round((r.get("seconds") or 0) / 60, 1), "ok": bool(r.get("ok")),
                        "judged": "lead", "agent": r.get("agent"),
                        **({"unmeasured": why} if why else {})})
        elif not r.get("type") and r.get("trial") == t["id"] and not r.get("resume_chain") and r["run_id"] in jobs:
            job = jobs[r["run_id"]]
            spans = _at_work(job)
            agent = str(r.get("caller") or "claude")
            lead = (_lead(p, agent, spans[0][0], now, r.get("lead_session"), subs, compressed=compressed, memo=memo,
                          times=times.get(agent, ()), me=r["run_id"])
                    if spans and ledger.is_finite_num(r.get("ts")) else
                    {"tokens": 0, "usd": 0.0, "unmeasured": "no start time in its ledger row"})
            work = [x for x in job if not str(x.get("label") or "").startswith("review:")]
            v = next((verdicts[x["run_id"]] for x in reversed(work) if x["run_id"] in verdicts), None)    # the last round's
            ok = v["ok"] if v else (work[-1].get("status") == "done")
            out.append({"arm": "delegated", "bucket": r.get("bucket") or bucket(r.get("kind"), r.get("b")),
                        "lead_tokens": lead["tokens"], "lead_usd": lead["usd"],
                        "sub_usd": round(sum(x["ae_usd"] for x in job if ledger.is_finite_num(x.get("ae_usd"))), 6),
                        "minutes": round(sum(b - a for a, b, *_ in spans) / 60, 1), "ok": bool(ok),
                        "judged": ("soft" if v.get("soft") else "lead") if v else "none",
                        "agent": r.get("caller"), "run_id": r["run_id"],
                        **({"unmeasured": lead["unmeasured"]} if lead.get("unmeasured") else
                           # as $0, or as its known part, it would make handing over look cheaper (#1564)
                           {"unmeasured": "what the sub-agents cost is not all known"}
                           if any(ledger.row_cost_unknown(x) for x in job) else {}),
                        **({"unread_files": lead["unread"]} if lead.get("unread") else {})})
        elif r.get("type") == "trialtag" and r.get("trial") == t["id"]:
            out.append({k: r.get(k) for k in ("arm", "bucket", "lead_tokens", "lead_usd", "sub_usd", "minutes",
                                              "agent", "session")}
                       | ({"unmeasured": r["unmeasured"]} if r.get("unmeasured") else
                          {"unmeasured": "no price for its model when it was tagged"}       # a row of an older ccx
                          if any(r.get(f"{side}_tokens") and not r.get(f"{side}_usd") for side in ("lead", "sub")) else
                          {"unmeasured": why} if (why := _tag_left_out(r, times)) else {})
                       | {"ok": bool(r.get("ok")), "judged": "none" if r.get("ok") is None else "lead"})
    return out


def session_cost(p: Paths, session: str, since: float | None = None, until: float | None = None,
                 home=None) -> dict:
    """Everything one Claude conversation spent in a window: its own turns and every built-in helper or
    workflow agent it started."""
    from . import usage
    from .context import request_usd, turn_tokens
    evs = [e for e in usage.claude_session_events(session, home)
           if (since is None or e["ts"] >= since) and (until is None or e["ts"] <= until)]
    if not evs:
        raise ValueError(f"no Claude turns found for session {session!r} in that window")
    c = {"lead_tokens": 0, "lead_usd": 0.0, "sub_tokens": 0, "sub_usd": 0.0, "turns": 0, "helper_turns": 0}
    if usage.claude_lost(since or 0.0, float("inf") if until is None else until, set(), session, home):
        c["unmeasured"] = f"{usage.CLAUDE_LOST}: conversation {session}"         # what is known of it would look cheaper than it was
    helpers, workflows = set(), set()
    for e in evs:
        tok = turn_tokens(e["usage"]) + int(e["usage"].get("output_tokens", 0) or 0)
        usd = request_usd(p, "claude", e.get("model"), e["usage"])
        if usd is None:                    # as $0 it would look cheaper than it was
            c["unmeasured"] = f"no price for claude:{e.get('model') or 'unknown'}: conversation {session}"
        usd = usd or 0.0
        side = "sub" if e.get("role") == "builtin" else "lead"
        c[f"{side}_tokens"] += tok
        c[f"{side}_usd"] += usd
        c["helper_turns" if side == "sub" else "turns"] += 1
        if side == "sub":
            helpers.add(e["session"])
            if e.get("workflow"):
                workflows.add(e["workflow"])
    ts = [e["ts"] for e in evs]
    return {**c, "lead_usd": round(c["lead_usd"], 6), "sub_usd": round(c["sub_usd"], 6),
            "helpers": len(helpers), "workflows": len(workflows), "first": min(ts), "last": max(ts),
            "minutes": round((max(ts) - min(ts)) / 60, 1)}


def tag(p: Paths, session: str, arm: str = "native", kind: str | None = None, b: float | None = None,
        ok: bool | None = None, since: float | None = None, until: float | None = None, note: str = "",
        home=None) -> dict:
    """Count one task done outside ccx's own assignment — Claude Code's built-in helpers or a workflow
    (native), or the lead on its own (self) — into the running trial (the last one when none is running)."""
    from . import ledger
    if arm not in ("native", "self"):
        raise ValueError("--arm must be native or self (delegated runs are counted by ccx itself)")
    t = active(p) or _last(p)
    if not t:
        raise ValueError("no trial yet: `ccx trial start` first")
    if any(r.get("type") == "trialtag" and r.get("trial") == t["id"] and r.get("session") == session
           and r.get("since") == since for r in ledger.rows(p)):
        raise ValueError(f"session {session} is already tagged in {t['id']}")
    c = session_cost(p, session, since, until, home)
    row = {"type": "trialtag", "ts": time.time(), "trial": t["id"], "arm": arm, "session": session,
           "agent": "claude", "kind": kind, "b": b, "bucket": bucket(kind, b), "ok": ok,
           "since": since, "until": until, "note": note, "by_request": True, **c}
    ledger.append_event(p, row)
    return row


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 5) if xs else None


@once
def summarize(p: Paths, t: dict | None = None, compressed: bool = False) -> dict:
    t = t or active(p) or _last(p)
    if not t:
        return {"trial": None, "note": "no trial yet: `ccx trial start` (7 days, half the delegable tasks done "
                                       "by the lead itself)"}
    every = samples(p, t, compressed=compressed)
    ss = [s for s in every if not s.get("unmeasured")]          # a task whose spend could not be read is left out
    arms = {}
    for arm in ARMS:
        xs = [s for s in ss if s["arm"] == arm]
        total = [s["lead_usd"] + s["sub_usd"] for s in xs]
        judged = [s for s in xs if s["judged"] != "none"]        # unjudged runs don't count as having held up
        arms[arm] = {"n": len(xs), "ok_rate": round(sum(s["ok"] for s in judged) / len(judged), 3) if judged else None,
                     "rework": sum(not s["ok"] for s in judged), "unjudged": len(xs) - len(judged),
                     "lead_tokens_mean": _mean([s["lead_tokens"] for s in xs]),
                     "lead_usd_mean": _mean([s["lead_usd"] for s in xs]),
                     "sub_usd_mean": _mean([s["sub_usd"] for s in xs]),
                     "total_usd_mean": _mean(total), "minutes_mean": _mean([s["minutes"] for s in xs]),
                     "judged_by_lead": sum(s["judged"] == "lead" for s in xs),
                     "unmeasured": sum(s["arm"] == arm and bool(s.get("unmeasured")) for s in every)}
    unmeasured = [{"arm": s["arm"], "bucket": s["bucket"], "why": s["unmeasured"],
                   **({"run_id": s["run_id"]} if s.get("run_id") else {})} for s in every if s.get("unmeasured")]
    info = {k: t[k] for k in ("id", "start", "end", "rate", "note", "stopped")} | (
        {"void": t["void"]} if t.get("void") else {})
    res = {"trial": info, "running": active(p) is not None, "arms": arms,
           "buckets": sorted({s["bucket"] for s in ss}), "unmeasured": unmeasured}
    # Compressed Codex files not read in full, whichever run's window they fell in (one count per file, the same
    # file is in several runs' windows). Shown only when there are any, like `ccx report`'s field (#904).
    unread = {n for s in every for n in s.get("unread_files") or []}
    from .usage import unread_fields
    res |= unread_fields(unread)
    if t.get("void"):                      # the numbers stay visible; no saving and no result are claimed
        return res | {"void": t["void"], "compare": {}, "saving_per_task_usd": None, "saving_ci95": None,
                      "enough": False, "note": f"void: {t['void']} — no result is claimed from this trial"}
    compare = {arm: balanced(ss, arm) for arm in ("delegated", "native")}
    d = compare["delegated"]
    res |= {"compare": compare, "saving_per_task_usd": d["saving_per_task_usd"], "saving_ci95": d["saving_ci95"],
            "enough": d["enough"]}
    if not d["enough"]:
        res["note"] = d["note"]
    if unmeasured:
        res["note"] = (res.get("note", "") + f"; {len(unmeasured)} task(s) unmeasured and left out (see "
                       "`unmeasured`)").lstrip("; ")
    return res


def balanced(ss: list[dict], arm: str, base: str = "self", n: int = 2000, seed: int = 11) -> dict:
    """What `arm` saves per task against the lead doing it itself (base $ minus arm $, so positive = cheaper),
    compared only within a bucket (kind of work x difficulty) both halves have, weighted by the bucket's task
    count; 95 % interval by resampling within each bucket."""
    by: dict[str, tuple[list[float], list[float]]] = {}
    for s in ss:
        if s["arm"] in (arm, base):
            by.setdefault(s["bucket"], ([], []))[0 if s["arm"] == base else 1].append(s["lead_usd"] + s["sub_usd"])
    matched = {k: v for k, v in by.items() if v[0] and v[1]}
    nb = sum(len(v[0]) for v in matched.values())
    na = sum(len(v[1]) for v in matched.values())
    out = {"arm": arm, "base": base, "buckets": sorted(matched), "n_base": nb, "n_arm": na,
           "left_out": sum(len(v[0]) + len(v[1]) for k, v in by.items() if k not in matched),
           "saving_per_task_usd": None, "saving_ci95": None, "enough": min(na, nb) >= MIN_PER_ARM}

    def est(groups):
        w = sum(len(x) + len(y) for x, y in groups)
        return sum((len(x) + len(y)) * (sum(x) / len(x) - sum(y) / len(y)) for x, y in groups) / w
    if matched:
        groups = list(matched.values())
        out["saving_per_task_usd"] = round(est(groups), 5)
        if na >= 3 and nb >= 3:
            rng = random.Random(seed)
            ds = sorted(est([([rng.choice(x) for _ in x], [rng.choice(y) for _ in y]) for x, y in groups])
                        for _ in range(n))
            out["saving_ci95"] = [round(ds[int(0.025 * n)], 5), round(ds[int(0.975 * n)], 5)]
    if not out["enough"]:
        out["note"] = (f"deferred, no conclusion: fewer than {MIN_PER_ARM} tasks in a half within matching "
                       f"buckets ({nb} {base}, {na} {arm})")
    return out


def _last(p: Paths) -> dict | None:
    try:
        return json.loads(_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def markdown(s: dict) -> str:
    """The table for the README once the week is over."""
    if not s.get("trial"):
        return ""
    arms = [s["arms"][k] for k in ARMS if k in s["arms"]]
    def f(v, kind="usd"):
        if v is None:
            return "–"
        return f"${v:.4f}" if kind == "usd" else (f"{v:,.0f}" if kind == "n" else f"{v:.0%}" if kind == "%" else
                                                   f"{v:.1f}")
    rows = [("Tasks", "n", "n"), ("Lead tokens per task", "lead_tokens_mean", "n"),
            ("Lead spend per task", "lead_usd_mean", "usd"), ("Sub-agent spend per task", "sub_usd_mean", "usd"),
            ("Total per task", "total_usd_mean", "usd"), ("Minutes per task", "minutes_mean", "m"),
            ("Held up (no rework)", "ok_rate", "%")]
    t = s["trial"]
    head = (f"Trial {t['id']} ({time.strftime('%Y-%m-%d', time.localtime(t['start']))} – "
            f"{time.strftime('%Y-%m-%d', time.localtime(t.get('stopped') or t['end']))}), API-equivalent dollars.")
    names = ["Lead did it itself", "Delegated with ccx", "Claude Code's own helpers / workflow"][:len(arms)]
    if t.get("void"):
        head = f"**Void** — {t['void']}. No result is claimed from this trial.\n\n" + head
    lines = [head, "", "| | " + " | ".join(names) + " |", "|---|" + "---:|" * len(arms)]
    lines += [f"| {name} | " + " | ".join(f(x[key], k) for x in arms) + " |" for name, key, k in rows]
    for u in s.get("unmeasured") or []:
        lines += ["", f"Unmeasured, left out: {u['arm']} {u.get('run_id') or ''} ({u['bucket']}) — {u['why']}"]
    if n := s.get("codex_compressed_unread"):
        from . import rolloutcache
        missed = "could not be read in full" if rolloutcache.available() else "were not read"
        lines += ["", f"{n} compressed Codex session file(s) (.jsonl.zst) changed since the delegated runs started {missed}: "
                  "spend by other sessions in those windows may be missing from the numbers above."]
    if n := s.get("codex_format_unread"):
        from .agents.codex_log import UNKNOWN_FORM
        lines += ["", f"{n} Codex session file(s) changed since the delegated runs started record {UNKNOWN_FORM}: spend by "
                  "those sessions is missing from the numbers above."]
    if n := s.get("claude_format_unread"):
        from .usage import claude_note
        lines += ["", f"{claude_note(n)}."]
    for arm, label in (("delegated", "Delegated with ccx"), ("native", "Claude Code's own helpers / workflow")):
        c = (s.get("compare") or {}).get(arm)
        if not c or not s["arms"].get(arm, {}).get("n"):
            continue
        ci = c.get("saving_ci95")
        lines += ["", f"{label} vs the lead itself, same kind and difficulty ({c['n_base']} vs {c['n_arm']} tasks): "
                  + ("saving per task " + f(c["saving_per_task_usd"]) if c["saving_per_task_usd"] is not None else "")
                  + (f" (95 % interval {f(ci[0])} to {f(ci[1])})" if ci else "")
                  + ("" if c["enough"] else f" — {c['note']}")]
    return "\n".join(lines)
