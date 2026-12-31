"""A run that is over, but the agent it had at work still runs (`agent_running`, noted by takeover_run.itself_at_work as the run ended):
it may go on editing, so nobody goes on with that job, takes it in or undoes it meanwhile."""
from __future__ import annotations

import socket
import time

from .cliparts import left_of

WAIT_S = 5.0            # a program that is just ending gets this long before nobody goes on because of it (takeover_run.WAIT_S)


def said_left(left) -> list[str]:
    return [f"{name or 'process'} ({number})" for number, name, _ in left[:3]]


def itself_since(rec: dict, not_agent=(), doubts: bool = True) -> str | None:
    """Of a run that is over: why nobody may go on with its job yet. Its agent still ran when it ended (`agent_running`) and
    runs now. `not_agent`: the numbers that the person looked at and said are not it. `doubts` False: one whose start cannot
    be compared (nothing recorded, another container) does not count."""
    still = _still(rec, not_agent, doubts)
    return (f"{_said(rec, still)}. End it or wait until it ends, then go on (`ccx resume` and `--carry-on`: if you looked and it is not that agent, add "
            f"--not-agent {still[0][0]})") if still else None


def outlived(rec: dict) -> str | None:
    """The same for who only has to know that it is there (one that only may be it does not count); the caller says what to do."""
    return _said(rec, still) if (still := _still(rec, (), False)) else None


def once_over(look) -> str | None:
    """`look()`, asked again for a moment: why nobody may go on, None as soon as it finds nothing."""
    late = time.monotonic() + WAIT_S
    while (why := look()) and time.monotonic() < late:
        time.sleep(0.25)
    return why


def _said(rec: dict, still: list) -> str:
    return f"run {rec.get('run_id')} is over, but its agent itself still runs and may edit the files: {', '.join(said_left(still))}"


def _still(rec: dict, not_agent, doubts: bool) -> list[tuple[int, str, str]]:
    from .runners import _start_matches, pid_alive, proc_start, unreaped
    rows = rec.get("agent_running")
    if not isinstance(rows, list) or rec.get("host") not in (None, socket.gethostname()):
        return []
    rows = [r for r in rows if isinstance(r, dict) and type(r.get("pid")) is int and 0 < r["pid"] < 2 ** 31]
    began = {r["pid"]: r.get("start") for r in rows}
    return [x for x in left_of([{"left_running": rows}]) if x[0] not in (not_agent or ()) and pid_alive(x[0]) and not unreaped(x[0])
            and _start_matches(began[x[0]], proc_start(x[0])) in ((True, None) if doubts else (True,))]
