"""Does this process run inside a job ccx gave to a sub-agent? A sub-agent must not start jobs of its own.

`CCX_DEPTH` says so for what a sub-agent starts itself. An MCP server is started by the agent's program, and Codex hands
its servers only the variables their entry names, so there the answer comes from the process tree: a parent, or a
parent's parent and so on, that a running job's record names. When the tree, or the record of a job that may be running,
cannot be read, or the line of parents does not show which side of a running job this process is on, the answer is
"maybe", never "no".

A check that ccx runs (workspace.run_check) starts code a sub-agent wrote, also when no job is at work any more: what it
starts counts as part of a job, too (`checking`)."""
from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import ledger, runners
from .jsonfile import atomic_json
from .recover import STALE_SEC

WINDOWS, LINUX = os.name == "nt", sys.platform.startswith("linux")
DAYS = 3                    # a job still running after this long is not looked for
QUIET = STALE_SEC           # seconds without a file written in its folder: that job ended (a live one writes `beat`)
CHECK = "CCX_IN_CHECK"
IN_CHECK = "a check that ccx runs started this command"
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


def _began_after(start, child, margin: float = LATER) -> bool:
    """Windows: did the process with this start (runners.proc_start) begin after `child`, so that it cannot have started
    it? Only when both are known and lie more than `margin` seconds apart: a clock set back a little is no proof."""
    a, b = (s[3:] if isinstance(s, str) and s.startswith("nt:") else "" for s in (start, child))   # units of 100 ns
    return a.isdecimal() and b.isdecimal() and int(a) - int(b) > margin * 10 ** 7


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


def _before(start, began, back: float = 0.0) -> bool:
    """Do the two starts (runners.proc_start) prove that the first process began before the second? `back`: seconds the
    clock may have been set back in between, where starts are times of day (Linux: ticks since the machine began)."""
    a, b = (str(s or "").split(":") for s in (start, began))
    if a[0] != b[0] or len(a) != len(b):
        return False
    try:
        if a[0] == "linux":
            return a[1:4] == b[1:4] and int(a[4]) < int(b[4])
        unit = {"nt": 10 ** 7, "mac": 1}[a[0]]
        return float(a[1]) / unit + back + LATER < float(b[1]) / unit
    except (KeyError, IndexError, ValueError):
        return False


def _session(pid: int) -> int | None:
    """POSIX: the number of the process that began this one's session. What it starts stays in it, or begins its own."""
    try:
        return os.getsid(pid)
    except (AttributeError, OSError):                       # Windows has none
        return None


def _own_proc() -> bool:
    """Linux: does /proc count processes as this one does (not that of another container)?"""
    try:
        return os.readlink("/proc/self") == str(os.getpid())
    except OSError:
        return False


def _adopter() -> int | None:
    """Linux: which process above this one is given the children of those that end (tried out; None: not known)"""
    code = ("import os, time\nme = os.getpid()\nif os.fork() == 0:\n    while os.getppid() == me: time.sleep(.002)\n"
            "    print(os.getppid(), flush=True)\n    os._exit(0)")
    try:
        r = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, timeout=10,
                           stdin=subprocess.DEVNULL)
        return int(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _line(table: dict[int, int], pid) -> list[int]:
    """A process, its parent, that one's parent and so on, by number alone, as far as they are still there."""
    out: list[int] = []
    while type(pid) is int and pid > 0 and pid in table and pid not in out:
        out.append(pid)
        pid = table[pid]
    return out


def _unclear(rec: dict) -> bool:
    """A job that may still be at work and is not above this process: does it stay open whether this process belongs to
    it? Not when this one started the job itself, nor when it, or a process that surely started it, was there before the
    job or is in a session that was."""
    by = rec.get("started_by") if isinstance(rec.get("started_by"), dict) else {}
    began = rec.get("ccx_start") or by.get("start") or rec.get("pid_start")
    me, table, then = os.getpid(), _parents(), by.get("clock")
    own = runners.proc_start(me)
    if own and (me, own) in ((by.get("pid"), by.get("start")), (rec.get("ccx_pid"), rec.get("ccx_start"))):
        return False
    if table is None or me not in table or LINUX and not _own_proc():
        return True
    back = float("inf")                                     # how far the clock may have been set back since: not known
    if type(then) in (int, float) and abs(then) < 1e15:       # nan: neither
        back = then - (min(runners.clock_base(), runners.CLOCK_BASE_AT_START) if WINDOWS else runners.clock_base())
        back = back if back > 1 else 0.0                    # (elsewhere the base also moves when the machine sleeps)
    line = _line(table, me)
    if WINDOWS:
        all_ = runners.win_starts()
        for n in line:
            start, up = all_.get(n) or runners.proc_start(n), table[n]
            if _before(start, began, back):
                return False
            above = all_.get(up) or runners.proc_start(up)
            if up not in table or not start or not above or _began_after(above, start, -back):
                return True                                 # this one's parent has ended, or that cannot be ruled out
        return True
    job: set[int] = set()
    for pid, start in ((rec.get("pid"), rec.get("pid_start")), (rec.get("ccx_pid"), rec.get("ccx_start")),
                       (by.get("pid"), by.get("start"))):
        if type(pid) is int and runners.same_process(pid, start):
            job.update(_line(table, pid))
    if me in job:
        return False                                        # the job was started from here
    top = next((i for i, n in enumerate(line) if n == 1 or n in job), len(line))    # from here on: above the job too
    if not top or top == len(line) and table[line[-1]] <= 0:
        return False                                        # process 1 itself, or let in from outside this container
    for n in line[:top]:                                    # these are in the job together or not at all
        session = _session(n)                               # 0, 1: the machine's own; a sub-agent begins another
        if session in (0, 1) or _before(runners.proc_start(n), began, back) \
                or _before(runners.proc_start(session), began, back):
            return False
    if top == len(line) or line[top] == 1:                  # line[top] started the last of them, or was given it later
        return True
    return LINUX and _adopter() not in line[top + 1:]       # elsewhere only 1 is given any


@contextlib.contextmanager
def checking(p, env: dict):
    """While this process runs a check with `env`: what that starts is marked as part of a check, there and by a note under
    this process's number."""
    env[CHECK], note = str(p.hub), p.state / "checks" / f"{os.getpid()}-{os.urandom(4).hex()}.json"
    try:
        with contextlib.suppress(OSError):
            if p.state.is_dir():
                note.parent.mkdir(exist_ok=True)
                atomic_json(note, {"pid": os.getpid(), "start": runners.proc_start(os.getpid()), "host": socket.gethostname(),
                                   "clock": runners.clock_base()})
        yield
    finally:
        for _ in range(50):
            try:
                note.unlink(missing_ok=True)
                break
            except OSError:                                 # Windows: another ccx reads it just now
                time.sleep(.02)


def _in_check(p, ups: dict, mine: str | None, here: str) -> bool:
    for f in (p.state / "checks").glob("*.json"):
        with contextlib.suppress(*UNREADABLE, AttributeError):      # one that is just being taken away
            by = ledger.read_record(f)
            if (where := _starter(by, ups, mine, here)) == "above":
                return True
            if where == "gone":                             # that ccx was ended by force
                f.unlink()
    return False


_over: dict[str, tuple] = {}        # a job that did not run at the last look -> its record, and that file as it was then


def look(p) -> tuple[list[dict], list[str]]:
    """(the records of the running jobs, what could not be read and may be a running job too). A job looks some times
    within its run: a record of one that is over is not read again while its file is the same."""
    global _over
    since, out, unread = time.strftime("%Y%m%d", time.localtime(time.time() - DAYS * 86400)), [], []
    try:
        names = os.listdir(p.runs)
    except FileNotFoundError:
        return [], []
    except OSError:
        return [], ["the list of jobs"]
    runs, over = p.runs, {}
    for name in names:
        if not name[:8].isdigit() or name[:8] < since:
            continue
        file, now = f"{runs}{os.sep}{name}{os.sep}run.json", None
        try:
            with contextlib.suppress(PermissionError):                # Windows, while it is replaced: read_record waits for that
                now = (s := os.stat(file)).st_mtime_ns, s.st_size, s.st_ino
            if now and _over.get(name) == (file, now):
                over[name] = file, now
                continue
            rec = ledger.read_record(Path(file))
            if not isinstance(rec, dict):
                raise ValueError("no record")
        except (FileNotFoundError, NotADirectoryError):    # nothing runs yet: a job has its record before its AI starts
            continue
        except UNREADABLE:
            if moving(p.runs / name):
                unread.append(f"the record of job {name}")
            continue
        if rec.get("state") == "running":
            out.append({**rec, "run_id": name})             # the folder's name, whatever a damaged record says
        elif now:
            over[name] = file, now                          # taken before it was read: one replaced meanwhile is read again
    _over = over
    return out, unread


def _at_work(rec: dict, agent: int | None, folder: Path) -> bool:
    """May this job's ccx or its sub-agent still be there? What a damaged record does not tell is asked of its folder."""
    for there in (lambda: runners.ccx_alive(rec), lambda: runners.pid_alive(agent) and runners.same_process(agent, rec.get("pid_start"))):
        try:
            if there():
                return True
        except (ValueError, TypeError, OverflowError):
            if moving(folder):
                return True
    return False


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


def levels_below(cfg: dict) -> int | None:
    """How many more times a job started here may be handed on; its sub-agent gets CCX_DEPTH + 1. None: defaults.max_depth
    allows it to no sub-agent."""
    most = int((cfg.get("defaults") or {}).get("max_depth", 1))
    return max(0, most - int(os.environ.get("CCX_DEPTH", "0") or 0) - 1) if most > 1 else None


def inside_job(p, *, lasting: bool = False, sure: bool = False) -> str | None:
    """Why this process counts as part of a sub-agent's job, in words, or None when it does not. `lasting`: only what
    stays so as long as this process lives; a record that cannot be read just now is then left to the next look.
    `sure`: never "ccx cannot tell", for what a person or a lead does all the time."""
    lasting = lasting or sure
    try:
        deep = int(os.environ.get("CCX_DEPTH", "0") or 0) > 0
    except ValueError:
        deep = True
    if deep or os.environ.get("CCX_ROLE") == "subagent":
        return "this AI is doing a job ccx gave it"
    if os.environ.get(CHECK) == str(p.hub):
        return IN_CHECK
    ups = ancestors()
    if ups is None:
        return None if sure else ("ccx cannot tell here whether this AI is itself doing a ccx job (the process list is "
                                  "not readable)")
    mine, here = runners.proc_start(os.getpid()), socket.gethostname()
    if _in_check(p, ups, mine, here):
        return IN_CHECK
    sessions = {_session(n) for n in (os.getpid(), *ups)} - {None}
    jobs, unread = look(p)
    unclear = far = None
    for rec in jobs:
        by = rec.get("started_by")
        if not rec.get("ccx_pid") and isinstance(by, dict):
            where, folder = _starter(by, ups, mine, here), p.runs / rec["run_id"]
            if where == "above":
                return f"this AI is doing the ccx job {rec.get('run_id')}"
            # held back only while a sub-agent may be at work: one that has started has spoken, and its folder moves
            if (where or by.get("host") == here) and any(folder.glob("events.*.log")) and moving(folder):
                if where:
                    unread.append(f"the sub-agent of job {rec.get('run_id')}, whose ccx process is {where},")
                elif not (lasting or unclear) and _unclear(rec):
                    unclear = str(rec.get("run_id"))
            continue
        if _elsewhere(mine, rec.get("pid_start")):         # before the host name: a container has one of its own
            far = far or str(rec.get("run_id"))                 # a later record may say for certain
            continue
        if rec.get("host") not in (None, here):
            continue
        for key, start in (("pid", "pid_start"), ("ccx_pid", "ccx_start")):
            if type(rec.get(key)) is int and _above(ups, rec[key], rec.get(start), by):
                return f"this AI is doing the ccx job {rec.get('run_id')}"
        agent = rec.get("pid") if type(rec.get("pid")) is int else None
        same = runners.same_process(agent, rec.get("pid_start"))
        if agent in sessions and same:                      # a sub-agent always begins a session
            return f"this AI is doing the ccx job {rec.get('run_id')}"
        if lasting or unclear:
            continue
        folder = p.runs / rec["run_id"]
        at_work = _at_work(rec, agent, folder)
        if LINUX and not at_work and not _own_proc():       # the record's numbers mean nothing here: ask its folder
            at_work = moving(folder)
        if at_work and _unclear(rec):
            unclear = str(rec.get("run_id"))
    if far and not sure:
        return f"ccx cannot tell here whether this AI is itself doing the ccx job {far} (another container)"
    if unclear:
        return (f"ccx cannot tell here whether this AI is itself doing the ccx job {unclear} (it cannot see "
                f"whether that job started this program); ask again when that job is over, or the person ends it: "
                f"ccx stop {unclear}")
    if unread and not lasting:
        return (f"ccx cannot tell here whether this AI is itself doing a ccx job ({unread[0]} cannot be read just now; "
                "ask again in a few minutes)")
    return None
