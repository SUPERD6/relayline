"""One merge or undo at a time in a project: the lock `ccx q accept`, `ccx autonomy merge --apply` and `ccx undo
--apply` hold while they change what the project has checked out (#1212, #1234)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import oslock
from .config import Paths
from .gitpaths import canonical
from .jsonfile import atomic_json
from .runners import pid_alive

LANDING_WAIT_S = 1.0       # only long enough to outlast a dry run's look (landing_busy), not another merge
LOOK_WAIT_S = 0.25         # a dry run's look: long enough to outlast another look, never a merge
_Unlockable = oslock.Unlockable           # the lock itself is ccx/oslock.py, shared with sessionguard (#1213 #1216)
_let_go = oslock.let_go


class Busy(Exception):
    """#1212: another merge into the same working tree is under way; nothing was done."""


class NoLock(Busy):
    """Nothing can be locked here (a read-only hub, a file system without locks)."""


def _landing_name(top: Path) -> str:
    key = os.path.normcase(str(canonical(top)))
    return "land-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16] + ".lock"


@contextmanager
def copy_lock(p: Paths, wt: Path):
    """Serialize publication of a write continuation with automatic merges of this worktree. Take before
    verdict and archive locks. Never wait while holding another lock. A merge never proceeds without this one, so where
    nothing can be locked (NoLock) a continuation has none to wait for."""
    try:
        lock = oslock.take(p.state / ("publish-" + _landing_name(wt)), 0,
                           lambda: Busy("a run is starting or merging in this copy; retry when it has finished"))
    except oslock.Unlockable as e:
        raise NoLock(f"cannot lock this copy ({e}); retry when it can be locked") from e
    try:
        yield
    finally:
        oslock.let_go(lock)


def _take_landing(p: Paths, name: str, wait: float):
    """The open, locked lock file; Busy when another process holds it after `wait` seconds; _Unlockable when the file
    cannot be made, opened or written, or this file system refuses locks."""
    return oslock.take(p.state / name, wait, lambda: Busy(_holder(p, name)))


@contextmanager
def landing(p: Paths, top: Path, what: str):
    """#1212: one merge at a time into the branch checked out at `top` (a working tree's top folder): `ccx q accept`
    (also the workbench's Merge button, which runs it) and `ccx autonomy merge --apply`. Without it, a second accept
    saw the first one's merge while that one's joint check was still running, recorded it as accepted, and the first
    then took it back. An OS file lock in the hub (as the ability table's): the system lets go of it when the process
    ends however it ends, so a killed holder never blocks later merges and no process id is ever trusted. Raises Busy
    instead of waiting for the other one: a joint check can hold it for many minutes (check_timeout_sec), and what
    the other one landed has to be judged again anyway. Where nothing can be locked (the hub is read-only, the file
    system refuses locks) the merge goes on as before this lock: it yields why, else None. `what`: said to the one
    turned away."""
    name = _landing_name(top)
    try:
        f = _take_landing(p, name, LANDING_WAIT_S)
    except _Unlockable as e:
        yield (f"the merge lock could not be taken here ({e}), so this ran without it: do not start two "
               "accepts or merges in this project at once (没能加锁，照旧运行：别同时开两个验收或合并)")
        return
    who = p.state / (name + ".who")      # only told to the one turned away; the lock itself is the truth
    try:
        try:
            atomic_json(who, {"pid": os.getpid(), "since": time.time(), "what": what}, cache=True)
        except OSError:
            pass
        yield None
    finally:
        try:
            who.unlink()
        except OSError:
            pass
        _let_go(f)


def landing_busy(p: Paths, top: Path) -> str | None:
    """What landing() would say now, without keeping it (for a dry run); None when nothing holds it, or when it cannot
    be looked at (a read-only hub, a file system without locks): a look never fails for that. Creates nothing: with
    no lock file yet, nobody can hold it (a dry run writes no hub files)."""
    name = _landing_name(top)
    if not (p.state / name).exists():
        return None
    try:
        _let_go(_take_landing(p, name, LOOK_WAIT_S))
    except Busy as e:
        return str(e)
    except _Unlockable:
        return None
    return None


def _holder(p: Paths, name: str) -> str:
    try:
        w = json.loads((p.state / (name + ".who")).read_text(encoding="utf-8"))
        if not pid_alive(int(w["pid"])):    # a note left by a killed holder: only who to name, never who holds it
            raise ValueError("gone")
        about = (f" ({' '.join(str(w['what']).split())[:120]}, process {int(w['pid'])}, since "
                 f"{time.strftime('%H:%M:%S', time.localtime(float(w['since'])))})")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        about = ""
    return (f"another merge into this project is under way{about} (另一个验收或合并正在进行): nothing was done here; "
            "wait until it has finished, then look again. When no ccx is running any more, its hold went with it")
