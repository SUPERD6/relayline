"""What a piece of the queue keeps in its run's folder once its AI has ended: how the files are and what the AI answered,
then what the check said. When ccx is gone while the check or the review runs, `ccx q resume` takes it up from here
(delegate.finish_cut_off): the check is run, or only the review made, and no AI writes the same work once more.

It counts only for a run that was cut off right there, and only while the files are as they were kept."""
from __future__ import annotations

import json
import os
from contextlib import suppress
from pathlib import Path

from .jsonfile import atomic_json, read_json
from .owed import AGAIN
from .stillthere import git
from .workspace import full_tree

NAME = "ai_ended.json"
LOOK_S = 60                     # git's calls about the files together: a folder that takes longer is not kept


def write(run_dir: Path, record: dict, req, cwd: Path, *, tree: str | None = None, **more) -> None:
    """Never raises: without it the piece goes on as one that was cut off in the middle of its work."""
    with suppress(Exception):
        if tree := tree or full_tree(cwd, timeout=LOOK_S):
            atomic_json(run_dir / NAME, {"tree": tree, "asked": os.path.abspath(req.cwd), "again": {k: getattr(req, k) for k in AGAIN},
                                         "record": json.loads(json.dumps(record, default=str)), **more})
            return
    drop(run_dir)


def drop(run_dir: Path) -> None:
    with suppress(OSError):
        (run_dir / NAME).unlink(missing_ok=True)


def read(run_dir: Path) -> dict:
    return read_json(run_dir / NAME)[0] or {}


def of(run_dir: Path, rec: dict) -> dict:
    """What was kept of this run, {} when it does not fit: it was not cut off there, was stopped, or the files changed since."""
    kept = read(run_dir)
    was = kept.get("record")
    if (not isinstance(was, dict) or (rec.get("state"), rec.get("kind")) != ("interrupted", "interrupted")
            or rec.get("stop_requested") or (run_dir / "stop.request").exists() or rec.get("verdict") or rec.get("dismissed")
            or len(was.get("attempts") or []) != len(rec.get("attempts") or [])):
        return {}
    return kept if end(kept, Path(str(rec.get("cwd") or "?"))) else {}


def end(kept: dict, cwd: Path) -> str | None:
    """The files as they are now, None when they are not those that were kept. A check that was cut off, or ran since, may have
    left new files, as it may in a run that came to its end."""
    with suppress(Exception):
        now = full_tree(cwd, timeout=LOOK_S) if cwd.is_dir() else None
        if now == kept["tree"]:
            return now
        if now and not kept.get("checked"):
            rc, rows = git(cwd, "diff-tree", "-r", "--no-renames", "--name-status", kept["tree"], now)
            if rc == 0 and all(row.startswith("A\t") for row in rows.splitlines()):
                return now
    return None
