"""Run an agent CLI headless and read what comes back: the parts every agent shares. What differs per tool (its
command line, its output, where its files are, what it can do) lives in ccx/agents/<name>.py."""
from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from . import keptgit
from .agents import all_adapters, get
from .awake import STEP, Awake
from .cliparts import Invocation, Outcome, decode_output, quota_hint, read_back
from .config import loads_deep_safe
from .osproc import exe_path, git_exe, group_flags, kill_tree, pid_alive, which  # noqa: F401 — the names it had

# what the adapters say, by agent name
BUILDERS = {a.name: a.build for a in all_adapters()}
PARSERS = {a.name: a.parse for a in all_adapters()}
TESTED_VERSIONS = {a.name: a.tested_version for a in all_adapters()}


LAUNCHER_VARS = ("CCX_RUN_ID", "CCX_LEAD_VIEW", "CCX_DISCUSS_ID", "CCX_COPY_ADDED", "CCX_WENT_ON")


def without_launcher_vars(env: Mapping[str, str]) -> dict[str, str]:
    """Copy an environment without ccx's detached-launch controls.

    These identify the launcher process or select its log output. Inheriting them in checks or agent CLIs
    can bind nested runs to the wrong receipt or change their default output (notably CCX_LEAD_VIEW=full).
    Other settings, including the intentional CCX_DEPTH / CCX_ROLE / CCX_PARENT_RUN identity, stay intact.
    Match case-insensitively on every platform because Windows treats environment names that way.
    """
    return {key: value for key, value in env.items() if key.upper() not in LAUNCHER_VARS}


def real_objects(env: Mapping[str, str] | None = None, attrs: str | None = None) -> dict[str, str]:
    """`env` (default: this process's) for a git that reads the objects themselves, not what `git replace` shows in
    their place: a run's start, what its review is given and what is merged are then the same content. `attrs`: the
    commit whose .gitattributes a diff goes by, not the working tree's (git 2.41+; an older git ignores it). Every git
    call that makes a run's worktree, records or compares its content, or merges it goes through here, and so do those that
    read ccx's copy of a folder without git (ccx/keptgit.py)."""
    return {**keptgit.env_of(os.environ if env is None else env), "GIT_NO_REPLACE_OBJECTS": "1",
            **({"GIT_ATTR_SOURCE": attrs} if attrs else {})}


class AsksFirst:
    """`subprocess` for a skill script that ccx loads (the copy in the hub may be an older one): its git commands ask
    first like ccx's own. `Held` is an OSError, which it takes for a missing git."""
    def __getattr__(self, name: str):
        return getattr(subprocess, name)

    def run(self, argv, **kwargs):
        if argv[0] == "git":
            argv = [git_exe(kwargs.get("cwd")), *argv[1:]]
        return subprocess.run(argv, **kwargs)


def _first_session_id(agent: str, line: str) -> str | None:
    try:
        ev = loads_deep_safe(line)
    except ValueError:
        return None
    if not isinstance(ev, dict):        # valid JSON but not an event (`[]`, `3`, `null`, ...): no session id (#1099)
        return None
    if agent == "codex":
        sid = ev.get("thread_id") if ev.get("type") == "thread.started" else None
    else:
        sid = (ev.get("session_id") or ev.get("conversation_id")      # agy's own name for it, and dsh's
               or (ev.get("sessionId") if ev.get("type") == "session" else None))
    return sid if isinstance(sid, str) else None


# #911: a Windows Job Object around the process tree of a check, and of a sub-agent (_AgentJob, #1885), so a timeout or
# `ccx stop` also ends the orphans that `taskkill /T` cannot find (their parent already exited). No limit is set: not
# kill-on-close (what one that ended normally leaves running keeps running) and not breakaway-OK (Git Bash would take
# every child out of the job).
# Each helper returns a reason instead of raising, so a machine without jobs falls back to kill_tree alone.
_JOB_API = None                 # (kernel32, ctypes) once prepared, or the exception that stopped it


def _job_api():
    global _JOB_API
    if _JOB_API is None:
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)    # private: windll's shared prototypes stay as they are
            k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.AssignProcessToJobObject.restype = k.TerminateJobObject.restype = k.CloseHandle.restype = wintypes.BOOL
            k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            k.QueryInformationJobObject.restype = wintypes.BOOL
            k.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                    ctypes.c_void_p)
            k.WaitForSingleObject.restype = wintypes.DWORD
            k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            _JOB_API = (k, ctypes)
        except Exception as e:  # noqa: BLE001 — no job, today's kill
            _JOB_API = e
    return _JOB_API


def _tree_job_new():
    """(a new Job Object handle, "") on Windows, made before the check's Popen; (None, why) if it cannot be made.
    Linux (#959): (a _TreeMark, "") when /proc can be read as ours, else (None, why). (None, "") elsewhere."""
    if _linux():
        why = _proc_scan_unavailable()
        return (None, why) if why else (_TreeMark(), "")
    if os.name != "nt":
        return None, ""
    try:
        api = _job_api()
        if isinstance(api, Exception):
            return None, f"{type(api).__name__}: {api}"
        k, ct = api
        h = k.CreateJobObjectW(None, None)
        return (h, "") if h else (None, f"CreateJobObjectW failed (winerror {ct.get_last_error()})")
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def _tree_job_add(job, pid: int) -> str:
    """Put a just-started process in the job; "" or why not. The caller's Popen still holds the process, so the pid is
    not anyone else's. Linux: notes when the root started instead, and always gives "" (no fallback: the caller's
    poll() for one is Windows only)."""
    if isinstance(job, _TreeMark):
        job.start, job.pgrp = _start_of(pid), pid
        return ""
    try:
        k, ct = _JOB_API
        h = k.OpenProcess(0x0101, False, int(pid))                  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not h:
            return f"OpenProcess failed (winerror {ct.get_last_error()})"
        try:
            if not k.AssignProcessToJobObject(job, h):
                return f"AssignProcessToJobObject failed (winerror {ct.get_last_error()})"
        finally:
            k.CloseHandle(h)
        return ""
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def _tree_job_end(job) -> None:
    """End every process in the job; the handle stays open (closed once, by _tree_job_close). Harmless to repeat.
    Linux: nothing (#959 only reports what is left, it ends nothing)."""
    if isinstance(job, _TreeMark):
        return
    try:
        _JOB_API[0].TerminateJobObject(job, 1)
    except Exception:  # noqa: BLE001
        pass


def _tree_job_close(job) -> None:
    """Close the handle; the processes in the job keep running (no kill-on-close). Linux: nothing to close."""
    if isinstance(job, _TreeMark):
        return
    try:
        _JOB_API[0].CloseHandle(job)
    except Exception:  # noqa: BLE001
        pass


def _tree_job_hold(job) -> dict:
    """{number: a handle to wait on} for every process in the job now. A process has let go of its files only when such a
    handle says it has ended: its number and the job's own count may be gone earlier."""
    k, ct = _JOB_API
    buf = ct.create_string_buffer(8 + 8 * 4096)              # JOBOBJECT_BASIC_PROCESS_ID_LIST: two counts, then the numbers
    if not k.QueryInformationJobObject(job, 3, buf, len(buf), None) and ct.get_last_error() != 234:     # MORE_DATA
        raise OSError(f"QueryInformationJobObject failed (winerror {ct.get_last_error()})")
    n = ct.cast(buf, ct.POINTER(ct.c_uint32))[1]
    pids = (ct.c_size_t * n).from_buffer(buf, 8)
    return {pid: h for pid in pids if (h := k.OpenProcess(0x00100000, False, pid))}                     # SYNCHRONIZE


JOB_END_SEC = 5.0               # the most a stop waits for the processes it ended to be gone


class _AgentJob:
    """The Windows Job Object around a sub-agent's process tree (`execute`), the one a check has (#911); it does nothing
    on other systems, where such an orphan is mostly in the process group that is ended (#1885); one in a session of its own
    is not, and is named instead (still_at_work). `why`: why it is not there, or did
    not end everything; "" otherwise. The threads that stop a run share it with the one that closes it, hence the lock."""

    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.job, self.why = _tree_job_new() if os.name == "nt" else (None, "")

    def add(self, proc) -> None:
        if self.job is None:
            return
        why = _tree_job_add(self.job, proc.pid)
        if why:
            self.close()
            self.why = "" if proc.poll() is not None else why       # one that already ended cannot join: no fallback

    def end(self, tree=lambda: None) -> None:
        """End the process tree (`tree`: what started before the job held it is found only that way), then everything in
        the job, and wait until those processes are gone, so that nothing holds their files any more."""
        import time
        with self.lock:
            if self.job is None:
                tree()
                return
            held: dict = {}
            try:
                held = _tree_job_hold(self.job)
            except Exception as e:  # noqa: BLE001 — not waited for, but ended
                self.why = f"{type(e).__name__}: {e}"
            try:
                try:
                    tree()
                finally:                            # also on a second Ctrl-C while taskkill runs
                    _tree_job_end(self.job)
                late = time.monotonic() + JOB_END_SEC
                while held:
                    left = [pid for pid, h in held.items() if _JOB_API[0].WaitForSingleObject(
                        h, max(0, int((late - time.monotonic()) * 1000)))]
                    if left:
                        self.why = f"{len(left)} of the processes it ended were not gone after {JOB_END_SEC:g} s: {left}"
                        return
                    _drop(held)
                    held = _tree_job_hold(self.job)             # one that was just starting
                    _tree_job_end(self.job)
            except OSError as e:
                self.why = f"{type(e).__name__}: {e}"
            finally:
                _drop(held)

    def close(self) -> None:
        with self.lock:
            job, self.job = self.job, None
            if job is not None:
                _tree_job_close(job)


def _drop(held: dict) -> None:
    while held:
        _JOB_API[0].CloseHandle(held.popitem()[1])


# #959, Linux only: a process in a check that moved to a session or process group of its own is not reached by
# kill_tree (killpg). ccx does not end it (the maintainer chose "report only", 2026-12-11), but says it is left: the
# check's environment carries a token of its own, and after a timeout or a stop ccx reads /proc for processes that
# still carry it. Nothing here sends a signal. Any failure leaves today's behaviour (no report), never a failed check.
CHECK_TREE_VAR = "CCX_CHECK_TREE"
LEFT_SCAN_SEC = 2.0             # the most a timeout or a stop waits for that reading
LEFT_GRACE_SEC = 2.0            # what those programs get to end too, once the sub-agent has
LEFT_SHOWN = 10                 # pids written into the run record; the rest are counted
_PROC_SCAN = None               # "" once /proc proved readable as ours, else why not (probed once per process)
_BOOT = None                    # (boot time in Unix seconds, clock ticks per second), or () if unknown


def _linux() -> bool:
    return sys.platform.startswith("linux")


class _TreeMark:
    """What a Linux check's processes carry (`token`, in CCX_CHECK_TREE), when its root started (clock ticks after
    boot, or None if unknown: then nothing is left out by start time) and the root's process group (`pgrp`, the
    root's pid: start_new_session; the group kill_tree sends SIGKILL to). Stands where Windows has its Job Object."""

    def __init__(self):
        import secrets
        self.token, self.start, self.pgrp = secrets.token_hex(16), None, None


def _tree_job_env(job, env):
    """The environment to start a check with: a copy carrying the token when `job` is a _TreeMark, else None (start as
    asked). A token already there (ccx inside another ccx's check) is kept and this one appended after a colon, so the
    outer check's report still finds what the inner one started. The caller's mapping is never changed."""
    if not isinstance(job, _TreeMark):
        return None
    out = dict(os.environ if env is None else env)
    old = out.get(CHECK_TREE_VAR)
    out[CHECK_TREE_VAR] = f"{old}:{job.token}" if old else job.token
    return out


def _proc_self() -> tuple[str, str]:
    """(readlink /proc/self, /proc/self/status): their own function, so a test can stand in for them."""
    with open("/proc/self/status", encoding="utf-8", errors="replace") as f:
        return os.readlink("/proc/self"), f.read()


def _proc_scan_unavailable() -> str:
    """"" if this process may read /proc to find a check's leftovers, else why not. Probed once and cached: /proc must
    be this pid namespace's (/proc/self names this process, and NSpid has one value, ours: one mounted from another
    namespace would give other numbers), and the directory, dir_fd reads and our own environ must work."""
    global _PROC_SCAN
    if _PROC_SCAN is None:
        try:
            _PROC_SCAN = _probe_proc()
        except Exception as e:  # noqa: BLE001 — no report, today's behaviour
            _PROC_SCAN = f"{type(e).__name__}: {e}"
    return _PROC_SCAN


def _probe_proc() -> str:
    if not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd:
        return "no O_DIRECTORY / dir_fd here"
    me = str(os.getpid())
    link, status = _proc_self()
    if link != me:
        return f"/proc/self is {link}, not this process ({me}): /proc belongs to another pid namespace"
    ns = [line.split()[1:] for line in status.splitlines() if line.startswith("NSpid:")]
    if ns != [[me]]:
        return f"/proc/self/status NSpid is {ns[0] if ns else 'missing'}, not just {me}"
    if os.getpid() not in _proc_pids():
        return "this process is not listed in /proc"
    fd = _proc_open(os.getpid())
    try:
        _proc_read(fd, "stat")
        _proc_read(fd, "environ")
    finally:
        os.close(fd)
    return ""


def _proc_pids() -> list[int]:
    return [int(n) for n in os.listdir("/proc") if n.isdigit()]


def _proc_open(pid: int) -> int:
    """An fd for /proc/<pid> itself: reads through it stay with that one process, whatever later takes its pid."""
    return os.open(f"/proc/{int(pid)}", os.O_RDONLY | os.O_DIRECTORY)


def _proc_read(fd: int, name: str) -> bytes:
    f = os.open(name, os.O_RDONLY, dir_fd=fd)
    try:
        chunks = []
        while True:
            b = os.read(f, 65536)
            if not b:
                return b"".join(chunks)
            chunks.append(b)
    finally:
        os.close(f)


def _stat_fields(stat: bytes) -> tuple[str, int, int]:
    """(comm, pgrp, starttime) from /proc/<pid>/stat: comm is in parentheses and may hold any byte, so the fields after
    it are read from the last ")"; pgrp is field 5, starttime field 22 (clock ticks after boot)."""
    head, _, rest = stat.rpartition(b")")
    comm = head.partition(b"(")[2].decode("utf-8", "replace")[:15]
    fields = rest.split()
    return comm, int(fields[2]), int(fields[19])


def _start_of(pid: int) -> int | None:
    try:
        fd = _proc_open(pid)
        try:
            return _stat_fields(_proc_read(fd, "stat"))[2]
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 — unknown: nothing is left out by start time
        return None


def unreaped(pid: int | None) -> bool:
    """Linux: has this process already ended, only not yet been reaped by its parent (a zombie, state Z or X)? Such a
    number still answers os.kill(pid, 0), and so pid_alive, until someone waits for it: in a container whose process 1
    never does, forever. False on other platforms and whenever it cannot be read here (the same /proc check as the
    leftover scan), which keeps the old answer."""
    if not pid or not sys.platform.startswith("linux") or _proc_scan_unavailable():
        return False
    try:
        fd = _proc_open(int(pid))
        try:
            return _proc_read(fd, "stat").rpartition(b")")[2].split()[0] in (b"Z", b"X")
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 — unknown: taken for still running
        return False


def group_left(pgid: int | None) -> list[int]:
    """#1236, Linux: the processes other than `pgid` itself still running (not zombies) in process group `pgid`, what a
    sub-agent started (start_new_session made its pid its group's id) and left running when it ended. [] on other
    platforms and whenever /proc cannot be read as ours (the leftover scan's check): the old answer."""
    if sys.platform == "darwin" and pgid:
        try:
            return [x[0] for x in _mac_group(int(pgid))]
        except Exception:  # noqa: BLE001 — not readable: the old answer
            return []
    if not pgid or not _linux() or _proc_scan_unavailable():
        return []
    found = []
    for pid in _proc_pids():
        if pid == pgid:
            continue
        try:
            fd = _proc_open(pid)
            try:
                stat = _proc_read(fd, "stat")
            finally:
                os.close(fd)
            if stat.rpartition(b")")[2].split()[0] not in (b"Z", b"X") and _stat_fields(stat)[1] == int(pgid):
                found.append(pid)
        except (OSError, ValueError, IndexError):
            continue                       # gone meanwhile, or not readable: not counted
    return found


def _iso(unix_seconds: float) -> str:
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(unix_seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return ""


def _linux_one(pid: int) -> tuple[int, str, str]:
    """(pid, program name, start as UTC text) of a process, as far as /proc says; "" for what cannot be read."""
    comm, started = "", ""
    try:
        fd = _proc_open(pid)
        try:
            comm, _, ticks = _stat_fields(_proc_read(fd, "stat"))
        finally:
            os.close(fd)
        boot = _boot()
        started = _iso(boot[0] + ticks / boot[1]) if boot else ""
    except Exception:  # noqa: BLE001 — a label only
        pass
    return pid, comm, started


def _mac_lib():
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_pidinfo.restype = ctypes.c_int
    lib.proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    lib.proc_listpids.restype = ctypes.c_int
    lib.proc_listpids.argtypes = (ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int)
    return lib


def _mac_member(raw: bytes, pgid: int) -> tuple[str, str] | None:
    """(program name, start as UTC text) of the process a struct proc_bsdinfo (see _mac_start: 136 bytes) describes when
    it is in process group `pgid` and not already ended (a zombie, pbi_status 5: SZOMB); None otherwise. pbi_status is at
    4, pbi_comm (16 bytes) at 48, pbi_pgid at 100, pbi_start_tvsec at 120."""
    import struct
    if len(raw) != 136:
        return None
    status, = struct.unpack_from("=I", raw, 4)
    group, = struct.unpack_from("=I", raw, 100)
    sec, = struct.unpack_from("=Q", raw, 120)
    if status == 5 or group != pgid:
        return None
    return raw[48:64].split(b"\0")[0].decode("utf-8", "replace"), _iso(sec) if sec else ""


def _mac_group(pgid: int) -> list[tuple[int, str, str]]:
    """#1236, macOS: the processes other than `pgid` itself still running in process group `pgid`, as Linux's group_left
    finds them: libproc lists a group's members (PROC_PGRP_ONLY), each is read again and kept only when its own record
    says that group and a state other than zombie. Written without a Mac to run it on."""
    import ctypes
    lib = _mac_lib()
    buf = (ctypes.c_int * 4096)()
    lib.proc_listpids(2, int(pgid), buf, ctypes.sizeof(buf))          # 2: PROC_PGRP_ONLY
    found = []
    for pid in buf:
        if pid <= 0 or pid == pgid:
            continue
        raw = ctypes.create_string_buffer(136)
        if lib.proc_pidinfo(pid, 3, 0, raw, len(raw)) != len(raw):    # 3: PROC_PIDTBSDINFO
            continue
        import struct
        if struct.unpack_from("=I", raw.raw, 12)[0] != pid:
            continue
        one = _mac_member(raw.raw, int(pgid))
        if one:
            found.append((pid, *one))
    return found


def _win_table() -> dict[int, tuple[int, str]] | None:
    """Windows: {process number: (its parent's number, program name)} for every process, from one Toolhelp snapshot;
    None when it cannot be taken. A process keeps naming the parent that started it after that parent ended."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)     # private: windll's shared prototypes stay as they are
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k.Process32FirstW.restype = k.Process32NextW.restype = wintypes.BOOL
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    snap = k.CreateToolhelp32Snapshot(0x2, 0)               # TH32CS_SNAPPROCESS
    if snap in (None, 0, ctypes.c_void_p(-1).value):
        return None
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(Entry)
        table, ok = {}, k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            table[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = k.Process32NextW(snap, ctypes.byref(e))
        return table
    finally:
        k.CloseHandle(snap)


def _win_start_int(pid: int) -> int | None:
    s = _win_start(pid)
    return int(s[3:]) if s else None


def win_left(pid: int | None, recorded: str | None) -> list[tuple[int, str, str]]:
    """#1236, Windows: the processes still running that were started by the sub-agent `pid` (its recorded start
    `recorded`, proc_start's `nt:...`) or by what it started, after it ended itself: [(number, program name, start as UTC
    text)] oldest first. Windows has no process group to ask for, so this follows the parent each process names (it still
    names it when that parent has ended), from the sub-agent down through parents that are still running, and keeps a
    process only when it began after its parent did (a number reused by another process did not start what began
    before it; what counts as ccx's own goes by the same rule). While another process holds the sub-agent's number,
    only what began before that process did counts.
    This is evidence, not proof: a number reused and then ended in its turn cannot be told from the sub-agent, and a
    process whose own parent has ended too is not linked to it any more: so what this finds is only named, never ended
    (recover.left_running says not sure). [] with no recorded start, on another platform and whenever it cannot be
    read: the old answer (nothing left)."""
    return _win_left(pid, recorded, set())[0]


def _win_left(pid: int | None, recorded: str | None, names: set[str]) -> tuple[list[tuple[int, str, str]], bool]:
    """win_left and whether this same snapshot could account for children named in `names`."""
    if not pid or not isinstance(recorded, str) or not recorded.startswith("nt:"):
        return [], False
    try:                                       # (off Windows the snapshot raises: left_others only asks there)
        s0 = int(recorded[3:])
        table = _win_table()
        if not table:
            return [], False
        holder = None
        if pid in table:
            holder = _win_start_int(pid)
            # Not readable: it left the system after the snapshot, as if it had never been in it (#1636), or something
            # holds the number and refuses. pid_alive says no to both; a new snapshot tells them apart.
            if holder is None and pid in (_win_table() or {pid: None}):
                return [], False               # nothing to compare with
            if holder == s0 and pid_alive(pid):
                return [], False               # the sub-agent itself is still there: nothing was left
            holder = None if holder == s0 else holder
        starts: dict[int, int | None] = {}

        def after(p, q, slack=0):
            """Did `p` begin after `q`, as far as both are known? Then it is not q's parent: it got an ended one's number (#2365)."""
            for n in (p, q):
                if n not in starts:
                    starts[n] = _win_start_int(n) if n in table else None
            return None not in (starts[p], starts[q]) and starts[p] > starts[q] + slack
        mine, x = set(), os.getpid()           # this process, its ancestors and what it started: never counted
        below = x                              # the last one on the way up whose start is known
        while x and x not in mine and not after(x, below, slack=2 * 10 ** 7):       # 2 s: the clock may be set back a little (nested.LATER)
            mine.add(x)
            below = below if starts[x] is None else x
            x = table.get(x, (0, ""))[0]
        mine_below, grow = {os.getpid()}, True
        while grow:
            grow = False
            for p, (parent, _) in table.items():
                # An open handle can keep the ended launcher in this snapshot.
                # Its children belong to the attempt, not to our other helpers.
                if p == pid and holder is None:
                    continue
                if parent in mine_below and p not in mine_below and not after(parent, p):
                    mine_below.add(p)
                    grow = True
        mine |= mine_below
        found, todo, unsure = {}, [(pid, s0)], set()
        while todo:
            parent, began = todo.pop()
            for p, (up, name) in table.items():
                if up != parent or p in found or p == pid or p in unsure:
                    continue
                # A handle can keep our ended launcher listed, making its children look like ours too.
                at = _win_start_int(p) if p not in mine and began is not None and pid_alive(p) else None
                if at is None:
                    # Access denied can look like an exit. Follow an uncertain link only to check for a
                    # possible agent below it, never to name a process as this run's.
                    if names:
                        unsure.add(p)
                        todo.append((p, None))
                    continue
                if at < began or (parent == pid and holder is not None and at >= holder):
                    continue
                found[p] = (at, name)
                todo.append((p, at))
        left = [(p, name, _iso((at - 116444736000000000) / 1e7)) for p, (at, name) in
                sorted(found.items(), key=lambda kv: (kv[1][0], kv[0]))]
        return left, not any(Path(table[p][1]).stem.lower() in names for p in unsure)
    except Exception:  # noqa: BLE001 — not readable: nothing is judged
        return [], False


def scan_left(pid: int | None, recorded: str | None, names: set[str] | None) -> tuple[list[tuple[int, str, str]], bool]:
    """Only the closing run asks for evidence that its agent is gone. Other callers want the usual list."""
    if names is not None and os.name == "nt":
        return _win_left(pid, recorded, names)
    return left_others(pid, recorded), True


def win_unread(pid: int, recorded: str | None) -> bool:
    """Windows: is `win_left`'s [] only that nothing could be read (no start recorded, no list of the processes, something that
    refuses holds the number)?"""
    if os.name != "nt":
        return False
    try:
        table = _win_table() if isinstance(recorded, str) and recorded.startswith("nt:") else None
        return not table or pid in table and _win_start_int(pid) is None and pid in (_win_table() or {pid: None})
    except Exception:  # noqa: BLE001
        return True


def left_others(pid: int | None, recorded: str | None) -> list[tuple[int, str, str]]:
    """#1236: what a sub-agent that ended itself left running, (number, program name, start as UTC text) each: on Linux and
    macOS the other members of the process group its number names (group_left), on Windows the processes that began
    under it (win_left). [] when there are none or they cannot be looked for here."""
    if os.name == "nt":
        return win_left(pid, recorded)
    if sys.platform == "darwin":
        try:
            return _mac_group(int(pid)) if pid else []
        except Exception:  # noqa: BLE001
            return []
    return [_linux_one(p) for p in group_left(pid)]


END_GRACE_SEC = 3.0             # what a sub-agent's programs get to end by themselves before they are killed (not Windows)


@contextlib.contextmanager
def _finish_check(check):
    """Retry an interrupted read before ending a group. Never retry the signal itself, and pass Ctrl-C on."""
    try:
        result = check()
    except KeyboardInterrupt:
        yield check()
        raise
    else:
        yield result


def end_tree(pid: int | None, reap=None) -> bool:
    """kill_tree, but asked first where a program can be asked (not Windows): SIGTERM to the process group, so that the
    agent's CLI can end the commands it put in sessions of their own, which no signal to its group reaches. What is
    still in the group after END_GRACE_SEC is killed, at once when the wait is broken off (a second Ctrl-C).
    For our own child pass its Popen so we can also see when another thread has reaped it. A plain reap callback
    still works for callers that only need to keep zombies out of the group."""
    if os.name == "nt" or not pid:
        return kill_tree(pid)
    import signal
    poll = getattr(reap, "poll", reap)

    def still_ours():
        try:
            os.killpg(int(pid), 0)
        except OSError:
            return False
        # A live number after wait means a new owner. The leader may have exited during SIGTERM itself.
        return getattr(reap, "returncode", None) is None or not pid_alive(pid)

    force = True
    try:
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except OSError:
            force = False
            return False
        late = time.monotonic() + END_GRACE_SEC
        while time.monotonic() < late:
            time.sleep(0.05)
            if poll:
                poll()
            if not still_ours():
                force = False
                return True
            if (unreaped(pid) or not pid_alive(pid)) and not group_left(pid):
                break                             # only ended ones that nobody waited for, or not readable here
    finally:
        if force:                                  # including Ctrl-C during SIGTERM
            with _finish_check(still_ours) as ours:
                if ours:
                    kill_tree(pid)
    return True


class Program(NamedTuple):
    parent: int
    group: int
    name: str
    started: str        # UTC text, "" when unknown
    start: tuple        # as the system wrote it down: tells a reused number from this program


def _mac_program(pid: int, lib) -> Program | None:
    import ctypes
    import struct
    raw = ctypes.create_string_buffer(136)              # struct proc_bsdinfo, see _mac_member; pbi_ppid is at 16
    if lib.proc_pidinfo(pid, 3, 0, raw, len(raw)) != len(raw) or struct.unpack_from("=I", raw.raw, 12)[0] != pid:
        return None
    group, = struct.unpack_from("=I", raw.raw, 100)
    said = _mac_member(raw.raw, group)
    return said and Program(struct.unpack_from("=I", raw.raw, 16)[0], group, *said, struct.unpack_from("=QQ", raw.raw, 120))


def _linux_program(pid: int) -> Program | None:
    fd = _proc_open(pid)
    try:
        stat = _proc_read(fd, "stat")
    finally:
        os.close(fd)
    rest = stat.rpartition(b")")[2].split()
    name, group, ticks = _stat_fields(stat)
    boot = _boot()
    return None if rest[0] in (b"Z", b"X") else Program(
        int(rest[1]), group, name, _iso(boot[0] + ticks / boot[1]) if boot else "", (ticks,))


def _programs() -> dict[int, Program]:
    """The programs that run now, as far as this user may read them. OSError where they cannot be listed."""
    if sys.platform == "darwin":
        import ctypes
        lib, buf = _mac_lib(), (ctypes.c_int * 16384)()
        lib.proc_listpids(1, 0, buf, ctypes.sizeof(buf))                # 1: PROC_ALL_PIDS
        pids, one = [n for n in buf if n > 0], lambda n: _mac_program(n, lib)
    elif not _linux() or _proc_scan_unavailable():
        raise OSError("not readable here")
    else:
        pids, one = _proc_pids(), _linux_program
    found = {}
    for pid in pids:
        with contextlib.suppress(OSError, ValueError, IndexError):      # gone meanwhile
            if got := one(pid):
                found[pid] = got
    return found


def _words_of(pid: int) -> tuple[list[bytes], list[bytes]]:
    """(its command line, its environment) as it was started. macOS leaves the environment out for its own programs
    (/bin/bash, /bin/sleep) while System Integrity Protection is on, which is why `under` is there too."""
    if sys.platform != "darwin":
        fd = _proc_open(pid)
        try:
            return _proc_read(fd, "cmdline").split(b"\0"), _proc_read(fd, "environ").split(b"\0")
        finally:
            os.close(fd)
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    ask, size = (ctypes.c_int * 3)(1, 49, pid), ctypes.c_size_t(0)      # CTL_KERN, KERN_PROCARGS2
    if lib.sysctl(ask, 3, None, ctypes.byref(size), None, ctypes.c_size_t(0)):
        raise OSError(ctypes.get_errno(), "sysctl")
    buf = ctypes.create_string_buffer(size.value)
    if lib.sysctl(ask, 3, buf, ctypes.byref(size), None, ctypes.c_size_t(0)):
        raise OSError(ctypes.get_errno(), "sysctl")
    return _mac_words(buf.raw[:size.value])


def _mac_words(raw: bytes) -> tuple[list[bytes], list[bytes]]:
    """KERN_PROCARGS2: how many arguments (an int), the program's path, NULs, the arguments, the environment."""
    n = int.from_bytes(raw[:4], sys.byteorder)
    words = raw[4:].partition(b"\0")[2].lstrip(b"\0").split(b"\0")
    return words[:n], words[n:]


def _is_ccx(argv: list[bytes]) -> bool:
    """ccx itself, however it was started: its background work ends by itself, and a delegation has a run of its own."""
    first = [a.replace(b"\\", b"/").rpartition(b"/")[2] for a in argv[:3]]
    return first[:1] == [b"ccx"] or first[:1] != [] and first[0][:2].lower() == b"py" and (
        first[1:2] in ([b"ccx"], [b"ccx.py"]) or first[1:3] == [b"-m", b"ccx"])


def _looked(look) -> tuple[list, bool]:
    """(what `look` yields, did it come to its end), waited for at most LEFT_SCAN_SEC: see _tree_left."""
    import threading
    found, whole = [], threading.Event()

    def go():
        with contextlib.suppress(Exception):    # cannot be listed here: `whole` stays unset
            for x in look():
                found.append(x)
            whole.set()
    t = threading.Thread(target=go, daemon=True, name="ccx-look")
    with contextlib.suppress(RuntimeError):         # no thread
        t.start()
        t.join(LEFT_SCAN_SEC)
    done = whole.is_set()
    return list(found), done


def under(pid: int | None) -> dict[int, tuple]:
    """What runs under `pid` right now, {number: its start}, to be asked before it is ended: whoever is still there then
    has another parent. Not what a ccx started: that is a run of its own."""
    return look_under(pid)[0]


def look_under(pid: int | None) -> tuple[dict[int, tuple], bool, dict[int, tuple]]:
    """`under`, whether ccx could look at all of them, and the same with every ccx and what it started."""
    def look():
        all_, seen, todo = _programs(), set(), [(pid, False)]
        kids: dict[int, list[int]] = {}
        for n, x in all_.items():
            kids.setdefault(x.parent, []).append(n)
        while todo:
            up, below_ours = todo.pop()
            for n in kids.get(up, ()):
                ours = below_ours
                with contextlib.suppress(OSError, ValueError):
                    ours = ours or _is_ccx(_words_of(n)[0])
                if n not in seen:
                    seen.add(n)
                    todo.append((n, ours))
                    yield n, all_[n].start, ours
    if not pid or os.name == "nt":
        return {}, True, {}
    found, whole = _looked(look)
    return {n: at for n, at, ours in found if not ours}, whole, {n: at for n, at, _ in found}


def still_at_work(run_id: str | None, before: Mapping[int, tuple] | None = None, told=(), group: int | None = None,
                  wait: float = 0.0, every: bool = False) -> tuple[list[tuple[int, str, str]], bool]:
    """What a run's sub-agent started that still runs after it was ended, (number, program name, start as UTC text) each,
    and whether ccx could look at all of them: the programs with this run in the environment they were started with
    (CCX_PARENT_RUN, which every sub-agent has), those of `before` (`under`) and those of `told`, an earlier answer. ccx
    only names them. Not what is left in `group`, which was just killed, and nothing of a ccx among them: not itself, what it
    started, nor what shares its process group (the shell and the `| tail` around a `ccx run`). `wait`: how long they get
    to end. `every`: a ccx, and what is its, too: `ccx sum -- <tests>` that the
    agent ran may still change files. Nothing on Windows (the Job Object). A program that was given another environment and whose parent had ended
    before is not found."""
    if os.name == "nt":
        return [], True
    mark, before, told = f"CCX_PARENT_RUN={run_id}".encode(), before or {}, {(n, at) for n, _, at in told if at}

    all_: dict[int, Program] = {}

    def look():
        all_.update(_programs())
        for pid, x in list(all_.items()):
            if pid == os.getpid() or group and x.group == group:
                continue
            mine, ccx = before.get(pid) == x.start or (pid, x.started) in told, False
            with contextlib.suppress(OSError, ValueError):      # another user's (sudo), or gone
                argv, env = _words_of(pid)
                mine, ccx = mine or bool(run_id) and mark in env, not every and _is_ccx(argv)
            if mine:
                yield pid, x, ccx

    def once():
        all_.clear()
        got, whole = _looked(look)
        ours, groups = {n for n, _, ccx in got if ccx}, {x.group for _, x, ccx in got if ccx}

        def below(pid: int) -> bool:
            seen: set[int] = set()
            while pid in all_ and pid not in seen and pid not in ours:
                seen.add(pid)
                pid = all_[pid].parent
            return pid in ours
        return sorted(((n, x.name, x.started) for n, x, _ in got if x.group not in groups and not (ours and below(n))),
                      key=lambda f: (f[2], f[0])), whole
    late = time.monotonic() + wait
    while (left := once())[0] and time.monotonic() < late:
        time.sleep(0.2)
    return left


def runs_at_work() -> tuple[set[str], bool]:
    """The runs that a program of now was started under (CCX_PARENT_RUN), itself aside: which of them to ask `still_at_work`
    about, in one look at all programs; and whether it could look at all of them. Nothing on Windows, as there."""
    mark = b"CCX_PARENT_RUN="

    def look():
        for pid in _programs():
            with contextlib.suppress(OSError, ValueError):
                if pid != os.getpid():
                    yield from (x[len(mark):].decode("ascii", "replace") for x in _words_of(pid)[1] if x.startswith(mark))
    if os.name == "nt":
        return set(), True
    found, whole = _looked(look)
    return set(found), whole


def _carries(environ: bytes, token: str) -> bool:
    """Does this environ (NUL-separated, as /proc gives it) hold `token` as one whole item of CCX_CHECK_TREE?"""
    key = CHECK_TREE_VAR.encode() + b"="
    return any(token in item[len(key):].decode("ascii", "replace").split(":")
               for item in environ.split(b"\0") if item.startswith(key))


def _left_one(pid: int, job) -> tuple[int, int, str] | None:
    """(pid, starttime, comm) if this process carries the check's token, did not start before its root and is not in
    the root's process group; None if not, or if it cannot be read (another user's, not dumpable, gone). That group
    was just sent SIGKILL: a member still in /proc is on its way out, not left running."""
    try:
        fd = _proc_open(pid)
    except OSError:
        return None
    try:
        comm, pgrp, start = _stat_fields(_proc_read(fd, "stat"))
        if job.start is not None and start < job.start:      # older than the check: not started by it
            return None
        if job.pgrp is not None and pgrp == job.pgrp:        # in the group the kill reached
            return None
        return (pid, start, comm) if _carries(_proc_read(fd, "environ"), job.token) else None
    except (OSError, ValueError, IndexError):
        return None
    finally:
        os.close(fd)


def _tree_left(job, wait: float = LEFT_SCAN_SEC) -> tuple[list[tuple[int, int, str]], str]:
    """(the processes still carrying the check's token, "" when every process was looked at, else why not). Read by a
    daemon thread, at most `wait` seconds: reading a process's environ can block while it is stuck (uninterruptible
    sleep), and a daemon thread never keeps ccx from exiting. What the thread finds after the wait is dropped."""
    import threading
    found, lock, state = [], threading.Lock(), {"done": False, "late": False, "error": ""}
    me = os.getpid()

    def scan():
        try:
            for pid in _proc_pids():
                hit = None if pid == me else _left_one(pid, job)
                if hit:
                    with lock:
                        if state["late"]:
                            return
                        found.append(hit)
            with lock:
                state["done"] = True
        except Exception as e:  # noqa: BLE001 — not done: reported as an unfinished look, with the error's type
            with lock:
                state["error"] = type(e).__name__

    t = threading.Thread(target=scan, daemon=True, name="ccx-check-scan")
    try:
        t.start()
    except RuntimeError:                       # "can't start new thread"
        return [], "could not start (no thread: RuntimeError)"
    t.join(wait)
    with lock:
        state["late"] = True
        why = ("" if state["done"] else f"stopped on an error ({state['error']})" if state["error"]
               else f"did not finish within {wait:g}s")
        return list(found), why


def _boot() -> tuple:
    global _BOOT
    if _BOOT is None:
        try:
            with open("/proc/stat", encoding="ascii", errors="replace") as f:
                btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
            _BOOT = (btime, os.sysconf("SC_CLK_TCK"))
        except Exception:  # noqa: BLE001 — start times are then left out
            _BOOT = ()
    return _BOOT


def _tree_job_left(job, how: str) -> tuple[tuple[int, bool] | None, str]:
    """After a timeout or a stop (`how`): ((how many processes the check started are still running, whether ccx could
    look at all of them), the run record's text naming them) on Linux; (None, "") elsewhere; (None, why) when it failed
    (the tail is then as before)."""
    if not isinstance(job, _TreeMark):
        return None, ""
    try:
        left, unfinished = _tree_left(job)
        left.sort(key=lambda x: (x[1], x[0]))
        parts = []
        if left:
            boot = _boot()
            from datetime import datetime, timezone

            def started(ticks: int) -> str:
                if not boot:
                    return ""
                at = datetime.fromtimestamp(boot[0] + ticks / boot[1], timezone.utc)
                return f" started {at.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            shown = ", ".join(f"pid {pid}{started(start)} comm={comm}" for pid, start, comm in left[:LEFT_SHOWN])
            more = f" (+{len(left) - LEFT_SHOWN} more)" if len(left) > LEFT_SHOWN else ""
            parts.append(f"still running after the {how}, not ended by ccx (may include processes this check did "
                         f"not start, and a pid may have been reused since: check the start time and name before "
                         f"ending any): {shown}{more}")
        if unfinished:
            parts.append(f"the look for processes it started that are still running {unfinished}")
        return (len(left), not unfinished), "; ".join(parts)
    except Exception as e:  # noqa: BLE001 — no count, so the tail is today's; the record says what went wrong
        return None, f"the look for processes it started that are still running failed ({type(e).__name__})"


def _win_start(pid: int) -> str | None:
    """Windows: the process's creation time (a FILETIME, fixed when it started: a changed clock does not move it)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)     # private: windll's shared prototypes stay as they are
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetProcessTimes.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return f"nt:{(t[0].dwHighDateTime << 32) | t[0].dwLowDateTime}"
    finally:
        k.CloseHandle(h)


def win_starts() -> dict[int, str]:
    """Windows: {process number: its start, as proc_start gives it} for every process, also those this account may not
    open, from one NtQuerySystemInformation list (kind 5). {} elsewhere and when it cannot be read."""
    if os.name != "nt":
        return {}
    try:
        import ctypes
        import struct
        ask = ctypes.WinDLL("ntdll").NtQuerySystemInformation
        ask.argtypes = (ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
        size, need = 1 << 20, ctypes.c_ulong()
        for _ in range(8):
            buf = ctypes.create_string_buffer(size)
            status = ask(5, buf, size, ctypes.byref(need)) & 0xffffffff
            if status != 0xc0000004:                        # STATUS_INFO_LENGTH_MISMATCH: more processes than room
                break
            size = max(size * 2, need.value + 65536)
        if status:
            return {}
        # each entry: how far the next one is at 0, CreateTime at 32, UniqueProcessId at 80 (68 in a 32-bit Python)
        number, out, at = (("=Q", 80) if ctypes.sizeof(ctypes.c_void_p) == 8 else ("=I", 68)), {}, 0
        while True:
            began, = struct.unpack_from("=Q", buf, at + 32)
            if began:
                out[struct.unpack_from(number[0], buf, at + number[1])[0]] = f"nt:{began}"
            step, = struct.unpack_from("=I", buf, at)
            if not step:
                return out
            at += step
    except Exception:  # noqa: BLE001 — not known, as in proc_start
        return {}


def _linux_start(pid: int) -> str | None:
    """Linux: `linux:<boot id>:<pid namespace>:<time namespace>:<start ticks>`. The start is in clock ticks after
    boot, not converted to wall-clock time (that moves when the clock is set); the boot id tells a reboot; the pid
    namespace says whose pid numbers these are (another container's process 5 is not ours); the time namespace
    (`-` when it cannot be read) because starttime is shifted by it. Nothing is read unless /proc is this process's own
    pid namespace's (the check the leftover scan makes: /proc/self is us, NSpid has one level): a /proc mounted from
    another namespace answers about other processes. That check also wants our own `environ` and `stat` readable (it
    was made for the leftover scan, #959): when it fails, no identity can be taken at all, and the old behaviour (judge
    by the number) stays, the safe direction."""
    if _proc_scan_unavailable():
        return None
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
        boot = f.read().strip()
    ns = os.readlink("/proc/self/ns/pid").partition("[")[2].rstrip("]")      # "pid:[4026531836]" -> the number
    try:
        tns = os.readlink("/proc/self/ns/time").partition("[")[2].rstrip("]") or "-"
    except OSError:
        tns = "-"                                                           # Linux before 5.6: no time namespaces
    ticks = _start_of(pid)
    if not boot or not ns or ticks is None:
        return None
    return f"linux:{boot}:{ns}:{tns}:{ticks}"


def _mac_start(pid: int) -> str | None:
    """macOS: `mac:<seconds>.<microseconds>`, when the process started (#1273). The kernel wrote it down then, so a
    clock changed later does not move it. From libproc's proc_pidinfo, so no `ps` is started and no date text is read.
    None for a process of another user, an ended one nobody has reaped, and an answer that is not the whole record
    (struct proc_bsdinfo in <sys/proc_info.h>: 136 bytes, pbi_pid at 12, pbi_start_tvsec and _tvusec at 120)."""
    import ctypes
    import struct
    info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    info.restype = ctypes.c_int
    info.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    buf = ctypes.create_string_buffer(136)
    if info(pid, 3, 0, buf, len(buf)) != len(buf):           # 3: PROC_PIDTBSDINFO
        return None
    sec, usec = struct.unpack_from("=QQ", buf.raw, 120)
    if struct.unpack_from("=I", buf.raw, 12)[0] != pid or not sec or usec >= 1_000_000:
        return None
    return f"mac:{sec}.{usec:06d}"


def proc_start(pid: int | None) -> str | None:
    """Who this process number is right now, as a short string, or None when that cannot be read (no such process,
    no permission, a platform without a reader). The same process gives the same string for as
    long as it lives; a process that took the number later gives another one. Run records keep it (`ccx_start`,
    `pid_start`) so that a reused number can be told from the original (#1045)."""
    if not pid:
        return None
    try:
        if os.name == "nt":
            return _win_start(int(pid))
        if sys.platform.startswith("linux"):
            return _linux_start(int(pid))
        if sys.platform == "darwin":
            return _mac_start(int(pid))
    except Exception:  # noqa: BLE001 — unknown, and unknown always means "still the same"
        return None
    return None


def clock_base() -> float:
    """The time of day this machine started at, by its clock now: less than earlier when the clock was set back since.
    Windows: always from the tick count, because time.monotonic reads another counter from Python 3.13 on."""
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetTickCount64.restype = ctypes.c_ulonglong
            return round(time.time() - k.GetTickCount64() / 1000, 3)
        except Exception:  # noqa: BLE001 — read while this module loads: no ccx command may fail on it
            pass
    return round(time.time() - time.monotonic(), 3)


CLOCK_BASE_AT_START = clock_base()          # of this process: its own start is compared with others' too (ccx.nested)


def same_process(pid: int | None, recorded: str | None) -> bool:
    """False only when it is proven that `pid` is not the process `recorded` (a proc_start string) was taken from: both
    can be read, are from the same kind of reader, and differ. Anything else (nothing recorded, an old record, not
    readable here, another platform or pid namespace) is True: a run is better taken for still there than closed under
    its own feet."""
    if not recorded or not pid:
        return True
    now = proc_start(pid)
    if not now:
        return True
    old, new = str(recorded).split(":"), now.split(":")
    if old[0] != new[0]:
        return True
    if old[0] in ("nt", "mac"):
        return recorded == now
    if old[0] == "linux" and len(old) == 5 and len(new) == 5:
        # (boot, pid ns, time ns, ticks); any other length (a draft 4-part format that was never released) is unknown
        o_boot, o_ns, o_tns, o_ticks = old[1], old[2], old[3], old[4]
        if o_boot != new[1]:
            # another boot: nothing from before it is running. ccx_alive only asks for records of this host name; two
            # machines sharing one host name (a shared hub) are not told apart by that, and this answer is then wrong
            # for a number that is free on the other machine. Known remainder: the code before this change judged
            # such a record gone as well, whenever the number was free here.
            return False
        if o_ns != new[2] or o_tns != new[3]:
            return True               # another pid or time namespace (or one unreadable on one side): cannot tell
        return o_ticks == new[4]
    return True


def _start_matches(recorded, now: str | None) -> bool | None:
    """True when a recorded process start (proc_start) and the one read now prove the same process, False when
    they prove another one, None when they cannot be compared (nothing recorded or readable, another reader or pid
    namespace). Stricter than same_process, which answers True for "cannot tell"."""
    if not (isinstance(recorded, str) and recorded and now):
        return None
    old, new = recorded.split(":"), now.split(":")
    if old[0] != new[0]:
        return None
    if old[0] in ("nt", "mac"):
        return recorded == now
    if old[0] == "linux" and len(old) == 5 and len(new) == 5:
        if old[1] != new[1]:
            return False                 # another boot
        if old[2] != new[2] or old[3] != new[3]:
            return None
        return old[4] == new[4]
    return None


def ccx_alive(rec: dict) -> bool:
    """Is the ccx process that owns this run record still there? Its number is alive and, where the record kept its
    start (`ccx_start`), the process holding it is the one that started the run. A number reused by an unrelated
    process says no (#1045)."""
    pid = rec.get("ccx_pid")
    if not pid_alive(pid):
        return False
    # another machine's record (a shared hub): its start says nothing about the process here that has the same number
    if pid == os.getpid() or rec.get("host") != socket.gethostname():
        return True
    return same_process(pid, rec.get("ccx_start"))


def starting(rec: dict) -> bool | None:
    """Of a record whose agent has not started: is the ccx process that prepares it still there? Before that only `started_by`
    names the process. None: it does not say, or names one of another machine."""
    by = rec.get("started_by")
    if rec.get("ccx_pid") or not isinstance(by, dict) or by.get("host") != socket.gethostname():
        return None
    return ccx_alive({"ccx_pid": by.get("pid"), "ccx_start": by.get("start"), "host": by["host"]})


def wall_now() -> str:
    """The wall-clock moment, UTC ISO 8601 with milliseconds (a timestamp to read back, never to subtract: durations
    come from a monotonic clock, time.perf_counter, which wall-clock changes cannot move on Windows or POSIX)."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def bind_receipt(inv, ids: dict) -> None:
    """Add the per-launch receipt to the wire prompt and its schema. The reusable task
    text (including a retry's original prompt) must never carry an earlier attempt's IDs."""
    from .config import RESULT_SCHEMA

    note = ("\nFor these IDs, use null if you do not know them. "
            "Return these two fields unchanged in the final JSON result: " + json.dumps(ids) + "\n")
    schema = RESULT_SCHEMA.read_text(encoding="utf-8")
    extended = json.loads(schema)
    fields = {k: {"type": ["string", "null"]} for k in ids}
    extended["properties"].update(fields)
    extended["required"].extend(ids)
    encoded = json.dumps(extended)
    # The adapters send the schema as a file, inline on argv, or in the task text.
    for flag in ("--output-schema", "--json-schema"):
        if flag not in inv.argv:
            continue
        i = inv.argv.index(flag) + 1
        if inv.argv[i] == str(RESULT_SCHEMA):
            directory = inv.last_message_file.parent if inv.last_message_file else inv.spill_dir
            if directory is None:
                continue  # no per-run file location: keep the original schema and still send the note
            path = directory / "receipt.schema.json"
            path.write_text(encoded, encoding="utf-8")
            inv.argv[i] = str(path)
        else:
            # Keep the inline adapter's relaxed required list.
            inline = json.loads(inv.argv[i])
            inline["properties"].update(fields)
            inv.argv[i] = json.dumps(inline)
    if "--input-format" in inv.argv and inv.argv[inv.argv.index("--input-format") + 1] == "stream-json":
        msg = json.loads(inv.stdin)
        msg["message"]["content"] = msg["message"]["content"].removesuffix(schema) + encoded + note
        inv.stdin = json.dumps(msg) + "\n"
    else:
        if inv.stdin.endswith(schema):
            inv.stdin = inv.stdin.removesuffix(schema) + encoded
        inv.stdin += note


def execute(agent: str, inv: Invocation, timeout: int, env: dict, on_session=None, watch=None,
            watch_every: float = 20.0, on_start=None, stop_file: Path | None = None,
            stall_sec: float = 0, on_line=None, registered=None) -> tuple[Outcome, str, str]:
    """Run the sub-agent, streaming stdout so the session id is persisted the moment it appears. `watch()` is
    asked every `watch_every` seconds while it runs; a reason it returns stops the run (e.g. a spending cap): a text,
    or (kind, text) for another kind than over_budget.
    `on_line(line)` gets each stdout line as it arrives.
    `on_start(pid)` gets the child's pid at once. False refuses the launch, True confirms that the PID was
    registered before any abandonment. A later PID write sets the shared `registered` event under the record
    lock. A plain `ccx stop` also stops a registered process.
    Windows: the sub-agent and what it starts are held in a Job Object, so every way of stopping it also ends a program
    whose parent has already exited, which `taskkill /T` cannot find. One that ends by itself leaves what it started
    running. `Outcome.tree_job` says why a stop may have missed one: the job could not be made or joined (the kill is
    then the tree alone), or a process in it was not gone in time. Ctrl-C is passed on, without an outcome.
    `stall_sec` > 0 (experimental, run.stall_minutes): no stdout line for that long stops the tree too, as a
    timeout marked `stalled`; 0 leaves the run exactly as before. A `stop_file` that already exists starts no
    process: the outcome is user_stopped at once (#1046). So does a final.lock beside it: the run was closed meanwhile (`--abandon`)."""
    import threading
    import time
    registered = registered or threading.Event()

    def cancelled() -> bool:
        if stop_file is None:
            return False
        if stop_file.exists():
            return True
        if registered.is_set() or not (stop_file.parent / "final.lock").exists():
            return False
        return not registered.is_set()  # the PID may have been published during exists()

    if cancelled():
        # #1046: a `ccx stop` that landed while the run was getting ready: the sub-agent is not started at all
        return Outcome(ok=False, error="stopped by `ccx stop`", kind="user_stopped"), "", ""
    if inv.last_message_file:
        # an earlier attempt of this run wrote its answer there: a program that ends without one must not hand that in as
        # its own (it was then refused as another dispatch's receipt, and the run stopped there)
        try:
            inv.last_message_file.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        from .semantic_cli import launch_argv
        if inv.receipt:
            bind_receipt(inv, inv.receipt)
        if inv.pictures:
            get(agent).add_pictures(inv)
        argv = launch_argv(inv.argv)     # #713: a .cmd shim never gets an argument cmd.exe would re-interpret
    except (ValueError, OSError) as e:       # OSError: a picture that cannot be read
        return Outcome(ok=False, error=f"could not start {agent} (ccx launch refused): {e}", kind="error"), "", ""
    job = _AgentJob()                    # before Popen: only the join is left between the start and the job
    try:
        if cancelled():                  # receipt and command preparation may have taken a while
            job.close()
            return Outcome(ok=False, error="stopped by `ccx stop`", kind="user_stopped"), "", ""
        # bytes, decoded line by line with decode_output (#335): a text-mode pipe with errors="replace" turned any
        # non-UTF-8 byte into U+FFFD for good
        proc = subprocess.Popen(argv, cwd=str(inv.cwd), env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_flags())
    except OSError as e:
        job.close()
        oc = Outcome(ok=False, error=f"could not start {agent} (ccx launch failed): {e}", kind="error")
        return oc, "", ""
    err_chunks: list[str] = []
    out_lines: list[str] = []
    seen = False
    fired: list[bool] = []
    stopped: list[tuple[str, str]] = []      # (kind, why)
    left: list[tuple[int, str, str]] = []
    done_ev = threading.Event()
    rc = -1

    below: dict[int, tuple] = {}             # what ran under it when it was stopped
    every: dict[int, tuple] = {}             # and with what a ccx had started there
    unseen: list[bool] = []                  # that look did not come to its end
    cut: list[bool] = []                     # it was asked to end while it ran: an exit code of 0 is then no success
    group_ended = False                      # shared by the watcher and the wait below, under job.end's lock

    def _ours():
        if proc.poll() is not None:
            # #1950: the POSIX group can outlive its leader. On Windows only the job is safe after wait.
            return os.name != "nt" and not pid_alive(proc.pid)
        if os.name != "nt":
            cut.append(True)
        return True

    def _end_group():
        nonlocal group_ended
        if group_ended:
            return
        try:
            if proc.poll() is None:
                found, whole, more = look_under(proc.pid)
                below.update(found)
                every.update(more)
                if not whole:
                    unseen.append(True)
        finally:                                    # also on a second Ctrl-C meanwhile
            with _finish_check(_ours) as ours:
                group_ended = True                  # end_tree itself finishes cleanup even on Ctrl-C
                if ours and not end_tree(proc.pid, proc) and proc.poll() is None:
                    proc.kill()

    def _stop():
        job.end(_end_group)

    def _stop_after_wait():
        if os.name == "nt":
            job.end()           # the job still holds its programs, even after the leader has exited
        else:
            _stop()
        remaining, whole = still_at_work(env.get("CCX_PARENT_RUN"), below, group=proc.pid, wait=LEFT_GRACE_SEC)
        job.why = job.why or ("" if whole and not unseen else "ccx could not look at all programs it may have left running")
        return remaining

    try:                        # from here on Ctrl-C ends the sub-agent, also while it is still starting
        job.add(proc)
        started_at, t_launch = wall_now(), time.perf_counter()       # #392: launch moment
        first_event: list = []                                         # [(wall, monotonic)] of the first stdout line
        accepted = None
        if on_start:
            try:
                accepted = on_start(proc.pid)
                if accepted is True:
                    registered.set()
            except Exception:  # noqa: BLE001 — bookkeeping alone is optional, cancellation is still checked below
                pass
        refused = False

        def refuse_start():
            nonlocal refused
            refused = True
            stopped.append(("user_stopped", "stopped by `ccx stop`"))
            try:
                _stop()
            except Exception as e:  # noqa: BLE001 — report the tree failure and still end the child we hold
                job.why = f"{type(e).__name__}: {e}"
            # Never send the brief, even if the tree could not be ended. We still own the child handle.
            if proc.poll() is None:
                proc.kill()
            proc.stdin.close()

        if accepted is False or cancelled():
            refuse_start()
        t_err = threading.Thread(target=lambda: err_chunks.extend(decode_output(raw) for raw in proc.stderr),
                                 daemon=True)
        t_err.start()

        def _tell():
            if cancelled():              # a stop while this thread was waiting to run
                refuse_start()
                return
            try:
                proc.stdin.write(brief)
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        # apart: a program that never reads a long brief must meet the time limit and `ccx stop` as well
        if not refused:
            # UTF-8 with the platform's line ending, as the former text-mode pipe wrote it
            brief = inv.stdin.replace("\n", os.linesep).encode("utf-8")
            threading.Thread(target=_tell, daemon=True).start()

        def _kill():
            fired.append(True)
            _stop()

        def _watch():
            import time
            nxt = time.monotonic() + watch_every
            while not done_ev.wait(min(1.0, watch_every) if stop_file else watch_every):
                if refused:
                    return
                if cancelled():
                    stopped.append(("user_stopped", "stopped by `ccx stop`"))
                    _stop()
                    return
                if not watch or time.monotonic() < nxt:
                    continue
                nxt = time.monotonic() + watch_every
                try:
                    why = watch()
                except Exception:  # noqa: BLE001 — a failing check never stops the run
                    why = None
                if why:
                    stopped.append(why if isinstance(why, tuple) else ("over_budget", why))
                    _stop()
                    return
        if not refused and (watch or stop_file):
            threading.Thread(target=_watch, daemon=True).start()
        awake = Awake()                          # neither limit runs while the computer sleeps
        last_event = [0.0]                       # the last stdout line (each is one event of the CLI's JSON stream)
        quiet_limit = max(0.0, stall_sec or 0.0)

        def _limits():
            step = min(STEP, quiet_limit / 4) if quiet_limit else STEP
            while not done_ev.wait(step if fired else max(0.01, min(step, timeout - awake.now()))):
                now = awake.now()                # asked until the end, also after a stop: `slept` must stay true
                quiet = now - last_event[0]
                if now >= timeout:
                    if not fired:
                        _kill()
                elif quiet_limit and quiet >= quiet_limit and not stopped and not (stop_file and stop_file.exists()):
                    stopped.append(("stalled", f"stalled: no event from {agent} for {quiet:.0f}s "
                                               f"(run.stall_minutes = {quiet_limit / 60:g})"))
                    _stop()
        threading.Thread(target=_limits, daemon=True).start()
        for raw in proc.stdout:
            last_event[0] = awake.now()
            if not first_event:
                first_event.append((wall_now(), time.perf_counter()))
            line = decode_output(raw)
            out_lines.append(line)
            if on_line:
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001 — showing the output must never kill the run
                    pass
            if not seen and on_session:
                sid = _first_session_id(agent, line.strip())
                if sid:
                    seen = sid
                    try:
                        if on_session(sid) is True:
                            registered.set()
                    except Exception:  # noqa: BLE001 — bookkeeping must never kill the run
                        pass
        rc = proc.wait()
        if ended := bool(fired or stopped or stop_file and stop_file.exists()):
            left = _stop_after_wait()
        done_ev.set()
        timed_out = bool(fired)
        t_err.join(timeout=5)
        so, se = "".join(out_lines), "".join(err_chunks)
        # An answer printed before the child received the task cannot turn a refused launch into a success.
        oc = (Outcome(ok=False) if refused else
              read_back(PARSERS[agent], so, se, rc or (-15 if cut else 0), inv.last_message_file, seen or None))
        if inv.receipt and oc.result is not None:
            # Missing IDs stay missing. A receipt is never populated from the outgoing prompt.
            reported = oc.result if isinstance(oc.result, dict) else {}
            oc.receipt = {key: reported.get(key) for key in inv.receipt}
        if not stopped and stop_file and stop_file.exists() and not oc.ok:
            stopped.append(("user_stopped", "stopped by `ccx stop`"))
            if not ended and not group_ended:       # a request first seen while reading the result
                left = _stop_after_wait()
    except BaseException:
        _stop()                 # Ctrl+C or a crash in ccx: its own process group no longer gets the signal
        raise
    finally:
        done_ev.set()
        job.close()             # only now: a stop seen while the result is read also ends what it left (#2330)
    oc.started_at, oc.exit_code, oc.tree_job, oc.slept_s = started_at, rc, job.why, awake.slept()
    oc.left_running, oc.was_under = left, every
    if first_event:
        oc.first_event_at = first_event[0][0]
        oc.startup_seconds = round(max(0.0, first_event[0][1] - t_launch), 3)
    if timed_out and not oc.ok:
        oc.error, oc.kind = f"timed out after {timeout}s", "timeout"
    if stopped and not (stopped[0][0] in ("user_stopped", "stalled", "max_usd") and oc.ok):
        # a stop that came as the sub-agent finished keeps its finished result: nothing done is thrown away
        oc.ok, oc.kind, oc.error = False, *stopped[0]
        if oc.kind == "stalled":
            # kept as a timeout: every rule for a timeout (no climb, resumable, not learned as the model's
            # failure, ccx resume / ui / lanes / merge) applies unchanged; `stalled` says which kind of timeout
            oc.kind, oc.stalled = "timeout", True
    if oc.kind == "quota" and not oc.retry_after and quota_hint(oc.error or ""):
        # whatever the agent, but only from an error that is itself the quota one: a later error may name another time
        from .quota_signals import parse_reset_time
        oc.retry_after = parse_reset_time(oc.error)
    return oc, so, se
