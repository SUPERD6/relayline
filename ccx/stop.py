"""`ccx stop <run_id>`: stop a running delegation and keep it resumable.

Stop asks, it does not take over: it writes <run>/stop.request, and the run's own ccx ends the sub-agent's process tree
(runners.end_tree); if it does not, and on Windows at once, stop kills that tree itself. The run's own ccx writes the final state itself (state=stopped,
kind=user_stopped), with everything it parsed so far. Only when that process is gone (killed, crashed, closed
window) does stop close the record and write the ledger row in its place. A run with no ccx_pid yet is still
preparing (#1046): its heartbeat decides, not the missing pid. ledger.claim_final makes sure only one
of the two ever does. A run folder with no run.json yet (#1049) only gets the request: there is nothing to close.
Past the sub-agent (the run is running its check or the review) there is no process for stop itself to kill: stop
answers `requested` after a moment, or `stopped` if the run closed by then. The run's own ccx sees the request: a
running check is ended with its process tree and recorded with no verdict; a review is not interrupted; the run ends
as user_stopped (#828). When nothing was left to run it ends finished with stop_requested set instead (#849).
A run already closed after its ccx process died whose sub-agent is still running (recover.left_running, its start
checked) has that one process tree ended; one that cannot be checked is only named (#1213). The same two kinds hold for
a record still `running` whose ccx process is gone (#1233); while that process is there, it holds the child and the
number is ended as before. A kill request alone is never proof of exit (#1340). `killed` in an answer: this stop's
signal reached the sub-agent, or it saw it end. Mostly false when the run's own ccx was first (`kind` still says it was
stopped), and false where the end could not be confirmed.
--abandon claims the run's final record without sending a request or touching the process. The run's own ccx, when it is
still there, then starts no agent any more and ends one whose PID it had not recorded yet.
"""
from __future__ import annotations

import os
import re
import socket
import sys
import time
from contextlib import contextmanager, suppress
from contextvars import copy_context
from pathlib import Path

from . import happened, lead, ledger, nod, oslock, owed, ownwrites, recover, runners, snapshots
from .assessment import not_seen_to_run, review_of, review_word, task_program
from .cliparts import left_of
from .config import NO_HUB, Paths, no_hub
from .jsonfile import atomic_json
from .runners import ccx_alive, end_tree, kill_tree, same_process
from .runroot import queue_piece


class DispatchStopped(RuntimeError):
    """A stop request prevented dispatch before an agent was launched."""


class HubUnknown(DispatchStopped, ValueError):
    """Nor does one start while it cannot be told which hub is meant: like a stop, no failure of the work."""


def dispatch_mark(p: Paths) -> Path:
    return p.state / "dispatch-stopped.json"


def _ancestors(p: Paths, parent: str | None):
    """Follow dispatch ownership across queue runners as well as ordinary delegations."""
    seen = set()
    while isinstance(parent, str) and re.fullmatch(r"[\w-]+", parent) and parent not in seen:
        seen.add(parent)
        yield parent
        path = (queue_request(p, parent).with_suffix(".json") if parent.startswith("q-")
                else p.runs / parent / "run.json")
        try:
            rec = ledger.read_record(path)
        except (OSError, ValueError, RecursionError):
            return  # a finished queue, an older record, or an owner outside this hub
        if not isinstance(rec, dict) or rec.get("run_id") != parent:
            return
        parent = rec["resumed_from"] if rec.get("review_round") and rec.get("resumed_from") else rec.get("parent_run")


def dispatch_guard(p: Paths, parent: str | None = None) -> None:
    """Every way to give an AI work comes through here."""
    if why := no_hub(p):                     # the caps and the settings of the hub that is meant would not hold
        raise HubUnknown(NO_HUB.format(why=why))
    if dispatch_mark(p).exists():
        raise DispatchStopped("Dispatch is paused in this hub. A person can run `ccx stop --lift` to allow it again.")
    for owner in _ancestors(p, parent or os.environ.get("CCX_PARENT_RUN")):
        request = (queue_request(p, owner) if owner.startswith("q-")
                   else p.runs / owner / "stop.request")
        if request.exists():
            raise DispatchStopped(f"Parent {owner} was stopped. No new dispatch from this run.")


def lift(p: Paths, yes: bool) -> dict:
    if ("CCX_PARENT_RUN" in os.environ or os.environ.get("CCX_ROLE") == "subagent"
            or int(os.environ.get("CCX_DEPTH", "0") or 0) > 0):
        raise ValueError("A sub-agent cannot lift a stop. Ask a person to run `ccx stop --lift`.")
    if not yes:
        if not sys.stdin.isatty():
            raise ValueError("Confirm on a terminal or use `ccx stop --lift --yes`.")
        print("Allow new dispatch in this hub? [y/N] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            raise ValueError("Lift cancelled. Dispatch setting unchanged.")
    unmark(p)
    return {"dispatch_paused": False}


def unmark(p: Paths) -> None:
    ownwrites.about(dispatch_mark(p), None)
    dispatch_mark(p).unlink(missing_ok=True)


def queue_request(p: Paths, qid: str) -> Path:
    return p.state / "queue-runs" / (qid + ".stop")


def queue_runs(p: Paths, qid: str) -> bool:
    """Has this `q run` not ended, as far as its own note in the hub says?"""
    return queue_request(p, qid).with_suffix(".json").exists()


@contextmanager
def queue_runner(p: Paths, qid: str, root: Path):
    """A queue has a local project lock. Publish its identity in the hub too, even between pieces. A stop that came while it
    was ending, or that it could not note, is noted here; failing that it is left for nod.note_stop."""
    request = queue_request(p, qid)
    path = request.with_suffix(".json")
    mine = {"run_id": qid, "pid": os.getpid(), "pid_start": runners.proc_start(os.getpid()),
            "host": socket.gethostname(), "parent_run": os.environ.get("CCX_PARENT_RUN"), "root": str(root)}
    atomic_json(path, mine)

    def noted() -> bool:
        with suppress(OSError, ValueError, RuntimeError):
            if Path(root).is_dir():                         # a drive may be out of reach
                nod.stopped(root)
                return True
        return False
    try:
        yield request
    finally:                                                # also when a piece or Ctrl-C broke it off
        if not (asked := request.exists()) or noted():      # else both stay, for nod.note_stop
            path.unlink(missing_ok=True)
            if asked or not request.exists() or noted():    # it may have come before `path` was gone
                request.unlink(missing_ok=True)
            else:
                atomic_json(path, mine)


def _left_json(pid: int, rec: dict, left=None) -> dict:
    """The answer's `left_running`: the number, the command the record says it ran, that ccx ended nothing and, when the
    sub-agent itself had ended but what it started still runs (#1236), those processes."""
    out = {"pid": pid, "recorded_command": rec.get("child"), "ended": False}
    others = getattr(left, "others", ())
    if others:
        out["others"] = [{"pid": p, "name": name, "started": at} for p, name, at in others]
    return out


def _running_fix_round(p: Paths, rec: dict) -> dict | None:
    """#847: the review fix round of this finished run (its own: review_round >= 1 and pointing back at it), when it is
    running now, else None. A `ccx resume` the person started later is no fix round and is not followed."""
    from .fixrounds import fix_round
    try:
        fix = fix_round(p, rec)
    except (OSError, ValueError, KeyError):
        return None
    return fix if fix and fix.get("state") == "running" else None


def _fix_round_pending(p: Paths, rec: dict) -> bool:
    """#847: the fix round of this finished run may still be about to start: ccx has not written its run.json yet, but
    the run ended less than fixrounds.FIX_ROUND_GRACE ago with issues and a session to fix in, and its ccx is alive. Not
    when the run says none will start (a stop was requested, or --max-usd kept it back)."""
    from .fixrounds import fix_round_due
    try:
        return (not rec.get("stop_requested") and not rec.get("max_usd") and fix_round_due(p, rec)
                and ccx_alive(rec))
    except (OSError, ValueError, KeyError):
        return False


def _fix_may_come(p: Paths, rec: dict) -> bool:
    return _fix_round_pending(p, rec) or owed.being_made(p, rec["run_id"])


def _request(run_dir, host: str) -> None:
    atomic_json(run_dir / "stop.request", {"ts": time.time(), "pid": os.getpid(), "host": host, **lead.behind()})
    ledger.keep_told(run_dir)               # now: the next one to ask writes over it


def call_off(run_dir) -> None:
    """A stop of a run that is over and would go on by itself (ccx/standby.py)."""
    if not (run_dir / "stop.request").exists():
        _request(run_dir, socket.gethostname())


def not_by_itself(p: Paths, run_id: str | None = None) -> dict[str, dict]:
    """It was stopped, so it does not go on by itself either (docs/go-on.md); None: nothing does. What was to. OSError,
    oslock.Busy: it may still."""
    from . import waitlist
    with suppress(OSError, ValueError):                 # its ccx may be about to put it on the list
        if run_id and ledger.load_run(p, run_id).get("kind") == "quota":
            call_off(p.runs / run_id)
    return waitlist.clear(p, run_id)


def queue_runners(p: Paths) -> dict[str, Path]:
    """{id: the folder of its list} of each `q run` that has not ended, also between two pieces."""
    out = {}
    for f in (p.state / "queue-runs").glob("q-*.json"):
        with suppress(OSError, ValueError, TypeError, KeyError, RuntimeError):
            if not _runner_gone(rec := ledger.read_record(f)):
                out[f.stem] = Path(rec["root"])
    return out


def _no_record_yet(p: Paths, run_id: str) -> bool:
    """#1049: `run_id` names a run folder that has no run.json (yet). Only a folder of its own directly under p.runs:
    "", "." or ".." name p.runs or its parents (on Windows trailing dots and spaces are dropped from a path too).
    Not ability._run_dir's test: that lets a trailing dot or space through ("<id>." opens <id> on Windows). A ":" needs
    no rule here: after a drive letter d.name differs, otherwise it names a stream, never another run's folder."""
    d = p.runs / run_id
    return d.name == run_id == run_id.strip(" .") and d.is_dir() and not (d / "run.json").exists()


NOT_RUNNING = "not running: nothing to stop"
_HOST_NAME = re.compile(r"[A-Za-z0-9._-]{1,255}")


def _say_claim_is_held(out: dict, run_id: str, run_dir, rec: dict) -> None:
    """#1136: the run's own ccx process is gone and the record is still `running`, because another process that is not
    this one holds the closing claim (final.lock: a sweep, another `ccx stop`). Saying "its own ccx process" would
    send the reader to wait for a process that no longer exists. Changes `closed_by` (still a string) and adds `why`
    and `closing_held_by` (what the claim itself says: by, pid, host; only what looks like it, never copied as is);
    `stopped`, `state`, `kind` and the exit code stay as they were."""
    held = ledger.final_holder(run_dir)
    if not held or recover.held_by_me(run_dir):
        return                      # nobody claimed it, or the claim is this process's own: nothing new to say
    lock = held[1]
    by = lock.get("by")
    pid = lock.get("pid")
    host = lock.get("host")
    info: dict = {}
    if isinstance(by, str) and 0 < len(by) <= 32 and by.replace("-", "").replace("_", "").replace(" ", "").isalnum():
        info["by"] = by
    if type(pid) is int and 0 < pid < 2 ** 31:
        info["pid"] = pid
    if isinstance(host, str) and _HOST_NAME.fullmatch(host):    # a machine name, nothing else (never free text)
        info["host"] = host
    here = host is None or host == socket.gethostname()          # a claim of an older version has no host: assume here
    who = "another process" + (f" ({info['by']})" if "by" in info else "")
    pid_text = f" (pid {info['pid']})" if "pid" in info else ""
    look = ""
    if "pid" in info and here:
        look = (f" To see what that process is, look it up by its number ({info['pid']}): `tasklist /FI \"PID eq "
                f"{info['pid']}\"` on Windows, `ps -p {info['pid']}` elsewhere.")
    elif not here:
        look = (" The claim was made on another machine" + (f" ({info['host']})" if "host" in info else "") +
                (f"; look the process up there by its number ({info['pid']})" if "pid" in info else "") + ".")
    takes = ("Once that process has ended, the next `ccx stop` or `ccx show` takes the claim over and closes the record."
             if here else
             "A claim made on another machine cannot be checked from here, so it counts as gone only when it has not "
             f"been touched for {recover.STALE_SEC // 60} minutes: after that, the next `ccx stop` or `ccx show` takes "
             "it over and closes the record.")
    out["closed_by"] = "nobody yet (its ccx process is gone; another process holds the claim to close it)"
    out["closing_held_by"] = info
    out["why"] = (f"stop requested, but the run is not closed yet. The run's own ccx process is gone; {who}{pid_text} "
                  f"holds the claim to close the record and has not written the final state yet. Run `ccx stop "
                  f"{run_id}` again in a moment (or look at `ccx show {run_id}`).{look} {takes}")


def _exited(pid: int, start: str | None) -> bool:
    """Require positive evidence. pid_alive alone also says False on a failed read."""
    if not same_process(pid, start):             # the number has already been reused
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k.OpenProcess(0x100000, False, pid)    # SYNCHRONIZE
        if not h:
            return ctypes.get_last_error() == 87   # ERROR_INVALID_PARAMETER: no such PID
        try:
            return k.WaitForSingleObject(h, 0) == 0  # WAIT_OBJECT_0
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    if sys.platform == "darwin":                 # unreaped child, see runners._mac_member
        import ctypes
        import struct
        raw = ctypes.create_string_buffer(136)
        # #1383: arg 1 also finds a zombie (XNU bsd/kern/proc_info.c, proc_pidinfo(): for PROC_PIDTBSDINFO, arg != 0
        # sets findzomb). With 0, an ended child its parent has not reaped answers ESRCH, so its exit was never proven
        n = runners._mac_lib().proc_pidinfo(pid, 3, 1, raw, len(raw))
        return n == len(raw) and struct.unpack_from("=I4xI", raw.raw, 4) == (5, pid)
    return runners.unreaped(pid)


def _unconfirmed(rec: dict, deadline: float) -> recover.Left | None:
    """None proves exit. Otherwise keep the last evidence, including surviving descendants."""
    pid, start = rec["pid"], rec.get("pid_start")
    others = []
    while True:
        try:
            if _exited(pid, start):
                others = runners.left_others(pid, start)
                if not others:
                    return None
        except OSError:
            break
        remaining = deadline - time.monotonic()
        if not remaining > 0:
            break
        time.sleep(min(0.05, remaining))
    return recover.Left(pid, False, others)


# until then the run's own ccx ends it: it looks for the request every second, and at what runs before it asks
OWNER_SEC = runners.END_GRACE_SEC + runners.LEFT_SCAN_SEC + 1.5


def _end(rec: dict) -> bool:
    """End the sub-agent of a run whose own ccx is there. Not Windows: that ccx sees the request and asks it to end; a
    second signal from here would cut short what the agent's CLI does on the first."""
    pid, start = rec.get("pid"), rec.get("pid_start")
    if not pid or not same_process(pid, start):
        return False

    def ended() -> bool:
        return _gone(pid, start) and not runners.group_left(pid)
    if os.name != "nt" and not ended():
        late = time.monotonic() + OWNER_SEC
        while time.monotonic() < late:
            time.sleep(0.05)
            if ended():
                return True
    return same_process(pid, start) and kill_tree(pid)


def _gone(pid: int, start: str | None) -> bool:
    with suppress(OSError):
        return _exited(pid, start)
    return False


def _under(p: Paths, run_id: str) -> dict[int, tuple]:
    """What the run's sub-agent has at work before it is stopped, as runners.still_at_work wants it."""
    with suppress(OSError, ValueError, RecursionError):
        rec = ledger.read_record(p.runs / run_id / "run.json")
        if isinstance(rec, dict) and rec.get("host") == socket.gethostname() and type(pid := rec.get("pid")) is int \
                and pid > 1 and same_process(pid, rec.get("pid_start")):
            return runners.under(pid)
    return {}


def _with_what_goes_on(p: Paths, out: dict, below: dict[int, tuple]) -> dict:
    """The sub-agent has ended, but what it had started may not have: a command in a session of its own is out of reach of
    any signal to the sub-agent's group. Then the run is not known to have stopped, and the answer names them. Not ended:
    they may be meant to stay (a server), and nobody can tell from here."""
    rid = out.get("run_id")
    if out.get("status") == "stop_unknown" or out.get("requested") and not out.get("stopped"):
        return out
    try:
        rec = ledger.read_record(p.runs / rid / "run.json")
        told = left_of(ledger.attempts_of(rec))
    except (OSError, ValueError, RecursionError, TypeError, AttributeError):
        return out
    away = rec.get("host") != socket.gethostname()
    if away:                                                # its own ccx looked, there
        left, whole = told, True
    else:
        left, whole = runners.still_at_work(rid, below, told, wait=runners.LEFT_GRACE_SEC if out.get("stopped") else 0)
    if left:
        return _goes_on(out, left, away)
    return out if whole else {**out, "note": NOT_ALL_SEEN}


NOT_ALL_SEEN = "ccx could not look at all programs it may have left running"


def _goes_on(out: dict, left: list[tuple[int, str, str]], away: bool = False) -> dict:
    before = f"{out['why'].rstrip('.')}. " if out.get("why") else ""
    return {**out, "status": "stop_unknown", "stopped": False, "why": before + going_on(left, away),
            "hint": _unknown(out["run_id"], {}, left=recover.Left(0, False, left))["hint"],
            "left_running": {"sub_agent_ended": True, "ended": False,
                             "others": [{"pid": n, "name": name, "started": at} for n, name, at in left]}}


CUT = ("user_stopped", "interrupted", "killed", "abandoned", "timeout", "over_budget", "max_usd")      # did not end by itself


def _ended_but_goes_on(p: Paths, but: set[str]) -> tuple[list[dict], bool]:
    """For a stop of everything: the runs of this computer that had ended before it and of which something still runs, and
    whether ccx could look at all programs. An earlier answer named it; that there is no run left to stop does not end it.
    Of a run that ended by itself only what was named for one of its agents: what else it left may be meant to stay."""
    rows, seen, whole = [], None, True
    for d in sorted(p.runs.iterdir()) if os.name != "nt" and p.runs.is_dir() else ():
        rid = d.name
        try:
            if rid in but or not (d / "run.json").is_file():
                continue
            rec = ledger.read_record(d / "run.json")
            if rec.get("run_id") != rid or rec.get("state") == "running" or rec.get("host") != socket.gethostname():
                continue
            told, cut = left_of(ledger.attempts_of(rec)), rec.get("kind") in CUT or bool(rec.get("stop_requested"))
            there = [x for x in told if runners.pid_alive(x[0])]
            if cut and seen is None:
                seen, all_ = runners.runs_at_work()
                whole = whole and all_
            if not there and not (cut and rid in seen):
                continue
            left, all_ = runners.still_at_work(rid if cut else None, None, told)
            if not all_:                        # those it did not get to: the number is in use, more is not known
                left, whole = list({x[0]: x for x in (*there, *left)}.values()), False
        except (OSError, ValueError, RecursionError, TypeError, AttributeError, OverflowError):
            continue                                        # one that cannot be read has its answer from `_targets`
        if left:
            rows.append(_goes_on({"run_id": rid, "state": rec.get("state"), "kind": rec.get("kind"), "why": NOT_RUNNING}, left))
    return rows, whole


def going_on(left: list[tuple[int, str, str]], away: bool = False) -> str:
    shown = ", ".join(f"{n} ({name or '?'}{', started ' + at if at else ''})" for n, name, at in left[:recover.SHOWN_LEFT])
    more = f" (+{len(left) - recover.SHOWN_LEFT} more)" if len(left) > recover.SHOWN_LEFT else ""
    return (f"The sub-agent has ended, but {len(left)} program(s) it started "
            + ("still ran on its computer when that was written down" if away else "still run") + f": {shown}{more}. ccx does not end them, "
            "and they may go on changing files. Look at them (`ps -p <number> -o pid,lstart,command`) and end the ones you do "
            "not want (`kill <number>`) before the work goes on.")


def _wait_record(p: Paths, run_id: str, deadline: float) -> dict:
    while True:
        rec = ledger.load_run(p, run_id)
        remaining = deadline - time.monotonic()
        if rec.get("state") != "running" or not remaining > 0:
            return rec
        time.sleep(min(0.2, remaining))


def _unknown(run_id: str, rec: dict, why: str = "", left=None) -> dict:
    hint = f"Check `ccx show {run_id}` before retrying."
    others = getattr(left, "others", ())
    if others and not why:
        why = "The sub-agent exited, but processes it started are still running: " + ", ".join(str(o[0]) for o in others)
    pid = others[0][0] if others else rec.get("pid")
    if type(pid) is int and pid > 0:
        hint += (f' On the run host, inspect PID {pid} with `tasklist /FI "PID eq {pid}"` on Windows '
                 f'or `ps -p {pid}` elsewhere.')
    out = {"run_id": run_id, "status": "stop_unknown", "stopped": False, "killed": False,
           "state": rec.get("state"), "kind": rec.get("kind"), "hint": hint,
           "why": why or "ccx could not confirm that the sub-agent exited."}
    if rec.get("pid"):
        out["left_running"] = _left_json(rec["pid"], rec, left)
    return out


@contextmanager
def record_guard(run_dir, *, required=False):
    """Serialize abandonment with the live owner's intermediate run.json writes."""
    try:
        lock = oslock.take(run_dir / "record.lock", 5, lambda: oslock.Busy("run record is busy"))
    except (oslock.Unlockable, oslock.Busy) as e:
        if required:
            raise RuntimeError(f"Cannot abandon without locking the run record: {e}") from e
        # Busy (False): the owner can still save ordinary progress, but cannot safely register a PID. No lock can be had
        # there (None): --abandon is usually refused as well, so the PID is written as ever and `ccx stop` finds the agent.
        yield None if isinstance(e, oslock.Unlockable) else False
        return
    try:
        yield True
    finally:
        oslock.let_go(lock)


def _abandon(p: Paths, run_id: str) -> dict:
    why = ("Abandoned. A registered agent may still be running. If it was still starting without a recorded "
           "PID, its ccx process cancels the launch or ends the agent.")
    rec = ledger.load_run(p, run_id)
    if rec.get("state") == "running":
        asked, behind = time.time(), lead.behind()
        closed = recover.close_dead(p, run_id, "abandoned", "abandoned", why, "ccx abandon",
                                    claim_guard=record_guard(p.runs / run_id, required=True))
        if closed:
            happened.note(p.runs / run_id, closed, "stop", {"abandoned": True, "ts": asked}, behind)
        rec = closed or ledger.load_run(p, run_id)
    out = {"run_id": run_id, "stopped": False, "killed": False, "state": rec.get("state"), "kind": rec.get("kind")}
    if rec.get("state") == "abandoned":
        out.update(status="abandoned", why=why)
    else:
        out["why"] = f"Run already closed or being closed. Check `ccx show {run_id}`."
    return out


def _single(p: Paths, run_id: str, wait: float, *, abandon: bool = False) -> dict:
    """Not yet what goes on after it (_with_what_goes_on): that is asked once the runs it had started have ended too."""
    out = stop(p, run_id, wait, abandon=abandon, close_unidentified=False)
    if out.get("process_exited"):
        out["stopped"] = True
    return out


def _runner_gone(rec: dict) -> bool:
    """Has the runner of this queue ended, on this computer? A number no process can have is not asked for (Windows)."""
    if not isinstance(rec, dict) or type(pid := rec.get("pid")) is not int or not 1 < pid < 2 ** 31:
        raise ValueError("invalid queue PID")
    return rec.get("host") == socket.gethostname() and _exited(pid, rec.get("pid_start"))


def _no_more_yes(rec: dict) -> None:
    """The runner of a queue was killed, or it is gone, and could not note the stop itself: its yes covers nothing now."""
    if rec["host"] == socket.gethostname() and rec.get("root") and Path(rec["root"]).is_dir():
        nod.stopped(Path(rec["root"]))


def _queue_result(p: Paths, rec: dict, wait: float) -> dict:
    """Never kill a queue by PID. Its workers own their records and the runner stops refilling."""
    rid, pid = rec["run_id"], rec["pid"]
    local = rec["host"] == socket.gethostname()
    deadline = time.monotonic() + wait
    while True:
        if (_exited(pid, rec.get("pid_start")) if local else not queue_runs(p, rid)):
            _no_more_yes(rec)
            return {"run_id": rid, "stopped": True, "pid": pid, "host": rec["host"],
                    "closed_by": "queue runner exited" if local else "remote queue runner released the queue"}
        if not time.monotonic() < deadline:
            out = _unknown(rid, rec, "Queue stop requested. Runner exit is unconfirmed.")
            out["hint"] = f"Check `ccx q ls --long` in the queue project and inspect PID {pid} on {rec['host']}."
            return out
        time.sleep(0.05)


def _targets(p: Paths, root: str | None, results: list[dict]) -> tuple[list[str], dict]:
    """Index the hub by dispatch parent, including finished intermediates. Never follow a plain resume."""
    queues, running, children, begun = {}, set(), {}, {}
    try:                         # the late review of a finished run (ccx/latereview.py): it is stopped, the run is not touched
        late = f"review:{root}" if root and owed.is_owed(ledger.read_record(p.runs / root / "run.json")) else None
    except (OSError, ValueError, RecursionError):
        late = None
    # A stop from inside a worker must live long enough to stop the others and return their evidence.
    protected = set(_ancestors(p, os.environ.get("CCX_PARENT_RUN"))) if root is None else set()
    for folder, queue in ((p.state / "queue-runs", True), (p.runs, False)):
        if not folder.is_dir():
            continue
        for entry in folder.iterdir():
            if queue:
                if not re.fullmatch(r"q-[0-9a-f]{32}\.json", entry.name):
                    continue
                rid, path = entry.stem, entry
            else:
                rid, path = entry.name, entry / "run.json"
                if rid == root or not entry.is_dir() or entry.is_symlink() or not path.is_file():
                    continue
            try:
                rec = ledger.read_record(path)
                if not isinstance(rec, dict) or rec.get("run_id") != rid:
                    raise ValueError("invalid run record")
                parent = rec.get("parent_run")
                if rec.get("review_round") and rec.get("resumed_from"):
                    if isinstance(parent, str):         # also of whoever began it: a list that made up for the review of a run of an earlier one
                        begun.setdefault(parent, []).append(rid)
                    parent = rec["resumed_from"]
                label = rec.get("label")
                if isinstance(label, str) and (label == late or root is None and label.startswith("review:")):
                    parent = label[7:]  # stop reviewers before waiting for their owners during --all
                if isinstance(parent, str):
                    children.setdefault(parent, []).append(rid)
                if queue:
                    if _runner_gone(rec) and root != rid:
                        continue  # a crashed runner may have left its registration behind
                    if root in (None, rid) and rid not in protected:
                        queue_request(p, rid).touch()
                    queues[rid] = rec
                elif rec.get("state") == "running" or recover.left_running(rec, entry):
                    running.add(rid)
                if rid in protected and (queue or rid in running):
                    row = _unknown(rid, rec, "Left running to avoid terminating the caller of `ccx stop --all`.")
                    row["hint"] = "Ask the lead to run `ccx stop --all` from outside this delegation."
                    results.append(row)
            except FileNotFoundError:
                continue  # runner finished between listing and reading
            except (OSError, ValueError, TypeError, KeyError, RecursionError) as e:
                if root is None or rid == root:
                    results.append(_unknown(rid, {}, f"Cannot read run state: {e}"))

    active = (running | queues.keys()) - protected
    nested = {child for group in children.values() for child in group}
    selected = [root] if root else sorted((active | children.keys()) - nested)
    seen = set(selected)
    for more in ({}, begun):                            # those last, so that what waits for a fix is stopped after it
        for rid in selected:
            for child in (*children.get(rid, ()), *more.get(rid, ())):
                if child not in seen:
                    seen.add(child)
                    selected.append(child)
    if root is None:
        selected.extend(sorted(active - seen))  # a bad cycle must not hide a running agent
    elif root not in queues:
        selected.pop(0)  # the ordinary root has its original single-run result
    if root:
        for rid in selected:
            if rid in queues and rid != root:
                queue_request(p, rid).touch()
    return [rid for rid in reversed(selected) if rid in active], queues


def _stop_members(p: Paths, root: str | None, wait: float, *, done: str | None = None) -> list[dict]:
    """done: a run that was stopped already, with an answer of its own; what it started is still looked at."""
    results = []
    selected, queues = _targets(p, root, results)

    def one(rid: str) -> dict:
        try:
            below = {} if rid in queues else _under(p, rid)
            row = (_queue_result(p, queues[rid], wait) if rid in queues else
                   _with_what_goes_on(p, _single(p, rid, wait), below))
            if not row.get("stopped") and row.get("status") != "stop_unknown":
                if row.get("state") in ("finished", "stopped") and not row.get("requested"):
                    row.update(stopped=True, closed_by="already closed during stop")
                else:
                    row.update(stopped=False, status="stop_unknown", hint=f"Check `ccx show {rid}` before retrying.")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
            row = _unknown(rid, {}, f"Could not confirm the stop: {e}")
        return row
    # Let every piece close its record before waiting for the queue that owns it.
    order = sorted((rid for rid in selected if rid != done), key=queues.__contains__)
    side: list[str] = []
    if os.name != "nt" and len(order) > 1:
        # Each gets its time to end, so they are stopped side by side: the last one would work on through all the others'.
        # Not a run that started another of them: its end takes the other's ccx along, before that has closed its record.
        # Nor one that is being reviewed: it cannot close before its reviewer has.
        above = {a for rid in order for a in _ancestors(p, rid) if a != rid}
        labels = [(ledger.look_record(p.runs / rid / "run.json")[0] or {}).get("label") for rid in order if rid not in queues]
        above |= {x[7:] for x in labels if isinstance(x, str) and x.startswith("review:")}
        side = [rid for rid in order if rid not in queues and rid not in above]
    rows: dict[str, dict] = {}
    if side:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as pool:                # each knows who asked, as this thread does
            asked_for = {rid: pool.submit(copy_context().run, one, rid) for rid in side}
        rows = {rid: t.result() for rid, t in asked_for.items()}
    return results + [rows[rid] if rid in rows else one(rid) for rid in order]


def stop_all(p: Paths, wait: float) -> dict:
    try:
        atomic_json(dispatch_mark(p), {"ts": time.time(), "host": socket.gethostname()})
    except OSError as e:
        raise RuntimeError(f"Dispatch mark not written, nothing was stopped: {e}") from e
    rows = _stop_members(p, None, wait)
    more, whole = _ended_but_goes_on(p, {r["run_id"] for r in rows})
    rows += more
    for f in (p.state / "queue-runs").glob("q-*.json"):     # left behind by runners that were killed
        try:
            rec = ledger.read_record(f)
            if _runner_gone(rec):
                _no_more_yes(rec)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
            if f.stem not in {r["run_id"] for r in rows}:
                rows.append(_unknown(f.stem, {}, f"Its runner is gone; whether its list still has a yes is not known: {e}"))
    return {"dispatch_paused": True, "lift": "ccx stop --lift",
            "stopped": [r for r in rows if r["stopped"]],
            "stop_unknown": [r for r in rows if not r["stopped"]],
            **({} if whole else {"note": NOT_ALL_SEEN}),
            "unreachable": ["Agent threads in apps: stop each thread in its app.",
                            "Scheduled tasks in apps: pause or disable them in the app's scheduler.",
                            "Agent sessions ccx did not start: stop them in their original terminal or app.",
                            "Agents started earlier with `ccx relay --launch`: they are not ccx runs; stop them in the terminal they run in."]}


def stop_for_cli(p: Paths, run_id: str, wait: float, *, abandon: bool = False) -> dict:
    """Preserve the plain run response. A tree adds evidence for each active descendant."""
    if abandon:
        return _single(p, run_id, wait, abandon=True)
    if re.fullmatch(r"q-[0-9a-f]{32}", run_id) and not (p.runs / run_id).is_dir():
        rows = _stop_members(p, run_id, wait)
        if not rows or rows[-1]["run_id"] != run_id:
            raise ValueError(f"No running queue {run_id}. Check `ccx q ls --long`.")
        out = rows.pop()
    else:
        late = owed.ask_to_stop(p, run_id)         # a finished run whose late review is being made: that is ended
        if late and not _running_fix_round(p, ledger.load_run(p, run_id)):
            return _stop_late(p, run_id, wait)
        below = _under(p, run_id)
        out = _single(p, run_id, wait)
        # a followed fix round (#847) is `out` itself, not also one of its children: asked twice, a check that takes
        # longer than a moment to end made the same accepted request `stop_unknown`, exit 2 (#1864)
        rows = _stop_members(p, run_id, wait, done=out["run_id"] if "followed_from" in out else None)
        out = _with_what_goes_on(p, out, below)
    if rows:
        out["children"] = rows
        unknown = next((r for r in rows if not r["stopped"]), None)
        if unknown:
            out.setdefault("status", "stop_unknown")
            out.setdefault("hint", unknown["hint"])
        elif out.get("why") == NOT_RUNNING:
            out.update(stopped=True, why="The parent had already ended. Its active descendants stopped.")
    return out


def _stop_late(p: Paths, run_id: str, wait: float) -> dict:
    """The reviewer first, then a look at whether the fix came all the same: that one may have changed files."""
    from .fixrounds import fix_may_start, fix_round
    rows = _stop_members(p, run_id, wait)
    out = _single(p, run_id, wait)
    if "followed_from" not in out:
        fix = fix_round(p, ledger.load_run(p, run_id)) or {}
        mine = next((r for r in rows if r["run_id"] == fix.get("run_id")), None)
        if mine:
            rows.remove(mine)
            out = {**mine, "followed_from": run_id,
                   "why": f"{run_id} had already ended; the fix after its late review, {mine['run_id']}, had just begun "
                          "and was told to stop" + (f": {mine['why']}" if mine.get("why") else "")}
        elif fix and out.get("status") != "stop_unknown":
            out.update(fix_run=fix["run_id"], why="not running: nothing to stop. Its late review found problems, and the "
                                                  f"fix, {fix['run_id']}, has ended")
        elif out.get("status") != "stop_unknown" and fix_may_start(ledger.load_run(p, run_id)) and owed.being_made(p, run_id):
            # it asks for the last time just before the fix starts, whose record takes a moment (#2343)
            out.update(stopped=False, why=f"{NOT_RUNNING} yet. Its late review found problems, and the fix that it may have let through "
                                          "just before has no record so far: stop again in a moment, or watch with "
                                          f"`ccx show {run_id} --wait`")
        elif out.get("status") != "stop_unknown":
            gone = all(r["stopped"] for r in rows) and not owed.being_made(p, run_id)
            waits = owed.is_owed(ledger.load_run(p, run_id))
            out.update({"stopped": gone, **({} if gone else {"requested": True}), **({} if waits else {"had_ended": True}),
                        "why": "the work had ended and is as it was; its late review " + (
                            "was told to stop and starts nothing more" if not gone else
                            "was stopped" if waits else "had just ended too, and nothing more is started")})
    unknown = next((r for r in rows if not r["stopped"]), None)
    if unknown:
        out.setdefault("status", "stop_unknown")
        out.setdefault("hint", unknown["hint"])
    if "followed_from" in out:              # else what was stopped is the review, and what the run left was so before
        out = _with_what_goes_on(p, out, {})
    return {**out, **({"children": rows} if rows else {})}


def stop(p: Paths, run_id: str, wait: float = 15.0, *, abandon: bool = False,
         close_unidentified: bool = True) -> dict:
    run_dir = p.runs / run_id
    host = socket.gethostname()
    if abandon:
        if run_dir.name != run_id or run_id != run_id.strip(" ."):
            raise ValueError("--abandon requires a run id")
        if not (run_dir / "run.json").is_file():
            raise FileNotFoundError(f"no run record yet for {run_id!r}, check `ccx show {run_id} --wait`")
        return _abandon(p, run_id)
    if _no_record_yet(p, run_id):
        # #1049: the id is handed out before run.json is written (--bg prints it, `ccx q ls` shows it as `live`). The
        # run looks for the request before it starts the sub-agent, so leave it; there is no record to close
        if not (run_dir / "stop.request").exists():         # there is no record yet to tell of the first one who asked
            _request(run_dir, host)
        # looked at again after the request went in: still no record means the run has not looked for one yet. A
        # record that appeared meanwhile is handled below like any other
        if not (run_dir / "run.json").exists():
            return {"run_id": run_id, "requested": True, "stopped": False, "state": "running", "kind": None,
                    "killed": False, "closed_by": "its own ccx process",
                    "why": "stop requested. The run has just started (it has not written its record yet): it will not "
                           "start the sub-agent, and ends as user_stopped (or as refused / not_delegated, when it was "
                           "not going to start one anyway). If no record ever appears, its ccx process ended before "
                           f"writing one and nothing is running. Follow it with `ccx show {run_id} --wait`."}
    rec = ledger.load_run(p, run_id)
    if rec.get("state") != "running":
        left = recover.left_running(rec, run_dir)
        if left:
            # whoever settles it later (`ccx q resume`) knows that it was stopped, also when its end stays unknown; and an
            # owner that is still there (`--abandon`) is asked to help, only by this later, explicit stop
            _request(run_dir, host)
        if left and not left[1]:
            # #1213: a number that only looks like its sub-agent (its start cannot be checked here): ended by nobody
            # but the person, who can look at it
            return _unknown(run_id, rec, f"the run was already closed as {rec.get('state')}; "
                            + recover.may_be_left(left, run_id), left)
        if left:
            # #1213: closed (by the sweep, as interrupted) after its ccx process ended, while the sub-agent it had
            # started kept running (its recorded start matches): end that one process and the ones it started,
            # nothing found by name
            killed = end_tree(left[0])
            remaining = _unconfirmed(rec, time.monotonic() + wait)
            if remaining:
                return _unknown(run_id, rec, left=remaining)
            out = {"run_id": run_id, "stopped": True, "state": rec.get("state"), "kind": rec.get("kind"),
                   "killed": killed, "closed_by": "already closed" if rec.get("state") == "abandoned"
                   else "already closed (its ccx process was gone)",
                   "why": (f"the run was already closed as {rec.get('state')}, but its sub-agent (process {left[0]}) "
                           "was still running and has now exited")}
            if rec.get("session_id"):
                out["resume"] = way_on(rec)
            return out
        fix = _running_fix_round(p, rec)
        pending = not fix and _fix_may_come(p, rec)
        if pending:
            # the fix round's run.json appears some time after its parent ends (not a few ms: fixrounds.FIX_ROUND_GRACE):
            # look for it for as long as ccx stop waits anyway
            end = time.time() + wait
            while time.time() < end:
                time.sleep(0.2)
                fix = _running_fix_round(p, rec)
                if fix or not _fix_may_come(p, rec):
                    break
        if fix:
            # the run itself ended when its review found problems; ccx is now running the fix round as a run of its own
            out = stop(p, fix["run_id"], wait, close_unidentified=close_unidentified)
            out["followed_from"] = run_id
            out["why"] = (f"{run_id} had already ended; its review fix round {fix['run_id']} was running, so the stop "
                          f"went to {fix['run_id']}" + (f": {out['why']}" if out.get("why") else ""))
            return out
        if pending and _fix_round_pending(p, rec):
            return {"run_id": run_id, "stopped": False, "state": rec.get("state"), "kind": rec.get("kind"),
                    "why": "not running: nothing to stop yet. Its review fix round did not start while ccx stop waited, "
                           "but it may start any moment (up to 30 s after the run ended): stop again in a moment, or "
                           f"watch with `ccx show {run_id} --wait`"}
        return {"run_id": run_id, "stopped": False, "state": rec.get("state"), "kind": rec.get("kind"),
                "why": NOT_RUNNING}
    _request(run_dir, host)
    if rec.get("host") and rec["host"] != host:
        # the run's own ccx sees the request: within about a second while the sub-agent or the check runs
        if rec.get("pid"):
            remote = {"requested": True, "host": rec["host"], "check": f"ccx show {run_id}"}
            final = _wait_record(p, run_id, time.monotonic() + wait)
            if final.get("state") in ("stopped", "finished"):
                return {**remote, "run_id": run_id, "stopped": True, "state": final["state"],
                        "kind": final.get("kind"), "killed": False, "closed_by": "its own ccx process"}
            return {**_unknown(run_id, rec, "Stop requested on another machine. Exit is unconfirmed."),
                    **remote, "state": final.get("state"), "kind": final.get("kind")}
        return {"run_id": run_id, "requested": True, "host": rec["host"],
                "why": "runs on another machine: its own ccx stops the sub-agent or a running check within about a "
                       "second; a review is not interrupted. It starts nothing more (no review, no fix round) and ends "
                       "as user_stopped, or, when nothing was left to run, finished with stop_requested set "
                       "(no auto-merge)", "check": f"ccx show {run_id}"}
    pid = rec.get("pid")
    if pid is not None and (type(pid) is not int or not 1 < pid < 2 ** 31 or pid in (os.getpid(), os.getppid())):
        return _unknown(run_id, rec, "Cannot verify the recorded PID.")
    parent = ccx_alive(rec)       # #1045: a ccx_pid some other process took over after the run's ccx ended is not it
    # #1046: no ccx_pid and no sub-agent pid yet: the run is still preparing (worktree, snapshot, start-up), before
    # on_start writes them. That says nothing about its ccx being gone, so the heartbeat decides (the sweep's rule):
    # a recent one means it is there. Only a record nothing has touched for recover.STALE_SEC is closed as dead
    preparing = (not parent and not rec.get("ccx_pid") and not rec.get("pid")
                 and not recover.gone(rec, run_dir, time.time()))
    parent = parent or preparing
    maybe, maybe_pid, maybe_left = None, None, None
    if parent:
        # #1045: never end a process number that is provably not the recorded sub-agent any more (same_process: unknown
        # = ok, as its own ccx is there and holds the child)
        killed = _end(rec)
    else:
        # #1233: its ccx is gone, so nothing vouches for the number any more: #1213's two kinds (recover.left_running).
        # A start that matches is ended with what it started; a number that only looks like it is named, not ended
        left = recover.left_running(rec, run_dir)
        killed = bool(left and left[1]) and end_tree(left[0])
        if left and not left[1]:
            maybe_pid, maybe_left = left[0], left
            maybe = recover.may_be_left(left, run_id)
        elif not left:
            # a record left_running does not judge (no `host`: an older version's; older than 14 days): if its
            # number still runs and is not proven another process, say so; nothing is ended
            maybe_pid = recover.unjudged_left(rec)
            maybe = recover.UNJUDGED.format(pid=maybe_pid) if maybe_pid else None
    # Older Python recovery callers close the accounting record even for an unidentified
    # leftover (#1233). The CLI leaves that record open, as it does for an unsuccessful kill.
    if maybe and not close_unidentified:
        return _unknown(run_id, rec, maybe, maybe_left)
    deadline = time.monotonic() + wait
    if pid and not maybe:
        remaining = _unconfirmed(rec, deadline)
        if remaining:
            return _unknown(run_id, rec, left=remaining)
    if parent:
        # no sub-agent pid: past it (running the check or the review, #828), or not started yet. Nothing here can end
        # that step sooner, so wait only the moment a between-attempts stop needs, then answer
        end = deadline if pid else time.monotonic() + min(wait, 2.0)
        rec = _wait_record(p, run_id, end)
        out = {"run_id": run_id, "stopped": rec.get("state") != "running", "state": rec.get("state"),
               "kind": rec.get("kind"), "killed": killed, "closed_by": "its own ccx process"}
        if rec.get("state") == "running":
            if preparing and not rec.get("pid"):    # #1046: the request is in; the run sees it before the sub-agent
                out.update(requested=True, why=(
                    "stop requested. The run is still preparing (no sub-agent PID recorded). Its ccx process "
                    "cancels the launch, or ends the agent if its PID could not be written down, and ends the run as user_stopped. If it is "
                    "still running after a while (its ccx process may already be gone), run `ccx stop "
                    f"{run_id}` again once nothing has changed in it for 10 minutes: that closes it (or the sweep behind "
                    f"`ccx show` has closed it as interrupted by then). See `ccx show {run_id}`."))
            elif pid and rec.get("pid") in (pid, None):
                # Legacy callers use stopped for record closure. The CLI reports the
                # confirmed process exit separately from the owner's pending write.
                out.update(process_exited=True, why=(
                    "The process stopped. Its ccx process has not closed the run yet and will write the final record. "
                    f"Check `ccx show {run_id}` again within a second."))
            elif rec.get("pid"):
                out.update(requested=True, why=(
                    "Stop requested while the sub-agent was starting. Its ccx process has not closed the run yet. "
                    f"Check `ccx show {run_id}`."))
            else:       # the request is in and will be honoured; the run is not stopped yet (exit 0, like another machine)
                out.update(requested=True, why=(
                    "stop requested. The run is past the sub-agent (it is running the check or the review), or is ending one whose "
                    "PID it could not write down: a running "
                    "check is ended within about a second, a review is not interrupted. It starts nothing more (no "
                    "review, no fix round) and ends as user_stopped, or, when nothing was left to run, finished with "
                    f"stop_requested set (no auto-merge). See `ccx show {run_id}`."))
    else:
        failed = None
        try:
            closed = recover.close_dead(p, run_id, "user_stopped", "stopped",
                                        "stopped by `ccx stop` (its ccx process was already gone)", "ccx stop")
        except Exception as e:  # noqa: BLE001 — #1132: a record that cannot be closed (Ctrl+C is not caught): answer as
            closed, failed = None, e                         # before, with the old fields, and say so
        if closed:
            snapshots.late(p, run_id)
        rec = closed or ledger.load_run(p, run_id)
        why = type(failed).__name__ + ("" if isinstance(failed, OSError) else
                                       "; its run.json may have a field of an unexpected shape")
        if failed and rec.get("state") != "running" and recover.held_by_me(run_dir):
            closed = rec                       # this stop wrote the final record; only what came after it failed
        if not closed:
            out = {"run_id": run_id, "stopped": rec.get("state") != "running", "state": rec.get("state"),
                   "kind": rec.get("kind"), "killed": killed, "closed_by": "its own ccx process"}
            if recover.closing_stuck(p, run_id):       # #1132: nobody will close it; closed_by keeps its meaning
                out["closing_failed"] = recover.STUCK_NOTE.format(n=ledger.TAKEOVER_MAX, dir=run_dir)   # as `ccx show`
            elif failed and rec.get("state") == "running":
                out["closing_failed"] = recover.TRY_AGAIN.format(why=why, n=ledger.TAKEOVER_MAX)
            elif rec.get("state") == "running":
                _say_claim_is_held(out, run_id, run_dir, rec)
        else:
            out = {"run_id": run_id, "stopped": True, "state": "stopped", "kind": "user_stopped", "killed": killed,
                   "closed_by": "ccx stop (its ccx process was gone)"}
            if failed:                                 # as `ccx show`'s field: the record is final, its row is not there
                out["ledger_row_missing"] = recover.ROW_LATER.format(why=why, days=recover.SWEEP_DAYS)
    if out.get("kind") == "user_stopped" and rec.get("session_id"):
        if stop_check_state(rec).startswith("passed"):
            # #867: the receipt says "look at the result first" after a passed check; say the same here, before the
            # resume command (which stays: JSON readers may use it)
            out["why"] = stopped_hint(rec)
        out["resume"] = way_on(rec)
    if maybe:
        # the record may be closed, but a process that may be the sub-agent was left running: not "stopped" (exit 2), as
        # a second `ccx stop` on the closed record says too, and no `resume` (it would be refused while that runs; the
        # note gives the --not-agent way once the person has looked)
        out["stopped"] = False
        out.update(status="stop_unknown", hint=f"Check `ccx show {run_id}` before retrying.")
        out.pop("resume", None)
        out["why"] = (out["why"] + "; " if out.get("why") else "") + maybe
        # #1233: what the person needs to handle it themselves, also for JSON readers: the number, the command the
        # record says it ran (`child`, the program's name), and that ccx ended nothing
        out["left_running"] = _left_json(maybe_pid, rec, maybe_left)
    return out


def asked(p: Paths, record: dict) -> bool:
    """Did somebody stop this run, or give it up (`--abandon`)? Also when its record was closed as something else: the
    stop came near its end, or the run's ccx died before it could write that it was stopped."""
    return (record.get("kind") in ("user_stopped", "abandoned") or bool(record.get("stop_requested"))
            or bool(record.get("run_id")) and (p.runs / record["run_id"] / "stop.request").exists())


def way_on(record: dict) -> str:
    """The command that goes on with a stopped run. A queue piece goes on in its queue: `ccx resume` of its run would do
    the work outside it, and the piece would stay stopped."""
    if piece := queue_piece(record):
        return f"ccx q{piece[0]} run --retry {piece[1]} --if-run {record['run_id']}"
    return f"ccx resume {record['run_id']}"


def stop_check_state(record: dict) -> str:
    """#848: what the acceptance check had come to when `ccx stop` ended the run (from the record's own check)."""
    chk = dict(record.get("check") or {})
    if not chk:
        return "not run"
    if chk.get("broken"):
        return "does not count" if chk.get("own_files_changed") else "tested nothing"
    if chk.get("stopped"):                    # ended by the stop itself, or never started because of it
        return "not run" if chk.get("started") is False else "interrupted, no result"
    passed = chk.get("passed")
    if passed is None:
        return "no result"                    # the check did not finish with a verdict
    if not passed:
        return f"failed (exit {chk.get('exit')})"
    if why := not_seen_to_run(chk):
        return f"not confirmed: {why}"
    # a pass is called plain "passed" only when the headline would too (leadview.record_headline's reading of the check)
    if chk.get("unchanged_tree"):
        return "passed, but on a tree the run left unchanged (no evidence of the work)"
    covers = chk.get("covers") if isinstance(chk.get("covers"), dict) else {}
    notes = [text for key, text in (("basis", "only tests the sub-agent wrote or changed"),
                                    ("basis_changed", "its basis changed"), ("covers_unknown", "what it covers is unknown"),
                                    ("weak", "weak"), ("status", "flagged"), ("note", "flagged")) if chk.get(key)]
    notes += [text for key, text in (("self_authored", "only tests the sub-agent wrote or changed"),
                                     ("basis_changed", "its basis changed"), ("unknown", "what it covers is unknown"))
              if covers.get(key) and text not in notes]
    notes += ["a program from the task directory"] if task_program(chk) else []
    return f"passed, but not independent evidence ({'; '.join(notes)})" if notes else "passed"


def stopped_hint(record: dict) -> str:
    """#848: the receipt's hint for a run `ccx stop` ended: the check's result as it stood, and what to do next. A
    passed check is not redone: the person looks at the work first (the stop only kept the review and fix round away)."""
    rid, state = record["run_id"], stop_check_state(record)
    verdict = review_word(review_of(record))
    seen = f"; the review said {verdict}" if verdict != "none" else ""
    if state.startswith("passed"):
        said = "had passed" if state == "passed" else state
        return (f"stopped by ccx stop; the acceptance check {said} and nothing more was started after the stop"
                f"{seen}: look at the result first (`ccx show {rid}`), then decide")
    what = ("no acceptance check had run" if state == "not run" else
            "the acceptance check was interrupted (no result)" if state.startswith("interrupted") else
            f"the acceptance check {state}")
    return f"stopped by ccx stop; {what}{seen}; continue later with `{way_on(record)}`"
