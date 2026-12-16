"""Task ownership for the live workbench. Date filters never decide who can sign off a step."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from . import ledger, workspace


def is_side(rec):
    # A fresh job in a reused session has its own settings. A board follow-up can inherit
    # the old task, step, and write access, but its answer is never the work product.
    return bool(rec.get("resumed_from") and not rec.get("continued") and rec.get("resume_chain") == 0)


def parent(rec):
    if rec.get("continued") or is_side(rec):
        return None
    return rec.get("resumed_from") or rec.get("review_of")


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


def _owner(cwd: Path) -> Path:
    """Read the common directory of ordinary linked Git worktrees without running Git on a poll. Each run's own
    folder decides: never this process's CHECKPOINT_ROOT, which names one project for a whole command."""
    for base in (cwd, *cwd.parents):
        marker = base / ".git"
        if marker.is_dir():
            return base.resolve()
        if marker.is_file():
            line = marker.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir: "):
                raise ValueError("invalid worktree")
            gitdir = (base / line[8:]).resolve()
            common = gitdir / "commondir"
            if common.is_file():
                gitdir = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
            return gitdir.parent
    return cwd.resolve()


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


def same_work(observed):
    """Which runs are one piece of work: retries by explicit parent, or the exact checkpoint shared across
    checkouts (a run can link both). `observed` is {run_id: (project root, record)}, hidden ancestors and siblings
    included. Returns (side-derived run ids, [(run ids, latest)]): `latest` stands for its group, None when that
    cannot be told. The workbench and the session-start count (ui.waiting) both use it. Reads `.git` files only."""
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
        latest = tips[0] if len(tips) == 1 else None
        if len(tips) > 1:
            times = [observed[i][1].get("ts") for i in tips]
            if all(ledger._is_finite_num(t) for t in times) and times.count(max(times)) == 1:
                latest = tips[times.index(max(times))]
        found.append((group, latest))
    return derived, found


def protect(rows, observed):
    """Leave only the latest run of each piece of work actionable, so that a queue item that outlives the date
    filter cannot bring an obsolete verdict button back to life."""
    rows = list(rows)
    derived, groups = same_work(observed)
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
            elif rid != latest:
                row.update(status="history", actions=[])
                if target is not None and target.root == entry.root:
                    row["successor"] = target.row["key"]
            elif running:
                row.update(status="conflict", actions=[], overlap=running)
