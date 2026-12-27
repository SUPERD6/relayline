"""Read-only selection of runs waiting for a verdict."""
from __future__ import annotations

import math
import os
import time
from pathlib import Path

from . import ledger
from .config import Paths

_WINDOWS = os.name == "nt"


def matches(record: dict, project: str | None, state: str | None) -> bool:
    """Project is an exact folder name or path; state is the result status."""
    if project:
        cwd = record.get("cwd")
        if not cwd:
            return False
        try:
            from .runroot import project_root
            root = project_root(str(Path(cwd).resolve()))
            if root is None:
                return False
            target = Path(project).resolve()
            # Names intentionally select every matching project; a full path disambiguates.
            name, wanted = root.name, project
            actual_path, wanted_path = str(root.resolve()), str(target)
            if _WINDOWS:
                name, wanted = name.casefold(), wanted.casefold()
                actual_path, wanted_path = actual_path.casefold(), wanted_path.casefold()
            if wanted != name and wanted_path != actual_path:
                return False
        except (OSError, ValueError, RuntimeError, TypeError):
            return False
    status = (record.get("result") or {}).get("status") or record.get("status") or record.get("state")
    return not state or status == state


def pending(p: Paths, days: float = 7, project: str | None = None,
            state: str | None = None, include_evals: bool = False, *, counts: dict | None = None) -> list[dict]:
    """Finished, unjudged runs; days=0 removes the age limit. Report unreadable records, and how many matching
    runs the age window hid (`older`, `oldest`), in counts."""
    if not math.isfinite(days) or days < 0:
        raise ValueError("--days must be a finite non-negative number (0 = all history)")
    since = time.time() - days * 86400 if days else float("-inf")
    if counts is None:
        counts = {}
    counts["unreadable"] = 0
    events = {}
    for row in ledger.rows(p):
        if row.get("type") in ("verify", "dismiss"):
            events[row.get("run_id")] = row
    out = []
    older, oldest = 0, None
    project_match: dict[str, bool] = {}
    from .transcript import masked
    for file in p.runs.glob("*/run.json"):
        try:
            rec = ledger.read_record(file)
        except (OSError, ValueError):
            counts["unreadable"] += 1
            continue
        if not isinstance(rec, dict):
            counts["unreadable"] += 1
            continue
        rid = rec.get("run_id")
        if not rid or rec.get("state") == "running" or rec.get("ephemeral"):
            continue
        if rec.get("verdict") or rec.get("dismissed") or rid in events:
            continue
        if not include_evals and (ledger.is_eval(rec) or str(rec.get("label") or "").startswith(
                ("review:", "quota-probe", "handoff-from-transcript"))):
            continue
        ts = float(rec.get("ts") or 0)
        if not matches(rec, None, state):
            continue
        if project:                         # same cwd, same answer: resolve each folder once, not once per run
            key = repr(rec.get("cwd"))
            if key not in project_match:
                project_match[key] = matches(rec, project, None)
            if not project_match[key]:
                continue
        if ts < since:                      # only the age window hides it: count it so the output can say so
            older += 1
            if ts > 0:                      # a record with no timestamp has no date to show
                oldest = ts if oldest is None else min(oldest, ts)
            continue
        result = rec.get("result") or {}
        out.append({"run_id": rid, "ts": rec.get("ts"), "cwd": rec.get("cwd"),
                    "state": result.get("status") or rec.get("status") or rec.get("state"),
                    "kind": rec.get("kind"), "label": rec.get("label") or "",
                    "summary": masked(result.get("summary") or "")[:400]})
    if older:                               # same unjudged runs, just before the window; absent when there are none
        counts["older"] = older
        if oldest is not None:
            counts["oldest"] = time.strftime("%Y-%m-%d", time.localtime(oldest))
    return sorted(out, key=lambda r: (float(r.get("ts") or 0), r["run_id"]), reverse=True)
