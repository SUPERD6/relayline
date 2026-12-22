"""Does this process run inside a job ccx gave to a sub-agent? A sub-agent must not start jobs of its own.

`CCX_DEPTH` says so for what a sub-agent starts itself. An MCP server is started by the agent's program, and Codex hands
its servers only the variables their entry names, so there the answer comes from the process tree: a parent, or a parent's
parent and so on, that a running job's record names. When the tree cannot be read the answer is "maybe", never "no"."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import ledger, runners

DAYS = 3                    # a job still running after this long is not looked for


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


def ancestors(pid: int | None = None) -> list[int] | None:
    """This process's parent, its parent and so on; None when the tree cannot be read."""
    pid = pid or os.getpid()
    table = _parents()
    if table is None or pid not in table:
        return None
    out: list[int] = []
    up = table[pid]
    while up > 0 and up not in out:
        out.append(up)
        up = table.get(up, 0)
    return out


def running(p) -> list[dict]:
    since, out = time.strftime("%Y%m%d", time.localtime(time.time() - DAYS * 86400)), []
    for d in p.runs.iterdir() if p.runs.exists() else ():
        if d.name[:8] < since:
            continue
        try:
            rec = ledger.read_record(d / "run.json") if (d / "run.json").exists() else {}
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("state") == "running":
            out.append(rec)
    return out


def _elsewhere(mine: str | None, start) -> bool:
    """Was `start` (runners.proc_start) taken on this boot in another pid namespace? Its numbers mean nothing here."""
    a, b = str(mine or "").split(":"), str(start or "").split(":")
    return len(a) == len(b) == 5 and a[0] == b[0] == "linux" and a[1] == b[1] and a[2] != b[2]


def inside_job(p) -> str | None:
    """Why this process counts as part of a sub-agent's job, in words, or None when it does not."""
    try:
        deep = int(os.environ.get("CCX_DEPTH", "0") or 0) > 0
    except ValueError:
        deep = True
    if deep or os.environ.get("CCX_ROLE") == "subagent":
        return "this AI is doing a job ccx gave it"
    ups = ancestors()
    if ups is None:
        return "ccx cannot tell here whether this AI is itself doing a ccx job (the process list is not readable)"
    ups, mine, here = set(ups), runners.proc_start(os.getpid()), socket.gethostname()
    for rec in running(p):
        if _elsewhere(mine, rec.get("pid_start")):         # before the host name: a container has one of its own
            return f"ccx cannot tell here whether this AI is itself doing the ccx job {rec.get('run_id')} (another container)"
        if rec.get("host") not in (None, here):
            continue
        for key, start in (("pid", "pid_start"), ("ccx_pid", "ccx_start")):
            if type(rec.get(key)) is int and rec[key] in ups and runners.same_process(rec[key], rec.get(start)):
                return f"this AI is doing the ccx job {rec.get('run_id')}"
    return None
