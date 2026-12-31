"""The list of work that goes on by itself (ccx/standby.py), `state/go-on.json`, and its alarms in Windows (ccx/alarm.py): one
is there while something is on the list, none otherwise. It only says where to look: {"runs": {run id: {"at": when to look
at it, or null while it works, "idle": tries in a row that got nowhere, "quiet": no reason to wake the computer, "cut": when
it went down under this run, "new": the run that was started to go on with it, "errors": how often ccx itself failed at its
time}}, "lists": {project folder: the same for a queue with the person's yes (ccx/listwake.py), with "wake": a later time to
wake the computer for, "no_alarm": why Windows did not take one, "since": when it began to wait, "why": for what, "root": the path of the folder, "args", "said", "cwd",
"session", "agreed" and "logins" (names of variables only): how and when its `ccx q run` was started, "n": how often it went on by itself}, "set": the alarms as
registered}. Whether one may go on is told from its own record, at that moment: nothing in this file makes ccx start something."""
from __future__ import annotations

import contextlib
import hashlib
import json
import time
from pathlib import Path

from . import alarm, awake, ledger, oslock
from .config import Paths, hub_named
from .jsonfile import atomic_json

FMT = 1
KINDS = ("runs", "lists")
AGAIN_S = 86400.0               # an alarm registered longer ago is registered anew: Windows deletes it after 8 days


def _file(p) -> Path:
    return p.state / "go-on.json"


def lock(p, wait: float = 10.0):
    return oslock.hold(p.state / "go-on.lock", wait, "the list of work that goes on by itself")


def beat(p, key: str) -> Path:
    """The sign of life of the `ccx q run` that works on that queue."""
    return p.state / f"list-{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:16]}.beat"


def read(p) -> dict:
    """OSError: it is there and cannot be read, which does not mean that nothing waits."""
    try:
        got = json.loads(_patiently(_file(p).read_text, encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        got = None
    got = got if isinstance(got, dict) and got.get("fmt") == FMT else {}
    got = {**got, **{k: {x: e for x, e in part.items() if isinstance(e, dict)} if isinstance(part := got.get(k), dict) else {}
                     for k in KINDS}}
    got["lists"] = {k: e for k, e in got["lists"].items() if isinstance(e.get("root"), str)}
    return got


def _patiently(what, **more):
    """Windows refuses what another program has open for a moment."""
    for _ in range(20):
        with contextlib.suppress(PermissionError):
            return what(**more)
        time.sleep(0.05)
    return what(**more)


def write(p, got: dict) -> None:
    if entries(got) or got.get("set"):
        atomic_json(_file(p), {"fmt": FMT, **got})
    else:
        _patiently(_file(p).unlink, missing_ok=True)
    at_work = {beat(p, k) for k, e in got["lists"].items() if e.get("at") is None}
    with contextlib.suppress(OSError):
        for f in {*p.state.glob("list-*.beat")} - at_work:
            f.unlink(missing_ok=True)


def entries(got: dict) -> list[dict]:
    return [e for k in KINDS for e in got[k].values()]


def arm(p, got: dict) -> None:
    """The alarms as the list needs them now, or none. OSError: Windows did not take one."""
    if not alarm.here():
        got.pop("set", None)
        return
    have = got.get("set") or {}
    if not entries(got):
        if got.pop("set", None) and not alarm.drop(p.hub):
            got["set"] = {"left": True}                 # looked at again by the next run, `ccx doctor` and uninstall
        return
    mains, times = awake.on_mains(), {True: [], False: []}
    for e in entries(got):
        at, later = (e[k] if ledger.is_finite_num(e.get(k)) else None for k in ("at", "wake"))
        if at is not None:
            times[mains and not e.get("quiet")].append(at)
        if mains and later and 0 < later - time.time() < alarm.DAYS * 86400:
            times[True].append(later)
    at, wake = min(times[False], default=None), min(times[True], default=None)
    if (not have.get("left") and (have.get("at", 0), have.get("wake", 0)) == (at, wake)
            and 0 <= time.time() - have["made"] < AGAIN_S):
        return
    got["set"] = {"left": True}                         # until all of it is done
    alarm.put(p.hub, command(p), at)
    if wake:
        alarm.put(p.hub, command(p), wake, wake=True)
    gone = wake or not (have.get("wake") or have.get("left")) or alarm.drop(p.hub, wake=True)
    got["set"] = {"at": at, "wake": wake, "made": time.time(), **({} if gone else {"left": True})}


def arm_or_say(p, got: dict) -> None:
    """`arm`. Where Windows refuses, a queue stays on the list, with why (listwake.kick starts it all the same); OSError when there
    is none, or a single run loses by it."""
    try:
        arm(p, got)
    except OSError as why:
        for e in got["lists"].values():
            e["no_alarm"] = " ".join(str(why).split())[:200]
        if got["runs"] or not got["lists"]:
            raise
    else:
        for e in got["lists"].values():
            e.pop("no_alarm", None)


def same(a: dict | None, b: dict | None) -> bool:
    """Is that entry of a queue as it was, whatever Windows said of the alarm since?"""
    a, b = ({k: v for k, v in (x or {}).items() if k != "no_alarm"} for x in (a, b))
    return a == b


def command(p) -> list[str]:
    """What the alarm gives Python to run."""
    return [str(Path(__file__).parent / "commands" / "go_on.py"), str(p.hub), *(["named"] if hub_named() else [])]


def clear(p, run_id: str | None = None, why: str = "it was called off", wait: float = 10.0,
          judging: bool = False, runs_only: bool = False) -> dict[str, dict]:
    """A person wants nothing (more) to go on by itself, or not this run (or the queue of this folder), or no single run
    (`runs_only`). What was on the list. OSError, oslock.Busy: it could not be written down. `judging`: its verdict's lock is held by this process."""
    if not _file(p).exists() or run_id and not any(run_id in part for part in map(read(p).get, KINDS)):
        return {}                                       # nor is Windows asked anything then
    with lock(p, wait):
        got = read(p)
        gone = {k: got["runs"].pop(k) for k in ([run_id] if run_id else [*got["runs"]]) if k in got["runs"]}
        if runs_only and not gone:
            return {}                                   # as it was: Windows is asked nothing for the queues
        got["lists"] = {k: e for k, e in got["lists"].items() if runs_only or run_id and k != run_id}
        try:
            arm_or_say(p, got)
        finally:
            write(p, got)
    for rid in gone:                                    # outside: whoever judges a run holds its lock and wants the list
        tell(p, rid, why, waiting=True, judging=judging)
    return gone


def settled(p, run_id: str, judging: bool = False) -> None:
    """Somebody judged that run, or took its changes back. Never raises, never waits long (the queue's lock may
    be held): when the alarm rings all of it is looked at anew."""
    with contextlib.suppress(OSError, ValueError, oslock.Busy):          # `p` may be of a second folder (ccx/beside.py): the run has one record
        clear(Paths(p.hub, p.guessed), run_id, "it was settled", wait=1.0, judging=judging)


def left(p) -> dict:
    """The alarms as registered, as far as this ccx folder knows; {} = none."""
    return read(p).get("set") or {}


def listed(p) -> dict[str, dict]:
    return read(p)["runs"]


def lists(p) -> dict[str, dict]:
    return read(p)["lists"]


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
