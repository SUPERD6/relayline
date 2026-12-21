"""#1503: deterministic regression tests for Windows pre-lock write/flush PermissionError in ability._lock and oslock.take."""
import os
import threading
import time

from ccx import ability, oslock
from ccx.config import Paths


def _acquire_zero_byte_lock(path):
    """Hold byte-0 OS lock on an empty 0-byte file (valid on Windows msvcrt.locking and POSIX flock)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    f.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def _release_lock(f):
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN)
    finally:
        f.close()


def test_ability_lock_does_not_write_before_acquiring_lock(tmp_path):
    """When byte 0 of a 0-byte ability.lock is already held, ability._lock must wait instead of raising PermissionError."""
    p = Paths(tmp_path / "hub")
    lock_file = p.state / "ability.lock"
    holder = _acquire_zero_byte_lock(lock_file)
    errors: list[BaseException] = []
    acquired_at: list[float] = []

    def contender():
        try:
            with ability._lock(p, timeout=5.0):
                acquired_at.append(time.monotonic())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=contender)
    t.start()
    time.sleep(0.15)
    t_rel = time.monotonic()
    _release_lock(holder)
    t.join(timeout=5.0)

    assert not errors, f"ability._lock raised before acquiring lock: {errors!r}"
    assert len(acquired_at) == 1
    assert acquired_at[0] >= t_rel - 0.05
    # Repeated acquisitions must not grow the lock file beyond 1 byte.
    for _ in range(5):
        with ability._lock(p, timeout=5.0):
            pass
    assert lock_file.stat().st_size <= 1


def test_oslock_take_does_not_write_before_acquiring_lock(tmp_path):
    """When byte 0 of a 0-byte lock file is held, oslock.take must wait cleanly (no pre-lock PermissionError/Unlockable)."""
    lock_path = tmp_path / "state" / "demo.lock"
    holder = _acquire_zero_byte_lock(lock_path)
    errors: list[BaseException] = []
    acquired_at: list[float] = []

    def contender():
        try:
            fh = oslock.take(lock_path, 5.0, lambda: TimeoutError("busy"))
            try:
                acquired_at.append(time.monotonic())
            finally:
                oslock.let_go(fh)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=contender)
    t.start()
    time.sleep(0.15)
    t_rel = time.monotonic()
    _release_lock(holder)
    t.join(timeout=5.0)

    assert not errors, f"oslock.take raised before acquiring lock: {errors!r}"
    assert len(acquired_at) == 1
    assert acquired_at[0] >= t_rel - 0.05
    assert lock_path.stat().st_size <= 1
