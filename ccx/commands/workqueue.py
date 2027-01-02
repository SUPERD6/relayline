"""ccx q — the project's durable work queue (ccx/queue.py): add pieces, see them, run every ready one."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from contextvars import copy_context
from decimal import Decimal
from pathlib import Path

from .. import agents, cliparts, decisions, diskroom, firstchange, gitconfig, grants, handdown, handon, holds, jobcost, joblimits, lanes, lead, ledger, listwake, livecap, nod, onlyperson, \
    own_files, personcheck, plan_check, prepare, printed, queue as wq, remotemain, resources, same_task, takeover_run, testcmd, unattended, verdicts, viewdata, waitcount, \
    waitlist, wholejob
from ..assessment import assess, late_problems, not_seen_to_run, open_issues, review_of, review_status
from ..budget_hold import Holds, left_of
from ..check_shell import refuse_unless_every_line_runs
from ..config import LimitWrong, load_config, paths, require_hub
from ..delegate import ModuleHeld, NotInstalled, Request, SessionBusy, not_installed, refuse_if_busy, require_space, run
from ..gitstate import TURNS_WHY, clean as _clean, in_git as _in_git
from ..lead import lead_session_id
from ..envfail import env_cause
from ..learn import SkillError, _no_price, cost_unknown
from ..metering import of_reviews, own_usd
from ..plan import DayUsedUp, NoRungLeft
from ..queuerules import _check_retry, _check_retry_options, mode_of, _run_record, done_notes, finish_done, never_began, no_record, refuse_at_work, root_of, settlement, that_wrote
from ..queueruns import LOCK_WAIT_S, RUNNER, _current_receipt, item_runs, runner
from ..receipt import alone, clock, compact, left_note, more_tokens, queue_token_hint, stop_note
from ..runners import proc_start, still_at_work
from ..runroot import in_folder
from ..stop import DispatchStopped, asked, dispatch_mark, queue_runner, stop_check_state, stopped_hint
from ..verdicts import PARTIAL, check_not_counted, how_it_ended, no_result, receipt_matches, to_be_seen
from ..workspace import BranchUnavailable, NoPlace, branch_start, canonical, place_away, place_preview, run_check, worktree_repo
from .common import _caller, _out, answer_out, other_mode, resolve, user_file
from .list_on import BG, afterwards, held_up, left_alone, news
from ..gitconfig import said_held
from ..gitpaths import canonical_or_as_is
from ..jsonfile import atomic_json


def cmd_q(a) -> int:
    try:
        return _cmd_q(a)
    finally:
        listwake.tidy(paths(), lambda: root_of(a))


def _cli_item(item: dict) -> dict:
    """Manual holds have an internal identity, including on an add that returns an existing piece."""
    return {k: v for k, v in item.items() if k != "hold_id"} if "hold_id" in item else item


def _cli_changes(rows: list[dict]) -> list[dict]:
    return [{**row, "says": _cli_item(row["says"])} for row in rows]


def _cmd_q(a) -> int:
    if a.q_cmd in ("budget", "done", "accept") and a.grant is not None:
        from ..grant_actions import run_action
        code = run_action(p := paths(), a)
        if code == 0 and a.q_cmd == "done" and not a.ok:       # as below; not before, the yes was given for the copy as it was
            items = wq.load(root_of(a))["items"]
            for i in a.id:
                _commit_left(p, items.get(wq.norm_id(i, items)) or {})
        return code
    root = root_of(a)
    if a.q_cmd == "add":
        if a.plan:
            if getattr(a, "from_branch", None) is not None:
                raise ValueError("with --plan, set from_branch on each intended task instead of --from-branch")
            with user_file(a.plan, "--plan"):
                plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
            tasks = plan if isinstance(plan, list) else (plan.get("tasks") or plan.get("pieces") or [])
            for t in tasks:
                if isinstance(t, dict) and "from_branch" in t:
                    mode = mode_of({"mode": t.get("mode"), "brief": t.get("brief") or t.get("title")})["mode"]
                    t["from_ref"] = branch_start(root, t["from_branch"], mode=mode, worktree=t.get("worktree", True))["base_ref"]
            out = wq.add_plan(root, plan, request_id=a.request_id, once=not a.again)
            told = plan_check.warnings(tasks, load_config(paths()), lambda n, t: f"plan task {t.get('id') or n}")
            if told:                         # a check from a plan runs only listed commands (ccx/plan_check.py)
                out["warnings"] = [*out.get("warnings", []), *told]
            _out(out)
            return 0
        # a check typed here is the person's (or the lead's own command line): it runs as given. ccx notes that in its
        # own state too, outside the project, where the queue file is (ccx/plan_check.py::mark_typed). Not while the piece
        # waits for `ccx q confirm`: nobody can tell then who typed it, so its check is held to the rules for a plan's
        refuse_unless_every_line_runs(a.check)
        if a.budget is not None and not 0 <= a.budget < math.inf:
            raise ValueError("--budget has to be an amount in dollars, 0 or more")
        branch = getattr(a, "from_branch", None)
        ref = None
        if branch is not None:
            ref = branch_start(root, branch, mode=mode_of({"mode": a.mode, "brief": a.brief or a.title})["mode"])["base_ref"]
        it = wq.add(root, a.title, a.brief or a.title, deps=a.dep or [], parent=a.parent, check=a.check, from_branch=branch,
                    check_from=plan_check.FLAG if a.check else None, from_ref=ref,
                    minutes=a.minutes, mode=a.mode, kind=a.kind, to=a.to, budget_usd=a.budget,
                    request_id=a.request_id, once=not a.again)
        if it.pop("twin", None):
            it["why"] = (f"{it['id']} asks for the same, word for word, and is still to be done: nothing was added, and what else you typed "
                         "(a budget, minutes) is not taken over; `--again` has it done once more")
        elif a.check and not it.get("to_confirm"):
            plan_check.mark_typed(paths(), root, it["id"], a.check)
        _out(_cli_item(it))
    elif a.q_cmd == "hold":
        _out(decisions.shown(decisions.hold(root, a.id, a.question, a.options)))
    elif a.q_cmd == "decide":
        said = decisions.shown(decisions.decide(root, a.id, a.answer))
        if news(root):
            said["next"] = "nothing to do: the list goes on by itself with this answer"
        elif moved := held_up(root):
            said["next"] = moved["say"]
        elif nod.due(paths(), root, load_config(paths()), left_alone(root))["next"] == "now":
            said["next"] = "ccx q run --bg: the person's yes to the list stands, it goes on with this answer"
        _out(said)
    elif a.q_cmd == "nod":
        return _nod(a, root)
    elif a.q_cmd in ("ls", "tree"):
        from ..snapshots import sweep
        sweep(paths())                  # as `ccx stats` does: a run whose ccx was killed shows as interrupted
        q = wq.load(root)
        yes = nod.standing(q, left_alone(root))
        q = wq.view(handon.mark(paths(), root, wq.judged(paths(), q), yes), wq.failure_limit(load_config(paths())))
        on = listwake.words(paths(), waitlist.lists(paths()).get(listwake.key(root), {}), left_alone(root))
        strange = [*_strange(root), *(yes.line(q) if yes else []), *_limit_line(root, yes, bool(on)), *([f"goes on {on}"] if on else [])]
        if a.q_cmd == "tree":
            print("\n".join([*(wq.tree(q) or ["(queue empty)"]), *strange]))
        elif not getattr(a, "long", False):
            print("\n".join([compact_ls(root, q, bool(getattr(a, "gate", False))), *strange]))
        else:
            gate = bool(getattr(a, "gate", False))
            out = {"items": [_cli_item(q["items"][i]) for i in q["order"]], "ready": [x["id"] for x in wq.ready(q, gate)],
                   "spent_usd": wq.spent(q), **wq.spent_unknown(q), "budget_usd": q["budget_usd"]}
            if questions := decisions.held(q):
                out["held"] = {i: decisions.shown(x) for i, x in questions.items()}
            if yes:
                out["nod"] = list(yes.covered)
            if on:
                out["go_on"] = on
            if waits := wq.to_confirm(root):
                out["to_confirm"] = {"items": _cli_changes(waits), "next": "ccx q confirm"}
            held = runner(root)
            if held:
                out["runner"] = held                 # a `q run` (--bg or not) is working on it now
            says = {i: s for i in q["order"] if q["items"][i]["status"] == "todo" and q["items"][i].get("uses")
                    and (s := resources.words(paths(), root, q, q["items"][i], wq))}
            if says:
                out["resource_clash"] = says         # #1259: only when a todo piece waits for, or cannot tell about, one
            try:
                out["last_run"] = json.loads((wq.qdir(root) / LAST).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            _out(out)
    elif a.q_cmd == "confirm":
        return _confirm(a, root)
    elif a.q_cmd == "budget":
        if not a.lower_only and not math.isfinite(a.usd):
            raise ValueError("the limit has to be an amount in dollars")
        try:
            wq.set_budget(root, a.usd, lower_only=a.lower_only or getattr(a, "no_raise", False))
        except wq.BudgetRaise as e:
            if not a.lower_only:
                raise ValueError(f"the limit has changed meanwhile (now {e.current}) and nothing was set: look again, then run it again") from None
            _out({"refused": "raise", "budget_usd": e.current})
            return 1
        _out({"budget_usd": a.usd})
    elif a.q_cmd == "done":
        p, q = paths(), wq.load(root)
        ids = list(dict.fromkeys(wq.norm_id(x, q["items"]) for x in a.id))
        known = wq.judge_runs(p, q, ids)
        notes = done_notes(p, q, ids, bool(a.ok), a.note or [])
        for i, decision in known.items():
            # A no needs no proof, so a piece whose record is lost can still be closed: it holds its files no longer.
            if decision.error and (a.ok or _run_record(p, q["items"][i].get("run"))):
                raise ValueError(decision.error)
        loose, skipped = [], {}
        for i in ids:
            refuse_at_work(root, q["items"][i])      # before the first one is written down
        for i in ids:
            it = q["items"][i]
            if not a.ok:
                _commit_left(p, it)
            fields = settlement(root, it, bool(a.ok), loose)  # do the Git checks outside the locks
            why = _record_done(p, root, it, known.get(i), notes[i], fields)
            if why:
                skipped[i] = why
        out = finish_done(root, ids, loose, q["items"])
        _out({**out, "learn_skipped": skipped} if skipped and isinstance(out, dict) else out)
    elif a.q_cmd == "accept":
        if not a.ids and not a.all_ready:
            raise ValueError("name the pieces to accept (`ccx q accept q1 q2`) or give --all-ready")
        if a.ids and a.all_ready:
            raise ValueError("give piece ids or --all-ready, not both")
        from ..accept import accept
        p = paths()
        out, code = accept(p, load_config(p), root, a.ids or [], all_ready=a.all_ready, check=a.check,
                           dry_run=a.dry_run, into_protected=a.into_protected)
        if not a.dry_run and not out.get("busy"):      # #1212: turned away, so nothing is written
            from ..ability import after_verdict
            after_verdict(p)
            onlyperson.settled(p, {x["run"] for x in out.get("accepted") or [] if x.get("run")})
        answer_out(out)
        return code
    elif a.q_cmd in ("run", "resume"):
        _check_retry_options(getattr(a, "retry", None), a.force, getattr(a, "reason", None), wq.load(root), getattr(a, "if_run", None))
        nod.note_stop(root)
        # a yes for this call is asked first; without one, the yes to the whole list, if there is one
        yes = None if a.grant is not None or a.approved or getattr(a, "retry", None) is not None else nod.standing(wq.load(root), left_alone(root))
        came = unattended.came().get("went_on")    # not kept in `a`: a grant holds for all that is in there
        if came and not yes:                  # started by the alarm, and taken back meanwhile
            _out({"stopped": "the yes is gone", "ask": "nothing was started: only a list with the person's yes goes on by itself"})
            return 2
        try:
            return _with_nod(a, root, yes, came) if yes else _start(a, root)
        finally:
            if not (isinstance(sys.exc_info()[1], KeyboardInterrupt) or getattr(a, "busy", False)):      # that one looks at its end
                afterwards(root)
    return 0


def _start(a, root: Path) -> int:
    from .delegation import _refused_off      # routing.mode=off (P0-9): nothing is delegated without --force
    require_hub()                             # here, and not once for every piece
    p = paths()
    jobcost.usd(a.max_usd), jobcost.from_settings(load_config(p))          # a bad amount fails here, not every piece
    if _refused_off(p, load_config(p), a, f"ccx q {a.q_cmd}"):
        return 0
    from .delegation import dispatch_grant, dispatch_op
    from .. import autonomy
    info = autonomy.plain_l0(p, load_config(p), root)
    approved = a.grant is not None or a.approved or bool(getattr(a, "nod", None))
    if a.grant is not None or (info and a.approved):
        from ..grant_dispatch import prepare
        if no := _none_here(a, p, root) or _no_place(a, p, root):
            return _refused_batch(a, root, {"delegated": False, **no},
                                  os.environ.get(BG))
        try:
            require_space(load_config(p), p, root)
        except diskroom.DiskFull as e:
            return _refused_batch(a, root, {"delegated": False, "refused": "disk_full", "why": str(e)}, os.environ.get(BG))
        try:
            a.admission = prepare(p, a) if a.grant is not None else None
            refusal = None if a.admission else dispatch_grant(p, a, dispatch_op(a, root))
        except grants.Refused as exc:
            refusal = _grant_refusal(p, a, exc)
        if refusal:
            return _refused_batch(a, root, refusal, os.environ.get(BG))
    if not getattr(a, "came", None) and (lead.a_person() or personcheck.asks()) and any(
            x["status"] == "todo" and mode_of(x)["mode"] == "write" for x in wq.load(root)["items"].values()):
        try:                                  # else (also when ccx started it) the first piece that changes files stops there, and those
                                              # that only read go on
            onlyperson.first_change(root)
        except holds.Held as e:
            _out({"delegated": False, "why": str(e)})
            return 2
    if info:
        q = wq.load(root)
        view = handon.mark(p, root, wq.with_parents_closed(wq.judged(p, q)), nod.standing(q, left_alone(root)))
        view = wq.view(view, wq.failure_limit(load_config(p)))    # as the run sees it
        ready = [{"id": x["id"], "title": viewdata.said(x.get("title")), **({"to": x["to"]} if x.get("to") else {})}
                 for x in wq.ready(view, bool(getattr(a, "gate", False)))]
        plan = {"queue": str(root), "ready": ready}
        if a.q_cmd == "resume":            # what `resume` would continue first: pieces left "doing"
            plan["resume"] = [i for i, it in q["items"].items() if it.get("status") == "doing"]
        stop = autonomy.gate(info, "write", approved, plan)
        if stop:
            _out(stop)
            return 0
    with lead.acting_for(**({"grant": a.grant} if a.grant is not None else {})):
        return _run(a, root)


def _with_nod(a, root: Path, yes: nod.Nod, came: dict | None) -> int:
    """`q run` that goes by the yes to the whole list. However it ends, it leaves word when the list can go on."""
    p = paths()
    jobcost.usd(a.max_usd)                      # a bad amount fails here, before it is written down for the alarm
    a.nod, a.gate, a.ended, a.came = yes, bool(getattr(a, "gate", False)) or yes.gate, False, came
    a.before = nod.begins(p, root, load_config(p), yes, a.gate)
    lead = _caller(a.caller)
    how = [x for k, v in (("--from", lead), ("--max", a.max), ("--lanes", a.lanes), ("--max-usd", a.max_usd)) if v is not None
           for x in (k, str(v))]
    a.lead_session = (came or {}).pop("session", None) or lead_session_id(lead)
    a.cap_since = (came or {}).pop("said", None)
    said = a.cap_since or time.time()
    a.cap_line = repr(said)                     # the same line when the alarm says it again
    # in the Windows Hello window: to this cap, for the pieces that are there now
    agreed = listwake.agreed(p, root, how) if came else {
        i: said for i, (said, _) in yes.covered.items()} if getattr(a, "person_agreed", False) else {}
    again = {"args": how, "said": said, "cwd": os.getcwd(), "session": a.lead_session,
             "agreed": agreed if came or getattr(a, "agreed_later", False) else {}, "no_lift": getattr(a, "no_lift", False)}
    yes.capped = agreed if personcheck.asks() else None
    a.watch = listwake.Watch(p, root, again, came, bool(a.once), left_alone(root))
    yes.elsewhere = a.watch.elsewhere

    def refused(why: str) -> None:              # before it began: `_run` leaves word itself
        if not (a.ended or a.watch.off):
            a.watch.end(nod.ends(p, root, load_config(p), yes, a.before, {}, why))
    try:
        code = _start(a, root)
    except Exception as e:
        refused(str(e))
        raise
    refused("`ccx q run` started nothing; run it to see why")
    return code


def _nod(a, root: Path) -> int:
    """`ccx q nod`: the person's yes to the whole list, or (--off) that it no longer counts."""
    if a.off or not listwake.stands(root):      # after a stop a new yes is not yet a start
        listwake.note_begun(paths(), root, None)
    if a.off:
        _out({"nod_off": nod.end(root)})
        return 0
    said = nod.give(root)
    q = wq.load(root)
    if (yes := nod.standing(q, left_alone(root))) and (held := [it for i in said["nod"] if not yes.allows(it := q["items"][i])]):
        said["first"] = yes.ask(held)
    if waits := wq.to_confirm(root):
        said["to_confirm"] = {"items": [w["id"] for w in waits], "next": "ccx q confirm, then `ccx q nod` again"}
    # else the first piece that changes files is held back in the background, where nobody sees it
    if yes and firstchange.needed(root) and any(_writer(it) and yes.allows(it) for it in (q["items"][i] for i in said["nod"])):
        said["first_change"] = f"{firstchange.stop(root)}. Until then only the pieces that read are done"
    limit = wq.failure_limit(load_config(paths()))
    _out({**said, "how": f"an AI is called at most {limit} times for each, a stronger model too, and not again after the same error twice running; one that lacks "
          "something only the person knows asks and waits, the others go on. It stays, also after a "
          "restart: a piece that is added or changed later, and all after a `ccx stop`, waits for a new `ccx q nod`; "
          "`ccx q nod --off` takes it back, and the queue goes on without asking",
          "next": "ccx q run --bg"})
    return 0


def _strange(root: Path) -> list[str]:
    """One line for `q ls` and `q tree` when the queue file in the project holds what ccx did not write."""
    waits = wq.to_confirm(root)
    if not waits:
        return []
    if waits[0]["what"] == "deleted":
        return ["the queue file is gone from the project; the queue goes on as ccx has it, and the next change puts the "
                "file back. For a new, empty queue: ccx q confirm deleted"]
    if waits[0]["what"] == "moved":
        says = waits[0]["says"]
        which = (f"the folder that was at {says['was']} before" if says["known_by"] == "name" else
                 f"this folder may be {says['was']} under a new name, and that one")
        return [f"{which} has a queue; until you say so nothing goes on here: ccx q confirm"]
    names = ", ".join(w["id"] for w in waits[:8]) + (f" and {len(waits) - 8} more" if len(waits) > 8 else "")
    return [f"to confirm: {names} (in the project's queue file, but not written by ccx here, so it does nothing yet): "
            "ccx q confirm"]


def _moved_words(says: dict, ok) -> tuple[str, str]:
    """Why ccx asks whether a queue is the one of this folder, and what the other answer means."""
    was, by, missing = says.get("was"), says.get("known_by"), says.get("missing_lines")
    why = {"number": f"this folder has the number on the disk that {was} had",
           "name": f"the folder that was at {was} had a queue, and by its number on the disk ccx cannot tell that this "
                   "is still that one (it can have been made anew, or put back from a copy)"
           }.get(by, f"there is no folder at {was} now, and the queue file here begins like the one it had")
    return (why + (f"; {missing} lines that ccx wrote to its queue are missing here" if missing else "") + ". "
            + ("A disk can give the number of a deleted folder to a new one: if this is a new project, say --ok 0. "
               if by == "number" and missing else "")
            + (f"Queues it could be besides this one: {says['others']}; --ok 0 leads to the next. "
               if says.get("others") else "")
            + ("With this its queue goes on here, and no longer there" if ok else
               "With this ccx does not ask about that one again, and its queue stays as it is")), "it is another project"


def _counted(it: dict) -> dict:
    """What says how work on a piece counts for its list (ccx/piececost.py, `wq.may_cost`, `wq.before_typed`)."""
    apart, doing = frozenset(it.get("apart") or ()), it.get("status") == "doing"
    return {"begun": any(it.get(k) for k in ("run", "live", "latest_run", "cost_usd")),
            # some of what work on it costs would not be added; a run that was accepted into the list is done, and nothing of it is
            "left_out": wq.from_later(it) or it.get("status") != "done" and bool(it.get("adopted") or apart),
            "whose": (bool(it.get("adopted")), it.get("added"), it.get("run"), it.get("live"), doing),
            "apart": apart,                                             # the runs that are added already
            "unknown": bool(it.get("cost_unknown")), "kept": float(doing and it.get("cap_now") or 0),
            "shares": it.get("part") and (it.get("parent"), True),
            "typed": {(k, it[k]) for k in ("cap_line", "cap_of_line") if it.get(k)}}


def _counts_less(had: dict, has: dict) -> bool:
    """Of two answers of `_counted`: can work on the piece, or on those it shares a cap with, count for less than before?"""
    return bool(has["left_out"] and not had["left_out"]
                or had["shares"] and has["shares"] != had["shares"]
                or has["typed"] - had["typed"]
                or had["begun"] and (has["whose"] != had["whose"] or has["apart"] - had["apart"]
                                     or had["unknown"] and not has["unknown"] or has["kept"] < had["kept"]))


def _money(root: Path, q: dict | None = None) -> tuple[float, float, dict, float, set, dict] | None:
    """(what the queue may spend, what it has spent, {piece: ({whose cap: how much}, its budget, what it has spent)}, what a piece without
    its own cap may, the parts that were given more by one of their own, {piece: `_counted`}); None: that cannot be read. An ended
    piece too: it can be put back to be done."""
    try:
        q, usual = q or wq.load(root), jobcost.from_settings(load_config(paths())) or math.inf
        return (math.inf if q["budget_usd"] is None else float(q["budget_usd"]), wq.spent(q),
                {i: ({who["id"]: float(cap or math.inf) for cap, who in wq.caps_over(q, it, usual)} if it.get("part") else
                     {i: usual if it.get("max_usd") is None else float(it["max_usd"]) or math.inf},
                     math.inf if it.get("budget_usd") is None else float(it["budget_usd"]), float(it.get("cost_usd") or 0))
                 for i, it in q["items"].items()}, usual, {i for i, it in q["items"].items() if wq.given_more(it)},
                {i: _counted(it) for i, it in q["items"].items()})
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        return None


SPENT, COUNTS = "已花 spent", "花费怎么算 how its cost counts"


def _rises(was, now) -> dict[tuple[str, str], str]:
    """Of two answers of `_money`: what lets more be spent than before, {(which amount, whose): how it changes}; {} for nothing. One
    that cannot be read counts as more, each part by itself."""
    if was is None or now is None:
        return {("读不出最多能花多少 / ccx cannot read what may be spent then", ""): ""}

    def change(*amounts: float, more: str = "") -> str:
        return " -> ".join("不限 no limit" if x == math.inf else f"${Decimal(f'{x:.15g}'):f}" for x in amounts) + more
    out, cap_, own_, spent_ = {}, "上限 cap", "预算 budget", SPENT
    if now[0] > was[0]:
        out[cap_, "queue"] = change(was[0], now[0])
    if was[0] < math.inf and now[1] < was[1]:
        out[spent_, "queue"] = change(was[1], now[1])
    for i, (caps, own, cost) in now[2].items():
        had, new, cap = was[2].get(i), "" if i in was[2] else " (新的 new)", min(caps.values())
        least = min(had[0].values()) if had else was[3]
        if cap > least:
            out[cap_, i] = change(least, cap, more=new)
        if had:                     # each cap by itself: which of them holds a piece back depends on what others have spent of it
            for who, x in had[0].items():
                if who not in caps and x < math.inf:
                    out["少了这份上限 a cap that is gone", i] = change(x)
                elif caps.get(who, 0) > x and (how := change(x, caps[who])) != out.get((cap_, i)):
                    out[cap_ if who == i else "合用的上限 shared cap", i] = how          # the last is the one of the piece split first
            if i in was[4] - now[4]:
                out[COUNTS, i] = ""
        had = (least, *(had[1:] if had else (math.inf, 0)))
        if own > had[1]:
            out[own_, i] = change(had[1], own, more=new)
        if min(cap, own) < math.inf and cost < had[2]:
            out[spent_, i] = change(had[2], cost)
        if min(was[0], *had[:2]) < math.inf and _counts_less(was[5].get(i) or _counted({}), now[5][i]):
            out[COUNTS, i] = ""
    return out | {("单算上限 a cap of its own", i): "" for i in now[4] - was[4]}


def _rises_said(rises: dict) -> str:
    """`_rises` for the window, which has little room: pieces with the same change together, and q2 q3 q4 as q2-q4."""
    same: dict[tuple, list[str]] = {}
    for (amount, whose), how in rises.items():
        same.setdefault((amount, how), []).append(whose)
    out = []
    for (amount, how), ids in same.items():
        runs: list[list[int]] = []
        plain = [i for i in ids if re.fullmatch("q[1-9][0-9]*", i)]                     # q007 is another piece than q7
        for n in sorted(int(i[1:]) for i in plain):
            if runs and runs[-1][1] == n - 1:
                runs[-1][1] = n
            else:
                runs.append([n, n])
        names = [i for i in ids if i not in plain] + [f"q{x}" if x == y else f"q{x}-q{y}" for x, y in runs]
        out.append(" ".join(x for x in (amount, ", ".join(names), how) if x))
    return "; ".join(out)


def _more(was, now) -> bool:
    """Of two answers of `_money`: can more be spent than before?"""
    return bool(_rises(was, now))


class _AskFirst(Exception):
    """More could be spent after this `ccx q confirm`, so the window asks: not while the queue is locked."""


def _asks_whose(root: Path) -> bool:
    """Is the question whose queue this folder has still open? Also when that cannot be read."""
    try:
        return any(w["what"] == "moved" for w in wq.to_confirm(root, wait=0.2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return True


def _ask_rise(a, root: Path, rises: dict) -> bool:
    """The Windows Hello window, before lines that let more be spent are taken over. False: no yes, and that is said."""
    line = ["q", "confirm", *(a.ids or ["--all"]), "--ok", str(int(a.ok))]
    answer, why = personcheck.check("cap", line, str(root), says=_rises_said(rises))
    if answer == "ok":
        return True
    _out({"ok": False, "refused": "person check", "answer": answer, "why": "nothing was taken over: more could be spent after it, so "
          "the person has to agree in the Windows Hello window, and " + (
              "they did not" if answer == "no" else "they could not be asked, or nobody answered") + f" ({why})",
          "next": "an AI does not try another way and tells the person. The person: type it again and agree in that window; "
                  "`ccx doctor --person-check check` says what is missing" + (
                      "; to ask about fewer pieces at a time: `ccx q confirm q1 q2`" if "too long" in why else "")})
    return False


def _confirm(a, root: Path) -> int:
    """`ccx q confirm`: shown first, then done with the code for exactly what was shown. Not for a sub-agent: its own
    lines are what this is about."""
    from ..lead import a_person
    from ..nested import inside_job
    if (why := inside_job(paths())) and not (why.startswith("ccx cannot tell") and a_person()):
        raise ValueError(f"only the person or the lead can confirm this, not a job of ccx: {why}")
    if a.all and a.ids:
        raise ValueError("name the pieces or give --all, not both")
    was, moved = _money(root), bool(a.code) and _asks_whose(root)

    agreed = None                                           # what may be spent after it, as the person agreed to in the window

    def as_seen(before, after, rises: dict) -> bool:
        """No more than they saw, and nothing that they did not see. Another piece may have ended since, which counts otherwise then."""
        more = after != agreed[0] and [x for x in _rises(agreed[0], after) if x[0] != COUNTS or x in rises]
        gone = [x for x in _rises(before, agreed[2]) if x[0] == SPENT and x in rises]         # more was spent since, and it goes away too
        return rises.keys() <= agreed[1].keys() and not more and not gone

    def may(now: dict, q: dict) -> None:                    # under the lock: `was` may be old by then
        nonlocal was
        before, after = _money(root, now), _money(root, q)
        was = before if agreed and was else was             # a minute may have gone by with the window open
        rises = _rises(before, after)
        if not rises or agreed and as_seen(before, after, rises):
            return
        if personcheck.asks():
            raise _AskFirst(after, rises, before)
        if who := onlyperson.an_ai():
            raise ValueError(f"nothing was taken over: {onlyperson.NOT_YOURS.format(who)}: `ccx q confirm`")

    def take() -> dict:
        return wq.confirm(root, a.ids, ok=bool(a.ok), code=a.code if a.ids or a.all else None, may=may)
    try:
        try:
            out = take()
        except _AskFirst as e:
            agreed = e.args
            if not _ask_rise(a, root, agreed[1]):
                return 2
            try:
                out = take()                                # the same code, so the same lines
            except _AskFirst:
                raise ValueError("nothing was taken over: what may be spent changed while the window was open. Look again: `ccx q confirm`") from None
    except BaseException:                                   # it can have been written already
        if was and _more(was, _money(root)) or moved and not _asks_whose(root):
            onlyperson.did(f"ccx q confirm --ok {int(a.ok)}", ok=False)
        raise
    for key in ("to_confirm", "confirmed", "set_aside"):
        if key in out:
            out[key] = _cli_changes(out[key])
    if "to_confirm" not in out:
        rows = out.get("confirmed") or out.get("set_aside")
        if rows[0]["what"] == "moved" or _more(was, _money(root)):
            ids = sorted((r["id"] for r in rows), key=lambda i: i != "budget")
            onlyperson.did(" ".join(["ccx q confirm", *ids[:8], *["…"][:len(ids) > 8], "--ok", str(int(a.ok))]))
        waitcount.outdated(paths())
        _out({**out, **wq.settle(root)} if a.ok else out)
        return 0
    if not out["to_confirm"]:
        _out({"to_confirm": []})
        return 0
    ask = " ".join(["ccx q confirm", *([f"--cwd {printed.folder(root)}"] if a.cwd else []), *(a.ids or ["--all"])])
    what = out["to_confirm"][0]["what"]
    why, no = {
        "deleted": ("the queue file is gone from the project, and ccx has its own copy. " + (
            "With this the queue is empty and has no spending limit; the old content is kept in ccx's folder" if a.ok else
            "With this the file is put back"), "to put the file back"),
        "moved": what == "moved" and _moved_words(out["to_confirm"][0]["says"], a.ok),
    }.get(what, ("these lines are in the project's queue file, but this ccx did not write them (an AI at work there, a "
                 "clone, an older ccx or another ccx folder did). They do nothing until you take them over: look at each "
                 "first", "not yours"))
    _out({"to_confirm": out["to_confirm"], "why": why,
          **({"changed": "the lines are not the ones that code was for: look again"} if out["changed"] else {}),
          "next": f"{ask} --ok {int(a.ok)} --code {out['code']}",
          **({"else": f"{no}: {ask} --ok 0"} if a.ok else {})})
    return 1 if a.code else 0


def _grant_refusal(p, a, exc):
    return {"delegated": False, **grants.refusal(p, a.grant, f"q {a.q_cmd}", exc, dispatch=True)}


def _refused_batch(a, root, refusal, bg):
    _out(refusal)
    if bg:
        _tell_lead(a, root, {"stopped": refusal["why"], "kind": "refused"})
    return 0


def _record_done(p, root, it, decision, note, fields) -> str | None:
    """Never redirect a manual verdict if a resume appeared or disappeared while we were looking. The verdict's
    learn_skipped, if any (#1526: written, learning pending)."""
    i = it["id"]
    lost = bool(decision and decision.error)          # only a no comes this far, and there is no record to write it in
    with wq.decision_lock(p, root, decision.ids if decision and not lost else ()) as check:
        q = wq.load(root)
        # Discovery already saved any missing links. Do not take another parent lock here.
        current = wq.judge_runs(p, q, [i], dry_run=True).get(i)
        if current != decision or q["items"].get(i) != it:
            raise ValueError(f"the queue item, run or verdict for {i} changed. Check it and retry.")
        check()
        skipped = None
        if decision and not lost:
            skipped = verdicts.verify_locked(p, decision.target, fields["verdict"], note, "").get("learn_skipped")
        wq._append_many(root, [{"ev": "update", "id": i, **fields}], check)
    return skipped


def _unverified_behind(q: dict, it: dict, on=()) -> list[str]:
    """The unverified pieces a todo piece waits on: among its dependencies, the parts of one that was split, and `on`."""
    items, look = q["items"], list(dict.fromkeys([*it.get("deps", []), *on]))
    for i in look:                       # grows while it is read; each piece once, also when a piece is its own parent
        if items.get(i, {}).get("status") == "split":
            look += [kid["id"] for kid in wq.children(q, i) if kid["id"] not in look]
    return [i for i in look if items.get(i, {}).get("status") == "unverified"]


def compact_ls(root: Path, q: dict, gate: bool = False) -> str:
    """`ccx q ls`: one line per piece (id, state, agent, seconds, $, then what to do or wait on, then the title)
    and one line about the queue. A finished worktree piece not landed yet shows as `unmerged`. `--long` prints
    the full JSON."""
    if not q["order"]:
        return "(queue empty)"
    from ..accept import accepted_unmerged, already_in, how_reviewed
    p, now, lines = paths(), time.time(), []
    loose = set(accepted_unmerged(root, q))
    waits = wq.waiting(q, gate)
    on_partial = {w["id"]: w for w in waits if w.get("partial")}                  # #1079
    left = {}
    previous = {}
    for u in _unfinished(root, q):
        if u.get("previous"):
            previous.setdefault(u["id"], []).append(_unfinished_next(u))
        else:
            left[u["id"]] = u
    on_rejected = {w["id"]: w["rejected"] for w in waits if w.get("rejected")}    # #1224
    waits_on = {w["id"]: w["on"] for w in waits}
    on_unverified = {i: no for i in q["order"] if (it := q["items"][i])["status"] == "todo"
                     and (no := _unverified_behind(q, it, waits_on.get(i, ())))}
    for i in q["order"]:
        it = q["items"][i]
        st = it["status"]
        unm = ((st == "done" and it.get("worktree") and not it.get("merged") and it.get("verdict") is not True)
               or i in loose or wq.awaiting_merge(it))
        if st == "doing":
            secs = now - float(it.get("updated") or it.get("added") or now)
        else:
            rec = _run_record(p, it["run"]) if it.get("run") else None
            secs = sum(float(x.get("seconds") or 0) for x in (rec or {}).get("attempts") or [])
        row = (f"{i} {'rejected' if it.get('rejected') else 'unmerged' if unm else st} {it.get('agent') or '-'} "
               f"{int(secs)}s "
               f"${float(it.get('cost_usd') or 0):.3f}" + (" (some cost unknown)" if it.get("cost_unknown") else ""))
        if under := [j for j in wq.built_on(it) if not wq.accepted(q["items"].get(j, {}), q=q)]:
            row += f" built on {','.join(under)}, lands after;"
        if st == "doing" and it.get("live"):
            row += f" live {it['live']}"
        elif why := wq.rejection(q, i):
            row += f" blocks what builds on it: {why}"
            there = already_in(root, q, it)
            if there:
                row += f"; {there}"
        elif st == "unverified":
            lacks = check_not_counted(rec)
            row += "".join(f" {x};" for x in (lacks, how_reviewed(p, it)) if x) + f" next: ccx q accept {i}"
        elif st == "todo" and i in on_rejected:
            row += f" blocked: {','.join(on_rejected[i])} judged wrong (see its line)"
        elif it.get("newer_run") and (it.get("verdict") is True or gate):
            row += f" next: {wq.look_again(it)}"
        elif wq.repair_to_judge(it):
            row += f" next: {wq.repair_next(it)}"
        elif unm and rec and late_problems(rec):
            row += (f" its later review found issues: ccx resume {it['run']}, or ccx verify {it['run']} --ok 1 to keep it as "
                    "it is")
        elif unm and it.get("verdict") is None and i not in loose:
            # one order, the same as ccx ui: your verdict on the run first, then the merge (#1219)
            counts = wq.run_that_counts(it)
            row += f" {unseen};" if (unseen := how_reviewed(p, it)) else ""
            if counts and assess(rec if counts == it["run"] else _run_record(p, counts))["decision"] != "accepted":
                row += f" next: read its changes, ccx verify {counts} --ok 1, then ccx q accept {i}"
            else:
                row += f" next: ccx q accept {i}"
        elif unm and it.get("verdict") is False:
            row += " rejected: not merged"
        elif unm and not Path(it["worktree"]).exists():
            row += f" its worktree is gone: ccx q accept {i} says how to go on"
        elif unm:
            row += f" next: ccx q accept {i}"
        elif st == "done" and it.get("verdict") is None and (unseen := how_reviewed(p, it)):       # it worked in the project folder
            row += f" {unseen}"
        elif st == "needs_write" and it.get("run"):
            if on := rec and that_wrote(it, {rid: _run_record(p, rid) or r for rid, r in jobcost.runs(p, rec)[0].items()}):
                row += f" run {on['run_id']} went on with it: once that is right, ccx verify {on['run_id']} --ok 1 finishes {i}"
            else:
                more = "".join(f" {x}" for x in jobcost.raised_for_answer(rec or {}))
                row += (f" may it change files? ccx run --after {it['run']} --mode write --brief-file FILE{more}; once that run "
                        f"is right, ccx verify RUN --ok 1 finishes {i}")
        elif st == "dep_blocked" and it.get("blocked_by"):
            row += f" fix {','.join(it['blocked_by'])} first"
        elif st in ("failed", "blocked") and it.get("verdict") is None and _needs_fix_limits(it, rec or {}):
            row += (" partial: " if it.get("why") == PARTIAL else " ") + _manual_next(it)
            if i in left:
                row += f" (worktree {left[i]['worktree']})"
        elif st == "blocked" and it.get("why") in (PARTIAL, wq.STOPPED):
            row += (" " if wq.is_stopped(it) else " partial: ") + _go_on(it)     # #1080
            if i in left:
                row += "; " + _unfinished_next(left[i])
        elif i in left:
            row += " " + _unfinished_next(left[i])
        elif st == "todo" and i in on_partial:
            w = on_partial[i]
            others = [x for x in w["on"] if x not in w["partial"]]
            row += f" waits on {','.join(w['partial'])} (only part done: see its line)"
            if others:
                row += f", and for {','.join(others)} to be accepted"
        elif st == "todo" and i in on_unverified:
            row += f" waits on {','.join(on_unverified[i])} (unverified: see its line)"
            if others := [x for x in it.get("deps", []) if x not in on_unverified[i]]:
                row += f", after {','.join(others)}"
        elif st == "todo" and (after := list(dict.fromkeys([*it.get("deps", []), *wq.not_accepted(q, it, gate)]))):
            row += f" after {','.join(after)}"
        if st == "todo" and it.get("uses"):                  # #1259: a port, database or file someone else has
            said = resources.words(p, root, q, it, wq)
            if said:
                row += f" {said}"
        if wq.not_tested(p, it):
            row += (f" not verified: {wq.why_not_tested(p, it)}, so look at the change" +
                    ("" if unm or gate and it.get("newer_run") else f"; if it is right: {', then '.join(wq.how_to_take(it))}"))
        if pending := wq.open_question(it):
            row += "; question " + decisions.describe(pending)
        if i in previous:
            row += " earlier unfinished branches: " + ", ".join(previous[i])
        title = viewdata.said(it.get("title"))
        lines.append(row + (f"  {title[:30]}{'...' if len(title) > 30 else ''}" if title else ""))
    spent = f"${wq.spent(q):.3f}"
    if wq.cost_open(q):                 # not $0.000 for a cost nobody knows (#1564)
        spent = f"{spent} + unknown" if wq.spent(q) else "unknown"
    tail = [f"spent {spent}" + (f" of ${q['budget_usd']}" if q["budget_usd"] is not None else "")]
    ready = [x["id"] for x in wq.ready(q, gate)]
    if ready:
        tail.insert(0, "ready " + ",".join(ready))
    held = runner(root)
    if held:
        tail.append(f"runner unknown: {held['unknown']}" if held.get("unknown") else
                    f"runner pid {held.get('pid')}" + (f" {held['run_id']}" if held.get("run_id") else ""))
    try:
        last = json.loads((wq.qdir(root) / LAST).read_text(encoding="utf-8"))
        tail.append(f"last_run exit {last.get('code')}" + (f" stopped: {last['stopped']}" if last.get("stopped")
                                                            else ""))
    except (OSError, ValueError, AttributeError):
        pass
    return "\n".join(lines + [" | ".join(tail)])


RESUME_NOTE = ("ccx was stopped while you were working on this piece. Go on from where you were: check what is "
               "already done before redoing anything.\n\n")



def _settle(rec: dict, stopped: bool = False) -> tuple[str, str | None]:
    """(status, why) a finished run gives its item; why only when the status alone does not say it. `q run` writes
    this and `q resume` asks it about a run that was cut off before it was written back, so both agree.
    #1134: a check that failed or tested nothing, or a review that found issues, fails the item whether the run's
    kind says so or only assessment.assess does. Writes without evidence wait for manual acceptance.
    A baseline that already failed stays blocked: not this run's fault, the lead settles it.
    stopped: somebody ended the run (stop.asked). Unless it was done all the same, that is no failure of the piece, and
    nothing but its name starts it again (queue.is_stopped). A split it had proposed is not carried out either."""
    status, why = how_it_ended(rec)
    if stopped and (status == "failed" or no_result(rec) or status == "blocked" and wq.parse_split(rec.get("result"))):
        return "blocked", wq.STOPPED
    return status, why


def _stopped(p, rec: dict) -> bool:
    """Ended by the person, or at its spending cap: a fresh start by itself would hand it the same money once more."""
    return asked(p, rec) or bool(rec.get("max_usd"))


def _capped(rec: dict) -> dict:
    hit = rec.get("max_usd")
    return {"cap_hit": _cap_hit(hit)} if isinstance(hit, dict) else {}


def _cap_hit(hit: dict) -> dict:
    if hit.get("day"):
        return {"said": livecap.said(hit), "day": True, "on": livecap.go_on(hit)}
    return {"said": f"its spending cap is used up ({livecap.amount(hit, 'spent', '.4f')} of {livecap.amount(hit)})", "day": False,
            **({"tokens": more_tokens(hit)} if hit.get("unit") == "tokens" else {"usd": jobcost.more(hit["spent"], hit["cap"])})}


def _still_open(rec: dict) -> dict:
    """What a review found in the work before this run and nobody has settled, for the answer about a piece."""
    left = open_issues(rec)
    return {"open_issues": {k: left.get(k) for k in ("run", "by", "issues")}} if left else {}


def _look_first(it: dict, rec: dict) -> dict:
    """What the answer says of a piece whose check does not count: how to go on without doing the work again. And what the
    run left running (#2065)."""
    out: dict = {"needs_lead": left} if (left := left_note(rec)) else {}
    own_files.note(out, own_files.of_run(rec))
    if no_result(rec):
        out["next"] = (f"look at those files, then run only the check again (`{rec['check'].get('cmd')}`); when it passes: "
                       f"`ccx q done {it['id']} --ok 1`" + (
                           f", then `ccx q accept {it['id']}`" if it.get("worktree") else ""))
    return out


def _stop_words(rec: dict) -> dict:
    """What a person should know before a stopped piece goes on: its work had been checked or reviewed already."""
    hint = stop_note(rec) or (stopped_hint(rec) if stop_check_state(rec).startswith("passed") else "")
    return {"hint": hint} if hint else {}


def _open_issues(p, run_id: str) -> str:
    """What the review of a run that was then stopped had found, or that of the work before it: no fix round has told its
    agent yet."""
    rv = review_of(rec := wholejob.Earlier(p)(ledger.load_run(p, run_id)))
    issues = rv.get("issues_full") or rv.get("issues") if review_status(rec) == "issues" else None
    if not isinstance(issues, list) or not issues:
        return ""
    return ("Before the stop, an independent review of your change found the problems below. Fix the real ones and say "
            "which you think are wrong and why.\n" + "".join(f"- {x}\n" for x in issues) + "\n")


def _same_session(why: str | None, rec: dict) -> bool:
    """A stopped piece that is started again goes on in the session it was stopped in."""
    return why == wq.STOPPED and bool(rec.get("session_id"))


def _unfinished(root: Path, q: dict) -> list[dict]:
    """wq.unfinished without the pieces whose worktree is gone or whose run changed nothing there (#1070): an empty
    branch is nothing to look at. Not known (no run record or snapshot, git cannot answer) counts as changed, so a
    branch is never hidden for lack of an answer. The judgement is workspace.unchanged on the run's own snapshot."""
    from ..workspace import run_snapshot, unchanged
    p, out = paths(), []
    for u in wq.unfinished(q):
        if not Path(str(u["worktree"])).is_dir():
            continue
        rec = _run_record(p, u["run"]) if u.get("run") else None
        try:
            if rec is not None and unchanged(run_snapshot(p, rec)) is True:
                continue
        except Exception:  # noqa: BLE001 - an unreadable snapshot is "not known"
            pass
        out.append(u)
    return out


def _unfinished_next(u: dict) -> str:
    """The `q ls` words for a failed or blocked piece that left work on a branch: where it is, how to look, the ways on.
    A partial or stopped piece already has its steps from _go_on, so it gets only where the work is."""
    branch = str(u.get("branch") or "?")
    name = printed.shown(branch)     # this line also has commands to copy
    if u.get("previous"):
        return f'{name} (worktree {u["worktree"]}): inspect first, then if no longer needed `git worktree remove {printed.folder(u["worktree"])}`'
    masked = "" if name == branch else " (other characters show as ?, the worktree has the exact name)"
    where = f"its work is on branch {name}{masked} (worktree {u['worktree']})"
    if u.get("why") == wq.STOPPED:                          # not committed while it can go on there (_commit)
        return f"its work is in the worktree {u['worktree']} (branch {name}{masked})"
    if u.get("why") == PARTIAL:
        return where
    wt = printed.folder(u["worktree"])
    if u.get("status") in ("todo", "dep_blocked"):
        return (f'unfinished: {where}; next q run retries when ready. Before taking over manually, '
                f'park it with `ccx q done {u["id"]} --ok 0`')
    return (f'unfinished: {where}; look with `git -C {wt} status` and `git -C {wt} show --stat HEAD`, go on with '
            f'`ccx resume {u.get("run") or "<run>"} --brief-file FILE` (what is left), or if you do not need its changes: '
            f'`git worktree remove {wt}` (the branch stays)')


def _partial_next(item_id: str, run_id: str, worktree: str | None) -> str:
    return (f'only part of it was done: go on with `ccx resume {run_id} --brief-file FILE` (what is left) or finish it yourself, then '
            f"`ccx q done {item_id} --ok 1`" + (f" and `ccx q accept {item_id}`" if worktree else ""))


def _manual_next(it: dict) -> str:
    """A broken fix link can hide the job's limits too. Do not suggest a resume that may be refused."""
    pending = wq.open_question(it)
    answer = f'answer `ccx q decide {pending["id"]} --answer "<text>"` first, then ' if pending else ""
    if it.get("run") and not _run_record(paths(), it["run"]):
        return (f"its run {it['run']} has no record that can be read, so it cannot be judged right: {answer}look at what is there, "
                f"close it with `ccx q done {it['id']} --ok 0`, then add what is left as a new piece (`ccx q add`), and what waits for "
                "it too")
    stop = f"{it['cap_hit']['said']}. " if it.get("cap_hit") else ""
    return (f"{stop}{answer}finish and check the work by hand. Only once it is complete, run `ccx q done {it['id']} --ok 1`"
            + (f" and `ccx q accept {it['id']}` to land its branch" if it.get("worktree") else ""))


def _go_on(it: dict) -> str:
    """The ways on for a piece that is only part done or was stopped."""
    p = paths()
    if (last := _goes_on_from(p, it)) and not _run_record(p, last) or _needs_fix_limits(it, p=p):
        return _manual_next(it)
    if it.get("why") != wq.STOPPED:
        return _partial_next(it["id"], it.get("run") or "<run>", it.get("worktree"))
    if hit := it.get("cap_hit"):
        if wq.token_stop(hit):
            return f"{hit['said']}. " + queue_token_hint(it.get("run"), it["id"], hit.get("tokens"))
        return (f"{hit['said']}: it does not start again by itself. `ccx q run --retry {it['id']}"
                + (f"` {hit.get('on') or livecap.GO_ON}" if hit.get("day") else
                   f" --max-usd {hit.get('usd') or 'N'}` goes on with it; the amount counts the whole piece, what is spent included "
                   "(0 = no limit)")
                + f". If you finished it by hand, `ccx q done {it['id']} --ok 1`")
    if left_of(it) == 0:
        return (f"stopped by `ccx stop`, and its own budget is used up: finish it by hand, then `ccx q done {it['id']} "
                "--ok 1`, or add it again with a larger --budget")
    return (f"stopped by `ccx stop`, it does not start again by itself: `ccx q run --retry {it['id']}` goes on with it; "
            f"if you finished it by hand, `ccx q done {it['id']} --ok 1`")


def _cost(rec: dict) -> float:
    return own_usd(rec)


def _item_cost(rec: dict) -> float:
    """What a piece cost for the queue's budget: after a review fix round, `run()` returns the fix round's record,
    whose own attempts are only the last round; `cost_chain` (ccx/delegate.py) holds the whole chain's total from the
    ledger, unrounded (#1061). Without a chain it is `_cost`, as before."""
    chain = (rec.get("cost_chain") or {}).get("ae_usd")
    return float(chain) if chain is not None else _cost(rec)


def _unpriced(row: dict) -> bool:
    """A ledger row or attempt with no price that used tokens, or ran and reported no usage: its cost is unknown, not
    zero (`learn.cost_unknown`: not one that never started or that the service refused on the spot)."""
    return cost_unknown(row)                            # #1124: the one rule, shared with `ccx way` and the receipt


def _row_unpriced(p, row: dict) -> bool:
    """Whether one ledger row of a piece's chain has an attempt of unknown cost (#1153). The record of the run, when it
    has attempts that can be read, decides attempt by attempt (`_unpriced`): the row's `kind` is the run's last one, so a timeout
    before a quota stop shows only there. Without it the row stands in: a row with no price is judged as before
    (`_unpriced`); one with a price is only the known part, and its `ae_unknown` (#1214) counts the attempts beside it
    that have none (a row of before that key shows none)."""
    try:
        atts = ledger.attempts_of(ledger.load_run(p, str(row.get("run_id"))))
    except (OSError, ValueError):
        atts = []
    if atts:
        return any(_unpriced(a) for a in atts)
    n = row.get("ae_unknown")                            # no record, or one with no attempt that can be read
    return _unpriced(row) or (not _no_price(row.get("ae_usd")) and isinstance(n, int) and not isinstance(n, bool) and n > 0)


def _cost_unknown(p, rec: dict) -> bool:
    """Whether some part of a piece's chain (its runs, their reviews) has an attempt of unknown cost (`_unpriced`), so
    `_item_cost` is a floor, not the whole. Only marks it (the stop for an unpriced model is #1060's); False when
    nothing is unpriced."""
    if any(_unpriced(a) for a in ledger.attempts_of(rec)):
        return True
    chain = (rec.get("cost_chain") or {}).get("runs")
    if rec.get("cost_chain_error") or (rec.get("review_of") and not chain):
        return True                                    # a fix round whose chain was not worked out: its first run is missing
    if of_reviews(rec, "usd_unknown"):
        return True
    if not chain and not (rec.get("review") or {}).get("run_id"):
        return False                                   # no review, no fix round: its attempts were all there was
    try:
        ids = set(chain or [rec.get("run_id")])
        labels = {f"review:{i}" for i in ids}
        return any(_row_unpriced(p, r) for r in ledger.rows(p)
                   if not r.get("type") and (r.get("run_id") in ids or r.get("label") in labels))
    except Exception:  # noqa: BLE001 — cannot tell: say so rather than count it as known
        return True


def _runs_cost(runs: list[dict]) -> float:
    """What the runs of one piece cost together (`q resume`). A fix round's record already holds the chain it
    belongs to (its first run included), so a run named in another run's chain is not added a second time."""
    inside = {r for rec in runs for r in (rec.get("cost_chain") or {}).get("runs") or [] if r != rec.get("run_id")}
    return sum(_item_cost(rec) for rec in runs if rec.get("run_id") not in inside)


def _still_live(p, item: dict, live: str) -> bool:
    """Check before worktree side effects, and again under the queue lock at write-back."""
    expected = {"task_id": item["id"], "dispatch_id": item.get("live") if item["status"] == "doing" else None}
    return receipt_matches(p, expected, {"task_id": item["id"], "dispatch_id": live}, live)


def _write_back(p, root: Path, item_id: str, dispatch_id: str | None, *, recovery=None, **fields) -> bool:
    """A newer dispatch may have taken over while the worker or recovery was reading the result."""
    if dispatch_id is None and not recovery:  # no launch yet, or recovery of a queue without live IDs
        wq.update(root, item_id, **fields)
        return True
    with wq._lock(root) as held:
        item = wq.load(root)["items"][item_id]
        if dispatch_id is not None and not _still_live(p, item, dispatch_id):
            return False
        if recovery and (not recovery.can_recover(item) or not held()):
            return False
        wq._append(root, {"ev": "update", "id": item_id, **fields})
        return True


# the queue file or its lock is held by another program or writer: nothing was read or written (#1632)
OUT_OF_REACH = (wq.QueueUnreadable, wq.LockBusy, PermissionError)
REACH_WAIT_S = 60.0                     # a run was paid for: worth more than the few seconds each try waits by itself
LEFT_DOING = "`ccx q resume` takes over the result of a piece that ended well and goes on with any other"


def _until_in_reach(step):
    """step(), one read or one write of the queue after a run has ended, tried again while the queue is out of reach."""
    end = time.monotonic() + REACH_WAIT_S
    while True:
        try:
            return step()
        except OUT_OF_REACH:
            if time.monotonic() > end:
                raise
        except OSError as e:
            if not diskroom.is_full(e):
                raise
            raise wq.QueueUnreadable(f"the disk the queue is on is full ({e})") from e       # #1876
        time.sleep(2)


def _tree_fields(rec: dict, root: Path) -> dict:
    """Fields for a finished run's item: where its work sits. In a ccx worktree its work is not in the project
    folder: one commit there (_commit), and whatever waits on it waits for the lead to merge that branch and accept the item
    (`ccx q done <id> --ok 1`; queue.accepted). In the project folder the fields are cleared, so a worktree or a
    verdict left from an earlier run of the item does not stick."""
    if not (cwd := _copy_of(rec, root).get("worktree")):
        return {"worktree": None, "branch": None, "verdict": None}
    from ..workspace import _git
    if holds.held(cwd, "git"):                            # #1656: no git there now; the work is not accepted either
        return {"worktree": cwd, "branch": None, "verdict": None}
    _, branch = _git(Path(cwd), "rev-parse", "--abbrev-ref", "HEAD")
    return {"worktree": cwd, "branch": branch or None, "verdict": None}


def _commit(rec: dict, fields: dict) -> str | None:
    """The one commit of a piece in its copy. Not yet when ccx goes on with it there, in the same session, by what `fields` say
    (after a limit, an answer, or with the rest of it; once somebody asks for that, if it was stopped): the review, whether one is
    due, and the undo count the whole piece from where it began, which a commit in between would end (workspace.chain_snapshot)."""
    if fields.get("status") in ("todo", "blocked") and fields.get("resume"):
        rec["goes_on_here"] = True                        # for a lane, which commits after each piece (lanes.commit_block)
        return None
    return lanes.commit_block(rec) if fields.get("worktree") else None


def _commit_left(p, it: dict) -> None:
    """The commit that _commit put off, of a piece that does not go on in its copy after all: it begins anew elsewhere, or is
    given up. What it had done is on its branch then, where `ccx q ls` says it is. Only while the copy is as that run left it
    and nobody works there: what somebody else has there is theirs."""
    from .. import folderhold
    from ..workspace import chain_snapshot
    wt, rec = it.get("worktree"), _run_record(p, it.get("run"))
    try:
        if wt and rec and os.path.isdir(wt) and not it.get("merged") and not folderhold.at_work(p, Path(wt), doubts=False) \
                and (chain_snapshot(p, rec, Path(wt), rec["run_id"]) or {}).get("chain_from"):
            lanes.commit_block({**rec, "cwd": wt})
    except Exception:  # noqa: BLE001 — it stays there uncommitted: no reason to start nothing
        pass


def restored(old_run: str, rec: dict) -> str:
    """How an interrupted piece came back (OpenRig's taxonomy): resumed | fresh | decide | failed."""
    if rec.get("kind") in ("quota", "capacity", "auth", "env", "needs_write", "over_budget", "max_usd", "user_stopped",
                               "interrupted",
                               "check_broken", "check_baseline_failed", "no_changes", "no_answer", "main_moved", "changed_outside"):
        return "decide"                 # something only the user or the lead can settle
    if not rec.get("ok") or rec.get("kind") in ("check_failed", "timeout", "error"):
        return "failed"
    return "resumed" if rec.get("continued") or rec.get("resumed_from") == old_run else "fresh"


def _retry_hint(piece: str, fields: dict, cfg: dict, again: bool = False, *, rec: dict | None = None) -> dict:
    if fields["status"] in ("failed", "blocked") and _needs_fix_limits(fields, rec):
        return {"next": _manual_next({"id": piece, **fields})}
    if fields["status"] == "todo" and fields.get("failures"):
        if again:
            return {"retry": f"again now (failure {fields['failures']} of {wq.failure_limit(cfg)})"}
        return {"retry": f"next q run (failure {fields['failures']} of {wq.failure_limit(cfg)})"}
    if fields["status"] == "failed":
        return {"try_again": f"given up: `ccx q run --retry {piece} --force --reason \"<what changed>\"` tries it once more"}
    return {}


OVERTAKEN = "what it goes on from was changed or judged meanwhile"
BRANCH = "branch"                    # `refused` of a piece whose branch to start from is gone or has moved


def _not_here(it: dict, why: str, refused: str = NotInstalled.refused) -> dict:
    """The answer for a piece whose AI has no program on this machine, cannot be kept to reading, or may not be used now, or
    whose branch to start from is not there:
    it stays as it was, the other pieces run."""
    return {"id": it["id"], "status": it.get("status", "todo"), "skipped": why, "refused": refused}


def _no_day_money(it: dict, why: str) -> dict:
    """The answer for a piece whose account has no money left today: it stays as it was, the other pieces run."""
    then = {"todo": ". A later `ccx q run` tries it again", "failed": ". Retry it again then"}.get(it["status"], "")
    return {"id": it["id"], "status": it["status"], "skipped": why + then, "refused": "day_money"}


def _no_place(a, p, root: Path) -> dict | None:
    """Why none of the pieces that would start first can: each needs a worktree, and the folder for those is not there, or
    the prepare command cannot run in it. Like `_none_here`, before a one-time yes is used up."""
    cfg = load_config(p)
    gate = bool(getattr(a, "gate", False))
    standing = nod.standing(wq.load(root), left_alone(root))
    q = wq.view(wq.with_parents_closed(_marked(a, p, root, standing, gate)), wq.failure_limit(cfg))
    said, unready = {}, set()
    for it in q["items"].values() if a.q_cmd == "resume" else ():
        if it["status"] == "doing":                    # as there: a run that has finished is taken first, where it can be looked at
            if not (why := place_away(_copy_of((item_runs(p, root, it) or [{}])[-1], root).get("worktree"))):
                return None
            said.setdefault(why, []).append(it["id"])
    try:
        ready = _ready(a, q, gate, root)
    except ValueError:                                 # `--retry` of one that cannot be: said where it starts
        return None
    width, away = int(a.max or cfg["defaults"].get("max_parallel", 3)), set()
    for it in ready:                                   # it waits alone, and gives its place to the next one
        if it.get("resume") and (why := place_away(it.get("worktree"))):
            said.setdefault(why, []).append(it["id"])
            away.add(it["id"])
    first = ready[:width]                              # these start side by side
    if away.issuperset(it["id"] for it in first):
        first = [it for it in ready if it["id"] not in away][:width]
    items, new = [it for it in first if it["id"] not in away], [it for it in first if _writer(it)]
    tree = _place(root, [it["id"] for it in new], {}, {"git": None, "clean": None, "turns": True, "shared": []}, _to_land(q, new, gate, lambda it: _takers(p, cfg, q, it, standing)))
    for it in items:
        why = None
        if not it.get("resume") and _writer(it) and _own_copy(it, tree):
            try:
                place_preview(root)
                prepare.for_new(p, root)
            except diskroom.NotStarted as e:
                why = str(e)
                unready |= {why} if isinstance(e, prepare.NotReady) else set()
            except ValueError:                         # that is said, and counted, where it starts
                pass
        if not why:
            return None
        said.setdefault(why, []).append(it["id"])
    return {"refused": "not_ready" if unready.issuperset(said) else "no_folder",
            "why": "; ".join(f"{', '.join(ids)}: {why}" for why, ids in said.items())} if said else None


def _limit_line(root: Path, yes, goes_on: bool) -> list[str]:
    """For `ccx q ls`, of a list with a yes: which usage limit it waits for and until when; and unless ccx goes on by itself, how to."""
    now = nod.due(paths(), root, load_config(paths()), left_alone(root)) if yes else {}
    if now.get("why") != "limit":
        return []
    until = f"until {clock(now['named'])}" if now.get("named") else "nobody said until when" + (f", worth a try at {clock(now['at'])}" if now.get("at") else "")
    then = "" if goes_on else f". Then: ccx q{in_folder(root)} run --bg"
    return [f"{', '.join([i for i in now['ids'] if i in now.get('limited', ())] or now['ids'])} waits for a usage limit to end ({until}){then}. {now.get('say') or ''}".rstrip()]


def _none_here(a, p, root: Path) -> dict | None:
    """Why no piece this batch would start can start: each one names an AI whose program is not here (#1663), a module
    that is off, or one that would go on for money, so a one-time yes would be used up for nothing. None once one may, or
    when there is nothing to start."""
    from ..agents import gone
    from ..available import why_not_paid
    cfg = load_config(p)
    gate = bool(getattr(a, "gate", False))
    q = _marked(a, p, root, nod.standing(wq.load(root), left_alone(root)), gate)
    q = wq.view(wq.with_parents_closed(q), wq.failure_limit(cfg))
    if a.q_cmd == "resume" and any(it["status"] == "doing" for it in q["items"].values()):
        return None                                    # its run may have finished: no program is needed to take that
    if getattr(a, "retry", None) is not None:
        items = [it] if (it := q["items"].get(wq.norm_id(a.retry, q["items"]))) else []
    else:
        items = wq.ready(q, gate)
    said, refused, seen = {}, "", {}
    for it in items:
        run_id = it.get("run") if it.get("resume") else None
        agent = (_run_record(p, run_id) or {}).get("to") if run_id else it.get("to")
        if not agent or agent == "auto":
            return None
        if (key := (agent, it.get("model"))) not in seen:
            seen[key] = next(((kind, why) for kind, ask in (
                ("not_installed", lambda: not_installed(cfg, agent)), ("module", lambda: gone(agent, cfg)),
                ("no_quota", lambda: why_not_paid(p, cfg, *key))) if (why := ask())), None)
        if not seen[key]:
            return None
        kind, why = seen[key]
        said.setdefault(why, []).append(it["id"])
        refused = refused or kind
    return {"refused": refused, "why": "; ".join(f"{', '.join(ids)}: {why}" for why, ids in said.items())} if said else None


def _fixed(p, rec: dict) -> dict | None:
    """The run whose review this one answers (a fix round). It says so once it has ended; until then its own number of rounds does."""
    of = rec.get("review_of") or rec.get("review_round") and rec.get("resumed_from")
    fixed = _run_record(p, of) if printed.is_run_id(of) else None
    if fixed is None or not _broken_fix_link(rec):
        return fixed
    # With no usable resume link, only the named parent's own attempts can justify another try.
    # nod counts those before the last one, which is the attempt the review addressed.
    if fixed.get("run_id") != of or of == rec.get("run_id"):
        return None
    attempts = fixed.get("attempts")
    if not isinstance(attempts, list) or not attempts:
        return None
    if not all(isinstance(a, dict) and isinstance(a.get("kind"), str) and a["kind"] for a in attempts):
        return None
    return fixed


def _broken_fix_link(rec: dict) -> bool:
    parent = rec.get("resumed_from")
    # Older fix rounds recorded review_of when they finished, without a review_round field.
    fix = rec.get("review_of") or rec.get("review_round")
    return bool(fix) and parent not in (None, "") and not printed.is_run_id(parent)


def _goes_on_from(p, it: dict) -> str | None:
    """The run whose limits hold for the next start. A start that never began has nothing to say of the job, so it is the one
    before it; None: there is none, the piece is new."""
    run = it.get("run")
    return it.get("again_of") if not run or printed.is_run_id(run) and never_began(p, it, run) else run


def _needs_fix_limits(it: dict, rec: dict | None = None, *, p=None) -> bool:
    """A known review parent counts tries, but does not repair the link to the job's limits."""
    if it.get("tries_incomplete") is True:
        return True
    if rec is None and printed.is_run_id(run := _goes_on_from(p or paths(), it)):
        rec = _run_record(p or paths(), run)
    return _broken_fix_link(rec or {})


def _lost_fix_origin(p, it: dict) -> bool:
    """Older queues could keep a previous session's id or none at all instead of the interrupted fix."""
    if it.get("tries_incomplete") is not True:
        return False
    run = _goes_on_from(p, it)
    if not printed.is_run_id(run):
        return True
    latest = next((t.get("run") for t in reversed(it.get("tries") or []) if t.get("run")), None)      # none: a start that failed
    if printed.is_run_id(latest) and latest in (run, it.get("again_of")):
        return False  # the last counted attempt, or its retry cut off before another attempt was counted
    return not _broken_fix_link(_run_record(p, run) or {})  # the fix itself may have had no counted attempts


def _hold_unfinished(rec: dict, fields: dict) -> None:
    """A check can already block this piece without holding its files. A partial delivery still holds them (#1079)."""
    result = rec.get("result")
    if isinstance(result, dict) and result.get("status") == PARTIAL and fields.get("why") != wq.STOPPED:
        fields["why"] = PARTIAL
    if fields["status"] != "blocked":
        fields.update(status="blocked" if fields.get("why") == PARTIAL or fields.get("questions") else "failed",
                      resume=False)


def _settle_tries(it: dict, rec: dict, fields: dict) -> dict:
    """Settle retries and holds together, including after a manual retry. Return the same decision for the receipt."""
    known_incomplete = it.get("tries_incomplete") is True
    status = fields["status"]
    if status not in ("todo", "failed", "blocked"):
        if status == "done" and known_incomplete:
            fields["tries_incomplete"] = False
        return {}
    # Also where the run it fixes can be read (review_of): that counts its tries, but the limits of the job are not found.
    if not known_incomplete and not _broken_fix_link(rec):
        if status == "todo" and fields.get("why") != "stale_receipt":
            fields.pop("why", None)
        return {}
    _hold_unfinished(rec, fields)
    note = nod.INCOMPLETE_FIX + " This piece will not retry automatically."
    summary = f"{note} {fields['summary']}"[:300] if fields.get("summary") else note
    fields.update(summary=summary, tries_incomplete=True)
    return {"summary": note, "status": fields["status"]}


def _first_run(p, it: dict) -> str | None:
    """Of a piece whose last run was the round after a review: the one that did the work."""
    try:
        return ledger.load_run(p, it["run"]).get("review_of") if it.get("run") else None
    except (OSError, ValueError):
        return None


def _cap_config() -> tuple[dict, float | None]:
    """The queue's hub now, even if a caller has a display snapshot. Never substitute the scheduler's old cap."""
    try:
        current = load_config(paths(), documents={})
        return current, jobcost.from_settings(current)
    except (OSError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise wq.QueueUnreadable(f"cannot check the current spending cap: {exc}") from exc


def _piece_cap(q, piece, default, typed, since, retry):
    """The named amount and the actual cap. A temporary reservation is not a spent cap."""
    spent = float(piece.get("cost_usd") or 0)
    if piece.get("budget_usd") is not None and spent >= float(piece["budget_usd"]):
        raise wq.StartBlocked(summary="its budget is used up")
    shared = piece.get("part") and typed is None
    named = wq.may_cost(q, piece, default) if shared else wq.named_cap(piece, typed, since)
    cap = default if named is None else jobcost.usd(named)
    if cap and (spent >= cap or named == wq.LEAST_CAP):
        if shared and (wq.may_cost(q, piece, default, held=False) or 0) > cap:
            raise wq.StartRefused("what is left of the spending cap it shares is held by a part that is still at work: "
                                  + ("type this again" if retry else "`ccx q run` starts it")
                                  + " once that one has ended (`ccx q resume`, when the window that had started it is gone)")
        hit = _cap_hit({"cap": cap, "spent": spent})
        if named == wq.LEAST_CAP:
            hit["said"] = f"the piece it was split from ({wq.used_up(q, piece, default)['id']}) has used up its spending cap"
        raise wq.StartBlocked(why=wq.STOPPED, cap_hit=hit)
    return named, cap


def _one(*a, **k) -> dict:
    with ExitStack() as held:                    # the task, until it has ended (ccx/same_task.py)
        return _one_held(held, *a, **k)


def _stale(it: dict, rec: dict | None) -> dict:
    """A newer dispatch has the piece by now: this one writes nothing back."""
    return {"id": it["id"], "status": "ignored", "why": "stale_receipt", **lanes.commit_said(rec or {})}


def _put_back(p, root: Path, it: dict, live: str | None, why: str, earlier: dict) -> dict:
    """The piece as it was before this try, with why nothing came of it; what to say when the queue cannot be written."""
    from ..transcript import cut
    try:
        _until_in_reach(lambda: _write_back(p, root, it["id"], live, **{"status": it["status"], "live": None, "summary": why, **earlier}))
    except OUT_OF_REACH as e:
        return {"not_recorded": cut(f"{type(e).__name__}: {e}", 300), "next": LEFT_DOING}
    return {}


def _named_start(root: Path, it: dict, mode: str, worktree: bool) -> tuple:
    """(the branch that the piece starts from, None), or (None, what is said instead when it cannot start there)."""
    if mode == "read" and it.get("part"):
        # The parent's inferred write mode does not grant its read-only part permission to write.
        why = f"read-only part cannot use from_branch {it['from_branch']!r}, which requires a write worktree"
        wq.update(root, it["id"], status="blocked", summary=why)
        return None, {"id": it["id"], "status": "blocked", "why": why}
    try:
        name = it.get("from_ref") or it["from_branch"]           # a branch of that short name made since is not it
        preview = branch_start(root, name, mode=mode, worktree=worktree)
        # Old experimental rows without a ref cannot tell which namespace a qualified short name meant.
        if not it.get("from_ref") and "/" in name and not name.startswith("refs/"):
            raise ValueError(f"no saved reference for {name!r}; add this piece again with the full branch ref")
    except ValueError as e:
        wq.update(root, it["id"], summary=str(e)[:300])
        return None, _not_here(it, str(e), BRANCH)
    return preview, None


def _start_note(p, cfg, it: dict, resume: str | None, again, on_top: dict, earlier: dict) -> dict:
    """What the queue row says while this try runs; `earlier` gets what has to be put back when nothing came of it."""
    note = {"retry_reason": it["_retry_reason"]} if "_retry_reason" in it else {}
    if note and it.get("failures", 0) >= wq.failure_limit(cfg):          # one more try, also when a limit or a question ends it
        earlier["failures"], note["failures"] = it["failures"], wq.failure_limit(cfg) - 1
    if not resume:                                             # else it goes on there
        if left := wq.preserve_branch(it):
            _commit_left(p, it)
        note.update(left)
    if it.get("why") in ("stale_receipt", wq.STOPPED):
        note.update(why=None, **({"cap_hit": None} if it.get("cap_hit") else {}))
    if again:
        note["again_of"] = again
    if not resume and (on_top or it.get("built_on")):
        earlier["built_on"], note["built_on"] = it.get("built_on"), on_top.get("built_on")
    if not resume and it.get("run"):
        note["run"] = None             # a verdict given before this one is written back must not go to that one (#1659)
    return note


def _fits(p, it: dict, warm: str, again, mode: str, to: str, preview: dict | None) -> bool:
    """Whether the session of the lane's last run can take this piece as a new task."""
    if (again or _needs_fix_limits(it, p=p) or (last := ledger.load_run(p, warm)).get("to") != to
            or other_mode(last, mode, to) or takeover_run.itself_since(last)):
        return False                   # its own session, another agent's (#1612), one that keeps the other mode, or still in use
    if preview:
        from ..autonomy import upstream_start
        start = upstream_start(p, last) or {}
        if (start.get("ref"), start.get("sha")) != (preview["base_ref"], preview["base_sha"]):
            return False               # this part needs a different starting commit
    return True


def _held_off(p, root: Path, it: dict, live: str, rec: dict, earlier: dict, got: dict | None) -> dict | None:
    """A run that was over before its first attempt: the piece waits as it did, and that is no failure of it."""
    if (rec.get("git_held") or rec.get("disk_full")) and not rec.get("attempts") and not rec.get("review_of"):
        # #1681: held (or #1876: out of space) just before its first attempt: like a piece refused before it started (Held, below). Not so a
        # held fix round (review_of): the work before it was done and paid for
        why = str(rec.get("error") or gitconfig.said_held(rec["git_held"]))
        stop = "held" if rec.get("git_held") else "disk full"
        if not _until_in_reach(lambda: _write_back(p, root, it["id"], live, status=it["status"], live=None, summary=why,
                                                   **earlier)):
            return _stale(it, rec)
        if got is not None:
            got["stop"] = {"stopped": stop, "ask": why}
        return {"id": it["id"], "skipped": why, "run": rec["run_id"]}
    if (hit := rec.get("max_usd") or {}).get("day") and not rec.get("attempts") and not rec.get("review_of"):
        # what was left today went to others after it was planned: it waits, that is no failure of it
        if not _until_in_reach(lambda: _write_back(p, root, it["id"], live, status=it["status"], live=None,
                                                   summary=livecap.said(hit), **earlier)):
            return _stale(it, rec)
        return {**_no_day_money(it, livecap.said(hit)), "run": rec["run_id"]}
    return None


def _told_split(p, root: Path, it: dict, kids: list, rec: dict, typed: bool) -> dict:
    if typed:            # the parts take the typed check, noted for each (mark_typed)
        for kid in kids:
            plan_check.mark_typed(p, root, kid, it["check"])
    out = {"id": it["id"], "split_into": kids, **({"needs_lead": left} if (left := left_note(rec)) else {}), **lanes.commit_said(rec)}
    gitconfig.note(out, rec.get("git_config_changed"), rec.get("git_held"))
    remotemain.note(out, rec)
    return out


def _more_of_it(out: dict, it: dict, rec: dict, res: dict, fields: dict, *, why, route: dict, unknown: bool, sha, resume: str | None) -> dict:
    """What else the lead is told of a piece that ran."""
    if login := (rec.get("check") or {}).get("login_hint"):
        out["login_hint"] = login
    for k in ("for_the_person", "agent_not_proven"):
        if res.get(k):
            out[k] = res[k]
    if unseen := (res.get("review") or {}).get("reviewer_not_proven"):
        out["reviewer_not_proven"] = unseen
    if rec.get("check_not_run"):
        out["check_not_run"] = rec["check_not_run"]
    gitconfig.note(out, rec.get("git_config_changed"), rec.get("git_held"))
    remotemain.note(out, rec)
    if seen := _look_first({**it, **fields}, rec):
        seen["needs_lead"] = "; ".join(x["needs_lead"] for x in (out, seen) if x.get("needs_lead"))
        out.update(seen)
    if route.get("not_considered"):                  # an older installed task-routing copy (#1565)
        out["not_considered"] = route["not_considered"]
    if unknown or it.get("cost_unknown"):
        out["cost_unknown"] = True
    if fields.get("why"):
        out.update(why=fields["why"], next=_go_on({**it, **fields}), **(_stop_words(rec) if why == wq.STOPPED else {}))
    if fields.get("worktree"):
        out.update(worktree=fields["worktree"], branch=fields.get("branch"))
        out.update({k: res[k] for k in ("worktree_base", "base_ref", "base_sha", "base_parts") if k in res})
        if res.get("base_ref") and res.get("base"):          # what is not in the named branch
            out["base"] = res["base"]
        if sha:
            out["commit"] = sha
        out.update(lanes.commit_said(rec))
    if resume:
        out["restored"] = restored(resume, rec)
    return out


def _never_began(p, root: Path, it: dict, live: str | None, e: Exception, earlier: dict, got: dict | None, preview: dict | None) -> dict:
    # #1656: a person has to look at the repository first (#1663: or install a program). The piece never
    # started: no failure of it
    why = str(e)
    left = _put_back(p, root, it, live, why, earlier) if live else {}
    if isinstance(e, NotInstalled):
        return {**_not_here(it, why, e.refused), **left}
    if isinstance(e, DayUsedUp):
        return {**_no_day_money(it, why), **left}
    if isinstance(e, LimitWrong):
        return {**_not_here(it, why, "setting"), **left}
    if isinstance(e, BranchUnavailable):
        return {**_not_here(it, why, BRANCH), **left}
    if isinstance(e, prepare.NotAgreed) and preview:         # of the branch or the pieces that this one starts from
        return {**_not_here(it, why, "prepare"), **left}
    if isinstance(e, NoRungLeft):            # no budget or quota left for it: the pieces for others still run
        return {**_not_here(it, why, "module" if isinstance(e, ModuleHeld) else "no_quota"), **left,
                **({"resets_at": e.resets_at} if e.resets_at else {})}
    if got is not None:
        got["stop"] = {"stopped": "disk full" if isinstance(e, diskroom.DiskFull) else
                       "not ready" if isinstance(e, prepare.NotReady) else
                       "no folder" if isinstance(e, NoPlace) else "no copy" if isinstance(e, diskroom.NotStarted) else "held", "ask": why}
    return {"id": it["id"], "skipped": why, **left}


def _out_of_reach(it: dict, live: str, rec: dict, why: str, got: dict | None) -> dict:
    """The run ended and the queue could not be written: the piece stays `doing` with this run as `live`, where resume looks."""
    more = ("the run ended and its record is kept, but the queue could not be updated. Once nothing holds "
            f"the queue file open, {LEFT_DOING}")
    if got is not None:      # start nothing new: what this run cost is missing in the budget
        limit = _pressure(rec)
        ask = f"{it['id']}: {more}" + (f". Also: {_backpressure(limit, rec)['ask']}" if limit else "")
        got.update(rec=rec, stop={"stopped": "queue out of reach", "ask": ask})
    return {"id": it["id"], "status": "doing", "run": rec.get("run_id") or live, "not_recorded": why,
            "next": more}


def _stays_as_it_was(p, root: Path, it: dict, live: str | None, published: bool, e: Exception, why: str, earlier: dict) -> dict:
    # its agent is still at work, say (SessionBusy): never started, so it stays as it was
    if live:
        _dropped_empty_run(p, live)
    said = f"{type(e).__name__}: {e}"               # whole: it says what to do
    if isinstance(e, SessionBusy) and not wq.is_stopped(it) and it.get("run"):
        said = _at_work(p, _run_record(p, it["run"]) or {"run_id": it["run"]}) or said
    back = {**earlier, "status": it["status"], "live": None, "summary": why}
    if it.get("run") and isinstance(e, (FileNotFoundError, ValueError, AttributeError)) and not _run_record(p, it["run"]):
        back["resume"] = False       # the record of its session is gone, so there is none to go on with
    left = _put_back(p, root, it, live if published else None, why, back)
    if isinstance(e, joblimits.UnknownLimits):
        left.setdefault("next", _manual_next(it))
    return {"id": it["id"], "skipped": said, **left}


def _went_wrong(p, root: Path, cfg, it: dict, live: str | None, published: bool, rec, e: Exception, why: str, *, standing, earlier: dict, got: dict | None) -> dict:
    """A try that failed with an error of its own: written down with its run and what that cost."""
    from ..transcript import cut
    row = {"id": it["id"], "status": "failed", "error": why}
    ran = {}
    if not isinstance(rec, dict) and live:          # run() itself raised: its run (named up front) may exist
        rec = _run_record(p, live)
    if isinstance(rec, dict) and rec.get("run_id"):   # it failed after the run: keep the run and what it cost
        ran = {"run": rec["run_id"], "agent": rec.get("to")}
        try:
            ran["cost_usd"] = round(float(it.get("cost_usd") or 0) + _item_cost(rec), 6)
        except Exception:  # noqa: BLE001
            pass
        row["run"] = rec["run_id"]
    elif live and _dropped_empty_run(p, live):
        ran = earlier                                # its folder was empty and is gone (#1141): no run to name
    elif live:
        ran = {"run": live, **({"no_start": live} if no_record(p, live) else {})}  # the folder holds something: name it
        row["run"] = live
    try:
        tried = {**ran, **(rec if isinstance(rec, dict) else {})}
        missing = no_record(p, live)
        fields = nod.not_begun(standing, it, tried, cfg, why) if missing else None
        # After a second lock refusal the retry starts fresh. Its limits still belong to
        # the parent, not the new directory containing only the unsent prompt.
        if fields or (missing and isinstance(e, wq.ResumeNotStarted) and it.get("resume")
                      and e.parent == it.get("run") and e.child == live):
            ran = earlier
        fixed = _fixed(p, tried) if _broken_fix_link(tried) else None
        fields = {"resume": False, "summary": why,
                  **(fields or nod.after(standing, it, tried, "failed", None, cfg, error=why, fixed=fixed))}
        row.update(_settle_tries(it, tried, fields))
        # Reserving a run folder does not make it the queue's live dispatch if publication failed.
        if not _write_back(p, root, it["id"], live if published else None,
                           **{**ran, **fields}, live=None):
            return _stale(it, rec)
        if not fields.get("resume") and fields["status"] != "todo":
            _commit_left(p, it)
        again = nod.goes_on(standing, fields)
        row.update(_retry_hint(it["id"], fields, cfg, again, rec=tried))
        if got is not None:
            got["again"] = again
    except Exception as e2:  # noqa: BLE001   writing the failure back failed too: still report, never raise
        row["not_recorded"] = cut(f"{type(e2).__name__}: {e2}", 300)
    return row


def _no_result(p, root: Path, it: dict, live: str, rec: dict) -> dict:
    # Our worker finished without a usable result. A plain q run can resume it next time.
    # Charge this dispatch's work, but never write back over a newer dispatch.
    back = {"status": "todo", "run": rec["run_id"], "resume": True, "live": None, "why": "stale_receipt",
            "cost_usd": round(float(it.get("cost_usd") or 0) + _item_cost(rec), 6), **_copy_of(rec, root),
            **({"cost_unknown": True} if _cost_unknown(p, rec) else {})}
    _settle_tries(it, rec, back)
    _until_in_reach(lambda: _write_back(p, root, it["id"], live, **back))
    return _stale(it, rec)


def _done_already(p, root: Path, it: dict, m: dict) -> tuple:
    """The key of this work, and the run that did the same before, if there was one."""
    from .delegation import done_before
    # its `worktree` is where its last run was, not a wish as in a plan: a later try is the same task
    name = same_task.key_of({**it, "worktree": True if it.get("from_branch") else None,
                             "mode": m["mode"], "mode_source": m["source"]}, root)
    last = None if it.get("run") or it.get("tries") else same_task.last(p, name)
    if last and any(last[0] in (x.get("run"), x.get("live"), _first_run(p, x)) and x.get("title") != it.get("title") for x in wq.load(root)["items"].values()):
        last = None                    # another piece of this list, in the same words: it is meant
    return name, done_before(p, last)


def _skill_broken(root: Path, it: dict, e: Exception, got: dict | None) -> dict:
    # #1565: the installed skill is broken, which every piece meets: nothing started, no failure counted
    why = f"the installed skill is broken, nothing new was started: {e}"
    wq.update(root, it["id"], summary=why[:300])
    if got is not None:
        got["stop"] = {"stopped": "backpressure", "kind": "env", "run": None,
                       "ask": f"{why}; then run `ccx q run` again"}
    return {"id": it["id"], "status": it.get("status", "todo"), "skipped": why}


def _one_held(held, it: dict, root: Path, caller: str, p, cfg, warm: str | None = None, got: dict | None = None,
         worktree: bool = False, user_force: bool = False, max_usd: float | None = None,
         cap_since: float | None = None, no_lift: bool = False, cap_line: str | None = None, gate: bool = False) -> dict:
    """Route and run one queue item; write its outcome back. Never raises (a thread must report).
    warm: a lane's last run (ccx/lanes.py), whose session takes this item as a new task; got["rec"]: its record.
    worktree: a write item that runs beside other writers works in its own git worktree (as `ccx batch`).
    max_usd, cap_since: `ccx q run --max-usd`, and when it was said if the alarm says it again; the piece keeps what
    `wq.named_cap` makes of it."""
    from ..transcript import cut
    rec, live = None, None
    published = finished = False
    batch, cap_line = (got or {}).get("batch"), cap_line or (got or {}).get("queue_run") or "?"
    standing = batch if isinstance(batch, nod.Nod) else None               # nobody is at hand: what goes on without them
    earlier = {k: it[k] for k in ("run", "verdict_run") if it.get(k)}     # put back when nothing was started,
    if wq.preserve_branch(it):                                            # with where that run's work is (#1219)
        earlier |= {"worktree": it["worktree"], "branch": it.get("branch"), "left_branches": it.get("left_branches", [])}

    if wq.is_stopped(it):
        earlier |= {k: it[k] for k in ("why", "cap_hit") if it.get(k)}

    try:
        now, part, typed = wq.load(root), it.get("part"), max_usd
        current_cfg, usual = _cap_config()
        retry = "_retry_reason" in it
        the_yes = standing or (nod.standing(now, left_alone(root)) if retry else None)      # one named to --retry goes by it too
        if part and not retry or max_usd is not None and standing and not standing.raises(it) and (
                onlyperson.lifts(now, [it], max_usd, current_cfg, cap_since)):
            max_usd = None                                   # what was typed for the list is kept for all its parts; or it keeps its cap

        def may_only_lower(current):
            return no_lift or max_usd is not None and bool(standing) and not standing.raises(current)

        def only_lowers(q, current):
            """Then the amount is this line's own, not one named by a person who typed it over the caps that count now."""
            was, piece = wq.before_typed(q, current)
            return may_only_lower(current) and not onlyperson.lifts(was, [piece], typed, _cap_config()[0], cap_since)

        def check_money(q, current):
            nonlocal it
            if any(current.get(k) != it.get(k) for k in ("status", "run", "live", "part", "parent")):
                raise wq.StartRefused("piece status changed, check ccx q ls")
            latest, default = _cap_config()
            was, piece = wq.before_typed(q, current, cap_line)
            lower = "its spending cap is lower now than when this was typed, and stays: look at `ccx q ls`, then type it again"
            if typed is not None and may_only_lower(current) and onlyperson.lifts(was, [piece], typed, latest, cap_since, alone=retry):
                raise wq.StartRefused(lower)
            if part and not retry and typed is not None:
                # A sibling may have prevented the whole list cap from being saved. Check the effective
                # shared amount, before dividing it, even for a part with a cap of its own (including 0).
                wanted = wq.shared_cap(q, current, default, typed, cap_since)
                actual = wq.shared_cap(q, current, default)
                if wanted and (not actual or actual > wanted):
                    raise wq.StartRefused("the shared spending cap could not be applied, check `ccx q ls` and type it again")
                without = wq.shared_cap(was, piece, default)       # the piece it was split from may have kept this line's amount
                if without and (not actual or actual > without):
                    raise wq.StartRefused(lower)
            # A late review can charge this run during routing. Keep that cost for the request and every write-back.
            it = {**it, **{k: current[k] for k in ("cost_usd", "cost_unknown", "budget_usd") if k in current}}
            return _piece_cap(q, current, default, max_usd, cap_since, retry)

        try:
            _, cap = _piece_cap(now, it, usual, max_usd, cap_since, retry)
        except wq.StartBlocked:
            # Do not route a spent piece. Only record the stop if it still holds under both locks.
            def confirm_stop(q, current):
                check_money(q, current)
                raise wq.StartRefused("the spending limit changed, check `ccx q ls` and try again")
            wq.update(root, it["id"], starting=True, can_start=confirm_stop)
            return {"id": it["id"], "status": it["status"], "skipped": "waiting for an answer"}
        except wq.StartRefused as e:                          # still waiting on another part's reservation
            return {"id": it["id"], "status": it.get("status", "todo"), "skipped": str(e)}
        if _lost_fix_origin(p, it):
            return {"id": it["id"], "skipped": "the fix run cannot be identified, so its job limits cannot be checked",
                    "next": _manual_next(it)}
        if it.get("resume") and (why := place_away(it.get("worktree"))):
            wq.update(root, it["id"], summary=why[:300])
            return _not_here(it, why, "no_folder")
        m = mode_of(it)                                      # before SPLIT_HINT is added (see mode_of)
        preview = None
        on_top = it.get("_start") or {}                      # it goes on from pieces that nobody accepted yet (handon.py)
        if on_top.get("sha"):
            preview, warm = handon.preview(on_top), None
        elif "from_branch" in it and not it.get("resume"):
            preview, cannot = _named_start(root, it, m["mode"], worktree)
            if cannot:
                return cannot
        spec = {"brief": it["brief"] + ("\n\n" + wq.SPLIT_HINT if it.get("depth", 0) < wq.MAX_DEPTH else ""),
                "to": it.get("to"), "minutes": it.get("minutes"), "kind": it.get("kind"), "mode": m["mode"],
                "mode_source": m["source"], "mode_why": m["why"], "cwd": str(root), "force": True,
                "_self_first_request_source": "queue", "_user_force": user_force}
        if not spec["minutes"]:
            spec["clarity"] = "goal"                       # switch on routing even without an estimate
        try:
            kw, route = resolve(spec, caller, p, cfg)
        except SkillError as e:
            return _skill_broken(root, it, e, got)
        if kw is None:
            wq.update(root, it["id"], summary=route.get("advice"))
            return {"id": it["id"], "status": it.get("status", "todo"), "skipped": route.get("advice")}
        resume = it.get("run") if it.get("resume") else None
        if resume and (agent := ledger.load_run(p, resume).get("to")):
            kw = {"to": agent, "tier": "auto"}    # #1621: that agent holds its session, so the model is that run's too
            #                                       (as `ccx resume`), not one routing now picked, maybe for another vendor
            route.pop("not_considered", None)     # said about that pick (#1757)
        kw = nod.last_start(p, it, kw, cfg)
        # A retry or split continues an earlier job. Reusing a different session
        # here would skip the settings that delegate.carried_on reads from again_of.
        again = _goes_on_from(p, it)
        if not again and it.get("parent"):
            again = _goes_on_from(p, wq.load(root)["items"].get(it["parent"]) or {})
        if warm and not _fits(p, it, warm, again, spec["mode"], kw["to"], preview):
            warm = None
        # named up front: `ccx q ls` shows it as `live` while it runs, so a lead can `ccx show <ids> --any --wait`
        # (ledger.new_run_id makes its folder: two pieces started in the same second can no longer draw one id and
        # share a run folder and a ccx/<run> branch)
        live = ledger.new_run_id(p)
        name, before = _done_already(p, root, it, m)
        try:
            held.enter_context(same_task.hold_here(p, name, live))
        except same_task.Going as e:
            _dropped_empty_run(p, live)
            return {"id": it["id"], "status": it["status"], "skipped": f"{e}; it was not given out a second time: wait "
                    f"for that one (`{f'ccx show {e.run_id} --wait' if e.run_id else 'ccx now'}`), then give the same `ccx q` command again",
                    **({"same_task": e.run_id} if e.run_id else {})}
        resources.attach(p, (got or {}).get("claim"), live)        # #1259: from now the claim is as live as this run
        note = _start_note(p, cfg, it, resume, again, on_top, earlier)

        given = ()

        def can_start(q, current):
            nonlocal cap, given
            named, cap = check_money(q, current)
            if stop := _budget_stop(q, batch):                  # an earlier review can also have spent the list's last dollar
                if got is not None:
                    got["stop"] = stop
                raise wq.StartRefused(stop["stopped"])
            if on_top:
                if handon.seen(p, root, q, on_top) != looked:
                    raise wq.StartRefused(OVERTAKEN)
                q = {**q, "starts": {current["id"]: on_top}}
            begins = {**current, "status": "todo", "resume": it.get("resume")}         # as it was found ready, also one named to --retry
            now = {**q, "items": {**q["items"], current["id"]: begins}}
            if gone := ((wq.waits_for(now, begins) if gate else wq.not_accepted(now, begins))        # taken out since the round began,
                        and wq.not_accepted(wq.judged(p, now, only=wq.prerequisites(now, current["id"])), begins, gate)):  # or, with --gate, gone on with
                raise wq.StartRefused(f"it waits for {', '.join(gone)} again")
            if batch and not batch.allows(current):
                return False
            # A share of an inherited cap is still inherited. An explicit zero is still named.
            if named is not None and (not part or max_usd is not None or wq.shared_cap(q, current, None) is not None):
                given = ("max_usd",)
            fields = {"cap_now": cap or 0} if part else {}
            if max_usd is not None:
                fields["max_usd"] = named
                if part:
                    most = wq.may_cost(q, wq.without_own(current), _cap_config()[1])      # a lower cap is no money beside that of the others
                    fields |= {"cap_own": True, "cap_within": bool(named and (not most or named <= most))}
                elif cap_since is not None and (current.get("cap_at") or 0) > cap_since:
                    pass                                    # said again: the amount on the piece stays, and so does whose it is
                elif (current.get("max_usd") is None or current.get("cap_line")) and only_lowers(q, current):
                    fields["cap_line"] = cap_line
                elif current.get("cap_line"):
                    fields["cap_line"] = None               # a person named it, or agreed to more than there was
                if cap_since is None:
                    fields["cap_at"] = time.time()
            return fields or True

        note["can_start"] = can_start
        if on_top:                         # as good now as when this round began? Before the locks: it can take a while
            q = wq.load(root)
            looked = handon.seen(p, root, q, on_top)
            now = handon.mark(p, root, wq.judged(p, q), the_yes and nod.standing(q, left_alone(root)), bool(gate), retry=it["id"] if retry else None, only=it["id"])
            if (now := (now.get("starts") or {}).get(it["id"])) is None or now.get("parts") != on_top.get("parts"):
                raise wq.StartRefused(OVERTAKEN)
        questions = wq.update(root, it["id"], starting=True, status="doing", agent=kw["to"], live=live, **note)
        if questions is None:
            _dropped_empty_run(p, live)
            return {"id": it["id"], "status": it["status"], "skipped": "waiting for an answer"}
        published = True
        left, spent = left_of(it), float(it.get("cost_usd") or 0)
        brief = ((nod.SESSION_NOTES.get(it["resume"], RESUME_NOTE) + (_open_issues(p, resume) if wq.is_stopped(it) else "")
                  if resume else "") + spec["brief"]
                 + ("" if resume else nod.tried({**it, **note})) + (nod.ASK_HINT if standing and not resume else "")
                 + ("" if resume else handdown.before(p, wq.load(root), {**it, "built_on": on_top.get("built_on")}, root))      # its session has it
                 + decisions.answers(questions))
        if not resume and again:
            kw["route"] = {**(kw.get("route") or {}), "again_of": again}           # the same work: review_task.first_commit
        # a plan's or a split's check runs only listed commands; a typed one as typed (ccx/plan_check.py)
        check, not_run, origin = plan_check.for_item(it, cfg, p, root)
        if got is not None:
            got["warm"] = bool(warm)
        if worktree and not warm and _takers(p, cfg, wq.load(root), it, the_yes):    # they go on from it only once it was reviewed
            kw.setdefault("review", "on")
        rec = run(Request(brief=brief, mode=spec["mode"], mode_source=spec["mode_source"], run_id=live,
                          queue_run=(got or {}).get("queue_run"), asks_person=bool(standing), start_elsewhere=bool(standing), enough=nod.enough(it, cfg),
                          mode_why=spec["mode_why"], cwd=root, caller=caller, label=f"q:{it['id']}",
                          check=check, check_not_run=not_run, check_origin=origin,
                          check_spec=it.get("check") if origin == plan_check.PLAN else None,
                          resume_run=resume or warm, continued=bool(warm and not resume),
                          from_branch=on_top.get("ref") or it.get("from_ref") or it.get("from_branch"), branch_preview=preview,
                          budget_usd=left, worktree=worktree, max_usd=cap, chain_usd=spent,
                          chain_unknown=int(bool(it.get("cost_unknown"))),
                          # one of several side by side, whoever named the amount: of a day's money it takes no more than
                          # half of what is left, unless the person started just this one
                          usual_cap="_retry_reason" not in it, caps_given=given, caps_named=given, **kw), p)
        finished = True
        current = _until_in_reach(lambda: wq.load(root))["items"][it["id"]]
        if not _still_live(p, current, live):
            return _stale(it, rec)
        if off := _held_off(p, root, it, live, rec, earlier, got):
            return off
        if rec.get("kind") == "stale_receipt":
            return _no_result(p, root, it, live, rec)
        if not _current_receipt(p, current, rec):
            return _stale(it, rec)
        if got is not None:
            got["rec"] = rec
        res = compact(rec)
        status = res.get("status")
        cost = _item_cost(rec)
        fields = {"run": rec["run_id"], "agent": rec["to"], "summary": (res.get("summary") or "")[:300],
                  "cost_usd": round(float(it.get("cost_usd") or 0) + cost, 6), "resume": False, "live": None}
        unknown = _cost_unknown(p, rec)
        if unknown:                                      # the figure above is a floor: say so (#1061)
            fields["cost_unknown"] = True
        fields.update(_tree_fields(rec, root))
        stopped = _stopped(p, rec)
        pieces = wq.parse_split(rec.get("result")) if status == "blocked" and not stopped else None
        if pieces and it.get("depth", 0) < wq.MAX_DEPTH:
            whole = {**it, "cost_usd": fields["cost_usd"]}
            _commit(rec, {**fields, "resume": False})
            kids = _until_in_reach(lambda: wq.add_split(
                root, whole, pieces, still=lambda now: _still_live(p, now, live), **fields))
            if kids is None:
                return _stale(it, rec)
            finished = False                         # written: nothing below is about the queue any more
            return _told_split(p, root, it, kids, rec, origin == plan_check.FLAG)
        attempt, why = _settle(rec, stopped)
        limited = _pressure(rec)
        if why:
            fields.update(why=why, resume=_same_session(why, rec), **(_capped(rec) if why == wq.STOPPED else {}))
        # another tool that went on after a limit and failed at the work itself: that is a try
        fixed = _fixed(p, rec)
        fields |= nod.after(standing, it, rec, attempt, why, cfg, pressure=_held_up(rec), fixed=fixed)
        incomplete = _settle_tries(it, rec, fields)
        sha = _commit(rec, fields)
        again = nod.goes_on(standing, fields, limited)
        if not _until_in_reach(lambda: _write_back(p, root, it["id"], live, **fields)):
            return _stale(it, rec)
        out = {"id": it["id"], "status": "blocked" if "questions" in fields else attempt, "run": rec["run_id"],
               **({"done_before": before} if before else {}), **incomplete,
               "assessment": res.get("assessment") or assess(rec), **_retry_hint(it["id"], fields, cfg, again, rec=rec), **_still_open(rec)}
        if "questions" in fields:
            out["asks"] = decisions.describe(fields["questions"][-1])
        if got is not None:
            got["again"] = again
        return _more_of_it(out, it, rec, res, fields, why=why, route=route, unknown=unknown, sha=sha, resume=resume)
    except wq.StartBlocked as stop:
        if live:
            _dropped_empty_run(p, live)
        if "cap_hit" not in stop.fields:
            return {"id": it["id"], "status": "blocked", "why": "budget"}
        return {"id": it["id"], "status": "blocked", "why": wq.STOPPED, "next": _go_on({**it, **stop.fields})}
    except wq.StartRefused as e:
        if live:
            _dropped_empty_run(p, live)
        return {"id": it["id"], "skipped": str(e)}
    except DispatchStopped as e:
        # No attempt was made. Leave the piece available without consuming a retry.
        _dropped_empty_run(p, live)
        why = str(e)
        left = _put_back(p, root, it, live, why, earlier)
        if got is not None:
            got["stop"] = {"stopped": "dispatch stopped", "ask": why}
        return {"id": it["id"], "skipped": why, **left}
    except Exception as e:  # noqa: BLE001
        if (isinstance(e, (holds.Held, NotInstalled, NoRungLeft, LimitWrong, diskroom.NotStarted, BranchUnavailable)) and not isinstance(rec, dict)
                and (not live or _dropped_empty_run(p, live)
                     # the prompt is written before a stand-in turns out not to be here; the record is not
                     or not isinstance(e, holds.Held) and not (Path(p.runs) / live / "run.json").exists()
                     or isinstance(e, prepare.NotReady))):          # its run says so itself
            return _never_began(p, root, it, live, e, earlier, got, preview)
        why = cut(f"{type(e).__name__}: {e}", 300)
        if isinstance(e, OUT_OF_REACH):
            if finished:
                return _out_of_reach(it, live, rec, why, got)
            if not published:                               # no attempt was made
                _dropped_empty_run(p, live)
                return {"id": it["id"], "skipped": why}
        if (wq.is_stopped(it) or isinstance(e, (SessionBusy, joblimits.UnknownLimits))) and not isinstance(rec, dict) and (
                not live or _run_record(p, live) is None):
            return _stays_as_it_was(p, root, it, live, published, e, why, earlier)
        return _went_wrong(p, root, cfg, it, live, published, rec, e, why, standing=standing, earlier=earlier, got=got)
    finally:
        resources.release(p, (got or {}).get("claim"))             # the port, database or file is free again


def _dropped_empty_run(p, run_id: str) -> bool:
    """Remove run_id's folder if it is empty and say so: True means the folder is gone (or never was), so there is no
    run to name. run() raised before it wrote anything (the model list refused its model, say): `ccx show` could never
    find that id and `show --wait` would wait on it to the timeout (#1141). A folder with anything in it (os.rmdir
    refuses it), or any other error, gives False: the id stays named, as it has since #143."""
    try:
        os.rmdir(Path(p.runs) / run_id)
        return True
    except FileNotFoundError:
        return True
    except Exception:  # noqa: BLE001 - never raise from the failure path
        return False


# an attempt that hit these (runners.py: rate limits are `quota`; envfail.env_failure: the sub-agent could not
# start a process on this machine, which every later item meets too): start nothing new
PRESSURE_KINDS = ("quota", "auth", "env")


def _pressure(rec: dict | None) -> str | None:
    """The quota/auth/env kind any attempt of this run hit (a fallback to another agent included), else None."""
    for x in (rec or {}).get("attempts") or []:
        if x.get("kind") in PRESSURE_KINDS:
            return x["kind"]
    if (rec or {}).get("offline"):             # whatever ended it (Codex waits for the network until its time limit)
        return "env"
    return (rec or {}).get("kind") if (rec or {}).get("kind") in PRESSURE_KINDS else None


def _held_up(rec: dict) -> bool:
    """Did a limit, a login or this computer (no network) end the run, not the work itself?"""
    return rec.get("kind") in PRESSURE_KINDS or bool(rec.get("offline"))


def _over_budget(root: Path, batch=None) -> dict | None:
    return _budget_stop(wq.load(root), batch)


def _limit(q, batch=None) -> float | None:
    return batch.budget(q) if batch else q["budget_usd"]


def _holds(p, batch) -> Holds:
    return Holds(p, lambda q: _limit(q, batch), lambda it: mode_of(it)["mode"])


def _budget_stop(q, batch):
    if batch and (gone := batch.over(q)):
        return gone
    limit = _limit(q, batch)
    if limit is not None and wq.spent(q) >= float(limit):
        return {"stopped": "budget reached", "spent_usd": wq.spent(q), **wq.spent_unknown(q), "budget_usd": limit,
                "ask": batch.ask_budget if batch else "raise it with `ccx q budget <usd>` if the rest is worth it"}
    return None


def _too_dear(holds: Holds, batch) -> dict | None:
    """The stop when a piece was left because what is left of the budget is known not to cover it."""
    row = next(iter(holds.too_dear.values()), None)
    return row and {**row, "ask": f"{row['ask']}: " + (
        batch.ask_budget if batch else
        "raise the budget with `ccx q budget <usd>` if it is worth it")}


def _backpressure(kind: str, rec: dict | None) -> dict:
    rid = (rec or {}).get("run_id")
    if (rec or {}).get("git_held"):
        return {"stopped": "backpressure", "kind": kind, "run": rid, "ask": said_held(rec["git_held"])}
    if (rec or {}).get("offline"):
        return {"stopped": "backpressure", "kind": kind, "run": rid,
                "ask": f"this computer has no network (see `ccx show {rid}`): nothing new was started; once it is back run "
                       "`ccx q run`"}
    if kind == "env":
        return {"stopped": "backpressure", "kind": kind, "run": rid,
                "ask": (env_cause((rec or {}).get("env_error"), (rec or {}).get("to")) or
                        "a run's sub-agent could not start a process on this machine") + " (see "
                       f"`ccx show {rid}`): nothing new was started; tell the person, and once they fixed it run "
                       "`ccx q run --max 1`"}
    # the first tool that is back can go on
    at = min((x["retry_after"] for x in (rec or {}).get("attempts") or []
              if x.get("kind") == "quota" and type(x.get("retry_after")) in (int, float)), default=None)
    return {"stopped": "backpressure", "kind": kind, "run": rid, **({"resets_at": at} if at else {}),
            "ask": "a run hit a quota/auth limit (its fallback may have finished the item): nothing new was "
                   "started; run `ccx q run --max 1` when it has reset"}


def _limited(standing: nod.Nod | None, it: dict, rec: dict | None) -> dict | None:
    """The stop when this run met a usage limit, a missing login or a broken machine. Under a yes to the whole list only a
    held repository or a lost network stops all; anything else is noted there, and the pieces for other tools go on."""
    if not (kind := _pressure(rec)):
        return None
    stop = _backpressure(kind, rec)
    if not standing or rec.get("git_held") or rec.get("offline"):
        return stop
    met = [x for x in rec.get("attempts") or [] if x.get("kind") in PRESSURE_KINDS]
    who = {k: ", ".join(dict.fromkeys(x["agent"] for x in met if x["kind"] == k and x.get("agent"))) for k in PRESSURE_KINDS}
    if kind == "quota" and who["quota"]:       # the one that would have gone on may need the person, not time
        also = [who["auth"] and f"{who['auth']} is not signed in", who["env"] and f"{who['env']} could not work on this computer"]
        stop["ask"] = "; ".join(filter(None, [f"{who['quota']} met a usage limit", *also])) + (
            f" (see `ccx show {rec.get('run_id')}`): `ccx q run` goes on when that limit has reset")
    standing.limited(it, stop, _held_up(rec), all(type(x.get("retry_after")) in (int, float) for x in met))
    return None


def _writer(it: dict) -> bool:
    return mode_of(it)["mode"] == "write"


def _writes_here(it: dict) -> bool:
    """In the project folder: one that goes on in its conversation goes on in the copy that has."""
    return _writer(it) and not _own_copy(it, {})


def _copy_of(rec: dict, root: Path) -> dict:
    """Where a run worked, for its piece, when that was a copy of its own; {} when it was the project folder."""
    cwd = canonical_or_as_is(rec.get("cwd") or root)
    return {} if cwd == canonical(root) or worktree_repo(str(cwd)) is None else {"worktree": str(cwd), "branch": rec.get("branch")}


def _copy_gone(it: dict) -> bool:
    """Somebody deleted the copy that this piece, or run, worked in. Not so when the drive it is on is not here."""
    return bool(it.get("worktree")) and not os.path.isdir(it["worktree"]) and not place_away(it["worktree"])


def _in_the_way(it: dict, there: list[dict], root: Path, st: dict) -> bool:
    """Has this piece to wait for one of those that are at work in the project folder now? Of two that write there, one waits
    unless the new one gets a copy of its own; under a yes no writer starts beside a piece that reads and is checked, or the reverse."""
    writers = any(map(_writes_here, there))
    if _writes_here(it):
        return st["turns"] and any(o.get("check") and not _writer(o) for o in there) or writers and (
            bool(it.get("resume")) or _must_share(root, st))
    return st["turns"] and writers and bool(it.get("check")) and not _writer(it)


def _still_there(st: dict) -> str:
    ai = [i for i, left in st["busy"].items() if isinstance(left, str)]
    said = [f"the AI of {', '.join(ai)} is still at work in the project folder although its run has ended"] if ai else []
    return "; ".join(said + [
        f"{', '.join(takeover_run.said_left(left))}, started by the AI of {i}, still runs although that run was ended, and may "
        f"still write: `ccx q run` goes on once it has ended (if it does not end, end it yourself)"
        for i, left in st["busy"].items() if not isinstance(left, str)])


def _at_work(p, rec: dict) -> str | None:
    """Who is still at work on this run, in words: its `q run` is gone, the AI it started need not be."""
    try:
        return refuse_if_busy(p, rec, then="ccx q resume")
    except SessionBusy as e:
        return str(e)


def _cut_short(rec: dict | None) -> str | None:
    """Was it, or one of its attempts, ended before the AI had answered? What the AI had begun until then (this time, "~": also
    later) may still write. What one that answered left is meant to stay (a server), and a limit or a missing login holds nobody
    up (takeover_run.note_left)."""
    if not rec:
        return None
    if not rec.get("result") and rec.get("kind") not in PRESSURE_KINDS:
        return "~"
    tries = ledger.attempts_of(rec)
    ended = [n for n, x in enumerate(tries, 1) if x.get("kind") in ("timeout", "error")]
    return str([*tries, {}][ended[-1]].get("started_at") or "~") if ended else None


def _may_go_on(rec: dict | None) -> bool:
    """Is it worth a look whether something of this run still writes: it was cut short, or its agent was not over with it?"""
    return bool(rec and (rec.get("agent_running") or _cut_short(rec)))


def _left_by(rec: dict) -> list[tuple[int, str, str]]:
    if not (until := _cut_short(rec)):
        return []
    return [x for x in still_at_work(rec["run_id"], told=cliparts.left_of(ledger.attempts_of(rec)))[0] if x[2][:19] <= until[:19]]           # to the second


def _note_left(st: dict, it: dict, rec: dict | None, row: dict) -> None:
    if row.get("status") != "done" and _writer(it) and _may_go_on(rec):
        st["left"][it["id"]] = rec


def _left_inside(p, st: dict, root: Path) -> list[str]:
    """The pieces with something at work in the project folder that no `q run` waits for: their AI, where the `q run` that
    started it is gone, or a program of a run that was cut short. st["busy"]: those in a copy of their own too, and what it is."""
    busy = {}
    looked = list(st["left"].items())                      # with --lanes another piece may be noted meanwhile
    for i, rec in looked:
        if at := _at_work(p, rec) or _left_by(rec):
            busy[i] = at
        else:
            st["left"].pop(i, None)
    st["busy"] = busy
    return [i for i, rec in looked if i in busy and not _copy_of(rec, root)]


def _must_share(root: Path, st: dict) -> bool:
    """Asked once a round (st["clean"]): a writer that begins meanwhile must not change the answer half-way."""
    if st["git"] is None:
        st["git"] = _in_git(root)
    if st["git"] and st["clean"] is None:
        st["clean"] = _clean(root)
    return not st["git"] or not st["clean"]


def _place(root: Path, new: list[str], alongside: dict[str, bool], st: dict, waiting: int = 0) -> dict[str, bool]:
    """{writer id: True} for the writers about to start that get their own git worktree. Writers that run at the
    same time (these and `alongside`, {writer still running: in a worktree}) must not trample each other: with more
    than one, each new one gets a worktree, as in `ccx batch`. Outside git there is no worktree, and with uncommitted
    changes a worktree (made from the last commit) would miss them: then they share the folder and take turns (listed in
    st["shared"], but not under a yes to the whole list, st["turns"]): a half-written piece fails the check of the one beside it.
    st["git"] caches whether the project is in git.
    `waiting`: writers that take turns with these only because of the budget (#1571). In one folder the changes of the
    first would stand in the way of the next, and of accepting it, so they count as if they started now. So do the
    finished ones in copies of their own that nobody accepted yet (_to_land)."""
    if not new or len(new) + len(alongside) + waiting < 2:
        return {}
    if _must_share(root, st):
        if st["git"] and not st["turns"] and len(new) + len(alongside) > 1:     # else it is alone in the folder
            st["shared"] += [i for i, tree in alongside.items() if not tree] + new
        return {}
    return {i: True for i in new}


def _to_land(q: dict, new: list[dict], gate: bool = False, takers=lambda it: ()) -> int:
    """How many pieces have work in a copy of their own that is still to be accepted, when one writer is about to start alone:
    `ccx q accept` lands none of them while files that git tracks are changed in the project folder, so its work there could
    keep them all out. Not one that was split (its parts are accepted), was turned down, or whose copy is gone.
    None when another piece can go on only if this one works in the folder (_lets_go_on). `takers`: handon.takers."""
    if len(new) != 1:
        return 0
    n = sum(o["id"] != new[0]["id"] and bool(o.get("worktree")) and not _copy_gone(o) and _still_to_land(q, o) for o in q["items"].values())
    return 0 if n and _lets_go_on(q, new[0]["id"], gate, takers(new[0])) else n


def _lets_go_on(q: dict, i: str, gate: bool = False, takers=()) -> bool:
    """Would the queue get further with the work of piece `i` in the project folder than with it in a copy, where whoever
    waits for it (or for a file they share) waits until it is accepted, but for `takers`, who go on from its branch? Played through with the rules of `ccx q run`, as if
    each piece that can start gets done."""
    def done(it: dict, copy=None) -> dict:
        kept = {k: v for k, v in it.items() if k in ("id", "deps", "parent", "files", "uses")}
        return {**kept, "status": "done", "run": "-", "worktree": copy, "verdict": None}

    def reached(copy: str | None) -> set[str]:
        items = {k: done(o, o.get("worktree")) if o["status"] == "doing" else o for k, o in q["items"].items()}
        items[i], seen, starts = done(q["items"][i], copy), set(), dict(q.get("starts") or {})
        for x in takers if copy else ():
            starts[x] = {"on": [*starts.get(x, {}).get("on", ()), i]}
        while True:
            now = wq.view(wq.with_parents_closed({**q, "items": items, "starts": starts}))
            if not (new := [it for it in wq.ready(now, gate) if it["id"] not in seen]):
                return seen
            items = {**now["items"], **{it["id"]: done(it) for it in new}}
            seen.update(it["id"] for it in new)
    return bool(reached(None) - reached("a copy"))


def _takers(p, cfg: dict, q: dict, it: dict, standing) -> list[str]:
    """Who goes on from the work of `it` before anybody accepts it, if it gets a copy of its own: nobody without a check, or
    without another vendor here to review it."""
    from ..review import reviewers
    from ..review_tests import trigger
    if trigger(cfg.get("review") or {}) == "off" or not (out := handon.takers(cfg, q, it, standing)):
        return []
    there = agents.installed()
    who = [it["to"]] if it.get("to") in agents.NAMES else there
    return out if any(reviewers(cfg, w, there.__contains__, p) for w in who) else []


def _still_to_land(q: dict, it: dict) -> bool:
    if wq.children(q, it["id"]) or it.get("verdict") is False or wq.rejection(q, it["id"]):
        return False
    if it["status"] == "done":
        return wq.awaiting_merge(it) or not it.get("merged") and it.get("verdict") is not True
    return it["status"] in ("unverified", "blocked", "todo", "doing") and not it.get("merged")


def _own_copy(it: dict, tree: dict[str, bool]) -> bool:
    """Does it write in a copy of its own? One that goes on in its conversation stays where that is, whatever _place says."""
    return bool(it.get("worktree") if it.get("resume") else "from_branch" in it or "_start" in it or tree.get(it["id"]))


def _peers(report, going: list[dict]) -> None:
    """A piece that names what it uses, started beside pieces that name nothing: said as unknown on its own receipt."""
    for it in going:
        if it.get("uses"):
            report.peers(it["id"], sum(1 for o in going if o is not it and not o.get("uses")))


def _may_start(p, root: Path, it: dict, report, held: dict, wait: bool = True) -> tuple[bool, str | None]:
    """#1259: (may it start now, its claim key). A piece that names a port, database or file takes it in the hub
    (ccx/resources.py) first; when a piece of another folder or process holds it, this one waits (held[id] = who).
    What cannot be told is said as unknown and does not hold it back; a piece that names nothing is never held."""
    mine, err = resources.item_keys(it, root)
    if err:
        report.unsure(it["id"], err)
    if not mine:
        return True, None
    got = resources.acquire(p, root, it["id"], mine)
    for why in got["unknown"]:
        report.unsure(it["id"], why)
    if got["holders"]:
        held[it["id"]] = got["holders"]
        report.hold(it["id"], got["holders"], other_process=True, will_wait=wait)
        return False, None
    return True, got["key"]


def _note_queue_waits(report, q: dict, root: Path) -> None:
    """Say which todo pieces wait for another piece of this queue because they name the same port or database."""
    for i in q["order"]:
        it = q["items"][i]
        if it["status"] == "todo" and it.get("uses"):
            for j in wq.held_by(q, it):
                s = wq.shared_uses(it, q["items"][j], root)
                if s:
                    report.hold(i, [{"item": j, "project": str(root), "run": None, "resources": s}], other_process=False)


def _marked(a, p, root: Path, standing, gate: bool) -> dict:
    """The queue as it is now, with what can go on from work that nobody accepted yet: also for one named to --retry, which goes by
    the same yes to the list."""
    q, retry = wq.load(root), getattr(a, "retry", None)
    if retry is not None:
        retry, standing = wq.norm_id(retry, q["items"]), nod.standing(q, left_alone(root))
    return handon.mark(p, root, wq.judged(p, q), standing, gate, retry=retry)


def _ready(a, q: dict, gate: bool, root: Path) -> list[dict]:
    """A manual override applies to one item in memory only, still subject to normal gates. So does this: a piece whose copy
    is gone has no conversation to go on with, it begins again."""
    batch = getattr(a, "approved_batch", None)

    def anew(it):
        it = {**it, "resume": False} if it.get("resume") and (_copy_gone(it) or handon.outdated(root, q, it)) else it
        start = (q.get("starts") or {}).get(it["id"])
        return {**it, "_start": start} if start else it
    if getattr(a, "retry", None) is None:
        ready = [anew(it) for it in wq.ready(q, gate) if not batch or batch.allows(it)]
        # without a yes no list goes on by itself: those that met a limit last, or `q run` after `q run` they take every place
        return ready if batch or nod.standing(q) else sorted(ready, key=lambda it: it.get("resume") == "limit" or bool(
            it.get("run") and not it.get("failures") and not it.get("resume")))
    i = wq.norm_id(a.retry, q["items"])
    it = q["items"].get(i)
    if batch and it and not batch.allows(it):
        return []
    _check_retry(q, i, gate, getattr(a, "if_run", None))
    return [{**anew(it), "_retry_reason": (a.reason or "named by the person after a stop").strip()}]


def _queue_stop(a) -> dict | None:
    if getattr(a, "stop_request", None) and a.stop_request.exists():
        return {"stopped": "ccx stop", "run": a.queue_run}
    return None


def _of_command(a) -> dict:
    """What this `ccx q run` says about every piece it starts."""
    said = {"user_force": getattr(a, "_user_force", False) or None, "gate": getattr(a, "gate", False) or None, "max_usd": getattr(a, "max_usd", None),
            "cap_since": getattr(a, "cap_since", None), "cap_line": getattr(a, "cap_line", None), "no_lift": getattr(a, "grant", None) is None and getattr(a, "no_lift", False) or None}
    return {k: v for k, v in said.items() if v is not None}


def _waves(a, root: Path, caller: str, p, cfg, width: int, n: int, done: list,
           shared: list | None = None, report=None, left: dict | None = None) -> dict | None:
    """Warm lanes: ready items for the same agent and mode share at most n sessions, one after another. An item is
    tried once per `q run` (one routing skipped stays todo and would otherwise be picked again and again). Writers
    of one round get worktrees (_place). A run that hit quota/auth: the lanes start nothing new (their next items
    stay todo), then it stops (`stopped: backpressure`)."""
    gate = bool(getattr(a, "gate", False))
    st = {"git": None, "shared": shared if shared is not None else [], "left": left or {}, "busy": {}, "clean": None}
    started: set[str] = set()
    refused: set[str] = set()                   # not started in this round: too dear for what was left of the budget
    hit: dict = {}
    approved = getattr(a, "approved_batch", None)
    standing = approved if isinstance(approved, nod.Nod) else None
    st["turns"], turn = bool(standing), threading.Lock()       # held by the one that writes in the project folder
    report = report or resources.Report("ccx q run")
    holds = _holds(p, approved)
    while True:
        wq.propagate(root, wq.failure_limit(cfg))
        stop = _queue_stop(a) or _over_budget(root, approved)
        if stop:
            return stop
        q = _marked(a, p, root, standing, gate)
        _note_queue_waits(report, q, root)
        batch = [it for it in _ready(a, q, gate, root) if it["id"] not in started and not (standing and standing.closed(it))]
        claims: dict[str, str | None] = {}
        held: dict = {}
        if any(it.get("uses") for it in batch):
            ok = []
            for it in batch:
                go, claims[it["id"]] = _may_start(p, root, it, report, held, not a.once)
                if go:
                    ok.append(it)
            batch = ok
            _peers(report, batch)
        if not batch:
            if held and not a.once:        # only another folder's run holds them: look again until it has ended
                if report.pause():
                    continue
                report.give_up(held)
            return standing and standing.stop() or _too_dear(holds, approved)
        started.update(it["id"] for it in batch)
        refused.clear()
        more: set[str] = set()             # under a yes to the whole list: came to nothing, and is tried again
        if held:
            resources.drop_waiting(p)      # a round runs to its end before anyone is asked again: no place held meanwhile
        st["clean"], inside = None, _left_inside(p, st, root)
        tree = _place(root, [it["id"] for it in batch if _writer(it)], dict.fromkeys(inside, False), st,
                      waiting=_to_land(q, [it for it in batch if _writer(it)], gate, lambda it: _takers(p, cfg, q, it, standing)))

        here = bool(inside) or any(_writes_here(it) and not _own_copy(it, tree) for it in batch)

        def step(it, warm):
            if it["id"] in st["busy"]:
                return not_yet(it)
            if warm and _own_copy(it, tree) and not _copy_of(_run_record(p, warm) or {}, root):
                warm = None                # that session works in the project folder, where this piece is not to write
            if not here or _own_copy(it, tree) or not (_writes_here(it) or standing and it.get("check") and not _writer(it)):
                return in_turn(it, warm)
            with turn:
                return not_yet(it) if _left_inside(p, st, root) else in_turn(it, warm)

        def not_yet(it):
            resources.release(p, claims.get(it["id"]))
            return {"id": it["id"], "skipped": _still_there(st)}, None

        def in_turn(it, warm):
            if not holds.wait(lambda: wq.load(root), it, lambda: bool(hit) or _queue_stop(a)):
                resources.release(p, claims.get(it["id"]))
                refused.add(it["id"])
                return {"id": it["id"], "skipped": "budget reached"}, None
            res = None
            try:
                res, rec = start(it, warm)
                return res, rec
            finally:
                holds.give(it, res)

        def start(it, warm):
            if not hit and (requested := _queue_stop(a) or _over_budget(root, approved)):
                hit.setdefault("stop", requested)
            if hit:
                resources.release(p, claims.get(it["id"]))
                if hit["stop"]["stopped"] == "budget reached":
                    return {"id": it["id"], "skipped": "budget reached"}, None
                if hit["stop"]["stopped"] != "backpressure":
                    return {"id": it["id"], "skipped": hit["stop"].get("ask", "ccx stop")}, None
                return {"id": it["id"], "skipped": "backpressure: a run hit a quota/auth limit or an environment "
                        "problem"}, None
            if standing and standing.closed(it):
                resources.release(p, claims.get(it["id"]))
                return {"id": it["id"], "skipped": "its tool has reached a limit or needs a login"}, None
            got: dict = {"claim": claims.get(it["id"]), "queue_run": getattr(a, "queue_run", None), "batch": approved}
            kw = {"worktree": True} if _own_copy(it, tree) else {}
            kw |= _of_command(a)
            res = _one(it, root, caller, p, cfg, warm=warm, got=got, **kw)
            if got.get("stop"):
                hit.setdefault("stop", got["stop"])
            _note_left(st, it, got.get("rec"), res)
            if limit := _limited(standing, it, got.get("rec")):
                hit.setdefault("stop", limit)
            if got.get("again"):
                more.add(it["id"])
            return {**res, **({} if got.get("warm") else {"warm": False})}, got.get("rec")
        rows = lanes.run_lanes(lanes.split(batch, n, lambda it: (it.get("to"), it.get("mode"), it.get("from_branch"))), step,
                               lanes.limits(cfg), width)
        again = not a.once and len(refused) < len(batch)     # a piece ended meanwhile, or the budget was raised: ask again
        if again:
            started -= refused
        started -= more
        done += [r for r in rows if not again or r["id"] not in refused]
        wq.close_parents(root)
        if hit:
            return hit["stop"]
        if a.once:
            return standing and standing.stop() or _too_dear(holds, approved)


def _refill(a, root: Path, caller: str, p, cfg, width: int, done: list,
            shared: list | None = None, report=None, left: dict | None = None) -> dict | None:
    """At most `width` runs at once; whenever one finishes, the slot goes to the next ready item (submit +
    wait-first-completed, not wave by wave). --once: only the items ready at the start. Ready as the queue says
    (dependencies accepted, --gate, dep_blocked propagated before each fill), and no file shared with a run in
    flight; a writer starting beside other writers gets its own worktree (_place). A run any of whose attempts
    hit quota/auth: nothing new starts, the runs in flight finish, then it stops (`stopped: backpressure`)."""
    gate = bool(getattr(a, "gate", False))
    st = {"git": None, "shared": shared if shared is not None else [], "left": left or {}, "busy": {}, "clean": None}
    started: set[str] = set()           # an item is tried once per `q run` (one routing skipped stays todo)
    later: set[str] = set()             # --once: its pieces that wait for room in the budget
    turns: set[str] = set()             # #1571: writers the budget held back while another one works in its own worktree
    stop: dict | None = None
    first, waits = True, []              # waits: held back by what is at work in the project folder
    approved = getattr(a, "approved_batch", None)
    standing = approved if isinstance(approved, nod.Nod) else None
    st["turns"] = bool(standing)
    report = report or resources.Report("ccx q run")
    holds = _holds(p, approved)
    with ThreadPoolExecutor(max_workers=max(1, width)) as ex:
        live: dict = {}                 # future -> (item, got, in a worktree)
        while True:
            held: dict = {}             # #1259: item id -> the other folders' runs it waits for this round
            short: list[dict] = []      # #1571: the ones with a free slot that wait for room in the budget
            claims: dict[str, str | None] = {}
            if stop is None and (first or later or not a.once):
                wq.propagate(root, wq.failure_limit(cfg))
                stop = _queue_stop(a) or _over_budget(root, approved)
                if stop is None:
                    running = [x[0] for x in live.values()]
                    new: list[dict] = []
                    q = _marked(a, p, root, standing, gate)
                    _note_queue_waits(report, q, root)
                    asked: set[str] = set()
                    ready = _ready(a, q, gate, root)
                    st["clean"], inside, waits, line = None, _left_inside(p, st, root), [], False
                    there = [q["items"][i] for i in inside if i in q["items"]] + [x[0] for x in live.values() if not x[2]]
                    for it in ready:
                        if len(live) + len(new) + (len(later) if a.once and first else 0) >= width:
                            break
                        if it["id"] in started or (a.once and not first and it["id"] not in later) or (
                                standing and standing.closed(it)):
                            continue
                        # held_by sees a run as `doing` only once its thread wrote that: check the runs in flight
                        if any(wq.clash(it, o, root) for o in running + new):
                            continue
                        # line: one that writes waits already. Checks that come after it do not go first, or it never gets a turn
                        if it["id"] in st["left"] or _in_the_way(it, there + new, root, st) or (
                                standing and line and it.get("check") and not _writer(it)):
                            waits.append(it["id"])
                            if st["git"] and not standing and _writes_here(it) and it["id"] not in st["left"]:
                                st["shared"] += [o["id"] for o in [*there, *new, it] if _writes_here(o)]
                            line = line or _writer(it) and it["id"] not in st["left"]
                            if a.once:
                                later.add(it["id"])
                            continue                    # its turn comes when the one that writes there now has ended
                        if not holds.take(q, it):
                            short.append(it)
                            if a.once:
                                later.add(it["id"])
                            continue
                        later.discard(it["id"])
                        asked.add(it["id"])
                        go, claims[it["id"]] = _may_start(p, root, it, report, held, not a.once)
                        if go:
                            new.append(it)
                        else:
                            holds.give(it)
                    for it in ready:                # not asked about this time: no place in the line meanwhile
                        if it.get("uses") and it["id"] not in asked and it["id"] not in started:
                            resources.withdraw(p, root, it["id"])
                    _peers(report, running + new)
                    tree = _place(root, [it["id"] for it in new if _writer(it)],
                                  {x[0]["id"]: x[2] for x in live.values() if _writer(x[0])} | dict.fromkeys(inside, False), st,
                                  waiting=sum(map(_writer, short)) + any(it["id"] in turns for it in new)
                                  + _to_land(q, [it for it in new if _writer(it)], gate, lambda it: _takers(p, cfg, q, it, standing)))
                    if tree or any(x[2] for x in live.values()):
                        turns.update(it["id"] for it in short if _writer(it))
                    for it in new:
                        started.add(it["id"])
                        got: dict = {"claim": claims.get(it["id"]), "queue_run": getattr(a, "queue_run", None),
                                     "batch": approved}
                        wt = _own_copy(it, tree)
                        kw = ({"worktree": True} if wt else {}) | _of_command(a)
                        live[ex.submit(copy_context().run, _one, it, root, caller, p, cfg, None, got, **kw)] = (it, got, wt)
            first = False
            if not live:
                if held and stop is None and not a.once:   # only another folder's run holds them: look again later
                    if report.pause():
                        continue
                    report.give_up(held)
                done += [{"id": i, "skipped": why} for i in waits if st["left"] and (why := _still_there(st))]
                return stop or standing and standing.stop() or (_too_dear(holds, approved) if short else None)
            # a piece held by another folder, or by a budget the person may raise, is asked about again every POLL
            # seconds, not only when one of ours ends
            t0 = time.monotonic()
            look = stop is None and (short or held and not a.once)
            fin, _ = wait(list(live), timeout=resources.POLL if look else None,
                          return_when=FIRST_COMPLETED)
            if held and not fin and not a.once and not report.tick(time.monotonic() - t0):
                report.give_up(held)                  # the line is given up: no one is asked for these again
                started.update(held)
                resources.drop_waiting(p)
            for fu in fin:
                it, got, _ = live.pop(fu)
                holds.give(it, None if fu.exception() else fu.result())
                done.append(fu.result())
                stop = stop or got.get("stop")
                if got.get("again"):
                    started.discard(it["id"])
                _note_left(st, it, got.get("rec"), done[-1])
                limit = _limited(standing, it, got.get("rec"))
                stop = stop or limit
            wq.close_parents(root)


LAST = "last-run.json"                  # how the last one ended (read by `ccx q ls`, for a --bg run's lead)


def _claim(root: Path, run_id: str | None = None) -> dict | None:
    """Take the queue's runner lock; the holder's info if another live `q run` has it (two runners would hand
    the same ready item out twice, and `q resume` would re-dispatch items the other one is running)."""
    wq.qdir(root).mkdir(parents=True, exist_ok=True)
    f = wq.qdir(root) / RUNNER
    for _ in range(2):
        try:
            fd = os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            held = runner(root)
            if held:
                return held
            try:
                f.unlink()              # left by a `q run` that was killed
            except FileNotFoundError:
                pass
            except PermissionError as e:
                return {"pid": None, "unknown": f"{f} is left over and cannot be removed ({e.strerror or e})"}
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"pid": os.getpid(), "pid_start": proc_start(os.getpid()), "started": time.time(), "run_id": run_id}, fh)
        return None
    return runner(root) or {"pid": None}


def _release(root: Path) -> None:
    f = wq.qdir(root) / RUNNER
    for _ in range(round(LOCK_WAIT_S / 0.05)):
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("pid") == os.getpid():
                f.unlink()
            return
        except PermissionError:           # held open for a moment: left behind, it would name a process that goes on
            time.sleep(0.05)
        except (OSError, ValueError):
            return


def _tell_lead(a, root: Path, out: dict | None, crash: BaseException | None = None) -> None:
    """The end of a `--bg` batch, as one line to the lead that started it (ccx/wake.py). Never fails the batch."""
    from .. import wake
    try:
        p, lead = paths(), _caller(a.caller)
        wake.queue_ended(p, load_config(p), out, lead, getattr(a, "lead_session", None) or lead_session_id(lead), os.getcwd(), crash=crash,
                         record=wq.qdir(root) / "last-wake.json")
    except Exception:  # noqa: BLE001 — the notice never changes the batch's own outcome
        pass


def _background(a, root: Path) -> int:
    """`ccx q run --bg`: the same command detached (hidden console on Windows), its output in the queue folder.
    detach() drops --bg from the child's arguments, so the child runs in the foreground of its hidden console."""
    from .. import wake
    from .common import detach
    held = runner(root)
    if held:
        _out(_busy(held))
        return 2
    log = wq.qdir(root) / f"run-bg-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
    args = a._queue_line
    detach(args, log, {BG: personcheck.hand_on(paths(), args)})
    _out({"state": "started", "log": str(log),
          "next": ("when the batch ends, ccx sends you one line saying what is done and what waits for you; until then "
                   if wake.hears(_caller(a.caller)) else "") + "ccx q ls: an item being run shows its run id as `live`; `ccx show <live ids> --any --wait` hands "
                  "back each one as it finishes; `runner` is set while the batch runs, `last_run` says how it ended"})
    return 0


def _busy(held: dict) -> dict:
    if held.get("unknown"):
        return {"stopped": "already running", "unknown": held["unknown"],
                "ask": "whether another `ccx q run` is working on this queue is not known, so nothing was started: "
                       "close the program that has that file open, then try again; if you know that none is working, "
                       "you can delete that file"}
    return {"stopped": "already running", "pid": held.get("pid"),
            "ask": "another `ccx q run` is working on this queue: follow it with `ccx q ls`, or stop that process "
                   "first"}


def _finish(root: Path, done: list, stop: dict | None, gate: bool = False,
            shared: list | None = None, report=None, batch=None) -> tuple[dict, int]:
    """The summary `q run` prints and its exit code. A stop adds its fields (exit 2) unless it is backpressure and
    nothing is left open: then every item is closed and the summary only notes the limit (exit 0). New keys
    (dep_blocked, waiting, unmerged, unfinished, shared_folder, restored, backpressure) only when there is something
    to say. `unfinished` (#1070) lists failed or blocked pieces that left changes on a worktree branch; `unmerged`
    stays the done ones."""
    wq.close_parents(root)              # also the ones a failed part closes (#1629): a `--retry` of one has run by now
    wq.propagate(root)
    q = handon.mark(paths(), root, wq.judged(paths(), wq.load(root)), batch if isinstance(batch, nod.Nod) else None)
    out = {"results": done, "open": [i for i in q["order"] if q["items"][i]["status"] not in wq.TERMINAL],
           "spent_usd": wq.spent(q), **wq.spent_unknown(q), "tree": wq.tree(q)}
    questions = decisions.held(q)
    if questions:
        out["held"] = {i: decisions.shown(x) for i, x in questions.items()}
    if no_use := nod.given_up(q):
        out["given_up"] = no_use         # {piece: how often it was tried, and why the last try came to nothing}
    if waits := wq.to_confirm(root):
        out["to_confirm"] = {"items": [w["id"] for w in waits], "next": "ccx q confirm"}
    pending = [i for i in q["order"] if q["items"][i]["status"] == "unverified"]
    if pending:
        out["unverified"] = pending
    stuck = [i for i in q["order"] if q["items"][i]["status"] == "dep_blocked"]
    if stuck:
        # {piece: the pieces that did not finish behind it}: settle those (fix, then `ccx q done <id> --ok 1`)
        out["dep_blocked"] = {i: q["items"][i].get("blocked_by") or [] for i in stuck}
        causes = {d for deps in out["dep_blocked"].values() for d in deps}
        retry = sorted(d for d in causes if q["items"][d]["status"] == "todo")
        steps = []
        if retry:
            steps.append(f"the next q run retries {', '.join(retry)} automatically; their dependents wait for success")
        causes -= {d for d in causes if wq.is_stopped(q["items"][d])}      # `next` says how those go on
        if causes.difference(retry):
            steps.append(f"resolve {', '.join(sorted(causes.difference(retry)))} manually, then "
                         "`ccx q done <id> --ok 1` and `ccx q run` again")
        if steps:
            out["settle"] = "; ".join(steps)
    no = {i: why for i in q["order"] if (why := wq.rejection(q, i, notice=True))}
    if no:
        out["rejected"] = no             # #1224: judged wrong; nothing built on them starts
    waits = wq.waiting(q, gate)
    if waits:
        out["waiting"] = waits
        part = list(dict.fromkeys(x for w in waits for x in w.get("partial", [])))
        steps = []
        repairs = {x: wq.look_again(o) if o.get("newer_run") else wq.repair_next(o) for w in waits for x in w["on"]
                   if x not in no and ((o := q["items"][x]).get("newer_run") or wq.repair_to_judge(o))}
        steps += [f"{x}: {say}" for x, say in repairs.items()]
        failed = list(dict.fromkeys(x for w in waits for x in w["on"] if q["items"][x]["status"] == "failed"))
        if failed:                                     # judged wrong after what waits here was built on it
            steps.append(f"resolve {', '.join(failed)} manually, then `ccx q done <id> --ok 1`; or, if the piece built on it "
                         "is right without it, merge that one by hand if its work is still in a worktree, then say "
                         "`ccx q done <that piece> --ok 1` again (landing what comes after "
                         f"it still asks for {', '.join(failed)})")
        if any(x not in w.get("partial", []) and x not in no and x not in pending and x not in repairs and x not in failed
               for w in waits for x in w["on"]):
            steps.append("they wait for your verdict on what they depend on: a piece on a worktree branch lands with "
                         "`ccx q accept <id>` (merge + joint check), one in the project folder with "
                         "`ccx q done <id> --ok 1`")
        if part:                                       # #1079: a piece that shares a file with a partial one
            first = q["items"][part[0]]
            more = f" (also not finished: {','.join(part[1:])})" if part[1:] else ""
            steps.append(f"{part[0]} holds the pieces that share a file with it{more}; {_go_on(first)}")
        steps += [f"{x}: {no[x]}" for x in dict.fromkeys(x for w in waits for x in w.get("rejected", []))]
        out["next"] = "; ".join([*steps, "then `ccx q run` again"])
    waited_on = {x for w in waits for x in w["on"]}
    missed = [i for i in q["order"] if wq.not_tested(paths(), q["items"][i])]
    loose = [u for u in wq.unmerged(q) if u["id"] not in waited_on]
    if loose:
        out["unmerged"] = loose          # nothing waits on them, but their work is only on these branches
        landable = [u["id"] for u in loose if u["id"] not in no and u["id"] not in missed and not wq.rejected_behind(q, u["id"])]
        if landable:
            out.setdefault("next", "land the branches with `ccx q accept " + " ".join(landable) + "`")
    unfin = [u for u in _unfinished(root, q) if u["id"] not in waited_on or u.get("previous")]
    if unfin:                            # #1070: not done, so not for `q accept`; their work is only on these branches
        out["unfinished"] = [{k: v for k, v in u.items() if v} for u in unfin]
        hints = [_unfinished_next(u) for u in unfin if u.get("previous")]
        if len(hints) < len(unfin):
            hints.insert(0, "inspect unfinished branches before continuing")
        if any(u["status"] == "todo" for u in unfin):
            hints.append("the next q run retries todo pieces; before taking one over manually, "
                         "park it with `ccx q done <id> --ok 0`")
        more = "; ".join(hints)
        out["next"] = f"{out['next']}; {more}" if out.get("next") else more
    if shared_here := [i for i in dict.fromkeys(shared or ()) if not any(q["items"].get(i, {}).get(k) for k in ("from_branch", "built_on"))]:
        out["shared_folder"] = {"ids": shared_here, "why": TURNS_WHY}
    clash = report.out(lambda i: q["items"].get(i, {}).get("status") != "todo") if report else {}
    if clash:                            # #1259: only when a port, database or file was shared or could not be told
        out["resource_clash"] = clash
    back = {r["id"]: r["restored"] for r in done if r.get("restored")}
    if back:
        # resumed = same session; fresh = started again; decide = needs you; finished = it had finished already
        out["restored"] = back
    kept = [r["id"] for r in done if r.get("not_recorded") and q["items"].get(r["id"], {}).get("status") == "doing"]
    actions = [f"{', '.join(kept)}: how it ended was not written to the queue; {LEFT_DOING}"] if kept else []
    actions += [f"{i}: {_go_on(q['items'][i])}" for i in q["order"] if wq.is_stopped(q["items"][i])]
    if waits := [r["id"] for r in done if r.get("for_the_person")]:
        actions.append(f"{', '.join(waits)}: a person has to look first: show them for_the_person of that result, as it is")
    actions += [f"answer: ccx q decide {question['id']} --answer <text>" for question in questions.values()]
    if batch:
        need = {r["id"] for r in done if r.get("skipped") == "needs approval"}
        attempted = {r["id"] for r in done}
        if batch.retry is None:
            need.update(it["id"] for it in wq.ready(q, gate)
                        if it["id"] not in attempted and not batch.allows(it))
            if isinstance(batch, nod.Nod):                   # left behind by a run that was cut off: it does not go on either
                need.update(i for i, it in q["items"].items()
                            if it["status"] == "doing" and i not in attempted and not batch.allows(it))
        else:
            i = wq.norm_id(batch.retry, q["items"])
            if i not in attempted and i in q["items"] and i not in questions and not batch.allows(q["items"][i]):
                need.add(i)
        if need:
            out["needs_approval"] = [i for i in q["order"] if i in need]
            actions.append(batch.ask([q["items"][i] for i in out["needs_approval"]]) if isinstance(batch, nod.Nod) else
                           batch.ask_more.format(ids=", ".join(out["needs_approval"])))
    again = False
    if pending:
        again = not out.get("waiting") and any(
            it["status"] == "todo" and _unverified_behind(q, it) for it in q["items"].values())
        records = {i: _run_record(paths(), q["items"][i]["run"]) for i in pending if q["items"][i].get("run")}
        actions.append("review the unverified work, then `ccx q accept " + " ".join(pending) + "`")
        # ccx's own words only: the notice at the end of a `--bg` batch carries this line, and a program's name is the
        # sub-agent's
        uncounted = [i for i, rec in records.items() if check_not_counted(rec)]
        if silent := [i for i in uncounted if not_seen_to_run(records[i]["check"])]:
            actions.append(f"the check of {', '.join(silent)} ended well but does not show that its tests passed, so it is not counted: "
                           "look at the work before you accept it")
        if odd := [i for i in uncounted if i not in silent]:
            actions.append(f"the check of {', '.join(odd)} passed but is not counted: it may have run a program from the "
                           "task directory that is new or changed since the run began, or nobody can tell since when; "
                           "`ccx q ls` names it, read it first")
    if missed:
        out["not_tested"] = missed
        actions.append(f"{', '.join(missed)}: done, but not verified: " +
                       "; ".join(dict.fromkeys(wq.why_not_tested(paths(), q["items"][i]) for i in missed)) +
                       ", so the check says nothing about it. Look at the change, then " +
                       ", ".join(" then ".join(f"`{x}`" for x in wq.how_to_take(q["items"][i])) for i in missed))
    if gone := [r["id"] for r in out["results"] if r.get("refused") == BRANCH]:
        actions.append(f"{', '.join(gone)}: no start without its branch (see `skipped`): put that branch back, or add the piece again with another one and "
                       "close this one (`ccx q done ID --ok 0`)")
    if out.get("next"):
        actions.append(out["next"])
    if again:                            # what waits on a part of a split piece is not in `waiting`
        actions.append("then `ccx q run` again")
    if actions:
        out["next"] = "; ".join(actions)
    if stop and stop.get("stopped") == "backpressure" and not out["open"]:
        out["backpressure"] = {"kind": stop["kind"], "run": stop.get("run")}
        stop = None
    if stop:
        return {**stop, **out}, 2       # out's spent_usd: counted after the runs in flight finished
    return out, 0


def _run(a, root: Path) -> int:
    if getattr(a, "q_cmd", None) == "resume" or getattr(a, "nod", None):
        holds.free(root, "git")             # #1656: before a piece is touched: its finished work is committed with git
    if getattr(a, "bg", False):
        if getattr(a, "retry", None) is not None:
            p = paths()
            q = wq.view(_marked(a, p, root, None, a.gate), wq.failure_limit(load_config(p)))
            _ready(a, q, a.gate, root)  # fail in the foreground; the child checks again under the runner lock
        code = _background(a, root)
        a.ended = True                          # the detached child says how the list stands
        return code
    bg = os.environ.pop(BG, None)           # taken away: what this batch starts is not the detached child itself
    a.queue_run = "q-" + uuid.uuid4().hex
    by_news = (getattr(a, "came", None) or {}).get("why") == "news"
    if by_news:                             # before the look: one at work that does a single piece finds it at its end (`afterwards`)
        listwake.news_file(paths(), root).touch()
    held = _claim(root, a.queue_run)
    if held:
        a.ended = a.busy = True             # the one at work says it
        _out(_busy(held))
        if bg and not by_news:              # two answers close together: the first one's is at work
            _tell_lead(a, root, _busy(held))
        return 2
    if by_news:
        listwake.news_file(paths(), root).unlink(missing_ok=True)      # taken up: whatever happens from here on starts no other one
    crash: BaseException | None = None
    watch = getattr(a, "watch", None)
    try:
        with queue_runner(paths(), a.queue_run, root) as a.stop_request:
            if watch:                           # whoever stops the list from here on finds this runner
                watch.begin()
            nod.note_stop(root, a.stop_request)
            if getattr(a, "admission", None):
                a.approved_batch = a.admission.batch(root)
            elif getattr(a, "nod", None):
                a.approved_batch = a.nod
            if getattr(a, "retry", None) is None and not dispatch_mark(paths()).exists():       # one piece by name is not the list
                nod.given_out(root)
            out, code = _locked_run(a, root)
            if a.stop_request.exists():                 # the last piece can end without anybody looking for it
                nod.stopped(root)
            if getattr(a, "nod", None):
                out["list"] = nod.ends(paths(), root, load_config(paths()), a.nod, a.before, out, once=a.once)
                out |= alone({"went_on": a.came})
                if on := a.watch.end(out["list"]):
                    out["go_on"] = on
                a.ended = True
    except grants.Refused as exc:
        out, code = _grant_refusal(paths(), a, exc), 0
    except BaseException as e:
        crash = e
        raise
    finally:
        if watch:
            watch.over()
        _release(root)
        if bg and crash is not None:        # after the release: the lead may start the next batch at once
            _tell_lead(a, root, None, crash)
    if out.get("grant"):
        return _refused_batch(a, root, out, bg)
    try:
        atomic_json(
            wq.qdir(root) / LAST,
            {"ended": time.time(), "code": code, "stopped": out.get("stopped"), "kind": out.get("kind"),
             "open": out.get("open"), "ask": out.get("ask"),
             **{k: out[k] for k in ("held", "unverified", "list", "went_on") if out.get(k)}})
    except OSError:
        pass
    answer_out(out)
    if bg:
        _tell_lead(a, root, out)
    return code


def _look_after_all(a, p, root: Path, it: dict, last: dict, cfg: dict) -> None:
    """The check of a piece whose AI had ended when ccx was gone, run now: whether it is to be tried again hangs on that."""
    check = plan_check.for_item(it, cfg, p, root)[0]
    if check and nod.not_looked_at(last) and not (last.get("check") or {}).get("passed") and Path(str(last.get("cwd") or "?")).is_dir():
        nod.looked_at(last, testcmd.refused(last, check, Path(last["cwd"])) or run_check(check, Path(last["cwd"]), log_dir=p.runs / last["run_id"], log_name="check.after",
                                      stop_file=getattr(a, "stop_request", None)))


def _what_was_missing(a, p, root: Path, it: dict, runs: list[dict], cfg: dict) -> bool:
    """A piece whose AI had ended when ccx was gone: only what was left is done now, its check and its review, and no AI writes it
    again. True when its run ended by that, or its review is over now (with `[review] late` it may wait, as any)."""
    from .. import delegate, endkept, latereview, oslock, owed, piececost, repofiles
    last = runs[-1]
    try:
        if not _stopped(p, last) and (kept := endkept.of(p.runs / last["run_id"], last)):
            if not kept.get("checked"):
                seen = repofiles.before(Path(last["cwd"]))
                _look_after_all(a, p, root, it, last, cfg)
                repofiles.hold_changed(seen, Path(last["cwd"]), last)
                kept["record"].update({k: v for k, v in last.items() if k.startswith("repo_settings")})
            last = delegate.finish_cut_off(p, cfg, last, kept) or {}
        elif last.get("cut_off_after") and owed.waits(p, last):
            delegate.count_reviews(p, last["run_id"])
        if not last.get("cut_off_after"):
            return False
        rid, stop, said, until = last["run_id"], getattr(a, "stop_request", None), False, None
        # somebody else may be at it, and then at the fix of what it found
        while (waits := owed.waits(p, ledger.load_run(p, rid))) or owed.being_made(p, rid):
            theirs = owed.being_made(p, rid)
            if stop and stop.exists():
                if waits and theirs:                       # asked to begin nothing further; a review it is in the middle of is its own
                    owed.ask_to_stop(p, rid)
                    if time.monotonic() > (until := until or time.monotonic() + 10):
                        break
                    time.sleep(0.2)
                    continue
                latereview.leave(p, rid, "`ccx stop` was asked for", stopped=True)
                break
            if waits and not theirs and dispatch_mark(p).exists():
                break                                      # `ccx stop --all`: it stays owed, `ccx owed --run` makes it once the list goes on
            if waits and not theirs and (gone := piececost.why_no_more(ledger.load_run(p, rid), lost=False)):
                if (ended := gone == piececost.LIST_STOPPED) or not owed.on(cfg):
                    latereview.leave(p, rid, gone, stopped=ended)
                break
            try:
                out = latereview.pay_all(p, cfg, only=rid, queue_run=getattr(a, "queue_run", None))
            except oslock.Busy:                        # one at a time for all projects: this one's turn comes, or it was among those
                if not said:
                    print(f"ccx: {it['id']}: its review waits until the one another ccx is at is over", file=sys.stderr)
                said = True
                time.sleep(1)
                continue
            if any(r.get("held") for r in out) and not (stop and stop.exists()):
                break                                      # the same, and it came just now
            if (stopped := any(r.get("stopped") for r in out) or bool(stop and stop.exists())) or not owed.on(cfg):
                latereview.leave(p, rid, stopped=stopped)
            break
    except Exception as e:  # noqa: BLE001 — the piece goes on as far as it was written down
        print(f"ccx: {it['id']}: what was left to do of its run {last.get('run_id')} could not be done: {type(e).__name__}: {e}", file=sys.stderr)
    return True


def _keep_typed(a, root: Path, cfg: dict, batch) -> None:
    """`--max-usd` without --retry: one cap for all the parts of each split piece (queue.typed_for_list), where it may be raised."""
    typed, since, no_lift = getattr(a, "max_usd", None), getattr(a, "cap_since", None), "no_lift" in _of_command(a)
    if typed is not None and getattr(a, "retry", None) is None:
        latest, line = None, getattr(a, "cap_line", None) or getattr(a, "queue_run", None) or "?"

        def raises(it):
            return not no_lift and (not isinstance(batch, nod.Nod) or batch.raises(it))

        def lowers(q, it, of=None):             # below what counted before that line, or any
            nonlocal latest
            if latest is None:                  # typed_for_list holds both locks across all the split pieces
                latest, _ = _cap_config()
            was, piece = wq.before_typed(q, it, of)
            return not onlyperson.lifts(was, [piece], typed, latest, since)

        wq.typed_for_list(root, jobcost.usd(typed) or 0, since, lambda q, parts: all(raises(it) or lowers(q, it, line) for it in parts),
                          lambda q, parts: line if not all(map(raises, parts)) and all(lowers(q, it) for it in parts) else None)


def _interrupted_origin(it: dict, last: dict, progress: dict) -> dict:
    """A manual retry inherits limits from the fix itself, even if that run never acquired a session."""
    if progress.get("tries_incomplete") is True or (_broken_fix_link(last) and not last.get("session_id")):
        return {"run": last.get("run_id") or it.get("run"), "resume": False}
    session = last["run_id"] if last.get("session_id") else it.get("run")
    return {"run": session, "resume": progress.get("resume", bool(session))}


def _locked_run(a, root: Path) -> tuple[dict, int]:
    p = paths()
    cfg = load_config(p)
    caller = _caller(a.caller)
    from ..snapshots import sweep
    sweep(p)                # runs whose ccx was killed (with the whole `q run`): interrupted, their spend in the ledger
    done: list[dict] = []
    batch = getattr(a, "approved_batch", None)
    if a.q_cmd == "resume" or getattr(a, "nod", None):
        # in progress when the machine stopped: continue the same session where there is one, else start again
        q = wq.load(root)
        for it in q["items"].values():
            if it["status"] == "doing" and (not batch or batch.can_recover(it)):
                unread: list[str] = []
                runs = item_runs(p, root, it, unread)
                # it may have finished, itself or in a review fix round: starting it again could redo it
                lost = [r for r in unread if r == it.get("live")] or (
                    unread if runs and runs[-1].get("kind") == "review_issues" else [])
                if lost:
                    done.append({"id": it["id"], "skipped": f"the record of run {', '.join(lost)} cannot be read now, so "
                                 "how this piece ended is not known: try `ccx q resume` again. If the record stays "
                                 f"unreadable: `ccx q done {it['id']} --ok 1` only once you see this piece's work in the "
                                 "project folder itself (it may still be in another folder of `git worktree list`, not "
                                 "committed; the queue cannot check that), else `--ok 0`"})
                    continue
                if runs and _what_was_missing(a, p, root, it, runs, cfg):
                    runs = item_runs(p, root, it)
                spent = _runs_cost(runs)                     # never reached the item: run() didn't return
                cost = round(float(it.get("cost_usd") or 0) + spent, 6)
                unk = {"cost_unknown": True} if any(_cost_unknown(p, r) for r in runs) else {}
                last = runs[-1] if runs else {}
                stopped = _stopped(p, last or {"run_id": it.get("live")})
                copy = _copy_of(last, root)                # nobody had written it down yet
                if why := place_away(copy.get("worktree")):         # what it did cannot be looked at now: it stays as it is
                    done.append({"id": it["id"], "status": "doing", "run": last["run_id"], "skipped": why})
                    continue
                if not _copy_gone(copy) and (last.get("ok") and last.get("kind") in (None, "ok", "ok_self_checked") and last.get("state") == "finished"
                        and (last.get("result") or {}).get("status") in ("done", PARTIAL)
                        or last and stopped or last.get("state") == "finished" and (
                            to_be_seen(last) or getattr(a, "nod", None) and not wq.parse_split(last.get("result")))):
                    # it finished; only writing it back to the queue was cut off. In a worktree: commit it there
                    # and keep its branch, so what waits on it still waits for the lead's merge (as in _one)
                    where = _tree_fields(last, root)
                    status, why = _settle(whole := wholejob.Earlier(p)(last), stopped)
                    if status == "unverified" and nod.each_other(q, it, whole):              # reviewed while nobody had written it down
                        status = "done"
                    fixed = _fixed(p, last)
                    fields = {"resume": _same_session(why, last), **({"why": why} if why else {}),
                              **nod.after(getattr(a, "nod", None), it, last, status, why, cfg,
                                          pressure=_held_up(last), fixed=fixed)}
                    fields.setdefault("summary", str((last.get("result") or {}).get("summary") or last.get("error") or "")[:300])
                    incomplete = _settle_tries(it, last, fields)
                    sha = _commit(last, {**fields, **where})
                    if not _write_back(p, root, it["id"], it.get("live"), recovery=batch, **fields, run=last["run_id"],
                                       agent=last.get("to"), cost_usd=cost, live=None,
                                       **(_capped(last) if why == wq.STOPPED else {}), **where, **unk):
                        continue
                    row = {"id": it["id"], "status": status, "run": last["run_id"], **incomplete,
                           "restored": "decide" if fields.get("why") or incomplete or to_be_seen(last) else "finished", **unk, "assessment": assess(whole),
                           **_retry_hint(it["id"], fields, cfg, rec=last), **_look_first({**it, **where}, last), **_still_open(whole)}
                    remotemain.note(row, last)
                    if "questions" in fields:
                        row["asks"] = decisions.describe(fields["questions"][-1])
                    if fields.get("why"):
                        row.update(why=fields["why"], next=_go_on({**it, **fields, "run": last["run_id"], "cost_usd": cost, **(_capped(last) if why == wq.STOPPED else {}), **where}),
                                   **(_stop_words(last) if why == wq.STOPPED else {}))
                    if where["worktree"]:
                        row.update(worktree=where["worktree"], branch=where["branch"], **({"commit": sha} if sha else {}),
                                   **lanes.commit_said(last))
                    done.append(row)
                    continue
                if last and not stopped and (busy := _at_work(p, last)):      # only its `q run` is gone: it stays as it is
                    if copy:                # what `ccx q done` then says is not in the project yet
                        _write_back(p, root, it["id"], it.get("live"), recovery=batch, run=last["run_id"], **copy)
                    done.append({"id": it["id"], "status": "doing", "run": last["run_id"], "skipped": busy})
                    continue
                progress = dict(status="todo", cost_usd=cost, live=None, **copy, **unk)
                fixed = _fixed(p, last)
                if stopped:                              # before its run had written anything
                    progress.update(status="blocked", why=wq.STOPPED, **_capped(last))
                else:
                    _look_after_all(a, p, root, it, last, cfg)
                    progress |= nod.cut(getattr(a, "nod", None), it, last, cfg, fixed)
                _settle_tries(it, last, progress)
                progress.update(_interrupted_origin(it, last, progress))
                if _write_back(p, root, it["id"], it.get("live"), recovery=batch, **progress):
                    if batch:
                        batch.recovered(it, progress)
                    if progress["status"] == "failed" or progress.get("why") == PARTIAL:
                        row = {"id": it["id"], "status": progress["status"], "run": progress["run"],
                               "summary": progress["summary"], **_retry_hint(it["id"], progress, cfg, rec=last)}
                        if progress.get("why") == PARTIAL:
                            row.update(why=PARTIAL, restored="decide", assessment=assess(last))
                        done.append(row)
    q = wq.load(root)
    left = {it["id"]: rec for it in q["items"].values() if it["status"] != "done" and _writer(it)       # see _left_inside
            and (rec := _run_record(p, it.get("live") or it.get("run")))
            and (it["status"] == "doing" or _may_go_on(rec))}
    if getattr(a, "retry", None) is not None:
        named = wq.norm_id(a.retry, q["items"])
        if not takeover_run.itself_since(left.get(named) or {}, doubts=False):        # that agent is surely at work: not beside it
            left.pop(named, None)                                       # the person said so
    width = int(a.max or cfg["defaults"].get("max_parallel", 3))
    if getattr(a, "retry", None) is not None:
        a.once = True
    gate = bool(getattr(a, "gate", False))
    shared: list[str] = []            # writers that shared the folder (uncommitted changes): see _place
    n = lanes.width(getattr(a, "lanes", None), cfg)
    report = resources.Report("ccx q run")         # #1259: who waited for whom over a port, database or file
    try:
        # A verdict, or the loop above, can have finished the last part of a split piece without closing it (#1629):
        # with nothing else ready, no round below would, and what waits on the whole piece would never start. One with
        # a failed part is left to _finish: `--retry` may be about to run that part again.
        wq.close_parents(root, failed=False)
        _keep_typed(a, root, cfg, batch)
        if n:
            stop = _waves(a, root, caller, p, cfg, width, n, done, shared, report, left)
        else:
            stop = _refill(a, root, caller, p, cfg, width, done, shared, report, left)
        return _finish(root, done, stop, gate, shared, report, batch)
    except OUT_OF_REACH as e:                      # the rows of this run are lost with it: say how its pieces go on
        raise type(e)(f"stopped, the queue or another file it needs is out of reach. If a piece is left as `doing`: {LEFT_DOING}. {e}") from e
    finally:
        resources.drop_waiting(p)                  # the places held in the line end with this run


def register(sub) -> None:
    from .delegation import GRANT_HELP
    qp = sub.add_parser("q", help="the project's durable work queue: add pieces, see them, run every ready one")
    qs = qp.add_subparsers(dest="q_cmd", required=True)
    ad = qs.add_parser("add", help="add a piece (or --plan plan.json with ids and deps)",
                       epilog="See also `ccx batch`: runs a plan file right away with no queue; it ignores `deps`, but "
                       "reads per-task cwd, tier, model, effort and review, which the queue does not keep (--plan warns when "
                       "a task names one: the queue routes each piece itself and leaves `review` at its default (auto)).")
    ad.add_argument("title", nargs="?", default="")
    ad.add_argument("--brief")
    ad.add_argument("--dep", action="append", help="id it waits for (repeat)")
    ad.add_argument("--parent")
    ad.add_argument("--check", metavar="CMD")
    ad.add_argument("--minutes", type=float)
    ad.add_argument("--mode", choices=["read", "write"])
    ad.add_argument("--from-branch", metavar="NAME", help="experimental: isolate a write piece in a worktree starting from a local "
                    "or existing remote-tracking branch, without fetching. Fix the branch ref now and its commit at "
                    "dispatch (plan field: from_branch)")
    ad.add_argument("--kind", choices=["code", "read", "research", "write"])
    ad.add_argument("--to")
    ad.add_argument("--budget", type=float, help="this item's budget (API-equivalent USD); split parts share it")
    ad.add_argument("--request-id", metavar="KEY", help="your own name for this request: asked again with the same "
                    "content, the piece (or plan) already queued is returned and nothing is added twice")
    ad.add_argument("--again", action="store_true", help="add it although a piece that asks for the same, word for word, is "
                    "still to be done (without this, that one is returned and nothing is added; in a plan: \"again\": true)")
    ad.add_argument("--plan", help="plan JSON: {\"tasks\": [{id, title?, brief, deps?, check?, minutes?, mode?, kind?, "
                    "to?, files?, from_branch?}]} or task-split's {\"pieces\": [{id, title, depends_on?, files?}]}; a dependency may "
                    "name a later piece; an unknown id is an error")
    hold = qs.add_parser("hold", help="wait for an answer before dispatching a piece")
    hold.add_argument("id", help="piece id (q1 or 1)")
    hold.add_argument("--question", required=True, help="one line for the person to answer")
    hold.add_argument("--options", help="allowed answers, separated by commas")
    decide = qs.add_parser("decide", help="answer a queue question (the first answer is kept)")
    decide.add_argument("id", help="question id from q hold or q ls")
    decide.add_argument("--answer", required=True, help="one line to include in the brief")
    nd = qs.add_parser("nod", help="experimental: the person's yes to every open piece at once: `ccx q run` then goes on "
                       "with them until each is done or cannot be, also after a restart")
    nd.add_argument("--off", action="store_true", help="take that yes back: `ccx q run` then starts whatever is ready, as before there was one")
    for name, hlp in (("ls", "one line per piece (--long: items as JSON)"), ("tree", "items as a tree")):
        ls = qs.add_parser(name, help=hlp)
        if name == "ls":
            ls.add_argument("--gate", action="store_true", help="list as ready what `q run --gate` would start")
            ls.add_argument("--long", action="store_true", help="every field of every item as JSON (the default is "
                            "one line per piece: id, state, agent, seconds, $)")
    cf = qs.add_parser("confirm", help="take over what the project's queue file holds that ccx did not write: it lists "
                       "it, with the command that does it")
    cf.add_argument("ids", nargs="*", help="piece ids (q1 or 1), `budget`, `deleted` or `moved`")
    cf.add_argument("--all", action="store_true", help="everything that is listed")
    cf.add_argument("--ok", type=int, choices=[0, 1], default=1, help="1 = it counts from now on, 0 = set it aside")
    cf.add_argument("--code", help="the code the list gave: only exactly those lines are taken over")
    bu = qs.add_parser("budget", help="stop `q run` when the queue has spent this much (API-equivalent USD)")
    bu.add_argument("usd", type=float)
    bu.add_argument("--lower-only", action="store_true", help="set a limit or lower it, never raise an existing limit")
    dn = qs.add_parser("done", help="the lead's verdict on an item (also `ccx verify` on its run)")
    dn.add_argument("id", nargs="+", help="piece id(s), q1 or 1; several with --ok 1 need evidence for each")
    dn.add_argument("--ok", type=int, choices=[0, 1], required=True, help="1 = right, 0 = wrong")
    dn.add_argument("--note", action="append", help='why (repeat; with several ids, one each: "q1: what you checked")')
    hlp = ("experimental: manually accept named unverified pieces or land finished worktree pieces: "
           "merge each branch in dependency order, run the joint check "
           "after each merge, roll that merge back if it fails (never pushes)")
    ac = qs.add_parser("accept", help=hlp, description=hlp)
    for action in (bu, dn, ac):
        action.add_argument("--grant", metavar="ID", help="one-use verified grant for this exact action")
    ac.add_argument("ids", nargs="*", help="piece ids (q1 or 1)")
    ac.add_argument("--all-ready", action="store_true", help="every finished piece still on a worktree branch")
    ac.add_argument("--check", metavar="CMD", help="the joint check run on the merged tree after each merge "
                    "(default: each piece's own check)")
    ac.add_argument("--dry-run", action="store_true", help="show the order and what would be refused; change nothing")
    ac.add_argument("--into-protected", action="store_true", help="the project is on a protected branch (main and "
                    "the like) and the person said yes to merging into it")
    for name, hlp in (("run", "experimental: route and run every ready item, in parallel, until nothing is ready"),
                      ("resume", "experimental: after a crash or a closed window: items left 'doing' continue, "
                                 "then run")):
        r = qs.add_parser(name, help=hlp, description=hlp)
        if name == "run":
            r.add_argument("--retry", metavar="ID", help="start only this item, once: one that was stopped with "
                           "`ccx stop` (it goes on in its session), or a failed one, which requires --force and "
                           "--reason. --force also bypasses routing.mode=off and self_first")
            r.add_argument("--if-run", metavar="RUN", help="with --retry: only while RUN is still that item's last run, else "
                           "nothing is started or changed; the commands that ccx suggests have it")
            r.add_argument("--reason", help="one line explaining the retry, recorded on the item")
        r.add_argument("--max", type=int, help="parallel runs (default: defaults.max_parallel)")
        r.add_argument("--once", action="store_true", help="one round only")
        r.add_argument("--max-usd", type=float, metavar="USD", help="spending cap of each piece it starts, all its runs "
                       "together, in $ at API prices (default: [run] max_usd; 0 = no limit); a part of a split "
                       "piece gets no more than its share, unless named with --retry")
        r.add_argument("--lanes", type=int, metavar="N", help="warm lanes: ready items for the same agent share at "
                       "most N sub-sessions, one item after another (default: [lanes] default, 0 = off)")
        r.add_argument("--gate", action="store_true", help="an item's dependents start only after your verdict "
                       "on it (`ccx q done <id> --ok 1` or `ccx verify RUN --ok 1`; a worktree piece also needs its "
                       "merge), not as soon as its run reports done (default: off)")
        r.add_argument("--from", dest="caller")
        r.add_argument("--force", action="store_true", help="delegate even with routing.mode off")
        r.add_argument("--approved", action="store_true", help="the person said yes to this dispatch (passes an "
                       "autonomy level L0 that only proposes, as `ccx run --approved` does)")
        r.add_argument("--grant", metavar="ID", help=GRANT_HELP)
        r.add_argument("--bg", action="store_true", help="run detached; its output goes to a log in the queue "
                       "folder; `ccx q ls` shows each running item's run id (`live`), the runner and how the last "
                       "run ended")
    # --cwd before or after the subcommand (`ccx q --cwd D ls` and `ccx q ls --cwd D`): SUPPRESS keeps a subcommand
    # that was not given it from overwriting the one given before it with None
    for x in qs.choices.values():
        x.add_argument("--cwd", default=argparse.SUPPRESS, help="the project folder (default: the current folder)")
    qp.add_argument("--cwd", help="the project folder (default: the current folder)")
    qp.set_defaults(fn=cmd_q)
