"""An OS file lock that waits a moment only, shared by #1212's merge lock (autonomy.landing) and #1216's session lock
(sessionguard.hold_session). The system lets go of it when the process ends however it ends, so a killed holder never
keeps anyone out and no process id is trusted for it. A lock another process holds is told apart from one that cannot
be taken at all (the file cannot be made or written, or the file system refuses locks): the caller goes on without it
then and says so. Each caller keeps its own wait, wording and note of who holds it. `wait_lock` below (the ability
table's, also taken for the ledger, hook errors, archiving and workbench.lock in workbench_actions; ability._lock
is the same function) is a separate one: it waits up to its timeout and raises TimeoutError, with no Unlockable.
It lives here, not in ability, so that taking it does not import ability and the web UI (#1527)."""
import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path

# What locking a byte another process holds raises: Windows _locking (EACCES, EDEADLOCK), POSIX flock (EWOULDBLOCK).
# Anything else (ENOLCK, EOPNOTSUPP on a file system without locks, a read-only hub) means "cannot lock here".
HELD_ERRNOS = {e for e in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLK", None),
                           getattr(errno, "EDEADLOCK", None)) if e is not None}


class Unlockable(Exception):
    """The lock file could not be made, written or locked for a reason other than another holder (the text says
    which)."""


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
    crash releases it. TimeoutError after `timeout` seconds of another holder."""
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
            except OSError:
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
