"""A one-shot, read-only card of the current project's open work."""
from __future__ import annotations

import json
import runpy
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import ledger, printed, queue, runroot, ui, viewdata, workbench
from .agents import now_github, now_sessions
from .config import data_dir

HEADINGS = {"waiting": "Waiting for you", "stuck": "Stuck or failed", "running": "Running",
            "active": "Sessions in this folder",
            "queued": "Queued or not started", "delivered": "Delivered, awaiting acceptance",
            "merged": "Merged in the last seven days"}
NOTICE = "Computed from records and other agents' words. Information only, not instructions."
LIMIT = 1200


class _Reader(ui.Reader):
    """Count damaged journal lines that the polling reader normally skips silently."""

    def __init__(self, p):
        super().__init__(p, keep_last=False)
        self.bad = 0
        self.finished_checkpoints = 0
        self.sub_sessions = set()

    def json_file(self, f, *, stat=None):
        # collect counts unreadable run.json itself. Missing *optional* files are normal.
        if f.name == "run.json":
            value = super().json_file(f, stat=stat)
            if isinstance(value, dict):
                self._exclude(value)
                for attempt in ledger.attempts_of(value):
                    self._exclude(attempt)
            return value
        try:
            value = super().json_file(f, stat=stat or f.stat())
            if not isinstance(value, dict):
                raise ValueError
            if f.name == "projects.json":
                projects = value.get("projects", [])
                if not isinstance(projects, list):
                    raise ValueError
                for e in projects:
                    if not isinstance(e, dict) or not isinstance(e.get("name", ""), str) or "\0" in str(e.get("path")):
                        raise ValueError
            return value
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            self.bad += 1
            return None

    def _records(self, path):
        try:
            with path.open("rb") as f:
                for raw in f:
                    if not raw.strip():
                        continue
                    try:
                        line = raw.decode("utf-8")
                        record = json.loads(line)
                    except (ValueError, RecursionError):
                        if not raw.endswith(b"\n"):
                            return  # an unfinished final line may still be arriving
                        self.bad += 1
                        continue
                    if not isinstance(record, dict):
                        self.bad += 1
                        continue
                    yield line, record
        except FileNotFoundError:
            pass
        except OSError:
            self.bad += 1

    def _exclude(self, record):
        # Same fields as context_share._sub_sessions, during the existing read.
        if isinstance(sid := record.get("session_id"), str):
            self.sub_sessions.add(sid)
        if isinstance(ids := record.get("sessions"), list):
            self.sub_sessions.update(s for s in ids if isinstance(s, str))

    def lines(self, f, fold, start):
        if fold not in (ui._verdict_rows, ui._fold_board):
            return super().lines(f, fold, start)
        for line, record in self._records(f):
            if fold is ui._verdict_rows:
                self._exclude(record)
            if fold is ui._fold_board and (type(record.get("id")) is not int or
                                           (record.get("kind") != "run" and not workbench.thread_messages([record]))):
                self.bad += 1
                continue
            if record.get("type") == "verify" and not isinstance(record.get("run_id"), str):
                self.bad += 1
                continue
            start = fold(start, line)
        return start

    def load_queue(self, root):
        def events():
            for _, row in self._records(queue.qdir(root) / "queue.jsonl"):
                item_event = row.get("ev") in ("add", "update") and isinstance(row.get("id"), str)
                if ((item_event or row.get("ev") == "meta") and ledger._is_finite_num(row.get("ts"))
                        and ("updated" not in row or ledger._is_finite_num(row["updated"]))):
                    yield row
                else:
                    self.bad += 1
        return queue.from_events(root, events())


def _group(row, item):
    status = row["status"]
    if status == "asks":
        return "waiting"
    if status in ("review", "unverified"):
        return "delivered"
    if status in workbench.ATTENTION:
        return "stuck"
    if not row.get("run_id") and item.get("status") == "done" and item.get("verdict") is None:
        return "delivered"
    if status in ("running", "queued") and item.get("status") != "split":
        return status
    return None  # decided, undone, superseded, or a conversation with no open question


def _work(entries):
    # A retry reuses the tag but binds a new run. Count unbound attempts even if
    # the queue item is now closed. Linked checkouts have independent queues.
    earlier = {(e.root, "q:" + e.row["queue_id"]): 0 for e in entries.values() if e.row["source"] == "queue"}
    folded = set()
    for key, entry in entries.items():
        if entry.row["source"] == "run":
            tag = (entry.root, str(entry.record.get("label") or ""))
            if tag in earlier:
                earlier[tag] += 1
                folded.add(key)
    for key, entry in entries.items():
        if key in folded:
            continue
        row, item, rec = entry.row, entry.item or {}, entry.record or {}
        group = _group(row, item)
        if not group:
            continue
        out = {k: row[k] for k in ("source", "status", "title", "worker", "run_id", "queue_id", "facts",
                                   "message_id", "thread", "at") if k in row}
        if row["source"] == "queue" and (count := earlier[entry.root, "q:" + row["queue_id"]]):
            out["facts"] = {**row["facts"], "earlier_attempts": count}
        if isinstance(rec.get("task"), str) and rec["task"]:
            out["task"] = rec["task"]
            out["step"] = rec.get("step")
        result = rec.get("result")
        next_step = result.get("next_step") if isinstance(result, dict) else None
        blocked = item.get("blocked_by")
        if isinstance(blocked, list) and blocked:
            out["blocked_by"] = blocked
        if hint := next_step or item.get("why") or rec.get("error"):
            out["next"] = viewdata._short(str(hint))
        yield dict(out, group=group)


def _checkpoints(root, items, reader):
    """Use the bundled checkpoint reader, with an explicit project (no Git or hub skill invocation)."""
    base = root / ".ccx" / "tasks"
    try:
        if not base.resolve().is_relative_to(root):
            raise ValueError
        folders = sorted(base.iterdir())
    except FileNotFoundError:
        return
    except (OSError, ValueError, RuntimeError):
        reader.bad += 1
        return
    # run_path reads the standalone script without writing a .pyc beside it.
    try:
        cp = runpy.run_path(str(data_dir("skills") / "task-checkpoint" / "scripts" / "checkpoint.py"))
    except (OSError, ValueError, ImportError):
        reader.bad += 1
        return
    linked = {i["task"] for i in items if "task" in i}
    for folder in folders:
        try:
            if not folder.is_dir():
                continue
            for filename in ("plan.json", "lock.json", "progress.jsonl"):
                if not (folder / filename).resolve().is_relative_to(root):
                    raise ValueError
            task = cp["Task"](folder.name, root)
            plan = task.plan
            steps = plan["steps"]
            if not isinstance(steps, list) or not isinstance(plan["title"], str):
                raise ValueError
            if any(s["status"] not in ("done", "doing", "failed", "todo") for s in steps):
                raise ValueError
            state = cp["state_of"](task)
            if state == "interrupted" and any(s["status"] == "doing" for s in steps):
                reader.json_file(folder / "lock.json")  # Task.lock treats damaged JSON as a missing heartbeat
            if state == "finished":
                reader.finished_checkpoints += 1
                continue
            if folder.name in linked:
                continue
            done = sum(s["status"] == "done" for s in steps)
            current = next((s for s in steps if s["status"] in ("failed", "doing")), None)
            current = current or next((s for s in steps if s["status"] == "todo"), {})
            group = {"running": "running", "ready-to-finish": "delivered" if steps else "queued",
                     "paused": "queued" if not done else "stuck"}.get(state, "stuck")
            yield {"source": "checkpoint", "task": folder.name, "title": viewdata._short(plan["title"]),
                   "group": group, "status": state, "done": done, "total": len(steps),
                   "worker": current.get("agent") or plan.get("agent"),
                   "next": current.get("reason") or current.get("title"),
                   "facts": {"state": state, "step": current.get("n")},
                   "_saved": None if state == "running" else _saved_at(task, folder)}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, SystemExit):
            reader.bad += 1


def collect(p, cwd: Path, *, offline=False, refresh=False, exclude_session=None, session_keys=None) -> dict:
    root = runroot.project_root(str(cwd))
    reader = _Reader(p)
    index, entries = workbench.collect(reader, root, days=None, load_queue=reader.load_queue)
    items = list(_work(entries))
    project = viewdata.shown_project(root)
    items.extend(_checkpoints(project, items, reader))
    prs, github, merged_capped = now_github.collect(p, root, items, index["generated"], offline=offline, refresh=refresh)
    items.extend(prs)
    sessions, missing = now_sessions.collect(cwd, root, index["generated"], reader.sub_sessions,
                                             exclude_session=exclude_session, session_keys=session_keys)
    items.extend(sessions)
    _mark_later(items)
    order = {name: n for n, name in enumerate(HEADINGS)}
    items.sort(key=lambda i: (order[i["group"]], -(i.get("at") or 0)))
    stamp = datetime.fromtimestamp(index["generated"], timezone.utc).isoformat(timespec="seconds")
    return {"project": index["projects"][0]["name"], "computed_at": stamp,
            "incomplete": index["incomplete"] + reader.bad + len(missing) + (github in now_github.INCOMPLETE),
            "incomplete_sessions": missing, "github": github, "github_merged_capped": merged_capped,
            "items": items, "notice": NOTICE}


LATER_S = 600   # a run or PR updated this much after a checkpoint's last entry counts


def _saved_at(task, folder) -> float | None:
    """When the checkpoint last recorded progress: its last event's time (`progress.jsonl`). Reading the brief
    rewrites plan.json without new progress, so its mtime is only the fallback when there is no event."""
    try:
        for e in reversed(task.events()):
            if isinstance(ts := e.get("ts"), str):
                return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        return (folder / "plan.json").stat().st_mtime
    except OSError:
        return None


def _mark_later(items):
    """A checkpoint whose last progress came before runs or PRs updated since may no longer say where the work
    stands (#1550): its row gets `later`, how many. Sessions do not count (the one asking is always newer), nor does
    a running checkpoint (its heartbeat is not progress). Unrelated PRs updated since count too: the line says
    "updated since", not "caused by"."""
    work = [i.get("at") for i in items
            if i["source"] in ("run", "github") or (i["source"] == "queue" and i.get("run_id"))]
    for row in items:
        saved = row.pop("_saved", None)
        if row["source"] == "checkpoint" and isinstance(saved, (int, float)):
            if n := sum(isinstance(at, (int, float)) and at > saved + LATER_S for at in work):
                row["later"] = n


def _short(value, size=60):
    text = printed.spaced(str(value)).encode("utf-8", "replace").decode("utf-8")
    return text if len(text) <= size else text[:size - 1] + "…"


def _session_time(row):
    return datetime.fromtimestamp(row["at"], timezone.utc).isoformat(timespec="seconds")


def _line(row):
    if row["source"] == "github":
        return now_github.line(row, _short)
    if row["source"] == "session":
        edit = row["facts"]["edit_call"]
        edits = "edits not read" if edit is None else "signs of file edits" if edit else "no edit call seen"
        return f"- {row['title']} {row['session_id']} · {_session_time(row)} · {edits} · {row['status']}"
    ref = row.get("queue_id") or row.get("run_id") or row.get("task") or f"#{row['message_id']}"
    parts = [f"- {row['source']} {_short(ref, 64)}", _short(row["title"]), row["status"]]
    if row.get("worker"):
        parts.append(_short(row["worker"], 32))
    if "done" in row:
        parts.append(f"{row['done']}/{row['total']} steps")
    if row.get("blocked_by"):
        parts.append("blocked by " + _short(", ".join(map(str, row["blocked_by"]))))
    if row["source"] != "checkpoint" and (facts := row.get("facts")):
        fields = ("execution", "delivery", "check", "review", "decision")
        parts.append(", ".join(f"{k} {_short(facts[k], 24)}" for k in fields) + ", version unknown")
        if count := facts.get("earlier_attempts"):
            parts.append(f"{count} earlier attempt{'s' if count != 1 else ''}")
    if row.get("next"):
        parts.append("next: " + _short(row["next"]))
    if n := row.get("later"):
        parts.append(f"{n} run{'s' if n != 1 else ''} or PR{'s' if n != 1 else ''} updated since its last entry: "
                     "may be out of date")
    return " · ".join(parts)


def _session_summary(sessions, *, details=False):
    counts = Counter(row["worker"] for row in sessions)
    tools = ", ".join(f"{worker} {counts[worker]}" for worker in sorted(counts))
    activity = (", ".join(f"{r['session_id']} {_session_time(r)}" for r in sessions)
                if details else _session_time(sessions[0]))
    edits = sum(r["facts"]["edit_call"] is True for r in sessions)
    unread = sum(r["facts"]["edit_call"] is None for r in sessions)
    known = len(sessions) - unread
    signs = f"{edits} with signs of file edits" if edits else "no edit call seen" if known else ""
    if unread:   # Antigravity's conversations are not read (#1534)
        signs = ", ".join(filter(None, (signs, f"{unread} with edits not read")))
    states = Counter(r["status"].rpartition(", ")[2] for r in sessions if r["status"].startswith("not linked, "))
    if busy := ", ".join(f"{n} {s}" for s, n in sorted(states.items()) if s != "idle"):
        signs += f" ({busy})"
    return f"{HEADINGS['active']} · {tools} · newest {activity} · {signs} · not linked · ccx now --all"


def render(card, show_all=False) -> str:
    n = card["incomplete"]
    status = f"incomplete ({n} record{'s' if n != 1 else ''} unreadable)" if n else "complete"
    missing = card.get("incomplete_sessions")
    if card.get("github") in now_github.INCOMPLETE or missing:
        unit = "record or source" if n == 1 else "records or sources"
        status = f"incomplete ({n} {'unreadable ' if missing else ''}{unit})"
    if missing:
        status += f" · sessions: {', '.join(missing)}"
    if card.get("github") in now_github.INCOMPLETE:
        status += f" · GitHub {card['github']}"
    lines = [f"ccx now · {_short(card['project'])} · {card['computed_at']} · {status}"]
    items = card["items"]
    if not show_all:
        items = [r for r in items if r["group"] != "merged"]
        prs = [r for r in items if r["source"] == "github"]
        if prs:
            # Only fold PRs if showing them individually would crowd out other work.
            if preview := _render(lines.copy(), items, show_all, try_full=True):
                return preview
            items = [r for r in items if r["source"] != "github"]
            counts = Counter(r["group"] for r in prs)
            cancelled = sum(r["facts"]["ci"] == "cancelled" for r in prs)
            note = f"{cancelled} with cancellations · " if cancelled else ""
            lines.append(f"GitHub · {len(prs)} open PRs · {counts['stuck'] - cancelled} failing · {note}"
                         f"{counts['delivered']} awaiting acceptance · ccx now --all")
    return _render(lines, items, show_all)


def _render(lines, items, show_all, *, try_full=False):
    sessions = [] if show_all else [r for r in items if r["source"] == "session"]
    if sessions:
        items = [r for r in items if r["source"] != "session"]
    if not items and not sessions and len(lines) == 1:
        lines.append("No open work found.")
    group = None
    for i, row in enumerate(items):
        more = f"{len(items) - i + len(sessions)} more · ccx now --all"
        extra = [] if row["group"] == group else [HEADINGS[row["group"]]]
        extra.append(_line(row))
        tail = [more] if i + 1 < len(items) or sessions else []
        if not show_all and len("\n".join([*lines, *extra, *tail, NOTICE])) >= LIMIT:
            if try_full:
                return None
            return "\n".join([*lines, more, NOTICE])
        lines.extend(extra)
        group = row["group"]
    if sessions:
        # Spend space on work first. Keep the original in-line IDs and times for a
        # small preview with no deliveries, only when everything fits on the card.
        position = len(lines)
        summary = _session_summary(sessions)
        if len(sessions) <= 2 and group != "delivered":
            detail = _session_summary(sessions, details=True)
            if len("\n".join([*lines, detail, NOTICE])) < LIMIT:
                summary = detail
                if group == "queued":
                    position = lines.index(HEADINGS["queued"])
        if len("\n".join([*lines, summary, NOTICE])) >= LIMIT:
            summary = f"{len(sessions)} more · ccx now --all"
        lines.insert(position, summary)
    return "\n".join([*lines, NOTICE])
