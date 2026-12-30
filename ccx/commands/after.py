"""`ccx run --after RUN`: the next leg of the same job, by another agent or in another mode (ccx/handover.py)."""
from __future__ import annotations

from pathlib import Path

NOT_WITH = ("carry_on", "seat", "fork", "worktree", "project", "role", "grant")


def check(a) -> None:
    """What can be said before anything is looked at."""
    if not getattr(a, "after", None):
        return
    wrong = [f"--{x.replace('_', '-')}" for x in NOT_WITH if getattr(a, x, None)]
    if wrong:
        raise ValueError(f"--after does not go with {', '.join(wrong)}")


def begin(p, a) -> dict | None:
    """The run to go on from (its review's fix round, when it had one), with what this command leaves open taken from it:
    the folder, the mode and the review. None without --after."""
    if not getattr(a, "after", None):
        return None
    from .. import fixrounds, joblimits, ledger
    from ..snapshots import sweep
    if Path(a.after).name != a.after or a.after == "..":
        raise ValueError(f"--after {a.after}: that is no run id")
    sweep(p)                            # closes it as interrupted first if its ccx process died mid-run
    prev = fixrounds.last_that_ran(p, {**ledger.load_run(p, a.after), "run_id": a.after})
    rid = prev["run_id"]
    if prev.get("kind") in fixrounds.NOTHING_RAN or not prev.get("cwd") or not prev.get("mode"):
        raise ValueError(f"run {rid} never began, so there is nothing to go on from: send the task as a new run")
    if a.cwd and Path(a.cwd).resolve() != Path(prev["cwd"]).resolve():
        raise ValueError(f"--after {rid} goes on in that run's own folder, {prev['cwd']}: leave --cwd out")
    if not Path(prev["cwd"]).is_dir():
        raise ValueError(f"the folder of run {rid}, {prev['cwd']}, is gone: there is nothing to go on from")
    a.cwd, a.mode, a.new = prev["cwd"], a.mode or prev["mode"], True
    if getattr(a, "to", None) == "auto" and not getattr(a, "provider", None):
        a.to = joblimits.stays_with(p, prev, getattr(a, "model", None)) or a.to
    a.no_fallback = bool(getattr(a, "no_fallback", False) or prev.get("no_fallback"))         # as `ccx resume` keeps it
    held = prev.get("held_to")          # False: --no-escalate; 0: a queue piece with no stronger start left
    a.no_escalate = bool(getattr(a, "no_escalate", False) or isinstance(held, dict) and held.get("escalate") == 0)
    if "--review" not in getattr(a, "_explicit", ()):
        a.review = None                 # as the job has it
    return prev


def whole(p, prev: dict, words: str) -> str:
    """The task as it was first given, and what is asked now: "go on" alone says nothing about how hard the job is."""
    from ..relaypack import task_text
    return "\n\n".join(x for x in (task_text(p, prev), words.strip()) if x)
