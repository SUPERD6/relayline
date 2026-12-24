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
    try:
        got = json.loads(_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"runs": {}}
    runs = got.get("runs") if isinstance(got, dict) and got.get("fmt") == FMT else None
    return {**got, "runs": {k: v for k, v in runs.items() if isinstance(v, dict)}} if isinstance(runs, dict) else {"runs": {}}


def write(p, got: dict) -> None:
    if got["runs"] or got.get("set"):
        atomic_json(_file(p), {"fmt": FMT, **got})
    else:
        _file(p).unlink(missing_ok=True)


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


def clear(p, run_id: str | None = None, why: str = "it was called off", wait: float = 10.0) -> bool:
    """A person wants nothing (more) to go on by itself, or not this run. Was there anything? OSError, oslock.Busy: it could
    not be written down."""
    if not _file(p).exists():
        return False
    with lock(p, wait):
        got = read(p)
        gone = [run_id] if run_id in got["runs"] else [] if run_id else [*got["runs"]]
        some = bool(gone or not run_id and got.get("set"))
        for rid in gone:
            del got["runs"][rid]
        try:
            arm(p, got)
        finally:
            write(p, got)
            for rid in gone:
                tell(p, rid, why, waiting=True)
    return some


def settled(p, run_id: str) -> None:
    """Somebody judged that run, or took its changes back. Never raises, never waits long (the queue's lock may
    be held): when the alarm rings all of it is looked at anew."""
    with contextlib.suppress(OSError, ValueError, oslock.Busy):
        clear(p, run_id, "it was settled", wait=1.0)


def left(p) -> dict:
    """The alarms as registered, as far as this ccx folder knows; {} = none."""
    return read(p).get("set") or {}


def listed(p) -> dict[str, dict]:
    return read(p)["runs"]


def tell(p, rid: str, why: str, waiting: bool = False) -> None:
    """Write in a run's record why it does not go on by itself, for its receipt and the list of what waits. `waiting`: only
    where the record says that it will."""
    put(p, rid, {"at": None, "why": why}, waiting)


def put(p, rid: str, said: dict, waiting: bool = False) -> None:
    """Read anew and written at once: somebody may have judged it meanwhile."""
    with contextlib.suppress(OSError, ValueError):
        rec = ledger.load_run(p, rid)
        if rec.get("state") == "running" or waiting and not (rec.get("go_on") or {}).get("at"):
            return
        rec["go_on"] = said
        ledger.write_record(p.runs / rid, rec)
