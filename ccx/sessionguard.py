"""Serialize archival with restoration and publication of a continuing run, and (#1216) hold a session for the one
ccx process that is continuing it."""
import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from threading import local

from . import oslock
from .oslock import wait_lock as _lock  # not from ability: that would import it (and more) for one lock, #1527
from .jsonfile import atomic_json

_held = local()


@contextmanager
def lock(p, timeout=60):
    key = p.state.resolve()
    held = getattr(_held, "paths", set())
    if key in held:
        yield
        return
    with _lock(p, name="archive.lock", timeout=timeout):
        _held.paths = held | {key}
        try:
            yield
        finally:
            _held.paths = held


def guarded(fn):
    from functools import wraps
    @wraps(fn)
    def call(p, *args, **kwargs):
        with lock(p):
            return fn(p, *args, **kwargs)
    return call


def _has_none_of(folder: str, sessions: list[bytes]) -> bool:
    """Surely no running run of one of these sessions, without taking its record apart: it names none of them, and there
    is no sign that its run is at work (the rule of _look_for_undo: then it does not matter whether it can be read)."""
    from .recover import STALE_SEC
    try:
        with open(folder + "/run.json", "rb", buffering=0) as f:
            text = f.readall()
        if any(s in text for s in sessions):
            return False
        return abs(time.time() - os.stat(folder + "/beat").st_mtime) > STALE_SEC
    except FileNotFoundError:
        return True
    except OSError:
        return False


def running_sessions(p, patience=None, of=None):
    """(the sessions running runs work in, the runs that may be at work and whose record cannot be read: which session
    is theirs is not known, the other runs whose record cannot be read). #1634. Whether such a run may be at work is
    judged as `ccx undo` does (_look_for_undo). `of`: only these sessions are asked about; others, and runs of the third
    kind, may then be left out."""
    from . import ledger
    from .recover import _look_for_undo
    sessions, unsure, quiet, patience = set(), [], [], patience or ledger.Patience()
    of = [s.encode() for s in of] if of and all(re.fullmatch(r"[\w-]{8,}", s, re.A) for s in of) else None
    files = ledger.record_files(p) if not of else []
    if of and (runs := p.runs).exists():
        files = [runs / d / "run.json" for d in sorted(os.listdir(runs)) if not _has_none_of(f"{runs}{os.sep}{d}", of)]
    for f in files:
        record, may_run = _look_for_undo(f.parent, patience)
        if may_run:
            unsure.append(f.parent.name)
        elif record is None:
            record, why = ledger.look_record(f, 0)
            if why in (ledger.REFUSED, ledger.DAMAGED):
                quiet.append(f.parent.name)
        if record and record.get("state") == "running":
            used = [record.get("session_id"), *(a.get("session_id") for a in ledger.attempts_of(record))]
            sessions.update(sid for sid in used if sid and isinstance(sid, str))
    return sessions, unsure, quiet


# ---- #1216: one ccx at a time in a session, from before a run that continues it prepares until that run returns
# An OS file lock shared with #1212's landing() (ccx/oslock.py): it waits a moment only (LOCK_WAIT_S, so a short look
# by another process is outlasted, not a run), and a file system that takes no locks at all is told apart from a lock
# another process holds. The system lets go of it when the process ends however it ends, so a ccx that
# crashed or was killed never keeps anyone out and no process id is trusted for it. A process holds a session once
# however often it asks (a review fix round inside its run, queue lanes in threads): only another process is turned
# away.
LOCK_WAIT_S = 1.0
FOLDER = "folder:"                    # what a key begins with that is a folder's (ccx/folderhold.py), not a session's
_sessions: dict = {}                  # key -> [the open lock file, how many holds of this process]
_sessions_guard = threading.Lock()


class SessionHeld(Exception):
    """Another ccx process holds the session (hold_session); the text says who and what to do."""


_Unlockable = oslock.Unlockable
_unlock = oslock.let_go


def _session_name(key: str) -> str:
    return "session-locks/" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24] + ".lock"


def _take(p, key: str, wait: float):
    """The open, locked file of `key`; SessionHeld when another process holds it after `wait` seconds; _Unlockable
    when the file cannot be made or written, or this file system refuses locks (oslock.take)."""
    return oslock.take(p.state / _session_name(key), wait, lambda: SessionHeld(_session_holder(p, key)))


def _session_holder(p, key: str) -> str:
    from .runners import pid_alive
    try:
        w = json.loads((p.state / (_session_name(key) + ".who")).read_text(encoding="utf-8"))
        pid = int(w["pid"])
        if not pid_alive(pid):               # a note a killed holder left: never name a process that is gone
            raise ValueError("gone")
        about = (f" (process {pid}, {' '.join(str(w['what']).split())[:120]}, since "
                 f"{time.strftime('%H:%M:%S', time.localtime(float(w['since'])))})")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        about = ""
    if key.startswith(FOLDER):
        return (f"another ccx{about} is going on with the work in {key[len(FOLDER):]} right now: two at once would "
                "undo each other's edits. Wait until it has finished (`ccx now` lists it), then look at what is left. "
                "Its hold ends when that process ends, however it ends.")
    return (f"another ccx{about} is starting or running a run in that session right now: two at once would both "
            "work in the same conversation and folder. Wait until it has finished (`ccx show RUN --wait` follows it "
            "once it has its record), then try again. Its hold ends when that process ends, however it ends.")


def hold_session(p, key: str, what: str):
    """Hold `key` (a session id, or `run:<id>` for a run that never had one) for this process until the returned
    function is called. Raises SessionHeld when another process holds it. Where nothing can be locked (the lock file
    cannot be made, or the file system refuses locks), nothing is held and the run goes on as before this guard: the
    returned function's `not_held` then says why (None otherwise)."""
    with _sessions_guard:
        mine = _sessions.get(key)
        if mine:
            mine[1] += 1
        else:
            try:
                f = _take(p, key, LOCK_WAIT_S)
            except _Unlockable as e:
                def nothing():
                    return None
                nothing.not_held = str(e)
                return nothing
            _sessions[key] = [f, 1]
            try:
                atomic_json(p.state / (_session_name(key) + ".who"),
                            {"pid": os.getpid(), "since": time.time(), "what": what}, cache=True)
            except OSError:
                pass                     # only who to name to the one turned away; the lock itself is the truth
    done = []

    def release():
        if done:
            return
        done.append(True)
        with _sessions_guard:
            mine = _sessions.get(key)
            if not mine:
                return
            mine[1] -= 1
            if mine[1] > 0:
                return
            del _sessions[key]
            try:
                (p.state / (_session_name(key) + ".who")).unlink()
            except OSError:
                pass
            _unlock(mine[0])
    release.not_held = None
    return release


def held_elsewhere(p, key: str) -> str | None:
    """What hold_session would say now, without keeping the session: None when no other process holds it (or nothing
    can be locked here)."""
    with _sessions_guard:
        if key in _sessions:
            return None
        if not (p.state / _session_name(key)).exists():
            return None                  # never held by anyone: nothing to look at, and no file made by looking
        try:
            _unlock(_take(p, key, LOCK_WAIT_S))
        except SessionHeld as e:
            return str(e)
        except _Unlockable:
            return None
    return None


CLAIM_MAX_AGE_SEC = 1800    # a claim is read only this long: guards against a reused pid being "alive" for ever


def _claim_file(p, session_id: str) -> Path:
    return p.state / "session-claims" / (re.sub(r"[^\w.-]", "_", session_id)[:120] or "_")


def _record_of_pid(p, pid: int, scan: int = 300) -> bool:
    """Has a run of this ccx process written its ccx_pid into run.json yet (delegate.on_start)? From then on
    delegate._busy() sees the session while the run works, and the claim is no longer read."""
    from . import ledger
    from .runners import same_process
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return False
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json") or {}
            # #1045: a leftover record whose number the claimant took over later is not this process's record
            if rec.get("ccx_pid") == pid and same_process(pid, rec.get("ccx_start")):
                return True
        except (OSError, ValueError):
            continue
    return False


def foreign_claim(p, session_id: str) -> int | None:
    """The pid of another live ccx process whose claim on this session still counts (see claim_session in
    commands/common.py), else None. Reads only: no lock, nothing written, and a missing or broken claim counts as none."""
    from .runners import pid_alive
    try:
        c = json.loads(_claim_file(p, session_id).read_text(encoding="utf-8"))
        other, ts = int(c["pid"]), float(c["ts"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None                                     # none, or broken: as none
    # a pid no process can have is broken too: pid_alive raises on a huge one, and POSIX kill(-1, 0) says "alive"
    if (0 < other < 2 ** 31 and other != os.getpid() and time.time() - ts < CLAIM_MAX_AGE_SEC and pid_alive(other)
            and not _record_of_pid(p, other)):
        return other
    return None
