"""Serialize archival with restoration and publication of a continuing run, and (#1216) hold a session for the one
ccx process that is continuing it."""
import hashlib
import json
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from threading import local

from . import ability
from .ability import _lock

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
                archive.bring_back(p, record["session_id"])
            except Exception:  # preserve the resume's existing best-effort restoration
                pass
        publish()


def running_sessions(p):
    from . import ledger
    sessions = set()
    for f in p.runs.glob("*/run.json"):
        try:
            record = ledger.read_record(f)
        except (OSError, ValueError):
            continue
        if record.get("state") == "running":
            if record.get("session_id"):
                sessions.add(record["session_id"])
            sessions.update(a["session_id"] for a in record.get("attempts", []) if a.get("session_id"))
    return sessions


# ---- #1216: one ccx at a time in a session, from before a run that continues it prepares until that run returns
# The OS lock of the ability table (ability._lock, looked up there each time: apart from the name archive.lock uses
# above), as #1212's landing(): the system lets go of it when the process ends however it ends, so a ccx that crashed
# or was killed never keeps anyone out and no process id is trusted for it. A process holds a session once however
# often it asks (a review fix round inside its run, queue lanes): only another process is turned away.
_sessions: dict = {}                  # key -> [ExitStack holding the lock, how many holds of this process]
_sessions_guard = threading.Lock()


class SessionHeld(Exception):
    """Another ccx process holds the session (hold_session); the text says who and what to do."""


def _session_name(key: str) -> str:
    return "session-locks/" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24] + ".lock"


def _session_holder(p, key: str) -> str:
    try:
        w = json.loads((p.state / (_session_name(key) + ".who")).read_text(encoding="utf-8"))
        pid = int(w["pid"])
        about = (f" (process {pid}, {' '.join(str(w['what']).split())[:120]}, since "
                 f"{time.strftime('%H:%M:%S', time.localtime(float(w['since'])))})")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        about = ""
    return (f"another ccx{about} is starting or running a run in that session right now: two at once would both "
            "work in the same conversation and folder. Wait until it has finished (`ccx show RUN --wait` follows it "
            "once it has its record), then try again. Its hold ends when that process ends, however it ends.")


def hold_session(p, key: str, what: str):
    """Hold `key` (a session id, or `run:<id>` for a run that never had one) for this process until the returned
    function is called. Raises SessionHeld when another process holds it. A hub where the lock file cannot be made
    (OSError) holds nothing: the run goes on as before this guard."""
    with _sessions_guard:
        mine = _sessions.get(key)
        if mine:
            mine[1] += 1
        else:
            stack = ExitStack()
            try:
                (p.state / "session-locks").mkdir(parents=True, exist_ok=True)
                stack.enter_context(ability._lock(p, name=_session_name(key), timeout=0))
            except TimeoutError:
                raise SessionHeld(_session_holder(p, key)) from None
            except OSError:
                return lambda: None
            _sessions[key] = [stack, 1]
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
            mine[0].close()
    return release


def held_elsewhere(p, key: str) -> str | None:
    """What hold_session would say now, without keeping the session: None when no other process holds it."""
    with _sessions_guard:
        if key in _sessions:
            return None
    try:
        with ability._lock(p, name=_session_name(key), timeout=0):
            return None
    except TimeoutError:
        return _session_holder(p, key)
    except OSError:
        return None
