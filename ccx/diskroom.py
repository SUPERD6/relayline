"""Space on the hub's disk that a run keeps for its own record (#1876): a disk that fills up while a sub-agent works
must not cost its answer, and what is told afterwards must name the full disk."""
from __future__ import annotations

import errno
import os
from pathlib import Path

ROOM = 512 * 1024          # the final record, the ledger row, the end of the output, the undo record: a few 10 KB as a rule
FULL = "no space left on device"        # one of envfail.DISK_FULL: how kind `env` knows a full disk
FILE, MARK = "disk-room", "disk-full"


class DiskFull(RuntimeError):
    """The run did not start, or could not go on, because the hub's disk is full."""


def is_full(e: BaseException) -> bool:
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


class Room:
    """ROOM bytes in the run's folder, held while something that may fill the disk runs (the sub-agent, the check, the
    review), and given back before ccx writes what came of it."""

    def __init__(self, run_dir: Path):
        self.dir, self.full = run_dir, False

    def take(self) -> bool:
        """False: there is no such space. Any other error is not this module's to tell: the run's own writes meet it."""
        try:
            with open(self.dir / FILE, "wb", buffering=0) as f:
                left = memoryview(os.urandom(ROOM))       # not zeros: a file system may keep those without using space
                while left:
                    left = left[f.write(left):]
        except OSError as e:
            if is_full(e):
                self.give()
                self.full = True
        return not self.full

    def give(self) -> None:
        drop(self.dir)

    def mark(self) -> None:
        """For whoever closes this run later, should its own record not get written: why. Needs no space to speak of."""
        try:
            (self.dir / MARK).touch()
        except OSError:
            pass


def drop(run_dir: Path) -> None:
    try:
        (run_dir / FILE).unlink(missing_ok=True)
    except OSError:
        pass


def marked(run_dir: Path) -> bool:
    return (run_dir / MARK).exists()
