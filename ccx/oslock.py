"""An OS file lock that waits a moment only, shared by #1212's merge lock (landing.landing) and #1216's session lock
(sessionguard.hold_session). The system lets go of it when the process ends however it ends, so a killed holder never
keeps anyone out and no process id is trusted for it. A lock another process holds is told apart from one that cannot
be taken at all (the file cannot be made or written, or the file system refuses locks): the caller goes on without it
then and says so. Each caller keeps its own wait, wording and note of who holds it. `wait_lock` below (the ability
table's, also taken for the ledger, hook errors, archiving and workbench.lock in workbench_actions; ability._lock
is the same function) is a separate one: it waits up to its timeout and raises TimeoutError, with no Unlockable.
It lives here, not in ability, so that taking it does not import ability and the web UI (#1527)."""
import errno
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# What locking a byte another process holds raises: Windows _locking (EACCES, EDEADLOCK), POSIX flock (EWOULDBLOCK).
# Anything else (ENOLCK, EOPNOTSUPP on a file system without locks, a read-only hub) means "cannot lock here".
HELD_ERRNOS = {e for e in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLK", None),
                           getattr(errno, "EDEADLOCK", None)) if e is not None}


class NoLocks(TimeoutError):
    """`wait_lock`: this file system refuses locks, so the wait ended at once. A TimeoutError: what a caller does when
    the lock stays busy is right here as well."""


class Unlockable(Exception):
    """The lock file could not be made, written or locked for a reason other than another holder (the text says
    which)."""


class Busy(RuntimeError):
    """`hold`: another process held the lock for the whole wait; nothing was done under it. A RuntimeError, so a
    command line prints it as its error (cli.main)."""


def lock_step(f) -> None:
    """One try at the lock, without waiting (OSError when it is not taken)."""
    f.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def let_go(f) -> None:
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        pass                              # closing the file lets go of it as well
    finally:
        f.close()


def take(path: Path, wait: float, held):
    """The open, locked file at `path` (its folder made if needed); `held()` is raised when another process still
    holds it after `wait` seconds; Unlockable when the file cannot be made or written, or this file system refuses
    locks."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path, "a+b")
    except OSError as e:
        raise Unlockable(f"{type(e).__name__}: {e}") from None
    locked = False
    try:
        end = time.monotonic() + wait
        while True:
            try:
                lock_step(f)
                locked = True
                break
            except OSError as e:
                if e.errno not in HELD_ERRNOS:
                    raise Unlockable(f"{type(e).__name__}: {e}") from None
                if time.monotonic() >= end:
                    raise held() from None
                time.sleep(0.02)
        try:
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                f.write(b"0")
                f.flush()
        except OSError as e:             # a full disk, a read-only share: nothing to lock, as with a refused lock
            raise Unlockable(f"{type(e).__name__}: {e}") from None
        return f
    except BaseException:
        if locked:
            let_go(f)
        else:
            f.close()
        raise


@contextmanager
def wait_lock(p, *, name: str = "ability.lock", timeout: float = 10.0):
    """An OS lock on `p.state / name` (p: config.Paths): concurrent commands cannot lose a verdict or an override; a
    crash releases it. TimeoutError after `timeout` seconds of another holder; NoLocks (one too) at once when the file
    system refuses locks; another OSError when the file cannot be opened."""
    p.state.mkdir(parents=True, exist_ok=True)
    with open(p.state / name, "a+b") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in HELD_ERRNOS:      # waiting changes nothing
                    raise NoLocks(f"no lock here ({type(e).__name__}: {e})") from None
                if time.monotonic() >= deadline:
                    raise TimeoutError("ability table is busy; try again")
                time.sleep(0.02)
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


LEGACY_FRESH_S = 10.0       # an older ccx's lock file younger than this is taken as held (it takes over older ones)


@contextmanager
def hold(path: Path, wait: float, what: str, legacy: Path | None = None):
    """A with-block under the lock at `path` for files several ccx processes write (#1526: shared and project memory,
    the board, the routing state). Waits up to `wait` seconds, inside a session hook far less (hookbudget.lock_wait),
    then raises Busy: never takes the lock away from its holder, never goes on without it because it was busy. A lock
    this file system cannot give (Unlockable) is said in one stderr line and the block runs without it, as with the
    other callers of take().

    `legacy`: the file an older ccx creates as its lock and deletes when done (memory.lock, board.lock). While the
    upgrade is under way, once the OS lock is held this also waits, within the same `wait`, while that file exists
    and is younger than LEGACY_FRESH_S (an older one is a crashed writer's: the older ccx takes those over too).
    One way only: an older ccx does not see the OS lock. The file is never deleted here."""
    from . import hookbudget
    wait = hookbudget.lock_wait(wait)
    end = time.monotonic() + wait

    def busy():
        return Busy(f"{what} is busy: another ccx process held {path.name} for {wait:g}s; nothing was written, "
                    "try again")
    try:
        f = take(path, wait, busy)
    except Unlockable as e:
        print(f"ccx: {what}: no lock here ({e}); going on without it", file=sys.stderr)
        from . import hooktimeout
        hooktimeout.note("Unlockable", f"{what} lock")
        f = None
    try:
        while legacy is not None and _fresh(legacy):
            if time.monotonic() >= end:
                raise Busy(f"{what} is busy: an older ccx holds {legacy.name}; nothing was written, try again")
            time.sleep(0.02)
        yield
    finally:
        if f is not None:
            let_go(f)


def _fresh(f: Path) -> bool:
    """Made within LEGACY_FRESH_S seconds of now, either way: a few seconds ahead (a network drive's clock a little
    off) still counts as held; further ahead (a clock set back) does not, or it would be waited for until the clock
    caught up."""
    try:
        age = time.time() - f.stat().st_mtime
    except OSError:                       # gone (released), or not there at all
        return False
    return -LEGACY_FRESH_S < age < LEGACY_FRESH_S
