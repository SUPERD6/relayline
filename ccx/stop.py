"""`ccx stop <run_id>`: stop a running delegation and keep it resumable.

Stop asks, it does not take over: it writes <run>/stop.request and kills the sub-agent's process tree. The run's own
ccx process sees its child end with the request present and writes the final state itself (state=stopped,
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
number is ended as before. A kill request alone is never proof of exit (#1340). --abandon claims
the run's final record without sending a request or touching the process.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

from . import ledger, oslock, recover, runners
from .config import Paths
from .runners import ccx_alive, exe_path, kill_tree, same_process


def _same_image(pid: int, child: str | None) -> bool:
    """With its ccx process gone, is `pid` still the sub-agent it recorded (pids get reused)? Windows only: on POSIX
    the process group stop kills is the sub-agent's own (start_new_session)."""
    if os.name != "nt" or not child:
        return True
    want = child.lower()
    if want.endswith((".cmd", ".bat")):
        want = "cmd.exe"                      # a .cmd shim runs as cmd.exe
    elif "." not in want:
        want += ".exe"
    try:
        r = subprocess.run([exe_path("tasklist"), "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=20, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip().strip('"').split('","')[0].lower() == want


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
    from .commands.records import _fix_round
    try:
        fix = _fix_round(p, rec)
    except (OSError, ValueError, KeyError):
        return None
    return fix if fix and fix.get("state") == "running" else None


def _fix_round_pending(p: Paths, rec: dict) -> bool:
    """#847: the fix round of this finished run may still be about to start: ccx has not written its run.json yet, but
    the run ended less than records.FIX_ROUND_GRACE ago with issues and a session to fix in, and its ccx is alive. Not
    when the run says none will start (a stop was requested, or --max-usd kept it back)."""
    from .commands.records import fix_round_due
    try:
        return (not rec.get("stop_requested") and not rec.get("max_usd") and fix_round_due(p, rec)
                and ccx_alive(rec))
    except (OSError, ValueError, KeyError):
        return False


def _request(run_dir, host: str) -> None:
    (run_dir / "stop.request").write_text(json.dumps({"ts": time.time(), "pid": os.getpid(), "host": host}),
                                          encoding="utf-8")


def _no_record_yet(p: Paths, run_id: str) -> bool:
    """#1049: `run_id` names a run folder that has no run.json (yet). Only a folder of its own directly under p.runs:
    "", "." or ".." name p.runs or its parents (on Windows trailing dots and spaces are dropped from a path too).
    Not ability._run_dir's test: that lets a trailing dot or space through ("<id>." opens <id> on Windows). A ":" needs
    no rule here: after a drive letter d.name differs, otherwise it names a stream, never another run's folder."""
    d = p.runs / run_id
    return d.name == run_id == run_id.strip(" .") and d.is_dir() and not (d / "run.json").exists()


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
        n = runners._mac_lib().proc_pidinfo(pid, 3, 0, raw, len(raw))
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
        lock = oslock.take(run_dir / "record.lock", 5, lambda: oslock.Unlockable("run record is busy"))
    except oslock.Unlockable as e:
        if required:
            raise RuntimeError(f"Cannot abandon without locking the run record: {e}") from e
        yield                    # the owner still checks final.lock before writing, even on timeout
        return
    try:
        yield
    finally:
        oslock.let_go(lock)


def _abandon(p: Paths, run_id: str) -> dict:
    why = "Abandoned without stopping the process. It may still be running."
    rec = ledger.load_run(p, run_id)
    if rec.get("state") == "running":
        rec = (recover.close_dead(p, run_id, "abandoned", "abandoned", why, "ccx abandon",
                                  claim_guard=record_guard(p.runs / run_id, required=True))
               or ledger.load_run(p, run_id))
    out = {"run_id": run_id, "stopped": False, "killed": False, "state": rec.get("state"), "kind": rec.get("kind")}
    if rec.get("state") == "abandoned":
        out.update(status="abandoned", why=why)
    else:
        out["why"] = f"Run already closed or being closed. Check `ccx show {run_id}`."
    return out


def stop_for_cli(p: Paths, run_id: str, wait: float, *, abandon: bool = False) -> dict:
    """The same proof and exit reporting for a single run and a pipeline stage."""
    out = stop(p, run_id, wait, abandon=abandon, close_unidentified=False)
    if out.get("process_exited"):
        out["stopped"] = True
    return out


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
        if left and not left[1]:
            # #1213: a number that only looks like its sub-agent (its start cannot be checked here): ended by nobody
            # but the person, who can look at it
            return _unknown(run_id, rec, f"the run was already closed as {rec.get('state')}; "
                            + recover.may_be_left(left, run_id), left)
        if left:
            # #1213: closed (by the sweep, as interrupted) after its ccx process ended, while the sub-agent it had
            # started kept running (its recorded start matches): end that one process and the ones it started,
            # nothing found by name
            if rec.get("state") == "abandoned" and ccx_alive(rec):
                _request(run_dir, host)  # only this later, explicit stop asks the live owner to help
            killed = kill_tree(left[0])
            remaining = _unconfirmed(rec, time.monotonic() + wait)
            if remaining:
                return _unknown(run_id, rec, left=remaining)
            out = {"run_id": run_id, "stopped": True, "state": rec.get("state"), "kind": rec.get("kind"),
                   "killed": killed, "closed_by": "already closed" if rec.get("state") == "abandoned"
                   else "already closed (its ccx process was gone)",
                   "why": (f"the run was already closed as {rec.get('state')}, but its sub-agent (process {left[0]}) "
                           "was still running and has now exited")}
            if rec.get("session_id"):
                out["resume"] = f"ccx resume {run_id}"
            return out
        fix = _running_fix_round(p, rec)
        pending = not fix and _fix_round_pending(p, rec)
        if pending:
            # the fix round's run.json appears some time after its parent ends (not a few ms: records.FIX_ROUND_GRACE):
            # look for it for as long as ccx stop waits anyway
            end = time.time() + wait
            while time.time() < end:
                time.sleep(0.2)
                fix = _running_fix_round(p, rec)
                if fix or not _fix_round_pending(p, rec):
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
                "why": "not running: nothing to stop"}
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
                 and not recover._gone(rec, run_dir, time.time()))
    parent = parent or preparing
    maybe, maybe_pid, maybe_left = None, None, None
    if parent:
        # #1045: never end a process number that is provably not the recorded sub-agent any more (same_process: unknown
        # = ok, as its own ccx is there and holds the child)
        killed = bool(rec.get("pid")) and same_process(rec["pid"], rec.get("pid_start")) and kill_tree(rec["pid"])
    else:
        # #1233: its ccx is gone, so nothing vouches for the number any more: #1213's two kinds (recover.left_running).
        # A start that matches is ended with what it started; a number that only looks like it is named, not ended
        left = recover.left_running(rec, run_dir)
        killed = bool(left and left[1]) and kill_tree(left[0])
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
                    "stop requested. The run is still preparing (the sub-agent has not started): it stops once the "
                    "preparing steps are done, before it starts the sub-agent, and ends as user_stopped. If it is "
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
                    "stop requested. The run is past the sub-agent (it is running the check or the review): a running "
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
        from .delegate import stop_check_state, stopped_hint
        if stop_check_state(rec).startswith("passed"):
            # #867: the receipt says "look at the result first" after a passed check; say the same here, before the
            # resume command (which stays: JSON readers may use it)
            out["why"] = stopped_hint(rec)
        out["resume"] = f"ccx resume {run_id}"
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
