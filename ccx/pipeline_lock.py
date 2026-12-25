"""One ccx process at a time runs a `ccx way --preset` pipeline: the lock a fresh run (ccx/pipeline.py) and every
`ccx resume` (ccx/pipeline_resume.py) take, and who holds it now, which `ccx stop` asks (#917 §6)."""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path

from . import oslock
from .jsonfile import atomic_json

LOCK_FILE = "run.lock"          # an OS lock (oslock) held by the one ccx process that runs the pipeline now
WHO_FILE = "run.lock.who"       # who that is, for the one turned away; the lock itself is the truth
LOCK_WAIT_S = 1.0               # outlasts `ccx stop` looking at the lock, not a run


class Busy(ValueError):
    """Another ccx process runs this pipeline now (#917 §6: two at once would run each stage twice)."""


class _Taken(Exception):
    pass


def _who(folder: Path) -> dict:
    try:
        w = json.loads((folder / WHO_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pid": None}
    return w if isinstance(w, dict) else {"pid": None}


def _holder(folder: Path) -> dict | None:
    """Who runs the pipeline now (its note), or None when nobody does. The OS lets go of the lock when its process
    ends however it ends, so a ccx that was killed never keeps anyone out."""
    f = folder / LOCK_FILE
    if not f.exists():
        return _unlocked(folder)        # a ccx that could not even make the lock file may still run it
    try:
        oslock.let_go(oslock.take(f, 0, _Taken))
    except _Taken:
        return _who(folder)
    except oslock.Unlockable:
        return _unlocked(folder)
    return None


def _unlocked(folder: Path) -> dict | None:
    """Where no lock can be taken: the note of a ccx that runs it without one, if that process still lives ("unsure":
    it cannot be confirmed), else None (#1256)."""
    from .runners import proc_start
    w = _who(folder)
    if not w.get("no_lock") or not isinstance(w.get("pid"), int):
        return None
    if w.get("host") not in (None, socket.gethostname()):
        return {**w, "unsure": True}
    if w.get("start") and proc_start(w["pid"]) != w["start"]:
        return None                    # that process has ended (its number is gone or taken by another)
    return {**w, "unsure": True}       # alive, or this platform cannot say


class _Lock:
    """One ccx process at a time runs a pipeline: a fresh run and every `ccx resume` take this, and a second one is
    refused (Busy) instead of running the same stages again beside it. An OS lock (ccx/oslock.py, as the merge and
    session locks): nothing is taken over by hand, so two that find one left behind cannot both get it. Where this
    file system takes no locks, it goes on without one and says so (`not_held`)."""

    def __init__(self, folder: Path, wid: str):
        self.folder, self.f, self.wid, self.fh, self.not_held = folder, folder / LOCK_FILE, wid, None, None

    def _busy(self) -> Busy:
        held = _who(self.folder)
        pid = held.get("pid")
        where = "" if held.get("host") in (None, socket.gethostname()) else f" on {held['host']}"
        return Busy(f"pipeline {self.wid} is already running (ccx process {pid or '?'}{where}): only one ccx runs it "
                    f"at a time, so nothing was started here. Wait for it to end, or stop it with `ccx stop "
                    f"{self.wid}`, then `ccx resume {self.wid}`")

    def __enter__(self):
        from .runners import proc_start
        me = {"pid": os.getpid(), "start": proc_start(os.getpid()), "host": socket.gethostname(), "since": time.time()}
        try:
            self.fh = oslock.take(self.f, LOCK_WAIT_S, self._busy)
        except oslock.Unlockable as e:
            self.not_held = (f"no lock: the pipeline's lock could not be taken here ({e}), so a second `ccx resume` "
                             "of it would not be turned away, and `ccx stop` cannot be sure whether it still runs")
            me["no_lock"] = True       # `ccx stop` reads it: "cannot tell", not "not running" (#1256)
        try:
            atomic_json(self.folder / WHO_FILE, me)
            self.wrote = True
        except OSError:
            self.wrote = False
        return self

    def __exit__(self, *exc):
        if getattr(self, "wrote", False):
            try:
                (self.folder / WHO_FILE).unlink()
            except OSError:
                pass
        if self.fh is not None:
            oslock.let_go(self.fh)
            self.fh = None
        return False
