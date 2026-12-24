"""Jobs an AI asked for over MCP (ccx/mcp_jobs.py) that are not started until the person agrees, kept where ccx itself can
see them: `<hub>/ccx/put-off/<id>.json`.

The job waits in the connection's own database, which only the AI that asked knows the place of; without this file neither
`ccx now` nor the web page could tell the person about it. The database stays the truth: a file whose job was started,
withdrawn or turned down since says nothing any more, and the next `keep` removes it."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path

from .gitpaths import worktree_repo
from .handoff_store import DATABASE, open_db
from .tailread import write_json

FOLDER = "put-off"
DAYS = 3                    # as long as the connection itself follows a job that waits (nested.DAYS)


def keep(p, state: Path, room: str, rid: str, project: Path, who: str, title: str, refusal: dict,
         folder=None) -> None:
    """`folder`: where the job would work when it goes on from another one, which can be a repository of its own inside the
    project. `refusal`: what the AI was told, for its words on what the person has to do. A hub that cannot be written to does
    not stop the answer to the AI, which still says it."""
    for f in _files(p):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            row = json.loads(f.read_text(encoding="utf-8"))
            if _old(row) or _place(row).exists() and not _waits(row):       # a disk that is away just now is not an answer
                f.unlink()
    with contextlib.suppress(OSError, RuntimeError):         # its own copy can be removed since; the stop is the repository's
        folder = worktree_repo(folder) or folder
    write_json(p.state / FOLDER / f"{rid}.json", {
        "id": rid, "state": str(state), "room": room, "project": str(project), "who": who, "title": title, "at": time.time(),
        "folder": folder and str(folder),
        **{k: refusal.get(k) for k in ("why", "only_the_person")}, "rules": bool(refusal.get("rules"))}, cache=False)


def _files(p) -> list[Path]:
    return sorted((p.state / FOLDER).glob("*.json")) if (p.state / FOLDER).is_dir() else []


def _place(row: dict) -> Path:
    return Path(row["state"]) / DATABASE


def _old(row: dict) -> bool:
    return not time.time() - row["at"] < DAYS * 86400


def _waits(row: dict) -> bool:
    """Does the connection's database still say so? A database that cannot be read just now does not make it settled; one
    that is not there does for now, since nobody can start the job."""
    if _old(row) or not _place(row).exists():
        return False
    try:
        db = open_db(Path(row["state"]), "ro", 0.1)          # a session's start waits for this
    except (OSError, sqlite3.Error):
        return True
    try:
        return db.execute("SELECT 1 FROM waiting WHERE room=? AND run_id=? AND withdrawn=0 AND refused IS NULL AND run_id NOT "
                          "IN (SELECT run_id FROM jobs) AND run_id NOT IN (SELECT run_id FROM states WHERE room=? AND "
                          "state<>'needs the person')", (row["room"], row["id"], row["room"])).fetchone() is not None
    except sqlite3.Error:
        return True
    finally:
        db.close()


def waiting(p) -> tuple[list[dict], int]:
    """(the jobs that wait for the person, how many files could not be read). Reads only."""
    out, bad = [], 0
    for f in _files(p):
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
            if not all(isinstance(row[k], str) for k in ("id", "state", "room", "project", "who", "title")) \
                    or type(row["at"]) not in (int, float):
                raise ValueError("not a job")
            if _waits(row):
                out.append(row)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
            bad += 1
    return out, bad
