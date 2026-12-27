"""Live workbench (experimental): a rebuildable, read-only index over runs, queues and project boards.

A title, window or lead session is not a join key. Outside a queue only explicit resume links
in the same project connect two runs. The browser gets opaque ids, never write authority.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import board, decisions as queue_decisions, desk_seen, holds, ledger, metering, needsyou, queue, runners, runroot, viewdata, viewreader
from . import notin, waiting, wholejob, workbench_history, workspace
from .assessment import asks, assess, review_of
from .gitpaths import _group
from .workbench_history import parent as _parent

RUN_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
ATTENTION = ("asks", "stuck", "review", "unverified", "partial", "rework", "blocked", "quota", "stale",
             "conflict", "undo_partial", "undo_unknown")
ORDER = (*ATTENTION, "running", "queued", "message", "answered", "accepted", "rejected", "undone", "history")


def _digest(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()[:32]


def _project(root: Path) -> str:
    return _digest(os.path.normcase(str(root)))


def _number(n):
    return n if ledger.is_finite_num(n) else None


def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def _text(x, limit=2000) -> str:
    return viewdata._clip(viewdata.said(x), limit)


def _modified(path):
    try:
        return path.stat().st_mtime
    except (FileNotFoundError, NotADirectoryError):
        return None


def _recent_activity(rd, run_dir, rec):
    """Just the last observable action. Do not fetch a vendor session or forward log text."""
    try:
        events = viewdata.run_activity(rd, run_dir, {**rec, "session_id": None})["events"]
        for event in reversed(events):
            if event.get("kind") not in ("change", "command", "message", "read", "tool"):
                continue
            stamp = _number(viewdata._activity_ts(event.get("ts")))
            if stamp and stamp < (_number(rec.get("ts")) or 0):
                continue
            return {"ts": stamp, "kind": event["kind"], "phase": event.get("phase"),
                    "exit": _number(event.get("exit_code"))}
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


def _metered(attempt):
    usage = _dict(attempt.get("usage"))
    keys = ("input_tokens", "output_tokens", "cache_write_tokens", "cached_input_tokens")
    return (all(k in usage for k in keys[:2])
            and all(type(usage.get(k, 0)) is int and usage.get(k, 0) >= 0 for k in keys))


def _totals(rec: dict) -> dict:
    """Own attempts only. The attempt in flight is not here yet. A partial usage reading and a missing
    duration affect different totals (#2084, #2099)."""
    attempts = rec.get("attempts") or []
    tokens = cost = seconds = None
    running = rec.get("state") == "running" and bool(attempts)
    time_missing = False
    if attempts and all(isinstance(a, dict) for a in attempts):
        if all(_metered(a) and (a.get("usage_partial") or not metering.usage_unread(a)) for a in attempts):
            try:
                u = ledger.sum_usage(attempts)
                tokens = u["input"] + u["cached"] + u["output"]
            except (TypeError, ValueError, OverflowError):
                pass
        if all(_number(a.get("ae_usd")) is not None and a["ae_usd"] >= 0 for a in attempts):
            cost = _number(round(sum(a["ae_usd"] for a in attempts), 6))
        # recover.py writes a placeholder zero for older readers when the start time was lost.
        timed = [a for a in attempts if not a.get("seconds_unknown")]
        time_missing = len(timed) != len(attempts)
        if timed and all(_number(a.get("seconds")) is not None and a["seconds"] >= 0 for a in timed):
            seconds = _number(round(sum(a["seconds"] for a in timed), 1))
    totals = {"tokens": tokens, "ae_usd": cost, "seconds": seconds, "count": len(attempts)}
    if running or any(isinstance(a, dict) and a.get("usage_partial") for a in attempts):
        totals["at_least"] = True
    if running or time_missing:
        totals["seconds_at_least"] = True
    return totals


def _state(rec, item, facts, now, beat, conflict, undone, verdict=None, apart=False):
    """Status, allowed decisions. Manual receipt never implies permission to merge a branch. apart: a run nobody queued,
    whose change is still only in its own copy."""
    if conflict:
        return "conflict", []
    if undone:
        if undone.get("undo_unreadable"):
            return "undo_unknown", []
        return ("undo_partial" if undone.get("undo_left") else "undone"), []
    if workbench_history.is_side(rec) and facts["execution"] != "running":
        return "history", []
    if not rec:
        status = item.get("status")
        if item.get("verdict") is True and status == "done":
            return "accepted", []
        if item.get("verdict") is False:
            return "rejected", []
        if status == "unverified":
            return "unverified", []
        if status in ("blocked", "dep_blocked", "failed", "needs_write"):
            return "blocked", []
        return ("stale" if status == "doing" else "queued" if status in ("todo", "split") else "history"), []
    if facts["execution"] == "running":
        return ("running" if beat and now - beat < viewdata.STALE_MIN * 60 else "stale"), []
    if facts["decision"] == "accepted" and needsyou.late_issues(rec, verdict):
        return "rework", []  # accepted before anybody reviewed it, and the review that came later found problems
    if facts["decision"] == "accepted" and (queue.awaiting_merge(item) or apart):
        return "blocked", []  # the run passed, but q accept must still land the branch
    if facts["decision"] in ("accepted", "rejected"):
        return facts["decision"], []
    if asks(rec) and rec.get("kind") != "needs_write" and not rec.get("git_held") and facts["execution"] == "finished" and item.get("status") not in ("doing", "todo", "split", "dep_blocked"):
        return "asks", []
    if rec.get("kind") in ("quota", "capacity", "over_budget", "max_usd") or rec.get("max_usd"):
        return "quota", []
    if (facts["execution"] != "finished" or rec.get("stop_requested")
            or item.get("status") in ("doing", "todo", "split", "dep_blocked")):
        return "stale", []
    if rec.get("kind") == "main_moved":             # the person looks at the remote first
        return "blocked", []
    if facts["delivery"] == "partial":
        return "partial", ["reject"]
    if facts["delivery"] != "done":
        return "blocked", []
    if (facts["check"] in ("failed", "broken", "unknown") or facts["review"] in ("issues", "unknown", "not-run")
            or rec.get("ok") is not True
            or rec.get("kind") not in (None, "ok", "ok_self_checked")
            or _dict(rec.get("namecheck")).get("hits")):
        return "rework", ["reject"]
    if item.get("status") == "unverified":
        return "unverified", ["reject"] if item.get("worktree") else ["accept", "reject"]
    if item and (item.get("status") != "done" or item.get("worktree") and not item.get("merged")):
        return "blocked", ["reject"]  # do not release a dependency whose files are still on a branch
    yes = [] if apart else ["accept"]
    return "unverified" if facts["check"] != "passed" or facts["review"] == "owed" else "review", [*yes, "reject"]


def _run_entry(rd, root, rid, rec, item, event, now, conflict=False, earlier=None):
    run_dir = rd.p.runs / rid if rec else None
    label = str(rec.get("label") or "")
    if label.startswith("q:") and label[2:] != item.get("id"):
        conflict = True
    undone = viewdata.undo_state(rd, rec)[1] if rec else {}
    own = rec
    rec = (earlier or wholejob.Earlier(rd.p, load=rd.json_file))(rec) if rec else rec
    if run_dir and not undone and (run_dir / "undone.json").exists():
        undone = {"undo_unreadable": True}
    result = _dict(rec.get("result"))
    attempts = rec.get("attempts") or []
    last = _dict(attempts[-1]) if attempts else {}
    v = _dict(rec.get("verdict"))
    sources = {"run": v, "ledger": event, "queue": {"ok": item.get("verdict")}}
    receipts = {k: d["ok"] if type(d.get("ok")) is bool and not d.get("soft") else None
                for k, d in sources.items()}
    decisions = [d for k, d in sources.items() if receipts[k] is not None]
    # A write can end between run.json and the journal. Preserve the surviving evidence
    # without presenting a one-sided receipt as a confirmed human decision.
    uncertain = bool(rec and decisions and (receipts["ledger"] is None or
                     (receipts["run"] is None and receipts["queue"] is None)))
    conflict |= uncertain
    conflict |= len({d["ok"] for d in decisions}) > 1
    if item.get("verdict") is not None and type(item.get("verdict")) is not bool:
        conflict = True
    if any(d.get("ok") is not None and type(d["ok"]) is not bool for d in (event, v)):
        conflict = True
    # A run rejected by verify stays done in the queue, held by judged() until corrected.
    if item and decisions:
        run_verdict = rid and item.get("status") == "done" and (item.get("verified_run") == rid or item.get("verdict_run"))
        expected = "done" if decisions[0]["ok"] or run_verdict else "failed"
        if item.get("verdict") is None or item.get("status") != expected:
            conflict = True
    verdict = decisions[0] if decisions else v or event
    facts = assess({**rec, "verdict": verdict})
    checkpoint = workbench_history.checkpoint(rec)
    if (checkpoint and checkpoint[1] not in ("matched", "missing")
            and facts["execution"] != "running" and not workbench_history.is_side(rec)):
        conflict = True
    if conflict and decisions:
        facts["decision"] = "unconfirmed"
    stamp = _number(rec.get("ts")) or _number(item.get("updated")) or _number(item.get("added"))
    beat = current = owner_alive = activity = None
    if rec.get("state") == "running":
        stamp = _modified(run_dir / "run.json") or stamp
        beat = _modified(run_dir / "beat")
        current = _dict(rec.get("current"))
        pid = rec.get("ccx_pid")
        if type(pid) is int and 0 < pid < 2**31 and rec.get("host") == socket.gethostname():
            owner_alive = runners.ccx_alive(rec)
        activity = _recent_activity(rd, run_dir, rec)
    live = max(beat or 0, stamp or 0) if owner_alive is not False else 0
    apart = None
    if run_dir and not undone and not item:
        apart = (notin.waits(run_dir, rec, verdict) if facts["decision"] == "accepted" else
                 notin.project_of(rec) if Path(str(rec.get("cwd"))).is_dir() else None)
    status, actions = _state(rec, item, facts, now, live, conflict, undone, verdict, bool(apart))
    # a question that waits or broke off, about work that was judged since: that dropped it, and the work speaks for itself
    dropped = (status in ("asks", "quota", "blocked", "partial", "stale", "rework") and not queue.open_question(item) and item.get("status") not in ("todo", "doing", "dep_blocked")
               and not wholejob.only_looked(own) and wholejob.about_open_work(rd.p, own))
    if dropped:
        status, actions = "history", []
    worker = current if current else last
    title = item.get("title") or rec.get("label")
    if not title and run_dir:
        title = viewdata.brief_of(run_dir, rd)
    pid = _project(root)
    qid = item.get("id")
    end = _dict(rd.json_file(run_dir / "end.json")).get("tree") if run_dir else None
    undo = _dict(rd.json_file(run_dir / "undo.json")) if run_dir else {}
    row = {"key": _digest(pid, "q" if qid else "run", qid or rid), "project": pid,
           "revision": _digest(rec, item, event, undone, end, undo, conflict, checkpoint),
           "source": "queue" if qid else "run", "checkpoint": checkpoint[1] if checkpoint else None,
           "queue_id": qid, "run_id": rid if rec else None, "title": viewdata._short(str(title or rid or qid)),
           "status": status, "actions": actions, "at": _number(verdict.get("ts")) or stamp, "heartbeat": beat,
           "owner_alive": owner_alive, "activity": activity,
           "worker": _text(worker.get("agent") or rec.get("to") or item.get("agent") or item.get("to"), 90),
           "model": _text(worker.get("model") or rec.get("model"), 128), "mode": rec.get("mode") or item.get("mode"),
           "facts": facts}
    if pending := queue.open_question(item):
        pending = queue_decisions.shown(pending)
        # A new question is news even when the person has seen this piece before.
        row.update(key=_digest(pid, "question", pending["id"]),
                   status=status if status in ("conflict", "rework") else "asks", actions=[],
                   at=item.get("updated"), title=queue_decisions.describe(pending), held=pending,
                   answer_with=f'ccx q{runroot.in_folder(root)} decide {pending["id"]} --answer "..."')
    elif status == "asks":
        row.update(key=_digest(pid, "question", rid), question=viewdata.said(" ".join(asks(rec))), answer_with=needsyou.answer_line(rec))
    return Entry(root, row, rec, item, dropped=dropped, apart=apart, verdict=verdict, receipts=receipts, undo=undone, checkpoint=checkpoint, end=end,
                 after=_dict(undo.get("after")))


def thread_messages(es) -> list[dict]:
    """The board lines the workbench lists, and the only ones its reply check compares: conversation messages with
    a thread, a sender and an addressee (a run's own start and finish notes are not)."""
    return [e for e in es if isinstance(e, dict) and isinstance(e.get("thread"), str) and e["thread"]
            and e.get("kind") != "run" and isinstance(e.get("from"), str) and isinstance(e.get("to"), str)]


def _threads(rd, root, es, since, cfg):
    counts = Counter(e["id"] for e in es)
    waits = {w["id"]: w["kind"] for w in viewdata._waits(rd, root, es, cfg)}
    threads = defaultdict(list)
    for e in es:
        threads[e["thread"]].append(e)
    pid = _project(root)
    for thread, messages in threads.items():
        revision = _digest(messages)
        answers = {e["reply_to"]: e for e in messages if board.vendor_of(e["from"]) == "user"
                   and type(e.get("reply_to")) is int and e["reply_to"] < e["id"]}
        machine = [e for e in messages if board.vendor_of(e["from"]) != "user"]
        if not machine:
            continue
        # Keep the question visible after replying, including its exact answer and receipt number.
        for parent in machine:
            mid = parent["id"]
            answer = answers.get(mid)
            status = waits.get(mid) or ("answered" if answer else "message")
            if status == "message" and parent is not machine[-1]:
                continue
            at = viewdata._board_ts((answer or parent).get("ts"))
            if not waits.get(mid) and at and at < since:
                continue
            try:
                target = board.norm(viewdata._reply_address(parent))
            except ValueError:
                target = None
            actions = ["reply"] if target and counts[mid] == 1 and not answer else []
            row = {"key": _digest(pid, "message", thread, mid), "project": pid, "source": "message",
                   "revision": _digest(revision, mid, status, actions), "status": status, "actions": actions,
                   "title": viewdata._short(str(parent.get("text") or thread)), "thread": thread,
                   "worker": _text(parent["from"], 100), "to": target, "message_id": mid, "at": at}
            yield Entry(root, row, messages=messages, parent=parent)


@dataclass
class Entry:
    root: Path
    row: dict
    record: dict | None = None
    item: dict | None = None
    apart: Path | None = None            # the project the change of a run nobody queued goes into
    verdict: dict | None = None
    receipts: dict | None = None
    undo: dict | None = None
    checkpoint: tuple | None = None
    end: str | None = None
    after: dict | None = None
    messages: list | None = None
    parent: dict | None = None
    dropped: bool = False                # a question about work that was judged since

    def to_land(self) -> str | None:
        """The command that merges a finished piece whose files are still only on its own branch, as far as the queue
        knows. Accepting such a piece here would release what waits on it without those files, so the page names what
        is missing. None: nothing to land."""
        it = self.item or {}
        if self.apart:
            return (f"ccx q accept {self.row['run_id']} --cwd {viewdata._at(str(self.apart))}"
                    if self.row["status"] in ("blocked", "unverified", "review") else None)
        if (self.row["status"] not in ("blocked", "unverified") or self.row["facts"]["delivery"] != "done"
                or it.get("status") not in ("done", "unverified") or not it.get("worktree") or it.get("merged")):
            return None
        return f"ccx q accept {viewdata._q(str(it['id']))} --cwd {viewdata._at(str(self.root))}"

    def detail(self, rd: viewreader.Reader, entries: dict) -> dict:
        if self.parent:
            # Keep the parent and its last direct human receipt together, even on a long thread.
            answer = next((m for m in reversed(self.messages) if m.get("reply_to") == self.parent["id"]
                           and board.vendor_of(m["from"]) == "user"), None)
            start = len(self.messages) - viewdata.CONV_MSGS_MAX
            messages = [m for i, m in enumerate(self.messages) if i >= start or m is self.parent or m is answer]
            return {**self.row, "messages": [
                {**{k: m.get(k) for k in ("id", "from", "to", "reply_to", "ts")},
                 "text": _text(m.get("text"), viewdata.CONV_MSG_CHARS)} for m in messages],
                "omitted": len(self.messages) - len(messages)}
        rec, item = self.record or {}, self.item or {}
        result, review = _dict(rec.get("result")), review_of(rec)
        check = _dict(rec.get("check"))
        check = viewdata.check_view(check and {**check, "tail": viewdata.said(check.get("tail"))})         # before it is cut there
        verdict = self.verdict or {}
        related = []
        for other in entries.values():
            if other.root != self.root or not other.record or not rec or other is self:
                continue
            if (_parent(other.record) == rec["run_id"] or _parent(rec) == other.record["run_id"]
                    or self.row.get("successor") == other.row["key"]):
                related.append({k: other.row.get(k) for k in ("key", "run_id", "title", "worker", "at", "status")})
        return {**self.row, "cwd": rec.get("cwd") or str(self.root), "kind": rec.get("kind"),
                "caller": rec.get("caller"), "session": rec.get("session_id"), "started": rec.get("ts"),
                "retry_after": _text(_dict((rec.get("attempts") or [{}])[-1]).get("retry_after"), 150),
                "brief": _text(item.get("brief") or (viewdata.brief_of(rd.p.runs / rec["run_id"], rd) if rec else "")),
                "summary": _text(result.get("summary") or rec.get("error") or item.get("summary"), 6000),
                "next": _text(result.get("next_step") or item.get("why")),
                "files": (result.get("files_changed") or [])[:viewdata.JUDGE_FILES_MAX],
                "verification": _text(result.get("verification")),
                "check": check and {k: viewdata.said(v) if isinstance(v, str) else v for k, v in check.items()},
                "reviewer": _text(review.get("by")), "issues": [viewdata.said(x) if isinstance(x, str) else x for x in (review.get("issues") or [])[:50]],
                "note": _text(verdict.get("note")), "reason": verdict.get("reason"),
                "receipts": self.receipts, "undo": self.undo,
                "side_step": bool(self.row.get("side_step") or workbench_history.is_side(rec)),
                "queue": {k: item.get(k) for k in ("status", "deps", "parent", "blocked_by", "worktree", "merged")},
                "to_land": self.to_land(),
                "checked_tree": rec.get("checked_tree"), "end_tree": self.end, "related": related,
                "tracked_tree": (self.after or {}).get("tree"),
                "handoffs": viewdata.handoff_history(rd, self.root)[-5:] if rec or item else [],
                "attempts": [{**{k: a.get(k) for k in ("agent", "model", "effort", "ae_usd", "usage_partial")},
                              "seconds": None if a.get("seconds_unknown") else a.get("seconds")}
                             for a in rec.get("attempts") or [] if isinstance(a, dict)],
                "usage": _totals(rec), "chain": _dict(rec.get("cost_chain")) or None}


def _read_run(rd, rid, scratch, demo, locations, rec=None):
    if not isinstance(rid, str) or not RUN_ID.fullmatch(rid):
        return None
    directory = rd.p.runs / rid
    f = directory / "run.json"
    if rec is None:
        rec = rd.json_file(f)
    if not isinstance(rec, dict) or rec.get("run_id") != rid or not isinstance(rec.get("cwd"), str):
        if f.exists():
            raise ValueError("incomplete run")
        return None
    if ledger.hidden_on_list(rec, demo=demo):
        return None
    cwd = rec["cwd"]
    if not Path(cwd).is_absolute() or directory.is_symlink() or f.is_symlink():
        return None
    # Many runs share the same checkout. Resolve it once per scan, never reuse it to authorize a later click.
    if cwd not in locations:
        owner = workspace.worktree_repo(cwd) or cwd
        locations[cwd] = None if not demo and viewdata.is_scratch(owner, scratch) else runroot.project_root(cwd)
    root = locations[cwd]
    return (root, rec) if root else None


def _bound_run(item):
    return item.get("live") if item.get("status") == "doing" else item.get("run")


def _writable(rd, root, q):
    """Whether queue commands read this queue as the page did. Only one with unreadable lines is read again:
    `queue.load` skips a half-written line and refuses others; then a verdict would reach the run and not its queue
    item, so none is offered. No wait, unless the reader has one: a page or `ccx now` asks again soon."""
    try:
        if queue.journal(root, rd.p) not in [f for f, n in rd.skipped.items() if n]:
            return True
        now = queue.load(root, rd.patience * 0.05)
        return {k: now[k] for k in q} == q
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def collect(rd: viewreader.Reader, project: Path | None, days: float | None, now=None, *, scratch=None):
    """Return a small public index plus private lookup entries. No writes, polling agents or CLI calls."""
    now = time.time() if now is None else now
    since = now - days * 86400 if days is not None else float("-inf")
    cfg, demo = rd.cfg(), viewdata.is_demo(rd.p)
    scope = project.resolve() if project else None
    groups = {}

    def group(home):
        if home not in groups:
            groups[home] = _group(home)
        return groups[home]
    # An explicit, all-time project scan includes that project even in a temporary directory.
    # tempfile.gettempdir() in scratch_roots can itself create a probe file.
    if scratch is None:
        scratch = [] if scope and days is None else viewdata.scratch_roots(rd.p)
    catalog = viewdata.catalog_of(rd)
    roots = {scope} if scope else {r for r in catalog if demo or not viewdata.is_scratch(r, scratch)}
    if scope and days is None:
        roots.add(group(scope))  # the main checkout can have a board or queue even without runs
    rd.skipped.clear()                               # counted again below, for the files this page shows
    events = ledger.last_verdicts(rd.ledger_rows())
    runs, observed, locations = defaultdict(dict), {}, {}
    starts = {}
    incomplete = 0
    try:
        folders = list(rd.p.runs.iterdir())
    except FileNotFoundError:
        folders = []
    except OSError:
        folders = []
        incomplete += 1
    for d in folders:
        try:
            f = d / "run.json"
            st, start = viewdata.record_or_start(d, now, since, scratch)
            if st is None:
                if start and (not scope or group(start.root) == group(scope)):
                    starts[d.name] = start
                continue
            record = rd.json_file(f, stat=st)
            recent = st.st_mtime >= since
            if not recent:
                old = _dict(record)
                recent = old.get("state") == "running" and (_modified(d / "beat") or 0) >= since
                if not recent and not (old.get("resumed_from") or old.get("review_of") or old.get("task")):
                    continue
            found = _read_run(rd, d.name, scratch, demo, locations, record)
            if found:
                observed[d.name] = found
            if found and recent and (not scope or group(found[0]) == group(scope)):
                roots.add(found[0])
                runs[found[0]][d.name] = found[1]
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):      # RuntimeError: also a symlink loop
            incomplete += 1
    entries, shown, visible, earlier = {}, {}, {}, wholejob.Earlier(rd.p, load=rd.json_file)
    for root in sorted(roots):
        rows = []
        try:
            q = queue.from_events(root, rd.records(queue.journal(root, rd.p), queue.read_event))
            held = not _writable(rd, root, q)
            items = queue.view(q, queue.failure_limit(cfg))["items"] if q["items"] else {}
            items = {i: it for i, it in items.items() if not notin.set_aside(it)}
            linked = Counter(_bound_run(it) for it in items.values() if _bound_run(it))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            incomplete += 1
            items, linked, held = {}, {}, False
        for item in items.values():
            rid = _bound_run(item)
            try:
                rec = runs[root].get(rid)
                if rid and not rec and days is not None:  # outside the date window; all-time already read it once
                    found = _read_run(rd, rid, scratch, demo, locations)
                    if found and found[0] == root:
                        observed[rid] = found
                        rec = found[1]
                rows.append(_run_entry(rd, root, rid, rec or {}, item, events.get(rid, {}), now,
                                       conflict=bool(rid and (not rec or linked[rid] != 1)), earlier=earlier))
                if held:
                    rows[-1].row["actions"] = []
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                incomplete += 1           # e.g. a deeply nested end.json or undo.json: this entry only
        for rid in linked:
            if rid in starts and starts[rid].root == root:
                del starts[rid]  # already represented by this queue
        for rid, rec in runs[root].items():
            if rid not in linked:
                try:
                    # A queue label alone never proves which run is bound to the item today.
                    rows.append(_run_entry(rd, root, rid, rec, {}, events.get(rid, {}), now, earlier=earlier))
                except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    incomplete += 1
        visible[root] = rows
    workbench_history.protect((e for rows in visible.values() for e in rows), observed, rd.p.runs)
    for root, rows in visible.items():
        for e in rows:
            e.row["revision"] = _digest(e.row["revision"], e.row["status"], e.row.get("successor"),
                                        e.row.get("overlap"))
        work = [e for e in rows if e.row["status"] != "history" and (e.item or {}).get("status") != "split"]
        progress = {"total": len(work), "accepted": sum(e.row["status"] == "accepted" for e in work)}
        try:
            es = viewreader.board_entries(rd, root)
            said = thread_messages(es)
            incomplete += sum(e.get("kind") != "run" for e in es) - len(said)      # a message with no thread or writer
            rows.extend(_threads(rd, root, said, since, cfg))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            incomplete += 1
        # Linked worktrees of one repository show as that repository; row keys and writes keep their own folder.
        home = group(root)
        meta = catalog.get(home) or catalog.get(root) or {}
        one = shown.setdefault(home, {"key": _project(home), "name": meta.get("name") or home.name or str(home),
                                      "path": str(home), "last": 0, "counts": Counter(),
                                      "progress": {"total": 0, "accepted": 0}})
        one["last"] = max(one["last"], max((t.row["at"] or 0 for t in rows), default=0))
        one["counts"].update(t.row["status"] for t in rows)
        for k in ("total", "accepted"):
            one["progress"][k] += progress[k]
        for e in rows:
            e.row["project"], e.row["home"] = one["key"], str(root)        # home: where its queue and board are
            e.row["marks"] = desk_seen.marks(e.row, e.record, e.end)       # #1257: what "seen since" compares
        entries.update((e.row["key"], e) for e in rows)
    # Append starts only after choosing project folders, queues and boards. A new folder gets a name
    # on its row, not a selectable project or a project health check.
    for rid, start in starts.items():
        home = group(start.root)
        entry = _run_entry(rd, start.root, rid, {}, {}, {}, now)
        row = entry.row
        row.update(run_id=rid, status="stale" if start.gone else "queued", at=start.at,
                   owner_alive=False if start.gone else None, facts=assess(None),
                   project=_project(home), home=str(start.root), start_project=home.name or str(home),
                   title=start.title(viewdata.ui_lang(cfg)))
        row["revision"] = _digest(row["revision"], row["status"], start.at)
        row["marks"] = desk_seen.marks(row, None, None)
        entries[row["key"]] = entry
        if home in shown:
            shown[home]["counts"][row["status"]] += 1
            shown[home]["progress"]["total"] += 1
    tasks = sorted((e.row for e in entries.values()), key=lambda t: (ORDER.index(t["status"]), -(t["at"] or 0)))
    asks, unread = waiting.asks(rd.p, scope, scratch, rd.shut & rd.skipped.keys())
    incomplete += unread
    stopped = {e.row["run_id"] for e in entries.values() if e.record and e.row["status"] in ATTENTION and needsyou.git_stop(e.record)}
    asks = [x for x in asks if scope or demo or not x["test"]]
    for x in asks:
        home = group(root) if (root := x.pop("root")) else None
        if home and home not in shown and scope:             # a repository in or around the one project shown here
            home = group(scope)
        x |= {"project": _project(home) if home else None, "told": waiting.told(x, stopped)}
        if home and home not in shown and not scope:         # a project with no work yet can have something that waits
            shown[home] = {"key": x["project"], "name": holds.plain(home.name or str(home)), "path": str(home),
                           "last": x["at"] or 0, "counts": Counter(), "progress": {"total": 0, "accepted": 0}}
    projects = [{**one, "counts": dict(one["counts"])} for one in shown.values()]
    projects.sort(key=lambda p: (-p["last"], p["name"].casefold()))
    return {"version": 1, "generated": now, "demo": demo, "lang": viewdata.ui_lang(cfg), "days": days,
            "attention": ATTENTION, "incomplete": incomplete + sum(rd.skipped.values()), "projects": projects,
            "tasks": tasks, "asks": asks}, entries


class Desk:
    """What the workbench page reads: the index and one entry's detail. It reads and never writes a record; the one
    thing it writes is this machine's "last seen" position, and only when the person says so (`mark_seen`)."""

    SNAPSHOTS = 6                                   # recent snapshots whose rows a "seen" may still name

    def __init__(self, p, project, days):
        self.p, self.project, self.days = p, project, days
        self.reader = viewreader.Reader(p, keep_last=False)     # a half-written record shows as unreadable, not old
        self.lock = threading.Lock()
        self.entries = {}
        self.project_roots = {}                         # 32-hex project key -> canonical repository Path
        self.shown = {}                                 # generated -> the rows of that snapshot, as `mark` wants them

    def snapshot(self):
        with self.lock:
            index, self.entries = collect(self.reader, self.project, self.days)
            self.project_roots = {row["key"]: Path(row["path"]) for row in index["projects"] if row.get("path")}
            judged, state, bad = desk_seen.judge(index["tasks"], *desk_seen.read(self.p))
            index["tasks"] = [{**row, "changed": hit[0]} if hit else row for row, hit in judged]
            index["seen"] = {"state": state, "unreadable": bad}
            self.shown[index["generated"]] = desk_seen.groups_of(index["projects"], index["tasks"])
            for old in sorted(self.shown)[:-self.SNAPSHOTS]:
                del self.shown[old]
            return index

    def mark_seen(self, generated, project=None):
        """Move this machine's position to what the snapshot `generated` showed (every project, or just `project`):
        not to what is on disk now, so a change that came in after the person looked stays news. LookupError when
        that snapshot is gone or does not have that project."""
        with self.lock:
            if not isinstance(generated, (int, float)) or isinstance(generated, bool) or generated not in self.shown:
                raise LookupError("changed")
            groups = self.shown[generated]
            if project is not None:
                if project not in groups:
                    raise LookupError("changed")
                groups = {project: groups[project]}
            return desk_seen.mark(self.p, groups, generated)

    def project_root(self, project_key: str) -> Path:
        """Resolve an opaque 32-hex project key from the latest workbench snapshot to its local folder."""
        with self.lock:
            if project_key not in self.project_roots:
                index, self.entries = collect(self.reader, self.project, self.days)
                self.project_roots = {row["key"]: Path(row["path"]) for row in index["projects"] if row.get("path")}
            root = self.project_roots.get(project_key)
            if root is None:
                raise FileNotFoundError("not found")
            return root

    def detail(self, key):
        with self.lock:
            if key not in self.entries:
                _, self.entries = collect(self.reader, self.project, self.days)
            if key not in self.entries:
                raise FileNotFoundError("changed")
            entry = self.entries[key]
            try:
                out = entry.detail(self.reader, self.entries)
                json.dumps(out, allow_nan=False)            # what the server sends: it must encode
                return out
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
                # A field of the wrong type in this one record: say so instead of failing the request.
                return {**entry.row, "unreadable": True}
