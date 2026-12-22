"""When a dispatched agent's program ends without a result (killed, crashed, never came up): may another vendor's agent
go on, and if not, why. `delegate.run` does the switch; `ccx/takeover.py` is something else, the session-start notice
about another tool's own stopped conversation."""
from __future__ import annotations

import time

WAIT_S = 5.0            # what a dead agent started gets this long to end by itself


def enabled(cfg: dict) -> bool:
    return (cfg.get("defaults") or {}).get("crash_fallback", True) is True


def stopped_midway(oc) -> bool:
    """Its program ended with an error and no result. A quota or capacity stop, a time-out, a login problem, a
    machine fault (env) and an agent that answered "failed" have kinds or results of their own and are not this."""
    return bool(oc) and not oc.ok and oc.kind == "error" and not oc.result and not oc.auth_problem


def still_running(record: dict, wait: float = WAIT_S) -> list[str]:
    """Programs the stopped agent started that still run after a short wait: then nobody else may edit its files.
    Only named, never ended (on Windows the link to the agent is evidence, not proof)."""
    from .runners import left_others
    end = time.monotonic() + wait
    while True:
        left = left_others(record.get("pid"), record.get("pid_start"))
        if not left or time.monotonic() >= end:
            return [f"{name or 'process'} ({pid})" for pid, name, _ in left[:3]]
        time.sleep(0.25)


def reviewers(prev: dict | None) -> tuple[str, ...]:
    """Agents that reviewed the earlier run: whoever takes its fix round over must be another one."""
    review = (prev or {}).get("review")
    found = []
    for key in ("by", "first_by"):            # "<agent>:<model>:<effort>"; first_by: a second look replaced it
        rung = review.get(key) if isinstance(review, dict) else None
        name = rung.split(":", 1)[0] if isinstance(rung, str) else ""
        if name and name not in found:
            found.append(name)
    return tuple(found)


def why_not(p, cfg: dict, agent: str, left: list[str], target: dict | None, excluded: tuple[str, ...]) -> str:
    if left:
        return f"nobody took over: {', '.join(left)} still runs and may edit the files"
    if target:
        return "nobody took over: the task as first given could not be read"
    from .plan import no_switch_reason
    why = no_switch_reason(p, cfg, agent)
    if why:
        return f"nobody took over: {why}"
    if excluded:
        return f"nobody took over: {', '.join(excluded)} reviewed this job and no third tool is set up"
    return "nobody took over: no other tool is set up and allowed"
