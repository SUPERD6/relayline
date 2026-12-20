"""Private receipts for `ccx ui --changes --reader NAME` (#1316). Only explicit acknowledgements write."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from . import desk_events, desk_seen, ledger, oslock, relay_state

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
EVENT = re.compile(r"[0-9a-f]{32}")


def _scratch_roots(p):
    """Like ui.scratch_roots, but don't create tempfile's test file on a cold poll."""
    if tempfile.tempdir is not None:
        candidates = [os.fsdecode(tempfile.tempdir)]
    else:
        # CPython's platform-specific search order, *before* it tries writing. Other interpreters: environment only.
        candidates = (tempfile._candidate_tempdir_list() if hasattr(tempfile, "_candidate_tempdir_list")
                      else [os.getenv(k) for k in ("TMPDIR", "TEMP", "TMP")])
    for name in candidates:
        if name and os.path.isdir(name) and os.access(name, os.W_OK):
            root, hub = Path(name).resolve(), p.hub.resolve()
            return [] if hub.is_relative_to(root) else [root]
    return []


def _store(p, name):
    key = hashlib.sha256(f"{desk_seen.host()}:{name}".encode()).hexdigest()[:32]
    return p.state / "desk-readers" / f"{key}.json"


def _valid(row):
    if not isinstance(row, dict) or set(row) != {"event_id", "state", "marks"}:
        return False
    marks = row["marks"]
    return (isinstance(row["event_id"], str) and EVENT.fullmatch(row["event_id"])
            and row["state"] in ("running", "said_done", "checked", "needs_you", "stuck", "unknown")
            and isinstance(marks, dict) and (not marks or set(marks) == set(desk_seen.FIELDS))
            and all(isinstance(v, str) and v.isascii() for v in marks.values()))


def _read(path):
    """Missing and corrupt records are never trusted. A transient read error must not allow a replacement."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        at, rows = data["at"], data["rows"]
        if (type(data["version"]) is int and data["version"] == 1 and ledger._is_finite_num(at) and isinstance(rows, dict)
                and all(EVENT.fullmatch(k) and _valid(v) for k, v in rows.items())):
            return "ok", at, rows
    except FileNotFoundError:
        return "none", None, {}
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    return "unreadable", None, {}


def _save(path, at, before, updates):
    """Merge specific receipts under a process lock. A slower writer may not roll a newer receipt back."""
    lock = oslock.take(path.with_suffix(".lock"), 2, TimeoutError)
    try:
        status, latest, rows = _read(path)
        if (before and status != "ok") or any(rows.get(k) not in (before.get(k), v) for k, v in updates.items()):
            raise OSError("reader position changed")
        rows.update(updates)
        relay_state.atomic_json(path, {"version": 1, "at": max(latest or at, at), "rows": rows})
    finally:
        oslock.let_go(lock)


def _difference(row, prior):
    if not prior:
        return ["new"], {}, {}
    previous = {"state": "ok", "marks": {row["key"]: prior["marks"]}}
    what, before, after = desk_seen.compare(row, previous) or ([], {}, {})
    if prior.get("state") != row["event"]["state"]:
        what.append("state")
        before["state"], after["state"] = prior.get("state"), row["event"]["state"]
    return what or ["event"], before, after


def report(p, project, days, *, reader, seen, ack, offset, limit):
    # Read the position *before* scanning. Otherwise a slow scan can overwrite a newer receipt already on disk.
    path = _store(p, reader)
    problem = None
    try:
        status, since, receipts = _read(path)
    except OSError as e:
        status, since, receipts, problem = "unreadable", None, {}, type(e).__name__
    index = desk_events.collect(p, project, days, scratch=_scratch_roots(p))
    hits, notes, target = [], [], None
    for row in index["tasks"]:
        event_id = row["event"]["event_id"]
        if event_id == ack:
            target = row
        prior = receipts.get(row["key"])
        if not prior or prior["event_id"] != event_id:
            hits.append((row, _difference(row, prior) if status == "ok" else None))
    if status != "ok":
        notes.append(("No receipts yet." if status == "none" else "Reader receipts could not be read.")
                     + " Listing current items by time, nothing marked as new.")
    # Sorting by the key as well keeps equal timestamps in the same order across calls.
    hits.sort(key=lambda pair: (-(pair[0].get("at") or 0), pair[0]["key"]))
    names = {pr["key"]: pr["name"] for pr in index["projects"]}
    out = desk_seen.page(hits, names, status, since, days, offset, limit, notes)
    out.update(reader=reader, incomplete=index["incomplete"])
    if not (seen or ack):
        if hits:
            out["next"] = ("After delivery, add `--ack EVENT_ID` to the same reader query for one item. "
                           "`--seen` instead acknowledges the page listed by that call.")
        return out
    if problem:
        return {**out, "mark_error": problem}
    if ack:
        if target is None:
            return {**out, "mark_error": "UnknownEvent"}
        selected = [target]
    else:
        selected = [row for row, _ in hits[offset:offset + len(out["changes"])]]
        if not selected:
            return out
    updates = {r["key"]: {"event_id": r["event"]["event_id"], "marks": r["marks"], "state": r["event"]["state"]}
               for r in selected}
    try:
        if any(receipts.get(k) != v for k, v in updates.items()):
            _save(path, index["generated"], receipts, updates)
    except (oslock.Unlockable, OSError) as e:
        return {**out, "mark_error": type(e).__name__}
    return {**out, "marked": True, "acknowledged": [v["event_id"] for v in updates.values()]}
