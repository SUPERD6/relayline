"""Fail-closed workspace relay ownership and known ccx writer checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
import uuid

from . import ledger
from .config import paths
from .runners import pid_alive


def known_writers(cwd: Path) -> dict:
    """Inspect only ccx run records, never client homes or private transcripts."""
    live, unreadable, patience = [], 0, ledger.Patience()
    for path in paths().runs.glob("*/run.json"):
        try:
            rec = ledger.read_record(path, patience=patience)
            place = Path(rec.get("cwd") or "").resolve()
            workspace = cwd.resolve()
            # ccx may start inside a repository subdirectory. Stop at another worktree/repo boundary.
            while place != workspace and place != place.parent and not (place / ".git").exists():
                place = place.parent
            if place != workspace or rec.get("state") not in ("running", "starting"):
                continue
            for key in ("ccx_pid", "pid"):
                pid = rec.get(key)
                if pid and pid != os.getpid() and pid_alive(pid):
                    live.append({"run": path.parent.name, "pid": pid})
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            unreadable += 1
    return {"known_live_writers": live, "unreadable_records": unreadable,
            "untracked_native_processes": "Unknown: native Claude/Codex processes and auto-resume cannot be excluded"}


def held(root: Path) -> str | None:
    """What keeps a new writer out of `root`: the claim of a relay another process started (it leaves the claim when it
    is killed, or cannot end its AI). The relay writes no run record, so this file is all there is to see of it."""
    path = root / ".ccx" / "relay" / "workspace.launch-lock"
    try:
        owner = json.loads(path.read_text(encoding="utf-8"))
        if owner.get("pid") == os.getpid():
            return None
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return (f"a relay started an AI in this folder and has not said that it ended ({path}). Look whether it is still "
            "at work; when it is not, remove that file")


class WorkspaceLock:
    """Do not auto-delete stale claims: an orphan child may still own the workspace."""
    def __init__(self, folder: Path):
        self.path = folder / "workspace.launch-lock"
        self.token = uuid.uuid4().hex

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                owner = json.loads(self.path.read_text(encoding="utf-8"))
                status = "active" if pid_alive(owner.get("pid")) else "stale"
            except (OSError, ValueError, TypeError):
                status = "Unknown"
            raise ValueError(f"workspace relay lock is {status}; inspect owner and orphan writers before removing {self.path.name}") from None
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"pid": os.getpid(), "created_at": time.time(), "token": self.token}, stream)

    def release(self) -> None:
        try:
            owner = json.loads(self.path.read_text(encoding="utf-8"))
            if owner.get("token") == self.token:
                self.path.unlink()
        except (OSError, ValueError):
            pass
