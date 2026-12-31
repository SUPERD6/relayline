"""Ending a process a test started, by its number, without ending someone else's.

Windows gives the number of an ended process to a new one within moments, and test files run side by side: a clean-up
that ends "number 1234" may end another test's process, which then exits with 1 and says nothing. So a number is only
ended while it is provably still the process the test started; on Windows an unknown one is left alone."""
import os
from contextlib import suppress
from pathlib import Path

from ccx.runners import kill_tree, pid_alive, proc_start, same_process


def is_own(pid, start) -> bool:
    """Is number `pid` still the process whose `start` (runners.proc_start; `pid_start` / `ccx_start` in a run record)
    was noted? Off Windows a number that has ended says yes too: what is left of its process group still goes."""
    if not pid:
        return False
    return bool(start) and proc_start(pid) == start if os.name == "nt" else same_process(pid, start)


def still_runs(pid, start) -> bool:
    """Is the process whose `start` was noted still running? Only the start of another process proves that the number was
    given on; with none noted or readable a number that is in use counts as still the same process."""
    return same_process(pid, start) and pid_alive(pid)


def end_own(pid, start) -> None:
    """End the process with this start and what it started. Off Windows kill_tree reaches a process group by its
    leader's number only: any other process is ended by itself."""
    if is_own(pid, start) and not kill_tree(pid) and os.name != "nt" and pid_alive(pid):
        with suppress(OSError):
            os.kill(pid, 9)


def began_before(pid, when: float) -> bool:
    """Did number `pid` begin before `when` (seconds since 1970)? Windows only; elsewhere always yes. 50 ms late still
    counts: a parent may write the number right after starting it, and the two clocks need not be equally fine."""
    if os.name != "nt":
        return True
    start = proc_start(pid)                              # "nt:<100 ns steps since 1601>"
    return bool(start) and (int(start[3:]) - 116444736000000000) / 1e7 <= when + 0.05


def written(file: Path) -> str:
    """What stands in `file`, for waiting until a process that was just started has written it: "" while it is not there, is empty,
    or cannot be read yet: on Windows one that was just made, even by a rename, was seen and refused to open (#2365)."""
    try:
        return file.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, PermissionError):
        return ""


def noted(file: Path) -> list[int]:
    """The numbers written in `file` (by the processes themselves, or by what started them) that are still running and
    began before it was last written: a process that took a number over began after its first owner had ended."""
    try:
        pids, when = [int(x) for x in file.read_text(encoding="utf-8").split()], file.stat().st_mtime
    except (OSError, ValueError):
        return []
    return [p for p in pids if pid_alive(p) and began_before(p, when)]
