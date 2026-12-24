"""The list of work that goes on by itself (ccx/standby.py), `state/go-on.json`, and its alarms in Windows (ccx/alarm.py): one
is there while something is on the list, none otherwise. It only says where to look: {"runs": {run id: {"at": when to look
at it, or null while it works, "idle": tries in a row that got nowhere, "quiet": no reason to wake the computer, "cut": when
it went down under this run, "new": the run that was started to go on with it, "errors": how often ccx itself failed at its
time}}, "set": the alarms as registered}. Whether a run may go on is told from its own record, at that moment: nothing in this
file makes ccx start something."""
from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from . import alarm, awake, ledger, oslock
from .jsonfile import atomic_json

FMT = 1
AGAIN_S = 86400.0               # an alarm registered longer ago is registered anew: Windows deletes it after 8 days


def _file(p) -> Path:
    return p.state / "go-on.json"


def lock(p, wait: float = 10.0):
    return oslock.hold(p.state / "go-on.lock", wait, "the list of work that goes on by itself")


def read(p) -> dict:
    """OSError: it is there and cannot be read, which does not mean that nothing waits."""
    try:
        got = json.loads(_patiently(_file(p).read_text, encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {"runs": {}}
    runs = got.get("runs") if isinstance(got, dict) and got.get("fmt") == FMT else None
    return {**got, "runs": {k: v for k, v in runs.items() if isinstance(v, dict)}} if isinstance(runs, dict) else {"runs": {}}


def _patiently(what, **more):
    """Windows refuses what another program has open for a moment."""
    for _ in range(20):
        with contextlib.suppress(PermissionError):
            return what(**more)
        time.sleep(0.05)
    return what(**more)


def write(p, got: dict) -> None:
    if got["runs"] or got.get("set"):
        atomic_json(_file(p), {"fmt": FMT, **got})
    else:
        _patiently(_file(p).unlink, missing_ok=True)


def arm(p, got: dict) -> None:
    """The alarms as the list needs them now, or none. OSError: Windows did not take one."""
    have = got.get("set") or {}
    if not got["runs"]:
        if got.pop("set", None) and not alarm.drop(p.hub):
            got["set"] = {"left": True}                 # looked at again by the next run, `ccx doctor` and uninstall
        return
    mains, times = awake.on_mains(), {True: [], False: []}
    for e in got["runs"].values():
        if ledger._is_finite_num(e.get("at")):
            times[mains and not e.get("quiet")].append(e["at"])
    at, wake = min(times[False], default=None), min(times[True], default=None)
    if (not have.get("left") and (have.get("at", 0), have.get("wake", 0)) == (at, wake)
            and 0 <= time.time() - have["made"] < AGAIN_S):
        return
    got["set"] = {"left": True}                         # until all of it is done
    command = [str(Path(__file__).parent / "commands" / "go_on.py"), str(p.hub)]
    alarm.put(p.hub, command, at)
    if wake:
        alarm.put(p.hub, command, wake, wake=True)
    gone = wake or not (have.get("wake") or have.get("left")) or alarm.drop(p.hub, wake=True)
    got["set"] = {"at": at, "wake": wake, "made": time.time(), **({} if gone else {"left": True})}


def clear(p, run_id: str | None = None, why: str = "it was called off", wait: float = 10.0,
          judging: bool = False) -> dict[str, dict]:
    """A person wants nothing (more) to go on by itself, or not this run. What was on the list. OSError, oslock.Busy: it
    could not be written down. `judging`: its verdict's lock is held by this process."""
    if not _file(p).exists() or run_id and run_id not in listed(p):         # nor is Windows asked anything then
        return {}
    with lock(p, wait):
        got = read(p)
        gone = {k: got["runs"].pop(k) for k in ([run_id] if run_id else [*got["runs"]]) if k in got["runs"]}
        try:
            arm(p, got)
        finally:
            write(p, got)
    for rid in gone:                                    # outside: whoever judges a run holds its lock and wants the list
        tell(p, rid, why, waiting=True, judging=judging)
    return gone


def settled(p, run_id: str, judging: bool = False) -> None:
    """Somebody judged that run, or took its changes back. Never raises, never waits long (the queue's lock may
    be held): when the alarm rings all of it is looked at anew."""
    with contextlib.suppress(OSError, ValueError, oslock.Busy):
        clear(p, run_id, "it was settled", wait=1.0, judging=judging)


def left(p) -> dict:
    """The alarms as registered, as far as this ccx folder knows; {} = none."""
    return read(p).get("set") or {}


def listed(p) -> dict[str, dict]:
    return read(p)["runs"]


def tell(p, rid: str, why: str, waiting: bool = False, judging: bool = False) -> None:
    """Write in a run's record why it does not go on by itself, for its receipt and the list of what waits. `waiting`: only
    where the record says that it will. `judging`: as in `clear`."""
    put(p, rid, {"at": None, "why": why}, waiting, judging)


def put(p, rid: str, said: dict, waiting: bool = False, judging: bool = False) -> None:
    """Under the lock of its verdict: somebody may judge it at this moment."""
    with contextlib.suppress(OSError, ValueError), contextlib.nullcontext() if judging else ledger.verdict_lock(p, rid):
        rec = ledger.load_run(p, rid)
        if rec.get("state") == "running" or waiting and not (rec.get("go_on") or {}).get("at"):
            return
        if said["at"] and rid not in listed(p):         # called off just now
            said.update(at=None, why="it was called off")
        rec["go_on"] = said
        ledger.write_record(p.runs / rid, rec)
