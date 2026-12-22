"""Does this process run inside a job ccx gave to a sub-agent? A sub-agent must not start jobs of its own.

`CCX_DEPTH` says so for what a sub-agent starts itself. An MCP server is started by the agent's program, and Codex hands
its servers only the variables their entry names, so there the answer comes from the process tree: a parent, or a
parent's parent and so on, that a running job's record names. When the tree, or the record of a job that may be running,
cannot be read the answer is "maybe", never "no"."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import ledger, runners
from .recover import STALE_SEC

DAYS = 3                    # a job still running after this long is not looked for
QUIET = STALE_SEC           # seconds without a file written in its folder: that job ended (a live one writes `beat`)
LATER = 2                   # seconds: see _began_after
UNREADABLE = (OSError, ValueError, RecursionError)          # what reading a record raises: refused, or damaged


def _parents() -> dict[int, int] | None:
    """{process number: its parent's} for the processes of this machine; None when that cannot be read."""
    try:
        if os.name == "nt":
            table = runners._win_table()
            return {pid: up for pid, (up, _) in table.items()} if table else None
        if sys.platform.startswith("linux"):
            out = {}
            for d in Path("/proc").iterdir():
                if d.name.isdigit():
                    try:                                # the name is in parentheses and may hold any byte
                        out[int(d.name)] = int((d / "stat").read_bytes().rpartition(b")")[2].split()[1])
                    except (OSError, ValueError, IndexError):
                        continue                        # it ended meanwhile
            return out or None
        r = subprocess.run(["/bin/ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=10, stdin=subprocess.DEVNULL)
        rows = [x.split() for x in r.stdout.splitlines()]
        return {int(x[0]): int(x[1]) for x in rows if len(x) == 2} if r.returncode == 0 and rows else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _began_after(start, child) -> bool:
    """Windows: did the process with this start (runners.proc_start) begin after `child`, so that it cannot have started
    it? Only when both are known and lie more than LATER apart: a clock set back a little is no proof."""
    a, b = (s[3:] if isinstance(s, str) and s.startswith("nt:") else "" for s in (start, child))   # units of 100 ns
    return a.isdecimal() and b.isdecimal() and int(a) - int(b) > LATER * 10 ** 7


def _start(pid: int) -> str | None:
    """When a process began, where a parent's number can be another's by now: on Windows."""
    return runners.proc_start(pid) if os.name == "nt" else None


def ancestors(pid: int | None = None) -> dict[int, tuple[str | None, bool]] | None:
    """The numbers of this process's parent, of its parent and so on; None when the tree cannot be read. With each, on
    Windows: a start it cannot have begun after (the nearest known one below it; None: not known), and whether the line
    was already broken there. Windows goes on naming a parent that has ended and gives its number to a new process: one
    that began after its "child" is not the parent, nor is anything above it. Elsewhere an orphan gets a new parent."""
    pid = pid or os.getpid()
    table = _parents()
    if table is None or pid not in table:
        return None
    out: dict[int, tuple[str | None, bool]] = {}
    start, broken = _start(pid), False
    up = table[pid]
    while up > 0 and up not in out:
        above = _start(up) if up in table else None
        broken = broken or _began_after(above, start)
        out[up] = start, broken
        up, start = table.get(up, 0), above or start
    return out


def _above(ups: dict, pid, start, by) -> bool:
    """Is the process a record names by number and start above this one? Also when its start cannot be read or was not
    kept. Not when the starts show that the number was another's then: they are times of day, so that counts only when
    the clock was not set back since the job began (`by`: the record's `started_by`)."""
    if pid not in ups or not runners.same_process(pid, start):
        return False
    below, broken = ups[pid]
    return not (broken or _began_after(start, below)) or _set_back(by)


def _set_back(by) -> bool:
    """May the clock have been set back since this job began? True also when its record does not tell."""
    then = by.get("clock") if isinstance(by, dict) else None
    return type(then) not in (int, float) or not runners.clock_base() >= then - 1


def look(p) -> tuple[list[dict], list[str]]:
    """(the records of the running jobs, what could not be read and may be a running job too)"""
    since, out, unread = time.strftime("%Y%m%d", time.localtime(time.time() - DAYS * 86400)), [], []
    try:
        names = os.listdir(p.runs)
    except FileNotFoundError:
        return [], []
    except OSError:
        return [], ["the list of jobs"]
    for name in names:
        if not name[:8].isdigit() or name[:8] < since:
            continue
        try:
            rec = ledger.read_record(p.runs / name / "run.json")
            if not isinstance(rec, dict):
                raise ValueError("no record")
        except (FileNotFoundError, NotADirectoryError):    # nothing runs yet: a job has its record before its AI starts
            continue
        except UNREADABLE:
            if moving(p.runs / name):
                unread.append(f"the record of job {name}")
            continue
        if rec.get("state") == "running":
            out.append(rec)
    return out, unread


def moving(folder: Path) -> bool:
    """Was anything written in this job's folder lately? True when that cannot be told either."""
    now = time.time()
    try:
        with os.scandir(folder) as files:
            for f in files:
                try:
                    if abs(now - f.stat(follow_symlinks=False).st_mtime) < QUIET:       # abs: a clock that was set back
                        return True
                except FileNotFoundError:                   # replaced meanwhile
                    return True
        return False
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def _elsewhere(mine: str | None, start) -> bool:
    """Was `start` (runners.proc_start) taken on this boot in another pid namespace? Its numbers mean nothing here."""
    a, b = str(mine or "").split(":"), str(start or "").split(":")
    return len(a) == len(b) == 5 and a[0] == b[0] == "linux" and a[1] == b[1] and a[2] != b[2]


def _starter(by: dict, ups: dict, mine: str | None, here: str) -> str | None:
    """The ccx process that started a job whose record does not name its sub-agent (yet), seen from here: "above" this
    process, "gone", "in another container", or None: this process is not below it."""
    pid, start = by.get("pid"), by.get("start")
    if _elsewhere(mine, start):                 # before the host name: a container has one of its own
        return "in another container"
    if by.get("host") != here:
        return None
    if type(pid) is not int or not 0 < pid < 2 ** 31:
        return "gone"
    if _above(ups, pid, start, by):
        return "above"
    return None if runners.ccx_alive({"ccx_pid": pid, "ccx_start": start, "host": here}) else "gone"


def inside_job(p, *, lasting: bool = False) -> str | None:
    """Why this process counts as part of a sub-agent's job, in words, or None when it does not. `lasting`: only what
    stays so as long as this process lives; a record that cannot be read just now is then left to the next look."""
    try:
        deep = int(os.environ.get("CCX_DEPTH", "0") or 0) > 0
    except ValueError:
        deep = True
    if deep or os.environ.get("CCX_ROLE") == "subagent":
        return "this AI is doing a job ccx gave it"
    ups = ancestors()
    if ups is None:
        return "ccx cannot tell here whether this AI is itself doing a ccx job (the process list is not readable)"
    mine, here = runners.proc_start(os.getpid()), socket.gethostname()
    jobs, unread = look(p)
    for rec in jobs:
        by = rec.get("started_by")
        if not rec.get("ccx_pid") and isinstance(by, dict):
            where, folder = _starter(by, ups, mine, here), p.runs / str(rec.get("run_id"))
            if where == "above":
                return f"this AI is doing the ccx job {rec.get('run_id')}"
            # held back only while a sub-agent may be at work: one that has started has spoken, and its folder moves
            if where and any(folder.glob("events.*.log")) and moving(folder):
                unread.append(f"the sub-agent of job {rec.get('run_id')}, whose ccx process is {where},")
            continue
        if _elsewhere(mine, rec.get("pid_start")):         # before the host name: a container has one of its own
            return f"ccx cannot tell here whether this AI is itself doing the ccx job {rec.get('run_id')} (another container)"
        if rec.get("host") not in (None, here):
            continue
        for key, start in (("pid", "pid_start"), ("ccx_pid", "ccx_start")):
            if type(rec.get(key)) is int and _above(ups, rec[key], rec.get(start), by):
                return f"this AI is doing the ccx job {rec.get('run_id')}"
    if unread and not lasting:
        return (f"ccx cannot tell here whether this AI is itself doing a ccx job ({unread[0]} cannot be read just now; "
                "ask again in a few minutes)")
    return None
