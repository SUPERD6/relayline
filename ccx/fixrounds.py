"""The fix round after a review: a finished run whose review found problems is continued once in its own session, as a
run of its own. This finds that run, says whether one is about to start or just ended, and follows the chain to the
last one, for `ccx show`, `ccx stop`, the wake-up line and the MCP job tools."""
from __future__ import annotations

import time

from . import ledger

POLL_SEC = 2.0                          # `ccx show --wait` reads run.json this often
FIX_ROUND_GRACE = 30.0                  # a review fix round's run.json appears within this after its parent ends
NOTHING_RAN = ("refused", "not_delegated", "never_began")      # kinds of a run whose agent was never started
FIX_ROUND_STEP = "the fix round after the review"      # the step name `ccx show` reads: no fix round will start


def _is_fix_round_of(r: dict, rid: str) -> bool:
    """Is r the review fix round of run rid? review_of is written when the fix round ends; while it runs, its own
    review_round (>= 1) says so. A `ccx resume rid` the lead started later has review_round 0: not followed. Records
    from before review_round was kept (no key) are matched by resumed_from alone, as then."""
    if r.get("review_of") == rid:
        return True
    return r.get("resumed_from") == rid and ("review_round" not in r or int(r.get("review_round") or 0) >= 1)


def check_fix(parent: dict, fix: dict) -> None:
    """A fix continues the same job in the same folder. Both directions of
    traversal must agree, even while the parent has yet to write review_of."""
    rid = parent["run_id"]
    if (fix.get("resumed_from", rid) != rid or fix.get("review_of") not in (None, rid)
            or fix.get("review_round") and not fix.get("resumed_from")
            or fix.get("continued") or fix.get("resume_chain") == 0):
        raise ValueError("conflicting fix round links")
    if fix.get("cwd") != parent.get("cwd") or fix.get("asked_in") != parent.get("asked_in"):
        raise ValueError("different folder for a fix round")
    if not any(str(r.get("label") or "").startswith("q:") for r in (parent, fix)):
        return
    if fix.get("label") != parent.get("label") or fix.get("parent_run") != parent.get("parent_run"):
        raise ValueError("different queue runner or piece for a fix round")
    if any(r.get("task_id", r["label"][2:]) != r["label"][2:] for r in (parent, fix)):
        raise ValueError("different task for a queue fix round")
    if "dispatch_id" in fix or "queue_dispatch_id" in fix or "queue_dispatch_id" in parent:
        if fix.get("queue_dispatch_id") != parent.get("queue_dispatch_id", rid):
            raise ValueError("different queue dispatch for a fix round")


def _fix_may_start(rec: dict) -> bool:
    """A finished review_issues run with a session to fix in: its fix round may still be about to start. Not once
    the lead has given a verdict or dismissed it (that rewrites run.json, which says nothing about a fix round)."""
    return (rec.get("state") != "running" and rec.get("kind") == "review_issues" and bool(rec.get("session_id"))
            and not rec.get("verdict") and not rec.get("dismissed") and not rec.get("fix_round_not_started")    # #1687
            and not any((x or {}).get("step") == FIX_ROUND_STEP         # #1059: the model list refused it: none will start
                        for x in [rec.get("model_allowlist"), *(rec.get("model_allowlist_earlier") or [])]))


def fix_round(p, rec: dict, *, strict: bool = False) -> dict | None:
    """The review fix round a finished run started (delegate.run resumes the same sub-session once when the
    independent review finds problems), or None. The fix run's record points back with review_of / review_round.
    A reader can skip a conflicting link. A caller about to resume the job must stop on one (strict)."""
    if rec.get("kind") != "review_issues" or not rec.get("session_id") or not p.runs.exists():
        return None
    rid = rec["run_id"]
    # run ids sort by start second (YYYYMMDD-HHMMSS), then, from an older ccx, 4 random hex digits: a fix round started in the same
    # second may sort below its parent (CI on Linux/macOS: fast fakes), so compare the second, not the whole id
    stamp = rid[:15]
    for d in sorted(x for x in p.runs.iterdir() if x.name[:15] >= stamp and x.name != rid):
        f = d / "run.json"
        if not f.exists():
            continue
        try:
            r = ledger.read_record(f)
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and _is_fix_round_of(r, rid):
            try:
                if r.get("run_id") != d.name or d.is_symlink() or f.is_symlink():
                    raise ValueError("invalid fix round record")
                check_fix(rec, r)
            except ValueError:
                if strict:
                    raise
                continue
            return r
    return None


def follow_chain(p, rec: dict, *, strict: bool = False) -> tuple[dict, str]:
    """The last record of the review fix round chain rec started (rec itself when there is none yet), and its id.
    `ccx show ID` without --wait reports the same final state and kind as `--wait`, never the first run's stale
    result; a fix round still running shows as running."""
    seen = {rec["run_id"]}
    while True:
        nxt = fix_round(p, rec, strict=strict)
        if not nxt or nxt.get("run_id") in seen:
            return rec, rec["run_id"]
        seen.add(nxt["run_id"])
        rec = nxt


def last_that_ran(p, rec: dict) -> dict:
    """rec, or the last fix round it led to that did start: what whoever goes on with the job finds in the folder."""
    last, seen = rec, {rec["run_id"]}
    while (nxt := fix_round(p, rec)) and nxt.get("run_id") not in seen:
        seen.add(nxt["run_id"])
        rec = nxt
        if rec.get("kind") not in NOTHING_RAN:
            last = rec
    return last


def fix_round_due(p, rec: dict) -> bool:
    """A finished run whose review found problems, with a session to fix them in and no fix round yet, that ended
    less than FIX_ROUND_GRACE ago (by its run.json): the fix round is about to start (the rule RunWaiter waits by).
    Later than that, none started: review_issues is then its final kind."""
    if not _fix_may_start(rec):
        return False
    return _written_within(p, rec, FIX_ROUND_GRACE)


def fix_round_finishing(p, rec: dict) -> bool:
    """A finished fix round its parent has not tagged yet (no review_of), written moments ago."""
    return rec.get("state") != "running" and not rec.get("review_of") and _written_within(p, rec, 5 * POLL_SEC)


def _written_within(p, rec: dict, seconds: float) -> bool:
    try:
        ended = (p.runs / rec["run_id"] / "run.json").stat().st_mtime
    except OSError:
        return False
    return time.time() - ended < seconds


def fix_rounds(rc: dict) -> int:
    """Fix rounds after a review: 0 or 1. Round 5: more rounds cost time and did not make units more often right."""
    try:
        return max(0, min(1, int(rc.get("fix_rounds", 1))))
    except (TypeError, ValueError):
        return 1


def fix_brief(review: dict, check: bool) -> str:
    """What the agent that wrote a change is told when its review found problems. `check`: ccx runs one itself."""
    issues = ("\n".join(f"- {x}" for x in (review.get("issues_full") or review["issues"]))
              or review.get("summary_full") or review["summary"])
    return (f"An independent review of your change found problems:\n{issues}\n"
            "Fix the real ones (say which you think are wrong and why), then re-run only the tests touching "
            "your fix (-k NAME / one test id)" + ("; not the whole check, ccx runs that itself. " if check else ". ") +
            "Change only what the task needs; do not add checks or hardening it did not ask for.")
