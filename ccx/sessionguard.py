"""Serialize archival with restoration and publication of a continuing run, and (#1216) hold a session for the one
ccx process that is continuing it."""
import hashlib
import json
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from threading import local

from . import oslock
from .oslock import wait_lock as _lock  # not from ability: that would import it (and more) for one lock, #1527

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


def start(p, record, publish):
    """Serialize resume startup when possible; a busy archive must not fail work."""
    from . import archive
    if not record.get("session_id"):
        publish()
        return
    with ExitStack() as scope:
        try:
            scope.enter_context(lock(p))
        except TimeoutError:
            record["archive_restore_lock_timeout"] = True
            # Fall back to the original unsynchronized, best-effort restore.
            # Nested bring_back/restore guards must not wait for the same lock
            # again. Restore the thread-local state even when publish fails.
            held = getattr(_held, "paths", set())
            _held.paths = held | {p.state.resolve()}
            scope.callback(setattr, _held, "paths", held)
        if record.get("session_id"):
            try:
                archive.bring_back(p, record["session_id"], agent=record.get("agent") or record.get("to"))
            except Exception:  # preserve the resume's existing best-effort restoration
                pass
        publish()


def running_sessions(p, patience=None):
    """(the sessions running runs work in, the runs that may be at work and whose record cannot be read: which session
    is theirs is not known, the other runs whose record cannot be read). #1634. Whether such a run may be at work is
    judged as `ccx undo` does (_look_for_undo)."""
    from . import ledger
    from .workspace import _look_for_undo
    sessions, unsure, quiet, patience = set(), [], [], patience or ledger.Patience()
    for f in ledger.record_files(p):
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
                (p.state / (_session_name(key) + ".who")).write_text(
                    json.dumps({"pid": os.getpid(), "since": time.time(), "what": what}), encoding="utf-8")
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
