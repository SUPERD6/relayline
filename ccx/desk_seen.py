"""What happened while the person was away (#1257): the position "last seen on this machine", and what moved since.

The workbench (ccx/workbench.py) gives every row three small fingerprints, `marks`: the decision, the check result and
the changed files. Whoever looks at the list (the page's "all seen" button, or `ccx ui --changes --seen` after the
assistant showed the list to the person) moves this machine's position to now; later, a row is news when it is a piece
that did not exist then, or one of its three fingerprints differs. The row's `revision` is not used: it changes with a
heartbeat or any rewritten field.

The record is one small file, `<hub>/ccx/desk-seen.json`: machine -> project -> {at, marks}. It is the person's, not the
assistant's (the assistants' own cursors, such as memory, the board and handoffs, are separate), and per machine: what
was seen on another machine is not known here. Reading never writes it. A missing or damaged file is "never seen": the
rows are then listed by time with nothing marked new, and the output says so.
"""
from __future__ import annotations

import hashlib
import json
import math
import socket
from pathlib import Path

FILE = "desk-seen.json"
FIELDS = ("decision", "check", "files")        # what a row is compared by; the order they are listed in
SHOWN = 10                                    # items `ccx ui --changes` prints
UNKNOWN = ("?", "unknown")                    # a value that could not be read: never "unchanged"


def host() -> str:
    """This machine, as the record names it (a digest: the hub may be a shared folder)."""
    return hashlib.sha256(socket.gethostname().encode("utf-8", "replace")).hexdigest()[:16]


def store(p) -> Path:
    return p.state / FILE


def _digest(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
                          .encode("utf-8")).hexdigest()[:8]


def _number(x):
    return x if type(x) in (int, float) and math.isfinite(x) else None


def marks(row: dict, rec, end) -> dict:
    """The fingerprints of one workbench row, from fields it already has; a field of the wrong type gives "?"."""
    if row.get("source") == "message":
        return {}
    facts = row.get("facts") if isinstance(row.get("facts"), dict) else {}
    out = {"decision": str(facts.get("decision") or "unknown"), "check": str(facts.get("check") or "unknown")}
    result = rec.get("result") if isinstance(rec, dict) else None
    files = result.get("files_changed", []) if isinstance(result, dict) else [] if result is None else "?"
    if (not isinstance(files, list) or not all(isinstance(f, str) for f in files)
            or not (end is None or isinstance(end, str))):
        out["files"] = "?"
    else:
        out["files"] = f"{len(files)}:{_digest(sorted(files), end)}"
    return out


def _show(field: str, value) -> str:
    """A fingerprint as the person reads it: the check and the decision as they are, files as a count."""
    if field != "files" or value in UNKNOWN or not isinstance(value, str):
        return str(value)
    n = value.split(":", 1)[0]
    return f"{n} file" + ("" if n == "1" else "s")


def read(p) -> tuple[str, dict]:
    """(state, projects) for this machine: state "none" (no file, or nothing for this machine), "unreadable" (the file
    or this machine's part is damaged) or "ok"; projects: key -> {at, marks}, or None for a damaged one."""
    f = store(p)
    if not f.exists():
        return "none", {}
    try:
        hosts = json.loads(f.read_text(encoding="utf-8"))["hosts"]
        mine = hosts.get(host())
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):    # ValueError: bad UTF-8 too
        return "unreadable", {}
    if mine is None:
        return "none", {}
    if not isinstance(mine, dict):
        return "unreadable", {}
    out = {}
    for key, rec in mine.items():
        ok = (isinstance(rec, dict) and _number(rec.get("at")) is not None and isinstance(rec.get("marks"), dict)
              and all(isinstance(m, dict) for m in rec["marks"].values()))
        out[str(key)] = {"at": rec["at"], "marks": rec["marks"]} if ok else None
    return ("ok" if out else "none"), out


def view(state: str, projects: dict, key: str) -> dict:
    """What to compare one project's rows with: {"state", "at", "marks"}. A project this machine has no record of is
    looked at as of the last time anything was seen here, so a project that started meanwhile shows as new."""
    if state == "unreadable":
        return {"state": "unreadable", "at": None, "marks": {}}
    if key in projects:
        mine = projects[key]
        return {"state": "ok", **mine} if mine else {"state": "unreadable", "at": None, "marks": {}}
    seen = [m["at"] for m in projects.values() if m]
    if seen:
        return {"state": "ok", "at": max(seen), "marks": {}}
    return {"state": "unreadable" if projects else "none", "at": None, "marks": {}}


def compare(row: dict, seen: dict):
    """(what, before, now) for one row against its project's record, or None when it is not news."""
    if seen["state"] != "ok":
        return None
    before, now = seen["marks"].get(row.get("key")), row.get("marks")
    if not isinstance(before, dict):
        at = _number(row.get("at"))
        # A piece the record lacks is new only if it is newer than the last look: one that came into the window
        # (a larger --days, a record read for the first time) is old news.
        return (["new"], {}, {}) if at is None or at >= seen["at"] else None
    if not isinstance(now, dict):
        return None
    what, was, is_ = [], {}, {}
    unknown = False
    for field in FIELDS:
        x, y = before.get(field), now.get(field)
        if y is None or x == y:
            continue
        was[field], is_[field] = _show(field, x), _show(field, y)
        if y in UNKNOWN:
            unknown = True
        else:
            what.append(field)
    if unknown:
        what.append("unknown")
    return (what, was, is_) if what else None


def judge(tasks: list[dict], state: str, projects: dict) -> tuple[list[tuple], str]:
    """Each row with what moved since the record ((what, before, now), or None when it is not news), and the
    page-wide state: "ok" when some project has a record here, else "unreadable" or "none"."""
    views, out = {}, []
    for row in tasks:
        v = views.get(row["project"]) or views.setdefault(row["project"], view(state, projects, row["project"]))
        out.append((row, compare(row, v)))
    states = {v["state"] for v in views.values()} or {state}
    return out, "ok" if "ok" in states else "unreadable" if "unreadable" in states else "none"


def mark(p, groups: dict[str, dict], at: float) -> int:
    """Move this machine's position to `at` for each project in `groups` (project key -> {row key: marks}); the
    other projects and machines keep theirs. A damaged file is replaced. Raises OSError when it cannot be written."""
    from .relay_state import atomic_json
    f = store(p)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        hosts = data["hosts"]
        if not isinstance(hosts, dict):
            raise ValueError("hosts")
    except (OSError, ValueError, RecursionError, UnicodeDecodeError, KeyError, TypeError):
        hosts = {}
    mine = hosts.get(host())
    mine = mine if isinstance(mine, dict) else {}
    for key, rows in groups.items():
        mine[key] = {"at": at, "marks": rows}
    hosts[host()] = mine
    atomic_json(f, {"version": 1, "hosts": hosts})
    return sum(len(r) for r in groups.values())


def groups_of(projects: list[dict], tasks: list[dict]) -> dict[str, dict]:
    """The rows of an index as `mark` wants them: every project (an empty one too, so that a first run there is news)."""
    out = {pr["key"]: {} for pr in projects}
    for row in tasks:
        out.setdefault(row["project"], {})[row["key"]] = row.get("marks") or {}
    return out


def _open(row: dict) -> str:
    if row.get("run_id"):
        return f"ccx show {row['run_id']}"
    if row.get("thread"):
        return f"ccx board --all --peek --thread {row['thread']} --cwd {row.get('home')}"
    return f"ccx q ls --cwd {row.get('home')}"


def report(p, index: dict, days: float, *, seen: bool = False) -> dict:
    """The output of `ccx ui --changes`: the rows that are news (at most SHOWN, then the total), or, when this machine
    has no usable record, the latest rows by time with nothing marked. Writes only when `seen` is true, and then
    after it worked out what to show, so a failed write never hides the list."""
    state, projects = read(p)
    judged, status = judge(index["tasks"], state, projects)
    names = {pr["key"]: pr["name"] for pr in index["projects"]}
    if status == "ok":
        hits, note = [(r, h) for r, h in judged if h], None
    else:
        hits = sorted(((r, None) for r, _ in judged), key=lambda x: -(x[0].get("at") or 0))
        note = (("this machine has no record yet of what was last seen: " if status == "none" else
                 "the record of what was last seen on this machine could not be read: ")
                + f"showing the last {days:g} days by time, nothing is marked as new. The position is kept per machine; "
                  "after the list has been shown to the person, `ccx ui --changes --seen` starts it.")
    items = [{"title": r.get("title"), "project": names.get(r["project"]), "what": h[0] if h else [],
              "before": h[1] if h else {}, "now": h[2] if h else {}, "status": r.get("status"), "at": r.get("at"),
              "run_id": r.get("run_id"), "cwd": r.get("home"), "open": _open(r)} for r, h in hits[:SHOWN]]
    out = {"baseline": status, "since": max((m["at"] for m in projects.values() if m), default=None)
           if status == "ok" else None, "days": days, "total": len(hits), "changes": items, "marked": False}
    if note:
        out["note"] = note
    if seen:
        mark(p, groups_of(index["projects"], index["tasks"]), index["generated"])
        out["marked"] = True
    return out
