"""Space on the hub's disk that a run keeps for its own record (#1876): a disk that fills up while a sub-agent works
must not cost its answer, and what is told afterwards must name the full disk."""
from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

ROOM = 512 * 1024          # the final record, the ledger row, the end of the output, the undo record: a few 10 KB as a rule
FULL = "no space left on device"        # one of envfail.DISK_FULL: how kind `env` knows a full disk
FILE, MARK = "disk-room", "disk-full"


class NotStarted(OSError):
    """The run did not start: nothing was sent, nothing was spent. What it says is for the person as it is."""


class DiskFull(NotStarted):
    """The run did not start because a disk is full: nothing was sent, nothing was spent."""

    def __init__(self, said: str):
        super().__init__(said)
        self.errno = errno.ENOSPC


def is_full(e: BaseException) -> bool:
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


def free_mb(folder: Path) -> float | None:
    """What is free on its disk; None = cannot be told (some mounted folders say 0 of 0)."""
    try:
        disk = shutil.disk_usage(next(d for d in (folder, *folder.parents) if d.is_dir()))
    except (OSError, StopIteration):
        return None
    return disk.free / 1e6 if disk.total else None


def enough(cfg: dict, *folders: Path) -> None:
    """Before a run starts: a sub-agent's work, its log and its tests need some space, and half an answer costs as much as
    a whole one (run.min_free_mb; 0 or unreadable = not looked at)."""
    try:
        need_mb = float((cfg.get("run") or {}).get("min_free_mb") or 0)
    except (TypeError, ValueError):
        return
    for folder in folders:
        free = free_mb(folder)
        if free is not None and free < need_mb:
            raise DiskFull(f"not started: {need_mb - free:.0f} MB more must be free on the disk of {folder} (it has {free:.0f} "
                           f"of the {need_mb:g} MB in run.min_free_mb). This run sent nothing. Free some space, or lower "
                           "run.min_free_mb when that disk is small on purpose")


class Room:
    """ROOM bytes in the run's folder, held while something that may fill the disk runs (the sub-agent, the check, the
    review), and given back before ccx writes what came of it."""

    def __init__(self, run_dir: Path, *others: Path):
        self.dir, self.full, self.others = run_dir, False, others       # `others`: where the work itself writes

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

    def again(self) -> bool:
        """Is there still space beside the room held, and where the work writes? Asked after something that ran and failed."""
        self.give()
        return self.take() and not any(free is not None and free < ROOM / 1e6 for free in map(free_mb, self.others))

    def give(self) -> None:
        drop(self.dir)

    def mark(self) -> None:
        """For whoever closes this run later, should its own record not get written: why. Needs no space to speak of."""
        try:
            (self.dir / MARK).touch()
        except OSError:
            pass


def write_end(path: Path, text: str) -> None:
    """All of it, or on a full disk its end: the rest would take the space the run's record needs."""
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        if not is_full(e):
            raise
        end = text[-ROOM // 16:]
        path.write_text(end[end.find("\n") + 1:], encoding="utf-8")


def drop(run_dir: Path) -> None:
    try:
        (run_dir / FILE).unlink(missing_ok=True)
    except OSError:
        pass


def drop_old(run_dir: Path, now: float) -> None:
    """In a folder with no record yet: only one no live ccx can still be preparing."""
    try:
        if now - (run_dir / FILE).stat().st_mtime > 86400:
            drop(run_dir)
    except OSError:
        pass


def marked(run_dir: Path) -> bool:
    return (run_dir / MARK).exists()
