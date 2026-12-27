"""Task ownership for the live workbench. Date filters never decide who can sign off a step."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from . import ledger, notin, workspace
from .gitpaths import _owner
from .wholejob import asked_about, asked_of, is_side, parent, said as heard, speaks


def side_derived(rid, observed):
    """A resume or review whose chain of earlier runs reaches a side message belongs to that side message,
    not to the task step it inherited: it must never replace the step's real attempt."""
    seen, rec = {rid}, observed[rid][1]
    while not rec.get("continued"):
        before = rec.get("resumed_from") or rec.get("review_of")
        if not isinstance(before, str) or before in seen or before not in observed:
            return False
        seen.add(before)
        rec = observed[before][1]
        if is_side(rec):
            return True
    return False


def checkpoint(rec):
    """Fingerprint the actual checkpoint step. Never send another session's note or id to the page."""
    task, step = rec.get("task"), rec.get("step")
    if not task or not step:
        return None
    try:
        if (not isinstance(task, str) or task in (".", "..") or any(c in task for c in "/\\:\0")
                or not str(step).isdecimal()):
            raise ValueError("invalid checkpoint")
        cwd = Path(rec["cwd"])
        base = _owner(cwd)
        path = base / ".ccx" / "tasks" / task / "plan.json"
        if not path.resolve().is_relative_to(base):
            raise ValueError("checkpoint outside project")
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return (str(base), "missing", "")
        saved, = [s for s in plan["steps"] if s["n"] == int(step)]
        sig = hashlib.sha256(json.dumps(saved, sort_keys=True, allow_nan=False).encode()).hexdigest()
        state = "matched"
        verdict = rec.get("verdict")
        # Only a person's verdict (`ccx verify`) closes a step; a provisional (soft) one never does. So a closed
        # step or a finished task without such a verdict on this run was closed by someone else.
        decided = isinstance(verdict, dict) and type(verdict.get("ok")) is bool and not verdict.get("soft")
        if saved.get("session") and saved["session"] != rec.get("session_id"):
            state = "other_session"
        elif (saved.get("status") == "done" or plan.get("finished")) and not decided:
            state = "already_done"
        return (str(base), state, sig)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return ("", "unknown", "")


def _line(rid: str, observed) -> list[dict]:
    """The run and what it goes on from, oldest first: another run of the same step is not what it is about."""
    line = [rid]
    while isinstance(before := parent(observed[line[-1]][1]), str) and before in observed and before not in line:
        line.append(before)
    return [observed[i][1] for i in reversed(line)]


def same_work(observed, dropped=frozenset()):
    """Which runs are one piece of work: retries by explicit parent, or the exact checkpoint shared across
    checkouts (a run can link both). `observed` is {run_id: (project root, record)}, hidden ancestors and siblings
    included. Returns (side-derived run ids, [(run ids, latest)]): `latest` stands for its group (not a run that only
    looked at the work after it: wholejob.speaks; nor one of `dropped`, questions that wait for nobody any more), None when that
    cannot be told. The workbench and the session-start count (needsyou.waiting) both use it. Reads `.git` files only."""
    leaders = {}

    def find(node):
        while node in leaders:
            if leaders[node] in leaders:
                leaders[node] = leaders[leaders[node]]
            node = leaders[node]
        return node

    def join(a, b):
        first, second = find(a), find(b)
        if first != second:
            leaders[second] = first

    nodes, active_side, predecessors, owners = {}, set(), set(), {}
    derived = {rid for rid, (_, rec) in observed.items() if not is_side(rec) and side_derived(rid, observed)}
    for rid, (root, rec) in observed.items():
        if is_side(rec) or rid in derived:
            if rec.get("state") != "running":
                continue
            active_side.add(rid)
        node = nodes[rid] = (root, rid)
        before = rec.get("resumed_from") if rid in active_side else parent(rec)
        if isinstance(before, str) and before:
            join(node, (root, before))
            if rid not in active_side:
                predecessors.add((root, before))
        if rec.get("task") and rec.get("step"):
            cwd = rec["cwd"]
            if cwd not in owners:
                try:
                    # A ccx worktree of a linked Git checkout: the ccx owner first, then Git's common directory.
                    owners[cwd] = _owner(Path(workspace.worktree_repo(cwd) or cwd))
                except (ValueError, OSError, RuntimeError):
                    owners[cwd] = root
            join(node, (owners[cwd], str(rec["task"]), str(rec["step"])))

    groups = defaultdict(list)
    for rid, node in nodes.items():
        groups[find(node)].append(rid)

    found = []
    for group in groups.values():
        tips = [i for i in group if i not in active_side and nodes[i] not in predecessors]
        since = {}
        for n, tip in enumerate(tips):   # a question asked after the work does not speak for it
            line = _line(tip, observed)
            answered = line[-1].get("mode") == "read" and heard(line[-1]) is not None        # a word on that is none on the work
            work = asked_about(line) if tip in dropped or answered else speaks(line)
            tips[n] = work["run_id"] if work else tip
            since[tips[n]] = (work if work and (tip in dropped or answered) else asked_of(line)).get("ts"), observed[tips[n]][1].get("ts")
        tips = list(dict.fromkeys(i for i in tips if i not in dropped)) or tips       # one is left: what it was about is not known here
        latest = tips[0] if len(tips) == 1 else None
        if len(tips) > 1:
            times = [since[i] for i in tips]           # as new as each other: the one that began last
            if all(ledger.is_finite_num(t) for both in times for t in both) and times.count(max(times)) == 1:
                latest = tips[times.index(max(times))]
        found.append((group, latest))
    return derived, found


def protect(rows, observed, runs):
    """Leave only the latest run of each piece of work actionable, so that a queue item that outlives the date
    filter cannot bring an obsolete verdict button back to life. One judged right that is not in the project yet stays
    too, unless a later one speaks for it (notin.kept). `runs`: the folder of the run records."""
    rows = list(rows)
    derived, groups = same_work(observed, {e.row["run_id"] for e in rows if e.dropped})
    for entry in rows:
        if entry.row.get("run_id") in derived:
            entry.row["side_step"] = True
            if observed[entry.row["run_id"]][1].get("state") != "running":
                entry.row.update(status="history", actions=[])
    member = {rid: n for n, (group, _) in enumerate(groups) for rid in group}
    visible = defaultdict(list)
    for entry in rows:
        n = member.get(entry.row.get("run_id"))
        if n is not None:
            visible[n].append(entry)

    for n, entries in visible.items():
        group, latest = groups[n]
        if len(group) < 2:
            continue
        target = next((e for e in entries if e.row["run_id"] == latest), None)
        running = sorted(i for i in group if observed[i][1].get("state") == "running")
        for entry in entries:
            row = entry.row
            rid = row["run_id"]
            if rid in running:
                if len(running) > 1:
                    row["overlap"] = [i for i in running if i != rid]
            elif not latest:
                row.update(status="conflict", actions=[])
            elif rid != latest and notin.kept(runs, {i: observed[i][1] for i in group}, rid, group, latest):
                pass
            elif rid != latest:
                row.update(status="history", actions=[])
                if target is not None and target.root == entry.root:
                    row["successor"] = target.row["key"]
            elif running:
                row.update(status="conflict", actions=[], overlap=running)
