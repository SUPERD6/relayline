"""ccx q — the project's durable work queue (ccx/queue.py): add pieces, see them, run every ready one."""
from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from .. import decisions, gitconfig, grants, holds, lanes, ledger, plan_check, printed, queue as wq, resources, verdicts
from ..assessment import assess
from ..budget_hold import Holds
from ..config import load_config, paths
from ..delegate import Request, compact, run
from ..gitstate import SHARED_WHY, clean as _clean, in_git as _in_git
from ..learn import SkillError, _no_price, cost_unknown
from ..modes import resolve_mode
from ..stop import DispatchStopped, queue_runner
from ..verdicts import receipt_matches, unverified_write
from ..workspace import canonical, worktree_repo
from .common import _caller, _out, resolve, user_file
from ..gitconfig import said_held
from ..runners import git_exe


def _root(a) -> Path:
    from .. import project
    root = project.find_root(Path(a.cwd) if getattr(a, "cwd", None) else None)
    if root:
        return root
    return Path(getattr(a, "cwd", None) or os.getcwd())


def cmd_q(a) -> int:
    if a.q_cmd in ("budget", "done", "accept") and a.grant is not None:
        from ..grant_actions import run_action
        return run_action(paths(), a)
    root = _root(a)
    if a.q_cmd == "add":
        if a.plan:
            with user_file(a.plan, "--plan"):
                plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
            out = wq.add_plan(root, plan, request_id=a.request_id)
            tasks = plan if isinstance(plan, list) else (plan.get("tasks") or plan.get("pieces") or [])
            told = plan_check.warnings(tasks, load_config(paths()), lambda n, t: f"plan task {t.get('id') or n}")
            if told:                         # a check from a plan runs only listed commands (ccx/plan_check.py)
                out["warnings"] = [*out.get("warnings", []), *told]
            _out(out)
            return 0
        # a check typed here is the person's (or the lead's own command line): it runs as given. ccx notes that in its
        # own state too, outside the project, where the queue file is (ccx/plan_check.py::mark_typed)
        it = wq.add(root, a.title, a.brief or a.title, deps=a.dep or [], parent=a.parent, check=a.check,
                    check_from=plan_check.FLAG if a.check else None,
                    minutes=a.minutes, mode=a.mode, kind=a.kind, to=a.to, budget_usd=a.budget,
                    request_id=a.request_id)
        if a.check:
            plan_check.mark_typed(paths(), root, it["id"], a.check)
        _out(it)
    elif a.q_cmd == "hold":
        _out(decisions.hold(root, a.id, a.question, a.options))
    elif a.q_cmd == "decide":
        _out(decisions.decide(root, a.id, a.answer))
    elif a.q_cmd in ("ls", "tree"):
        from ..recover import sweep
        sweep(paths())                  # as `ccx stats` does: a run whose ccx was killed shows as interrupted
        q = wq.view(wq.judged(paths(), wq.load(root)), wq.failure_limit(load_config(paths())))
        if a.q_cmd == "tree":
            print("\n".join(wq.tree(q)) or "(queue empty)")
        elif not getattr(a, "long", False):
            print(compact_ls(root, q, bool(getattr(a, "gate", False))))
        else:
            gate = bool(getattr(a, "gate", False))
            out = {"items": [q["items"][i] for i in q["order"]], "ready": [x["id"] for x in wq.ready(q, gate)],
                   "spent_usd": wq.spent(q), "budget_usd": q["budget_usd"]}
            if questions := decisions.held(q):
                out["held"] = questions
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
    elif a.q_cmd == "budget":
        try:
            wq.set_budget(root, a.usd, lower_only=a.lower_only)
        except wq.BudgetRaise as e:
            _out({"refused": "raise", "budget_usd": e.current})
            return 1
        _out({"budget_usd": a.usd})
    elif a.q_cmd == "done":
        p, q = paths(), wq.load(root)
        ids = list(dict.fromkeys(wq.norm_id(x, q["items"]) for x in a.id))
        known = wq.judge_runs(p, q, ids)
        notes = done_notes(p, q, ids, bool(a.ok), a.note or [])
        for decision in known.values():
            if decision.error:
                raise ValueError(decision.error)
        loose = []
        for i in ids:
            it = q["items"][i]
            fields = settlement(root, it, bool(a.ok), loose)  # do the Git checks outside the locks
            _record_done(p, root, it, known.get(i), notes[i], fields)
        out = finish_done(root, ids, loose)
        _out(out)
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
        _out(out)
        return code
    elif a.q_cmd in ("run", "resume"):
        _check_retry_options(getattr(a, "retry", None), a.force, getattr(a, "reason", None))
        from .delegation import _refused_off      # routing.mode=off (P0-9): nothing is delegated without --force
        p = paths()
        if _refused_off(p, load_config(p), a, f"ccx q {a.q_cmd}"):
            return 0
        from .delegation import dispatch_grant, dispatch_op, plain_l0
        from .. import autonomy
        info = plain_l0(p, load_config(p), root)
        approved = a.grant is not None or a.approved
        if a.grant is not None or (info and a.approved):
            from ..grant_dispatch import prepare
            try:
                a.admission = prepare(p, a) if a.grant is not None else None
                refusal = None if a.admission else dispatch_grant(p, a, dispatch_op(a, root))
            except grants.Refused as exc:
                refusal = _grant_refusal(p, a, exc)
            if refusal:
                return _refused_batch(a, root, refusal, os.environ.get(BG))
        if info:
            q = wq.load(root)
            view = wq.view(wq.with_parents_closed(wq.judged(p, q)), wq.failure_limit(load_config(p)))    # as the run sees it
            ready = [{"id": x["id"], "title": x.get("title"), **({"to": x["to"]} if x.get("to") else {})}
                     for x in wq.ready(view, bool(getattr(a, "gate", False)))]
            plan = {"queue": str(root), "ready": ready}
            if a.q_cmd == "resume":            # what `resume` would continue first: pieces left "doing"
                plan["resume"] = [i for i, it in q["items"].items() if it.get("status") == "doing"]
            stop = autonomy.gate(info, "write", approved, plan)
            if stop:
                _out(stop)
                return 0
        return _run(a, root)
    return 0


def _grant_refusal(p, a, exc):
    return {"delegated": False, **grants.refusal(p, a.grant, f"q {a.q_cmd}", exc, dispatch=True)}


def _refused_batch(a, root, refusal, bg):
    _out(refusal)
    if bg:
        _tell_lead(a, root, {"stopped": refusal["why"], "kind": "refused"})
    return 0


def _record_done(p, root, it, decision, note, fields):
    """Never redirect a manual verdict if a resume appeared or disappeared while we were looking."""
    i = it["id"]
    with wq.decision_lock(p, root, decision.ids if decision else ()) as check:
        q = wq.load(root)
        # Discovery already saved any missing links. Do not take another parent lock here.
        current = wq.judge_runs(p, q, [i], dry_run=True).get(i)
        if current != decision or q["items"].get(i) != it:
            raise ValueError(f"the queue item, run or verdict for {i} changed. Check it and retry.")
        check()
        if decision:
            verdicts.verify_locked(p, decision.target, fields["verdict"], note, "")
        wq._append_many(root, [{"ev": "update", "id": i, **fields}], check)


def settlement(root: Path, it: dict, ok: bool, loose: list[str]) -> dict:
    i = it["id"]
    settled = wq.verdict_fields(it, ok)
    if ok and it.get("worktree") and not it.get("merged"):
        from ..accept import _top, branch_landed, landed_head
        from ..autonomy import landing_busy
        if it["status"] == "unverified" or wq.awaiting_merge(it):
            head = landed_head(root, it)
            if head:
                settled["merged"] = head
            else:
                loose.append(i)
        elif landing_busy(paths(), _top(root)) or not branch_landed(root, it):
            loose.append(i)             # in the branch now, but a running accept may still take it back
    return settled


def finish_done(root: Path, ids: list[str], loose: list[str]) -> dict:
    out = {"id": ids[0]} if len(ids) == 1 else {"ids": ids}
    if loose:   # recorded as asked; but their work is still only on their branches
        from ..accept import merge_running
        out["not_merged"] = {"ids": loose, "next": merge_running(root, loose) or (
            "their branches are not in the checked-out branch: land them with `ccx q accept " + " ".join(loose) + "`")}
    out.update(wq.settle(root))
    from ..ability import after_verdict
    after_verdict(paths())
    return out


def _note_for(note: str, i: str, items: dict) -> bool:
    """Does `q1: tests pass` (or `1: ...`) speak of piece i?"""
    head, sep, _ = note.partition(":")
    return bool(sep) and wq.norm_id(head, items) == i


def done_notes(p, q: dict, ids: list[str], ok: bool, notes: list[str]) -> dict[str, str]:
    """{id: the note kept with its verdict}. One id: every --note, joined (as before). Several ids accepted at
    once: each needs evidence of its own, its run's passed check or review, or a `--note "<id>: why"` naming it;
    otherwise nothing is recorded and the ones without are named."""
    from ..accept import evidence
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


def compact_ls(root: Path, q: dict, gate: bool = False) -> str:
    """`ccx q ls`: one line per piece (id, state, agent, seconds, $, then what to do or wait on, then the title)
    and one line about the queue. A finished worktree piece not landed yet shows as `unmerged`. `--long` prints
    the full JSON."""
    if not q["order"]:
        return "(queue empty)"
    from ..accept import accepted_unmerged, already_in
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
        if st == "doing" and it.get("live"):
            row += f" live {it['live']}"
        elif it.get("rejected"):
            row += f" blocks what builds on it: {it['rejected']}"
            there = already_in(root, q, it)
            if there:
                row += f"; {there}"
        elif st == "unverified":
            row += f" next: ccx q accept {i}"
        elif st == "todo" and i in on_rejected:
            row += f" blocked: {','.join(on_rejected[i])} judged wrong (see its line)"
        elif wq.repair_to_judge(it):
            row += f" next: {wq.repair_next(it)}"
        elif unm and it.get("verdict") is None and i not in loose:
            # one order, the same as ccx ui: your verdict first, then the merge
            row += f" next: ccx q done {i} --ok 1, then ccx q accept {i}"
        elif unm and it.get("verdict") is False:
            row += " rejected: not merged"
        elif unm:
            row += f" next: ccx q accept {i}"
        elif st == "dep_blocked" and it.get("blocked_by"):
            row += f" fix {','.join(it['blocked_by'])} first"
        elif st == "blocked" and it.get("why") == PARTIAL:
            row += " partial: " + _partial_next(i, it.get("run") or "<run>", it.get("worktree"))     # #1080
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
        elif st == "todo" and it.get("deps"):
            row += f" after {','.join(it['deps'])}"
        if st == "todo" and it.get("uses"):                  # #1259: a port, database or file someone else has
            said = resources.words(p, root, q, it, wq)
            if said:
                row += f" {said}"
        if pending := wq.open_question(it):
            row += "; question " + decisions.describe(pending)
        if i in previous:
            row += " earlier unfinished branches: " + ", ".join(previous[i])
        title = str(it.get("title") or "")
        lines.append(row + (f"  {title[:30]}{'...' if len(title) > 30 else ''}" if title else ""))
    tail = [f"spent ${wq.spent(q):.3f}" + (f" of ${q['budget_usd']}" if q["budget_usd"] is not None else "")]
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

PARTIAL = "partial"   # an item's `why`: blocked because its sub-agent reported that it did only part of it (#1053)


def _settle(rec: dict) -> tuple[str, str | None]:
    """(status, why) a finished run gives its item; why only when the status alone does not say it. `q run` writes
    this and `q resume` asks it about a run that was cut off before it was written back, so both agree.
    #1134: a check that failed or tested nothing, or a review that found issues, fails the item whether the run's
    kind says so or only assessment.assess does. Writes without evidence wait for manual acceptance.
    A baseline that already failed stays blocked: not this run's fault, the lead settles it."""
    status = (rec.get("result") or {}).get("status")
    if rec.get("kind") == "needs_write":
        return "needs_write", None
    if rec.get("kind") == "check_baseline_failed":
        return "blocked", None
    if rec.get("kind") in ("check_failed", "check_broken", "review_failed", "review_issues",
                           "no_changes", "no_answer") or not rec["ok"] or status == "failed":
        return "failed", None
    if status == "blocked":
        return "blocked", None
    if status == PARTIAL:
        return "blocked", PARTIAL       # not done: nothing that waits on it may start
    said = assess(rec)
    if said["check"] in ("failed", "broken") or said["review"] == "issues":
        return "failed", None
    if unverified_write(rec, said):
        return "unverified", None
    return "done", None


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
    A partial piece already has its steps from _partial_next, so it gets only where the work is."""
    branch = str(u.get("branch") or "?")
    name = printed.shown(branch)     # this line also has commands to copy
    if u.get("previous"):
        return f'{name}: inspect first, then if no longer needed `git worktree remove "{u["worktree"]}"`'
    masked = "" if name == branch else " (other characters show as ?, the worktree has the exact name)"
    where = f"its work is on branch {name}{masked} (worktree {u['worktree']})"
    if u.get("why") == PARTIAL:
        return where
    wt = u["worktree"]
    if u.get("status") in ("todo", "dep_blocked"):
        return (f'unfinished: {where}; next q run retries when ready. Before taking over manually, '
                f'park it with `ccx q done {u["id"]} --ok 0`')
    return (f'unfinished: {where}; look with `git -C "{wt}" status` and `git -C "{wt}" show --stat HEAD`, go on with '
            f'`ccx resume {u.get("run") or "<run>"} "what is left"`, or if you do not need its changes: '
            f'`git worktree remove "{wt}"` (the branch stays)')


def _partial_next(item_id: str, run_id: str, worktree: str | None) -> str:
    return (f'only part of it was done: go on with `ccx resume {run_id} "what is left"` or finish it yourself, then '
            f"`ccx q done {item_id} --ok 1`" + (f" and `ccx q accept {item_id}`" if worktree else ""))


def _cost(rec: dict) -> float:
    """What this one run cost: its attempts and its review (not a review's fix round, which is another run)."""
    return sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(rec)) + ((rec.get("review") or {}).get("usd") or 0)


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


def _current_receipt(p, it: dict, rec: dict) -> bool:
    """Bind the worker's result to its attempt and the run (including fix rounds) to this queue dispatch."""
    if rec.get("kind") == "stale_receipt":
        return False  # already logged by delegate
    if "dispatch_id" not in rec:
        return True  # pre-#1338
    rid = rec["run_id"]
    if it.get("live"):
        expected = {"task_id": it["id"], "dispatch_id": it["live"]}
        received = {"task_id": rec.get("task_id"), "dispatch_id": rec.get("queue_dispatch_id", rid)}
        if not receipt_matches(p, expected, received, rid):
            return False
    return rec.get("result") is None or receipt_matches(p, rec, rec["result"], rid)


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
        time.sleep(2)


def item_runs(p, root: Path, it: dict, unread: list[str] | None = None) -> list[dict]:
    """The ccx runs this item started since it last went 'doing' (label q:<id>, this project), oldest first: the
    first run and a review's fix round. Found from the runs folder because the item hears of them only when
    run() returns, which a killed `q run` never reaches. `unread` takes the ids of the runs whose record is there and
    could not be opened: whose they are is not known (#1632)."""
    from .. import ledger
    import time as _t
    if not p.runs.exists():
        return []
    since = _t.strftime("%Y%m%d-%H%M%S", _t.localtime(float(it.get("updated") or it.get("added") or 0) - 5))
    if it.get("live"):       # named before the row was written, which may have waited long for the queue (#1632)
        since = min(since, str(it["live"]))
    out = []
    for d in sorted(p.runs.iterdir()):
        if d.name < since or not (d / "run.json").exists():
            continue
        try:
            rec = ledger.read_record(d / "run.json")
            if rec.get("label") == f"q:{it['id']}" and _here(Path(rec.get("cwd") or ""), root):
                if _current_receipt(p, it, rec):
                    out.append(rec)
        except PermissionError:
            if unread is not None:
                unread.append(d.name)
        except (OSError, ValueError):
            continue
    return _by_start(out)


def _by_start(recs: list[dict]) -> list[dict]:
    """Oldest first by the record's own start time (`ts`, with fractions). The run folder's name only has whole
    seconds plus 4 random digits, so a first run and its fix round begun in the same second came out in either order.
    Same or missing time: the run another one points to (review_of, resumed_from) goes first, then the folder name."""
    by_id = {r.get("run_id"): r for r in recs}

    def depth(r: dict) -> int:
        n, seen = 0, set()
        while True:
            up = by_id.get(r.get("review_of") or r.get("resumed_from"))
            if up is None or id(up) in seen:
                return n
            seen.add(id(r))
            n, r = n + 1, up

    def key(r: dict):
        ts = r.get("ts")
        return (float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0.0, depth(r),
                str(r.get("run_id") or ""))
    return sorted(recs, key=key)


@functools.lru_cache(maxsize=64)
def _top(root: str) -> str | None:
    try:
        git = git_exe(root)
    except holds.Held:                                    # #1656: found without starting git
        return str(dirs[0]) if (dirs := holds.repo_dirs(root)) else None
    r = subprocess.run([git, "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _here(cwd: Path, root: Path) -> bool:
    """A run in this project: in its folder, or in a ccx worktree of it (workspace.make_worktree's layout, named
    after the repository's top folder, which is not the project folder when the queue lives in a subfolder)."""
    cwd, root = canonical(cwd), canonical(root)
    if cwd == root:
        return True
    tops = {root}
    top = _top(str(root))
    if top:
        tops.add(canonical(top))
    return worktree_repo(cwd) in tops


def _mode(it: dict) -> dict:
    """An item's read/write mode, decided the same way when `q run` counts its writers and when it runs: from its
    own words (task-split's title for a piece without a brief), never from SPLIT_HINT, whose "JSON list" read as
    analysis and made a plain "Disk backend" piece read-only."""
    return resolve_mode(it.get("mode"), it.get("mode_from") or it.get("brief", ""))


def _tree_fields(rec: dict) -> tuple[dict, str | None]:
    """Fields for a finished run's item: where its work sits. In a ccx worktree its work is not in the project
    folder: one commit there, and whatever waits on it waits for the lead to merge that branch and accept the item
    (`ccx q done <id> --ok 1`; queue.accepted). In the project folder the fields are cleared, so a worktree or a
    verdict left from an earlier run of the item does not stick."""
    cwd = str(rec.get("cwd") or "")
    if worktree_repo(cwd) is None:
        return {"worktree": None, "branch": None, "verdict": None}, None
    cwd = str(canonical(cwd))
    from ..lanes import commit_block
    from ..workspace import _git
    if holds.held(cwd, "git"):                            # #1656: no git there now; the work is not accepted either
        return {"worktree": cwd, "branch": None, "verdict": None}, None
    sha = commit_block(rec)
    _, branch = _git(Path(cwd), "rev-parse", "--abbrev-ref", "HEAD")
    return {"worktree": cwd, "branch": branch or None, "verdict": None}, sha


def restored(old_run: str, rec: dict) -> str:
    """How an interrupted piece came back (OpenRig's taxonomy): resumed | fresh | decide | failed."""
    if rec.get("kind") in ("quota", "capacity", "auth", "env", "needs_write", "over_budget", "max_usd", "user_stopped",
                               "interrupted",
                               "check_broken", "check_baseline_failed", "no_changes", "no_answer"):
        return "decide"                 # something only the user or the lead can settle
    if not rec.get("ok") or rec.get("kind") in ("check_failed", "timeout", "error"):
        return "failed"
    return "resumed" if rec.get("continued") or rec.get("resumed_from") == old_run else "fresh"


def _retry_hint(fields: dict, cfg: dict) -> dict:
    if fields["status"] == "todo" and fields.get("failures"):
        return {"retry": f"next q run (failure {fields['failures']} of {wq.failure_limit(cfg)})"}
    return {}


def _one(it: dict, root: Path, caller: str, p, cfg, warm: str | None = None, got: dict | None = None,
         worktree: bool = False, user_force: bool = False) -> dict:
    """Route and run one queue item; write its outcome back. Never raises (a thread must report).
    warm: a lane's last run (ccx/lanes.py), whose session takes this item as a new task; got["rec"]: its record.
    worktree: a write item that runs beside other writers works in its own git worktree (as `ccx batch`)."""
    rec, live = None, None
    published = finished = False

    def stale():
        return {"id": it["id"], "status": "ignored", "why": "stale_receipt"}

    try:
        if it.get("budget_usd") is not None and float(it.get("cost_usd") or 0) >= float(it["budget_usd"]):
            wq.update(root, it["id"], status="blocked", summary="its budget is used up")
            return {"id": it["id"], "status": "blocked", "why": "budget"}
        m = _mode(it)                                      # before SPLIT_HINT is added (see _mode)
        spec = {"brief": it["brief"] + ("\n\n" + wq.SPLIT_HINT if it.get("depth", 0) < wq.MAX_DEPTH else ""),
                "to": it.get("to"), "minutes": it.get("minutes"), "kind": it.get("kind"), "mode": m["mode"],
                "mode_source": m["source"], "mode_why": m["why"], "cwd": str(root), "force": True,
                "_self_first_request_source": "queue", "_user_force": user_force}
        if not spec["minutes"]:
            spec["clarity"] = "goal"                       # switch on routing even without an estimate
        try:
            kw, route = resolve(spec, caller, p, cfg)
        except SkillError as e:
            # #1565: the installed skill is broken, which every piece meets: nothing started, no failure counted
            why = f"the installed skill is broken, nothing new was started: {e}"
            wq.update(root, it["id"], summary=why[:300])
            if got is not None:
                got["stop"] = {"stopped": "backpressure", "kind": "env", "run": None,
                               "ask": f"{why}; then run `ccx q run` again"}
            return {"id": it["id"], "status": it.get("status", "todo"), "skipped": why}
        if kw is None:
            wq.update(root, it["id"], summary=route.get("advice"))
            return {"id": it["id"], "status": it.get("status", "todo"), "skipped": route.get("advice")}
        resume = it.get("run") if it.get("resume") else None
        if resume and (agent := ledger.load_run(p, resume).get("to")):
            kw = {"to": agent, "tier": "auto"}    # #1621: that agent holds its session, so the model is that run's too
            #                                       (as `ccx resume`), not one routing now picked, maybe for another vendor
        if warm and (resume or ledger.load_run(p, warm).get("to") != kw["to"]):
            warm = None                    # it goes on in its own session, or (#1612) was routed to another agent
        # named up front: `ccx q ls` shows it as `live` while it runs, so a lead can `ccx show <ids> --any --wait`
        # (ledger.new_run_id makes its folder: two pieces started in the same second can no longer draw one id and
        # share a run folder and a ccx/<run> branch)
        live = ledger.new_run_id(p)
        resources.attach(p, (got or {}).get("claim"), live)        # #1259: from now the claim is as live as this run
        note = {"retry_reason": it["_retry_reason"]} if "_retry_reason" in it else {}
        if it.get("failures") or "_retry_reason" in it:
            note.update(wq.preserve_branch(it))
        if it.get("why") == "stale_receipt":
            note["why"] = None
        batch = (got or {}).get("batch")
        if batch:
            def can_start(q, current):
                if current["status"] != it["status"]:
                    raise wq.StartRefused("piece status changed, check ccx q ls")
                if not batch.allows(current):
                    return False
                if stop := _budget_stop(q, batch):
                    got["stop"] = stop
                    raise wq.StartRefused(stop["stopped"])
                return True

            note["can_start"] = can_start
        questions = wq.update(root, it["id"], starting=True, status="doing", agent=kw["to"], live=live, **note)
        if questions is None:
            _dropped_empty_run(p, live)
            return {"id": it["id"], "status": it["status"], "skipped": "waiting for an answer"}
        published = True
        left = (max(0.0, float(it["budget_usd"]) - float(it.get("cost_usd") or 0))   # F11: the cap is what it has left
                if it.get("budget_usd") is not None else None)
        brief = (RESUME_NOTE if resume else "") + spec["brief"] + decisions.answers(questions)
        # a plan's or a split's check runs only listed commands; a typed one as typed (ccx/plan_check.py)
        check, not_run, origin = plan_check.for_item(it, cfg, p, root)
        if got is not None:
            got["warm"] = bool(warm)
        rec = run(Request(brief=brief, mode=spec["mode"], mode_source=spec["mode_source"], run_id=live,
                          queue_run=(got or {}).get("queue_run"),
                          mode_why=spec["mode_why"], cwd=root, caller=caller, label=f"q:{it['id']}",
                          check=check, check_not_run=not_run, check_origin=origin,
                          check_spec=it.get("check") if origin == plan_check.PLAN else None,
                          resume_run=resume or warm, continued=bool(warm and not resume),
                          budget_usd=left, worktree=worktree, **kw), p)
        finished = True
        current = _until_in_reach(lambda: wq.load(root))["items"][it["id"]]
        if not _still_live(p, current, live):
            return stale()
        if rec.get("kind") == "stale_receipt":
            # Our worker finished without a usable result. A plain q run can resume it next time.
            # Charge this dispatch's work, but never write back over a newer dispatch.
            back = {"status": "todo", "run": rec["run_id"], "resume": True, "live": None, "why": "stale_receipt",
                    "cost_usd": round(float(it.get("cost_usd") or 0) + _item_cost(rec), 6),
                    **({"cost_unknown": True} if _cost_unknown(p, rec) else {})}
            _until_in_reach(lambda: _write_back(p, root, it["id"], live, **back))
            return stale()
        if not _current_receipt(p, current, rec):
            return stale()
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
        where, sha = _tree_fields(rec)
        fields.update(where)
        pieces = wq.parse_split(rec.get("result")) if status == "blocked" else None
        if pieces and it.get("depth", 0) < wq.MAX_DEPTH:
            kids = _until_in_reach(lambda: wq.add_split(
                root, {**it, "cost_usd": fields["cost_usd"]}, pieces, still=lambda now: _still_live(p, now, live), **fields))
            if kids is None:
                return stale()
            finished = False                         # written: nothing below is about the queue any more
            if origin == plan_check.FLAG:            # the parts take the typed check, noted for each (mark_typed)
                for kid in kids:
                    plan_check.mark_typed(p, root, kid, it["check"])
            out = {"id": it["id"], "split_into": kids}
            gitconfig.note(out, rec.get("git_config_changed"), rec.get("git_held"))
            return out
        attempt, why = _settle(rec)
        fields.update(wq.outcome(it, attempt, cfg))
        if why:
            fields["why"] = why
        if not _until_in_reach(lambda: _write_back(p, root, it["id"], live, **fields)):
            return stale()
        out = {"id": it["id"], "status": attempt, "run": rec["run_id"],
               "assessment": res.get("assessment") or assess(rec), **_retry_hint(fields, cfg)}
        if res.get("for_the_person"):
            out["for_the_person"] = res["for_the_person"]
        if rec.get("check_not_run"):
            out["check_not_run"] = rec["check_not_run"]
        gitconfig.note(out, rec.get("git_config_changed"), rec.get("git_held"))
        if route.get("not_considered"):                  # an older installed task-routing copy (#1565)
            out["not_considered"] = route["not_considered"]
        if unknown or it.get("cost_unknown"):
            out["cost_unknown"] = True
        if why:
            out.update(why=why, next=_partial_next(it["id"], rec["run_id"], fields.get("worktree")))
        if fields.get("worktree"):
            out.update(worktree=fields["worktree"], branch=fields.get("branch"))
            if sha:
                out["commit"] = sha
        if resume:
            out["restored"] = restored(resume, rec)
        return out
    except wq.StartRefused as e:
        _dropped_empty_run(p, live)
        return {"id": it["id"], "skipped": str(e)}
    except DispatchStopped as e:
        # No attempt was made. Leave the piece available without consuming a retry.
        _dropped_empty_run(p, live)
        why = str(e)
        left = {}
        try:
            _until_in_reach(lambda: _write_back(p, root, it["id"], live, status=it["status"], live=None, summary=why))
        except OUT_OF_REACH as e2:
            left = {"not_recorded": f"{type(e2).__name__}: {e2}"[:300], "next": LEFT_DOING}
        if got is not None:
            got["stop"] = {"stopped": "dispatch stopped", "ask": why}
        return {"id": it["id"], "skipped": why, **left}
    except Exception as e:  # noqa: BLE001
        if isinstance(e, holds.Held) and not isinstance(rec, dict) and (not live or _dropped_empty_run(p, live)):
            # #1656: a person has to look at the repository first. The piece never started: no failure of it
            why, left = str(e), {}
            try:
                if live:
                    _until_in_reach(lambda: _write_back(p, root, it["id"], live, status=it["status"], live=None, summary=why))
            except OUT_OF_REACH as e2:
                left = {"not_recorded": f"{type(e2).__name__}: {e2}"[:300], "next": LEFT_DOING}
            if got is not None:
                got["stop"] = {"stopped": "held", "ask": why}
            return {"id": it["id"], "skipped": why, **left}
        why = f"{type(e).__name__}: {e}"[:300]
        if isinstance(e, OUT_OF_REACH):
            if finished:                 # the piece stays `doing` with this run as `live`: that is where resume looks
                more = ("the run ended and its record is kept, but the queue could not be updated. Once nothing holds "
                        f"the queue file open, {LEFT_DOING}")
                if got is not None:      # start nothing new: what this run cost is missing in the budget
                    limit = _pressure(rec)
                    ask = f"{it['id']}: {more}" + (f". Also: {_backpressure(limit, rec)['ask']}" if limit else "")
                    got.update(rec=rec, stop={"stopped": "queue out of reach", "ask": ask})
                return {"id": it["id"], "status": "doing", "run": rec.get("run_id") or live, "not_recorded": why,
                        "next": more}
            if not published:                               # no attempt was made
                _dropped_empty_run(p, live)
                return {"id": it["id"], "skipped": why}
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
            pass                                         # its folder was empty and is gone (#1141): no run to name
        elif live:
            ran = {"run": live}                          # no record yet but the folder holds something: name it
            row["run"] = live
        try:
            fields = wq.outcome(it, "failed", cfg)
            # Reserving a run folder does not make it the queue's live dispatch if publication failed.
            if not _write_back(p, root, it["id"], live if published else None,
                               **fields, summary=why, live=None, resume=False, **ran):
                return stale()
            row.update(_retry_hint(fields, cfg))
        except Exception as e2:  # noqa: BLE001   writing the failure back failed too: still report, never raise
            row["not_recorded"] = f"{type(e2).__name__}: {e2}"[:300]
        return row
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


def _run_record(p, run_id: str) -> dict | None:
    """The record ccx wrote for run_id, if any (None when it was never written or cannot be read)."""
    try:
        from .. import ledger
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except Exception:  # noqa: BLE001
        return None


# an attempt that hit these (runners.py: rate limits are `quota`; delegate.env_failure: the sub-agent could not
# start a process on this machine, which every later item meets too): start nothing new
PRESSURE_KINDS = ("quota", "auth", "env")


def _pressure(rec: dict | None) -> str | None:
    """The quota/auth/env kind any attempt of this run hit (a fallback to another agent included), else None."""
    for x in (rec or {}).get("attempts") or []:
        if x.get("kind") in PRESSURE_KINDS:
            return x["kind"]
    return (rec or {}).get("kind") if (rec or {}).get("kind") in PRESSURE_KINDS else None


def _over_budget(root: Path, batch=None) -> dict | None:
    return _budget_stop(wq.load(root), batch)


def _limit(q, batch=None) -> float | None:
    return batch.budget(q) if batch else q["budget_usd"]


def _holds(p, batch) -> Holds:
    return Holds(p, lambda q: _limit(q, batch), lambda it: _mode(it)["mode"])


def _budget_stop(q, batch):
    limit = _limit(q, batch)
    if limit is not None and wq.spent(q) >= float(limit):
        return {"stopped": "budget reached", "spent_usd": wq.spent(q), "budget_usd": limit,
                "ask": "approve a new batch with a sufficient budget" if batch else
                       "raise it with `ccx q budget <usd>` if the rest is worth it"}
    return None


def _backpressure(kind: str, rec: dict | None) -> dict:
    rid = (rec or {}).get("run_id")
    if (rec or {}).get("git_held"):
        return {"stopped": "backpressure", "kind": kind, "run": rid, "ask": said_held(rec["git_held"])}
    if kind == "env":
        return {"stopped": "backpressure", "kind": kind, "run": rid,
                "ask": "a run's sub-agent could not start a process on this machine (an environment problem, see "
                       f"`ccx show {rid}`): nothing new was started; tell the person, and once they fixed it run "
                       "`ccx q run --max 1`"}
    return {"stopped": "backpressure", "kind": kind, "run": rid,
            "ask": "a run hit a quota/auth limit (its fallback may have finished the item): nothing new was "
                   "started; run `ccx q run --max 1` when it has reset"}


def _writer(it: dict) -> bool:
    return _mode(it)["mode"] == "write"


def _place(root: Path, new: list[str], alongside: dict[str, bool], st: dict, waiting: int = 0) -> dict[str, bool]:
    """{writer id: True} for the writers about to start that get their own git worktree. Writers that run at the
    same time (these and `alongside`, {writer still running: in a worktree}) must not trample each other: with more
    than one, each new one gets a worktree, as in `ccx batch`. Outside git there is no worktree, and with uncommitted
    changes a worktree (made from the last commit) would miss them: then they share the folder, as before (listed
    in st["shared"]); task-split's `files` keep them apart. st["git"] caches whether the project is in git.
    `waiting`: writers that take turns with these only because of the budget (#1571). In one folder the changes of the
    first would stand in the way of the next, and of accepting it, so they count as if they started now."""
    if not new or len(new) + len(alongside) + waiting < 2:
        return {}
    if st.get("git") is None:
        st["git"] = _in_git(root)
    if not st["git"]:
        return {}
    if not _clean(root):
        if len(new) + len(alongside) > 1:              # else it is alone in the folder: nobody to share it with
            st["shared"] += [i for i, tree in alongside.items() if not tree] + new
        return {}
    return {i: True for i in new}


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


def _ready(a, q: dict, gate: bool) -> list[dict]:
    """A manual override applies to one item in memory only, still subject to normal gates."""
    batch = getattr(a, "approved_batch", None)
    if getattr(a, "retry", None) is None:
        return [it for it in wq.ready(q, gate) if not batch or batch.allows(it)]
    i = wq.norm_id(a.retry, q["items"])
    it = q["items"].get(i)
    if batch and it and not batch.allows(it):
        return []
    _check_retry(q, i, gate)
    return [{**it, "_retry_reason": a.reason.strip()}]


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


def _queue_stop(a) -> dict | None:
    if getattr(a, "stop_request", None) and a.stop_request.exists():
        return {"stopped": "ccx stop", "run": a.queue_run}
    return None


def _waves(a, root: Path, caller: str, p, cfg, width: int, n: int, done: list,
           shared: list | None = None, report=None) -> dict | None:
    """Warm lanes: ready items for the same agent and mode share at most n sessions, one after another. An item is
    tried once per `q run` (one routing skipped stays todo and would otherwise be picked again and again). Writers
    of one round get worktrees (_place). A run that hit quota/auth: the lanes start nothing new (their next items
    stay todo), then it stops (`stopped: backpressure`)."""
    gate = bool(getattr(a, "gate", False))
    st = {"git": None, "shared": shared if shared is not None else []}
    started: set[str] = set()
    hit: dict = {}
    approved = getattr(a, "approved_batch", None)
    report = report or resources.Report("ccx q run")
    holds = _holds(p, approved)
    while True:
        wq.propagate(root, wq.failure_limit(cfg))
        stop = _queue_stop(a) or _over_budget(root, approved)
        if stop:
            return stop
        q = wq.judged(p, wq.load(root))
        _note_queue_waits(report, q, root)
        batch = [it for it in _ready(a, q, gate) if it["id"] not in started]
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
            return None
        started.update(it["id"] for it in batch)
        if held:
            resources.drop_waiting(p)      # a round runs to its end before anyone is asked again: no place held meanwhile
        tree = _place(root, [it["id"] for it in batch if _writer(it)], {}, st)

        def step(it, warm):
            holds.wait(lambda: wq.load(root), it, lambda: bool(hit) or _queue_stop(a))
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
            got: dict = {"claim": claims.get(it["id"]), "queue_run": getattr(a, "queue_run", None), "batch": approved}
            kw = {"worktree": True} if tree.get(it["id"]) else {}
            if getattr(a, "_user_force", False):
                kw["user_force"] = True
            res = _one(it, root, caller, p, cfg, warm=warm, got=got, **kw)
            if got.get("stop"):
                hit.setdefault("stop", got["stop"])
            kind = _pressure(got.get("rec"))
            if kind:
                hit.setdefault("stop", _backpressure(kind, got.get("rec")))
            return {**res, **({} if got.get("warm") else {"warm": False})}, got.get("rec")
        done += lanes.run_lanes(lanes.split(batch, n, lambda it: (it.get("to"), it.get("mode"))), step,
                                lanes.limits(cfg), width)
        wq.close_parents(root)
        if hit:
            return hit["stop"]
        if a.once:
            return None


def _refill(a, root: Path, caller: str, p, cfg, width: int, done: list,
            shared: list | None = None, report=None) -> dict | None:
    """At most `width` runs at once; whenever one finishes, the slot goes to the next ready item (submit +
    wait-first-completed, not wave by wave). --once: only the items ready at the start. Ready as the queue says
    (dependencies accepted, --gate, dep_blocked propagated before each fill), and no file shared with a run in
    flight; a writer starting beside other writers gets its own worktree (_place). A run any of whose attempts
    hit quota/auth: nothing new starts, the runs in flight finish, then it stops (`stopped: backpressure`)."""
    gate = bool(getattr(a, "gate", False))
    st = {"git": None, "shared": shared if shared is not None else []}
    started: set[str] = set()           # an item is tried once per `q run` (one routing skipped stays todo)
    later: set[str] = set()             # --once: its pieces that wait for room in the budget
    turns: set[str] = set()             # #1571: writers the budget held back while another one works in its own worktree
    stop: dict | None = None
    first = True
    approved = getattr(a, "approved_batch", None)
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
                    q = wq.judged(p, wq.load(root))
                    _note_queue_waits(report, q, root)
                    asked: set[str] = set()
                    ready = _ready(a, q, gate)
                    for it in ready:
                        if len(live) + len(new) + (len(later) if a.once and first else 0) >= width:
                            break
                        if it["id"] in started or (a.once and not first and it["id"] not in later):
                            continue
                        # held_by sees a run as `doing` only once its thread wrote that: check the runs in flight
                        if any(wq.clash(it, o, root) for o in running + new):
                            continue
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
                                  {x[0]["id"]: x[2] for x in live.values() if _writer(x[0])}, st,
                                  waiting=sum(map(_writer, short)) + any(it["id"] in turns for it in new))
                    if tree or any(x[2] for x in live.values()):
                        turns.update(it["id"] for it in short if _writer(it))
                    for it in new:
                        started.add(it["id"])
                        got: dict = {"claim": claims.get(it["id"]), "queue_run": getattr(a, "queue_run", None),
                                     "batch": approved}
                        wt = bool(tree.get(it["id"]))
                        kw = {"worktree": True} if wt else {}
                        if getattr(a, "_user_force", False):
                            kw["user_force"] = True
                        live[ex.submit(_one, it, root, caller, p, cfg, None, got, **kw)] = (it, got, wt)
            first = False
            if not live:
                if held and stop is None and not a.once:   # only another folder's run holds them: look again later
                    if report.pause():
                        continue
                    report.give_up(held)
                return stop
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
                kind = _pressure(got.get("rec"))
                if kind and stop is None:
                    stop = _backpressure(kind, got.get("rec"))
            wq.close_parents(root)


RUNNER = "run.lock"                     # the live `q run` / `q resume` of this queue: {"pid", "started"}
LAST = "last-run.json"                  # how the last one ended (read by `ccx q ls`, for a --bg run's lead)


LOCK_WAIT_S = 1.0                       # a scanner lets go, and a new owner has written who it is, well within this


def runner(root: Path) -> dict | None:
    """The `q run` working on this queue now, or None (no lock, or the process it names is gone). A lock that is there
    and stays refused (Windows, another program has it open) is held by someone not known: {"pid": None, "unknown":
    why} (#1633). One that is still empty was made this moment, or its owner was killed right then: asked again too."""
    from ..runners import pid_alive
    f = wq.qdir(root) / RUNNER
    for left in reversed(range(round(LOCK_WAIT_S / 0.05))):
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            if not left:
                return {"pid": None, "unknown": f"{f} cannot be read ({e.strerror or e})"}
        except ValueError:
            if not left:
                return None
        else:
            return info if isinstance(info, dict) and pid_alive(info.get("pid")) else None
        time.sleep(0.05)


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
            json.dump({"pid": os.getpid(), "started": time.time(), "run_id": run_id}, fh)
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


BG = "CCX_QUEUE_BG"                     # set for the detached child of `q run --bg`, which tells the lead when it ends


def _tell_lead(a, root: Path, out: dict | None, crash: BaseException | None = None) -> None:
    """The end of a `--bg` batch, as one line to the lead that started it (ccx/wake.py). Never fails the batch."""
    from .. import wake
    from .common import lead_session_id
    try:
        p, lead = paths(), _caller(a.caller)
        wake.queue_ended(p, load_config(p), out, lead, lead_session_id(lead), os.getcwd(), crash=crash,
                         record=wq.qdir(root) / "last-wake.json")
    except Exception:  # noqa: BLE001 — the notice never changes the batch's own outcome
        pass


def _background(a, root: Path) -> int:
    """`ccx q run --bg`: the same command detached (hidden console on Windows), its output in the queue folder.
    detach() drops --bg from the child's arguments, so the child runs in the foreground of its hidden console."""
    from .common import detach
    held = runner(root)
    if held:
        _out(_busy(held))
        return 2
    log = wq.qdir(root) / f"run-bg-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
    detach(sys.argv[1:], log, {BG: "1"})
    _out({"state": "started", "log": str(log),
          "next": "when the batch ends, ccx sends you one line saying what is done and what waits for you; until then "
                  "ccx q ls: an item being run shows its run id as `live`; `ccx show <live ids> --any --wait` hands "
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
    q = wq.judged(paths(), wq.load(root))
    out = {"results": done, "open": [i for i in q["order"] if q["items"][i]["status"] not in wq.TERMINAL],
           "spent_usd": wq.spent(q), "tree": wq.tree(q)}
    questions = decisions.held(q)
    if questions:
        out["held"] = questions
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
        if causes.difference(retry):
            steps.append(f"resolve {', '.join(sorted(causes.difference(retry)))} manually, then "
                         "`ccx q done <id> --ok 1` and `ccx q run` again")
        out["settle"] = "; ".join(steps)
    no = {i: q["items"][i]["rejected"] for i in q["order"] if q["items"][i].get("rejected")}
    if no:
        out["rejected"] = no             # #1224: judged wrong; nothing built on them starts
    waits = wq.waiting(q, gate)
    if waits:
        out["waiting"] = waits
        part = list(dict.fromkeys(x for w in waits for x in w.get("partial", [])))
        steps = []
        repairs = {x: wq.repair_next(q["items"][x]) for w in waits for x in w["on"] if wq.repair_to_judge(q["items"][x])}
        steps += [f"{x}: {say}" for x, say in repairs.items()]
        if any(x not in w.get("partial", []) and x not in no and x not in pending and x not in repairs
               for w in waits for x in w["on"]):
            steps.append("they wait for your verdict on what they depend on: a piece on a worktree branch lands with "
                         "`ccx q accept <id>` (merge + joint check), one in the project folder with "
                         "`ccx q done <id> --ok 1`")
        if part:                                       # #1079: a piece that shares a file with a partial one
            first = q["items"][part[0]]
            more = f" (also only part done: {','.join(part[1:])})" if part[1:] else ""
            steps.append(f"{part[0]} holds the pieces that share a file with it{more}; "
                         + _partial_next(part[0], first.get("run") or "<run>", first.get("worktree"))
                         + ("; `ccx q done` alone already releases them, so accept the branch first"
                            if first.get("worktree") else ""))
        steps += [f"{x}: {no[x]}" for x in dict.fromkeys(x for w in waits for x in w.get("rejected", []))]
        out["next"] = "; ".join([*steps, "then `ccx q run` again"])
    waited_on = {x for w in waits for x in w["on"]}
    loose = [u for u in wq.unmerged(q) if u["id"] not in waited_on]
    if loose:
        out["unmerged"] = loose          # nothing waits on them, but their work is only on these branches
        landable = [u["id"] for u in loose if u["id"] not in no and not wq.rejected_behind(q, u["id"])]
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
    if shared:
        out["shared_folder"] = {"ids": list(dict.fromkeys(shared)), "why": SHARED_WHY}
    clash = report.out(lambda i: q["items"].get(i, {}).get("status") != "todo") if report else {}
    if clash:                            # #1259: only when a port, database or file was shared or could not be told
        out["resource_clash"] = clash
    back = {r["id"]: r["restored"] for r in done if r.get("restored")}
    if back:
        # resumed = same session; fresh = started again; decide = needs you; finished = it had finished already
        out["restored"] = back
    kept = [r["id"] for r in done if r.get("not_recorded") and q["items"].get(r["id"], {}).get("status") == "doing"]
    actions = [f"{', '.join(kept)}: how it ended was not written to the queue; {LEFT_DOING}"] if kept else []
    if waits := [r["id"] for r in done if r.get("for_the_person")]:
        actions.append(f"{', '.join(waits)}: a person has to look first: show them for_the_person of that result, as it is")
    actions += [f"answer: ccx q decide {question['id']} --answer <text>" for question in questions.values()]
    if batch:
        need = {r["id"] for r in done if r.get("skipped") == "needs approval"}
        attempted = {r["id"] for r in done}
        if batch.retry is None:
            need.update(it["id"] for it in wq.ready(q, gate)
                        if it["id"] not in attempted and not batch.allows(it))
        else:
            i = wq.norm_id(batch.retry, q["items"])
            if i not in attempted and i in q["items"] and i not in questions and not batch.allows(q["items"][i]):
                need.add(i)
        if need:
            out["needs_approval"] = [i for i in q["order"] if i in need]
            actions.append("approve a new batch for " + ", ".join(out["needs_approval"]))
    if pending:
        actions.append("review the unverified work, then `ccx q accept " + " ".join(pending) + "`")
    if out.get("next"):
        actions.append(out["next"])
    if actions:
        out["next"] = "; ".join(actions)
    if stop and stop.get("stopped") == "backpressure" and not out["open"]:
        out["backpressure"] = {"kind": stop["kind"], "run": stop.get("run")}
        stop = None
    if stop:
        return {**stop, **out}, 2       # out's spent_usd: counted after the runs in flight finished
    return out, 0


def _run(a, root: Path) -> int:
    if getattr(a, "q_cmd", None) == "resume":
        holds.free(root, "git")             # #1656: before a piece is touched: its finished work is committed with git
    if getattr(a, "bg", False):
        if getattr(a, "retry", None) is not None:
            p = paths()
            q = wq.view(wq.judged(p, wq.load(root)), wq.failure_limit(load_config(p)))
            _ready(a, q, a.gate)  # fail in the foreground; the child checks again under the runner lock
        return _background(a, root)
    bg = os.environ.pop(BG, None)           # taken away: what this batch starts is not the detached child itself
    a.queue_run = "q-" + uuid.uuid4().hex
    held = _claim(root, a.queue_run)
    if held:
        _out(_busy(held))
        if bg:
            _tell_lead(a, root, _busy(held))
        return 2
    crash: BaseException | None = None
    try:
        with queue_runner(paths(), a.queue_run) as a.stop_request:
            if getattr(a, "admission", None):
                a.approved_batch = a.admission.batch(root)
            out, code = _locked_run(a, root)
    except grants.Refused as exc:
        out, code = _grant_refusal(paths(), a, exc), 0
    except BaseException as e:
        crash = e
        raise
    finally:
        _release(root)
        if bg and crash is not None:        # after the release: the lead may start the next batch at once
            _tell_lead(a, root, None, crash)
    if out.get("grant"):
        return _refused_batch(a, root, out, bg)
    try:
        (wq.qdir(root) / LAST).write_text(json.dumps(
            {"ended": time.time(), "code": code, "stopped": out.get("stopped"), "kind": out.get("kind"),
             "open": out.get("open"), "ask": out.get("ask"),
             **{k: out[k] for k in ("held", "unverified") if out.get(k)}}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    _out(out)
    if bg:
        _tell_lead(a, root, out)
    return code


def _locked_run(a, root: Path) -> tuple[dict, int]:
    p = paths()
    cfg = load_config(p)
    caller = _caller(a.caller)
    from ..recover import sweep
    sweep(p)                # runs whose ccx was killed (with the whole `q run`): interrupted, their spend in the ledger
    done: list[dict] = []
    batch = getattr(a, "approved_batch", None)
    if a.q_cmd == "resume":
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
                spent = _runs_cost(runs)                     # never reached the item: run() didn't return
                cost = round(float(it.get("cost_usd") or 0) + spent, 6)
                unk = {"cost_unknown": True} if any(_cost_unknown(p, r) for r in runs) else {}
                last = runs[-1] if runs else {}
                if (last.get("ok") and last.get("kind") in (None, "ok", "ok_self_checked") and last.get("state") == "finished"
                        and (last.get("result") or {}).get("status") in ("done", PARTIAL)):
                    # it finished; only writing it back to the queue was cut off. In a worktree: commit it there
                    # and keep its branch, so what waits on it still waits for the lead's merge (as in _one)
                    where, sha = _tree_fields(last)
                    status, why = _settle(last)
                    fields = wq.outcome(it, status, cfg)
                    if not _write_back(p, root, it["id"], it.get("live"), recovery=batch, **fields, run=last["run_id"],
                                       agent=last.get("to"), cost_usd=cost, live=None, resume=False,
                                       summary=str((last.get("result") or {}).get("summary") or "")[:300],
                                       **({"why": why} if why else {}), **where, **unk):
                        continue
                    row = {"id": it["id"], "status": status, "run": last["run_id"],
                           "restored": "decide" if why else "finished", **unk, "assessment": assess(last),
                           **_retry_hint(fields, cfg)}
                    if why:
                        row.update(why=why, next=_partial_next(it["id"], last["run_id"], where["worktree"]))
                    if where["worktree"]:
                        row.update(worktree=where["worktree"], branch=where["branch"], **({"commit": sha} if sha else {}))
                    done.append(row)
                    continue
                # the run it was in the middle of (a review's fix round included): its session goes on
                run_id = last["run_id"] if last.get("session_id") else it.get("run")
                progress = dict(status="todo", resume=bool(run_id), run=run_id, cost_usd=cost, live=None, **unk)
                if _write_back(p, root, it["id"], it.get("live"), recovery=batch, **progress) and batch:
                    batch.recovered(it, progress)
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
        if n:
            stop = _waves(a, root, caller, p, cfg, width, n, done, shared, report)
        else:
            stop = _refill(a, root, caller, p, cfg, width, done, shared, report)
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
    ad.add_argument("--kind", choices=["code", "read", "research", "write"])
    ad.add_argument("--to")
    ad.add_argument("--budget", type=float, help="this item's budget (API-equivalent USD); split parts share it")
    ad.add_argument("--request-id", metavar="KEY", help="your own name for this request: asked again with the same "
                    "content, the piece (or plan) already queued is returned and nothing is added twice")
    ad.add_argument("--plan", help="plan JSON: {\"tasks\": [{id, title?, brief, deps?, check?, minutes?, mode?, kind?, "
                    "to?, files?}]} or task-split's {\"pieces\": [{id, title, depends_on?, files?}]}; a dependency may "
                    "name a later piece; an unknown id is an error")
    hold = qs.add_parser("hold", help="wait for an answer before dispatching a piece")
    hold.add_argument("id", help="piece id (q1 or 1)")
    hold.add_argument("--question", required=True, help="one line for the person to answer")
    hold.add_argument("--options", help="allowed answers, separated by commas")
    decide = qs.add_parser("decide", help="answer a queue question (the first answer is kept)")
    decide.add_argument("id", help="question id from q hold or q ls")
    decide.add_argument("--answer", required=True, help="one line to include in the brief")
    for name, hlp in (("ls", "one line per piece (--long: items as JSON)"), ("tree", "items as a tree")):
        ls = qs.add_parser(name, help=hlp)
        if name == "ls":
            ls.add_argument("--gate", action="store_true", help="list as ready what `q run --gate` would start")
            ls.add_argument("--long", action="store_true", help="every field of every item as JSON (the default is "
                            "one line per piece: id, state, agent, seconds, $)")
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
            r.add_argument("--retry", metavar="ID", help="retry only this failed item once; requires --force and "
                           "--reason. --force also bypasses routing.mode=off and self_first")
            r.add_argument("--reason", help="one line explaining the retry, recorded on the item")
        r.add_argument("--max", type=int, help="parallel runs (default: defaults.max_parallel)")
        r.add_argument("--once", action="store_true", help="one round only")
        r.add_argument("--lanes", type=int, metavar="N", help="warm lanes: ready items for the same agent share at "
                       "most N sub-sessions, one item after another (default: [lanes] default, 0 = off)")
        r.add_argument("--gate", action="store_true", help="an item's dependents start only after your verdict "
                       "on it (`ccx q done <id> --ok 1`), not as soon as its run reports done (default: off)")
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
