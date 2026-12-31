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

from . import printed

FILE = "desk-seen.json"
FIELDS = ("decision", "check", "files")        # what a row is compared by; the order they are listed in
SHOWN = 10                                    # items `ccx ui --changes` prints
SLACK = 1.0                                   # board times are whole seconds: one posted in the second of the look is news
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
        return (["new"], {}, {}) if at is None or at >= seen["at"] - (SLACK if row.get("source") == "message" else 0) else None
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


def judge(tasks: list[dict], state: str, projects: dict) -> tuple[list[tuple], str, list[str]]:
    """Each row with what moved since the record ((what, before, now), or None when it is not news), the page-wide
    state ("ok" when some project has a record here, else "unreadable" or "none"), and the projects whose own
    record is damaged (their rows can never show as news until the position is written again)."""
    views, out = {}, []
    for row in tasks:
        v = views.get(row["project"]) or views.setdefault(row["project"], view(state, projects, row["project"]))
        out.append((row, compare(row, v)))
    states = {v["state"] for v in views.values()} or {state}
    bad = sorted(k for k, v in views.items() if v["state"] == "unreadable")
    return out, "ok" if "ok" in states else "unreadable" if "unreadable" in states else "none", bad


def mark(p, groups: dict[str, dict], at: float, at_by: dict | None = None) -> int:
    """Move this machine's position to `at` (or `at_by[project]`) for each project in `groups` (project key -> {row key:
    marks}); the other projects and machines keep theirs. A file that is not there or is damaged is replaced; one that
    cannot be read for another reason (another process has it open) is left alone: OSError, nothing written. Raises
    OSError too when it cannot be written."""
    from .jsonfile import atomic_json
    f = store(p)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        hosts = data["hosts"]
        if not isinstance(hosts, dict):
            raise ValueError("hosts")
    except (FileNotFoundError, ValueError, RecursionError, KeyError, TypeError):    # ValueError: bad UTF-8 too
        hosts = {}
    mine = hosts.get(host())
    mine = mine if isinstance(mine, dict) else {}
    for key, rows in groups.items():
        mine[key] = {"at": (at_by or {}).get(key, at), "marks": rows}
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
    """The command that shows one item. Only what ccx made itself (a run id) or what `printed` says is safe goes into
    it: a thread name is written by agents and may come from a synced board, a folder may have spaces, so the folder is
    always a placeholder for the item's `cwd` field."""
    if row.get("run_id"):
        return f"ccx show {row['run_id']}"
    if row.get("thread"):
        named = printed.option("--thread", str(row["thread"])) or "--thread <thread>"
        return f"ccx board --all --peek {named} --cwd <cwd>"
    return "ccx q ls --cwd <cwd>"


def page(hits, names, status, since, days, offset, limit, notes) -> dict:
    """The same JSON fields and pagination for the person and for named readers."""
    items = [{"title": r.get("title"), "project": names.get(r["project"], r.get("start_project")), "what": h[0] if h else [],
              "before": h[1] if h else {}, "now": h[2] if h else {}, "status": r.get("status"), "at": r.get("at"),
              "run_id": r.get("run_id"), "thread": r.get("thread"), "cwd": r.get("home"), "open": _open(r),
              **r.get("event", {})} for r, h in hits[offset:offset + limit if limit else None]]
    end = offset + len(items)
    left = max(len(hits) - end, 0)
    out = {"baseline": status, "since": since, "days": days, "total": len(hits), "offset": offset, "more": left > 0,
           "remaining": left, "changes": items, "marked": False}
    if left:
        out["next_offset"] = end
        notes = [*notes, f"{left} more are not listed: add `--offset {end}` to list the next page (reading does not move the "
                         "position), and tell the person; after `--seen`, what was not listed stays as news."]
    if notes:
        out["note"] = " ".join(notes)
    return out


def empty_page(out):
    """The offset skipped every unread item. There is nothing on this page to acknowledge."""
    hint = "nothing was listed, so nothing was written. Read again from `--offset 0` without marking."
    out["note"] = (out.get("note", "") + " " + hint).strip()
    out["next_offset"] = 0
    return out


def marked(out, notes, count):
    """Keep the page and counts as listed. A successful write can shift even the first unread item."""
    out["marked"] = True
    if count < out["total"]:
        out["next_offset"] = 0
        left = out["remaining"]
        prefix = f"{left} more are not listed. " if left else ""
        if "reader" not in out:
            prefix += "Only this page was marked, so after `--seen`, what was not listed stays as news. "
        hint = "Read again from `--offset 0` without marking. The unread list may have shifted."
        out["note"] = " ".join([*notes, prefix + hint])


def report(p, index: dict, days: float, *, seen: bool = False, offset: int = 0, limit: int = SHOWN) -> dict:
    """The output of `ccx ui --changes`: the rows that are news (a page of `limit`, 0 = all, starting at `offset`, then
    the total and whether more follow), or, when this machine has no usable record, the latest rows by time with nothing
    marked. Writes only when `seen` is true, and then after it worked out what to show: a failed write still returns the
    list (`marked` false, `mark_error`). `--seen` marks only the rows this call listed; every other news row (before the page,
    after it, or when the page is empty) is left as it was: still news. With no usable record the same holds: the record
    then written has the listed rows, and its position is the time of the oldest unlisted row, so those stay news."""
    state, projects = read(p)
    judged, status, bad = judge(index["tasks"], state, projects)
    names = {pr["key"]: pr["name"] for pr in index["projects"]}
    notes = []
    if status == "ok":
        hits = [(r, h) for r, h in judged if h]
        if bad:
            damaged = ", ".join(sorted(names.get(k) or "?" for k in bad))
            notes.append(f"{len(bad)} project(s) ({damaged}) have a damaged record of the last look and show nothing as new "
                         "until `--seen` writes a new one (`--project DIR` lists one by time).")
    else:
        hits = sorted(((r, None) for r, _ in judged), key=lambda x: -(x[0].get("at") or 0))
        notes.append(("this machine has no record yet of what was last seen: " if status == "none" else
                      "the record of what was last seen on this machine could not be read: ")
                     + f"showing the last {days:g} days by time, nothing is marked as new. The position is kept per machine."
                     + ("" if seen else " After the list has been shown to the person, the same command with "
                        "`--seen` added starts it."))
    since = max((m["at"] for m in projects.values() if m), default=None) if status == "ok" else None
    out = page(hits, names, status, since, days, offset, limit, notes)
    if index.get("incomplete"):
        out["incomplete"] = index["incomplete"]
    if status == "ok" and hits and not seen:        # #1307: without it an assistant showed the list and never marked it
        out["next"] = ("`changes` is what is new since the person last looked on this machine, so do not call it the last "
                       f"{days:g} days (it only looks at most {days:g} days back, `--days`). After showing it to them, run "
                       "the same command with `--seen` added; until then the same items are listed again.")
    if seen:
        listed = {r["key"] for r, _ in hits[offset:offset + len(out["changes"])]}
        if not listed and (hits or (status == "ok" and offset > 0)):
            return empty_page(out)
        groups, at_by = groups_of(index["projects"], index["tasks"]), {}
        if status == "ok":
            for r, _ in hits:                   # not listed by this call (before the page, after it, or an empty page)
                if r["key"] in listed:
                    continue                    # not shown: keep what the record had, and the position it is judged by
                v = view(state, projects, r["project"])
                old = v["marks"].get(r["key"])
                if old is None:
                    groups[r["project"]].pop(r["key"], None)
                else:
                    groups[r["project"]][r["key"]] = old
                at_by[r["project"]] = v["at"]
        else:                                   # no usable record (#1336): nothing in it is believed; only the page is seen
            for r, _ in hits:
                if r["key"] in listed:
                    continue
                groups[r["project"]].pop(r["key"], None)
                at = _number(r.get("at"))
                if at is not None:              # the position is the oldest unlisted row's time: it and newer ones stay news
                    at_by[r["project"]] = min(at, at_by.get(r["project"], at))
        try:
            mark(p, groups, index["generated"], at_by)
            marked(out, notes, len(listed))
        except OSError as e:
            out["mark_error"] = type(e).__name__
    return out
