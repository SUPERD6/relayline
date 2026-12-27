"""Optional follow-ups of a live run. A short-lived detached ccx waits for the conversation.
The queue lock covers each transition, never the wait or the agent. The conversation lock in
delegate.run covers the final checks and the durable claim, before anything is sent."""
from __future__ import annotations

import os
import socket
import time
from pathlib import Path

from .. import (autonomy, available, firstchange, jobcost, lead, ledger, listwake, oslock, overflow, projects, queue,
                recover, sessionguard, snapshots, standby, stop, wholejob)
from ..assessment import why_stop
from ..config import hub_env, load_config
from ..delegate import depth_guard
from ..fixrounds import POLL_SEC, fix_round, fix_round_due, follow_chain
from ..project import find_root
from ..receipt import compact
from ..request import Request
from ..runroot import project_root
from ..transcript import masked
from ..verdicts import how_it_ended
from .common import answer_out, detach


def busy(p, rec):
    last, rid = follow_chain(p, rec)
    return last.get("state") == "running" or (fix_round_due(p, last) and recover.being_closed(p.runs / rid))


def _origin(p, rec):
    """A live review fix already has resumed_from and review_round, before it gets review_of."""
    seen = set()
    while rec.get("review_round") or rec.get("review_of"):
        rid = rec["run_id"]
        parent = rec.get("resumed_from") or rec.get("review_of")
        if not parent or parent in seen or parent == rid or Path(parent).name != parent or parent == "..":
            raise ValueError("invalid review fix chain")
        seen.add(rid)
        prev = ledger.load_run(p, parent)
        if (prev.get("run_id") != parent or (fix_round(p, prev) or {}).get("run_id") != rid
                or any(prev.get(k) != rec.get(k) for k in ("cwd", "mode", "session_id", "to"))):
            raise ValueError("the review fix does not continue the original conversation")
        rec = prev
    return rec


def _anchor(q, rid, p=None):
    # A known anchor still permits cancellation after its run folder is gone. Otherwise resolve a fix ID.
    if p is not None and not _line(q, rid):
        rid = _origin(p, ledger.load_run(p, rid))["run_id"]
    return next((it["anchor"] for it in q["items"].values() if rid in (it.get("run"), it.get("last"))), rid)


def _line(q, anchor):
    return [it for it in q["items"].values() if it["anchor"] == anchor]


def _roots(cwd):
    """A linked checkout can use the main checkout's queue while the job stays in its own folder."""
    project = project_root(str(cwd))
    return str(project), str(find_root(Path(cwd)) or project)


def shown(p, *, rid=None, root=None):
    """What show and q ls may display. A bad journal must not hide the run itself."""
    try:
        q = queue.follow_ups(p)
        if not q["items"]:
            return []
        owner = Path(_roots(root)[1]) if root is not None else None
        items = _line(q, _anchor(q, rid, p)) if rid else [
            it for it in q["items"].values() if Path(it.get("queue_root", it["project"])) == owner
            and it["status"] not in ("done", "cancelled")]
        return masked([{k: it[k] for k in ("id", "anchor", "brief", "status", "why", "run", "last") if k in it}
                       for it in items])
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return [{"status": "unknown", "why": f"cannot read follow-ups: {exc}"}]


def _identity(prev):
    cwd = Path(prev["cwd"])
    if not cwd.is_absolute() or not cwd.is_dir() or prev.get("host") not in (None, socket.gethostname()):
        raise ValueError("the original folder is not available on this computer")
    node = cwd.stat()
    branch = listwake.checked_out(cwd)
    if prev.get("branch") and prev["branch"] != "(detached HEAD)" and branch != "refs/heads/" + prev["branch"]:
        raise ValueError("the original branch is no longer checked out")
    return queue.request_digest([str(cwd.resolve()), node.st_dev, node.st_ino, branch,
                                 *(prev.get(k) for k in ("run_id", "dispatch_id", "ts", "mode", "to", "cwd",
                                                        "task_id", "review_mode", "job_limits", "provider", "branch",
                                                        "max_usd_cap", "max_tokens_cap", "budget_usd", "held_to"))])


def enqueue(p, a, prev, cfg, caps, brief):
    allowed = {"--when-done", "--brief-file", "--from", "--no-escalate", "--no-fallback", "--max-usd", "--max-tokens"}
    if a.review and a.review == prev.get("review_mode"):
        allowed.add("--review")
    if extra := a._explicit - allowed:
        raise ValueError(f"{', '.join(sorted(extra))} cannot be queued: wait and resume in person")
    if prev.get("run_id") != a.run_id or not standby.standalone(prev) or prev.get("mode") not in ("read", "write"):
        raise ValueError("--when-done needs an ordinary saved job, outside a pipeline, project queue or parent run")
    prev = _origin(p, prev)
    if not standby.standalone(prev):
        raise ValueError("the original job is not a standalone run")
    depth_guard(cfg, p)
    stop.dispatch_guard(p)
    if os.environ.get("CCX_RUN_ID") or os.environ.get("CCX_PARENT_RUN"):
        raise ValueError("cannot enqueue inside another job")
    if any(not caps[k] or prev.get(k + "_cap") and caps[k] > prev[k + "_cap"] for k in caps["caps_named"]):
        raise ValueError("a queued follow-up cannot remove or raise a cap")
    if not brief.strip():
        raise ValueError("--when-done needs follow-up text")
    for key in ("caps_named", "caps_given"):        # same representation as on disk for queue.new_item(once=True)
        caps[key] = list(caps[key])
    project, owner = _roots(prev["cwd"])
    binding = dict(project=project, queue_root=owner, target=_identity(prev), source=prev["run_id"],
                   session=prev.get("session_id"), settings=queue.request_digest(cfg),
                   hold=_project_hold(p, cfg, prev, project, owner))
    added = {}

    def submit(q):
        # Deduplicate by queue, words and options. A newly published session or a later predecessor
        # cannot change the first request's identity checks or grant it fresh approval.
        item = queue.new_item(q, brief[:60], brief, once=True, anchor=_anchor(q, prev["run_id"]),
                              caps=caps, caller=a.caller or lead.lead_identity())
        added.update(item)
        if not item.get("already_queued"):
            return {"ev": "add", **item, **binding}

    queue.follow_ups(p, submit)
    rid, i = added["anchor"], added["id"]
    out = {"state": "queued", "id": i, "after": rid, "peek": f"ccx show {rid}",
           "cancel": f"ccx resume {rid} --cancel-follow-up {i}", "recover": f"ccx resume {rid} --drain-follow-ups"}
    if added.get("already_queued"):
        out["already_queued"] = True
        answer_out(out)
        return 0
    try:
        log = p.runs / rid / f"follow-{i}.log"
        proc = detach(["resume", rid, "--drain-follow-ups"], log, hub_env(p))
        out.update(waiter=proc.pid, log=str(log))
    except OSError as exc:
        out.update(why=f"saved, but could not start the waiter: {exc}", next=out["recover"])
    answer_out(out)
    return 0


def _update(p, it, **fields):
    def change(q):
        if q["items"][it["id"]] != it:
            raise ValueError("the queued follow-up changed or was cancelled")
        return {"ev": "update", "id": it["id"], **fields}
    queue.follow_ups(p, change)


def manage(p, a, resume, waiter_factory):
    if a.brief or a._explicit - {"--cancel-follow-up", "--drain-follow-ups"}:
        raise ValueError("give only the run id and the follow-up action")
    q = queue.follow_ups(p)
    anchor = _anchor(q, a.run_id, p)
    if not _line(q, anchor):
        raise ValueError("no queued follow-ups for this run")
    if hasattr(a, "cancel_follow_up"):
        it = q["items"].get(a.cancel_follow_up)
        if not it or it["anchor"] != anchor or it.get("run") or it["status"] not in ("todo", "blocked"):
            raise ValueError("no such waiting follow-up for this run: see ccx show, use ccx stop for a live run")
        _update(p, it, status="cancelled")
        answer_out({"cancelled": it["id"], "after": anchor})
        return 0
    if os.environ.get("CCX_RUN_ID") or os.environ.get("CCX_PARENT_RUN"):
        raise ValueError("cannot drain follow-ups inside another job")
    depth_guard(load_config(p), p)
    try:
        lock = oslock.take(p.runs / anchor / "follow.lock", 0, lambda: oslock.Busy("already waiting"))
    except oslock.Busy:
        answer_out({"after": anchor, "state": "already waiting"})
        return 0
    except oslock.Unlockable as exc:
        raise ValueError(f"cannot safely claim these follow-ups: {exc}") from exc
    old = os.environ.get(overflow.ALONE)
    try:
        os.environ[overflow.ALONE] = "1"             # a person's permission to pay beyond a plan never travels
        with lead.acting_for(who="ccx"):
            code = _drain(p, a, resume, anchor, lock, waiter_factory)
        answer_out({"after": anchor, "follow_ups": shown(p, rid=anchor)})
        return code
    finally:
        if old is None:
            os.environ.pop(overflow.ALONE, None)
        else:
            os.environ[overflow.ALONE] = old
        if not lock.closed:
            oslock.let_go(lock)


def _complete(p, rec):
    if stop.asked(p, rec) or rec.get("dismissed") or rec.get("max_usd"):
        raise ValueError("the previous run was stopped, dismissed or reached its cap")
    result = rec.get("result") or {}
    if result.get("open_questions"):
        raise ValueError("the previous run has unanswered questions")
    if not rec.get("session_id"):
        raise ValueError("no saved conversation to continue")
    whole = wholejob.whole(p, rec)
    said = compact(whole)
    why = why_stop(said["assessment"], ok=said["ok"])
    status, reason = how_it_ended(whole)
    if why or status != "done" or said.get("status") != "done" or said.get("needs_lead"):
        raise ValueError(why or said.get("needs_lead") or f"previous run: {reason or said.get('status') or status}")


def _permitted(p, it, prev):
    cfg = load_config(p, documents={})                 # never reuse a snapshot taken before waiting
    if queue.request_digest(cfg) != it["settings"] or cfg != load_config(p):
        raise ValueError("settings changed since submission: check them and resume manually")
    source = ledger.load_run(p, it["source"])
    roots = it["project"], it.get("queue_root", it["project"])
    if (_identity(source) != it["target"] or source["cwd"] != prev["cwd"] or source["mode"] != prev["mode"]
            or _roots(source["cwd"]) != roots or not standby.standalone(prev)
            or it.get("session") and it["session"] != source.get("session_id")
            or source.get("session_id") != prev.get("session_id") or source["to"] != prev["to"]):
        raise ValueError("the original project, branch or conversation changed")
    if stop.asked(p, source) or (source.get("verdict") or {}).get("ok") is False:
        raise ValueError("the original run was stopped or rejected")
    stop.dispatch_guard(p, it["anchor"])
    if (latest := jobcost.last_id(p, prev["session_id"])) != prev["run_id"]:
        if latest and jobcost.when(ledger.load_run(p, latest)) > jobcost.when(prev):
            raise ValueError("the conversation moved on")
        raise ValueError("the previous run is missing from the ledger")
    if why := standby.paid(prev, cfg) or standby.taken_out(p, prev):
        raise ValueError(why)
    if why := available.why_not_paid(p, cfg, prev.get("agent") or prev["to"], prev.get("model")):
        raise ValueError(why)
    if why := it.get("hold") or _project_hold(p, cfg, prev, *roots):
        raise ValueError(why)


def _project_hold(p, cfg, prev, *roots):
    cwd = Path(prev["cwd"])
    firstchange.free(cwd, prev["mode"])
    if autonomy.plain_l0(p, cfg, cwd):
        return "this project requires approval (L0)"
    cat = projects.load(p)
    for place in {cwd, *map(Path, roots)}:
        entry = projects.find(cat, str(place)) if cat else None
        info = autonomy.level_for(autonomy.in_folder(entry, place), p, cfg)
        if (blocked := autonomy.gate(info, prev["mode"], False, {})):
            return blocked["why"]
        if projects.approval_rules(projects.with_rules_now(entry or {}, place, cat)):
            return "check the project's approval rules before resuming manually"


def _dispatch(p, a, it, prev, resume):
    _complete(p, prev)
    _permitted(p, it, prev)
    # Only tighten the caps still in force, including those of an earlier follow-up.
    caps = it["caps"]
    history = jobcost.runs(p, prev)[0]
    for k in jobcost.CAPS:
        named = jobcost.named_last(history, k)
        had = (named or prev).get(k + "_cap")
        if had and k in caps["caps_named"] and (not caps[k] or caps[k] > had):
            raise ValueError("a queued follow-up cannot raise the job's cap")

    def claim(req, before, not_held):
        if not_held or prev != before or before != ledger.load_run(p, prev["run_id"]):
            raise ValueError("the conversation could not be locked or its receipt changed")
        _permitted(p, it, before)
        for k in jobcost.CAPS:
            if (cap := before.get(k + "_cap")) and (not getattr(req, k) or getattr(req, k) > cap):
                raise ValueError("the queued follow-up would remove or raise a cap")
        if (req.max_usd and req.chain_unknown) or (req.max_tokens and req.chain_unread):
            raise ValueError("the job's remaining allowance is unknown")
        req.only_there = "a queued follow-up must stay in the same conversation"
        req.run_id = req.run_id or ledger.new_run_id(p)
        _update(p, it, status="doing", run=req.run_id, predecessor=before["run_id"])

    req = Request(to=prev["to"], brief=it["brief"], tier="auto", caller=it["caller"], cwd=Path(prev["cwd"]),
                  resume_run=prev["run_id"], explicit_session=True, escalate=False, fallback=False, review=None,
                  required_session=(prev["to"], prev["session_id"]), before_start=claim, **caps)
    held = prev.get("held_to") or {}
    for k in ("allow_subagents", "subagents", "share_context"):
        if k in held:
            setattr(req, k, held[k])
    return resume(p, a, prev, req, queued=True)


def _still_closing(p, rec):
    # The run writes its finished record, books the row and finally releases the session, in that order.
    folder, sid = p.runs / rec["run_id"], rec.get("session_id")
    if not sid or not recover.being_closed(folder):
        return False
    latest = jobcost.last_in(p, sid)
    if latest and jobcost.when(latest) > jobcost.when(rec):
        return False
    if not latest or latest["run_id"] != rec["run_id"]:
        return not (folder / "final.row").exists()
    return bool(sessionguard.held_elsewhere(p, sid))


def _drain(p, a, resume, anchor, lock, waiter_factory):
    swept = 0
    waiter = None
    while True:
        def read(q):
            nonlocal it, before
            before, it = anchor, None
            for item in _line(q, anchor):
                if item["status"] == "done":
                    before = item["last"]
                elif item["status"] != "cancelled":
                    it = item
                    return
            oslock.let_go(lock)                       # no gap between observing empty and allowing another waiter

        it, before = None, anchor
        queue.follow_ups(p, read)
        if not it or it["status"] == "blocked":
            return 2 if it else 0
        try:
            if time.monotonic() >= swept:
                snapshots.sweep(p)
                swept = time.monotonic() + 20
            # Recovery of a durable claim only reads its receipt. It never sends the words again.
            rid = it.get("run") or before
            first = ledger.load_run(p, rid)
            if first.get("run_id") != rid:
                raise ValueError("the receipt does not match the queued follow-up")
            if it["status"] == "doing":
                if (first.get("resumed_from") != it["predecessor"]
                        or it["predecessor"] != follow_chain(p, ledger.load_run(p, before))[1]):
                    raise ValueError("the receipt does not continue the expected run")
            if not waiter or waiter.run_id != rid:
                waiter = waiter_factory(p, rid)
            rec = waiter.poll()
            if rec is None or _still_closing(p, rec):
                time.sleep(POLL_SEC / 4)
                continue
            if not it.get("run"):
                rec = _dispatch(p, a, it, rec, resume)
                it = queue.follow_ups(p)["items"][it["id"]]
            _complete(p, rec)
            if rec.get("session_id") != ledger.load_run(p, it["predecessor"]).get("session_id"):
                raise ValueError("the follow-up left its conversation")
            _update(p, it, status="done", last=rec["run_id"])
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            now = queue.follow_ups(p)["items"][it["id"]]
            if now["status"] == "cancelled":
                continue
            _update(p, now, status="blocked", why=str(exc))
            return 2
