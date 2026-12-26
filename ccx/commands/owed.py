"""`ccx owed`: the work that is not reviewed yet, and the later review of it (ccx/owed.py, ccx/latereview.py)."""
from __future__ import annotations

import contextlib
import time

from .. import latereview, ledger, oslock, owed, queuerules
from ..assessment import review_word
from ..config import load_config, paths
from .common import answer_out as _out
from .list_on import news


def _row(p, rec: dict) -> dict:
    review, verdict = rec["review"], rec.get("verdict") or {}
    row = {"run_id": rec["run_id"], "task": rec.get("task") or rec.get("label"), "cwd": rec.get("cwd"),
           "review": review_word(review), "why": str(review.get("error") or "").removeprefix("not reviewed yet: "),
           "waiting_for": review.get("waiting_for"), "accepted": verdict.get("ok") if verdict else None}
    for key in ("since", "until"):
        if review.get(key):
            row[key] = time.strftime("%Y-%m-%d %H:%M", time.localtime(review[key]))
    row["left_to_you"] = owed.left_to_you(rec)
    row["being_reviewed"] = True if owed.being_made(p, rec["run_id"]) else None
    return {k: v for k, v in row.items() if v not in (None, "", [])}


def _lists(p, run_id: str, due: bool) -> None:
    """What waited for this review goes on by itself, where the person said yes to the whole list."""
    with contextlib.suppress(OSError, ValueError):
        for root in queuerules.lists_of(ledger.load_run(p, run_id)):
            news(root, **({latereview.OFF: ""} if due else {}))          # set for this process, not for the work of the list


def cmd_owed(a) -> int:
    p = paths()
    cfg = load_config(p)
    if not a.run and not a.due:
        owed.restore(p)
        rows = [_row(p, rec) for rec, _ in owed.owing(p) if a.id in (None, rec["run_id"])]
        said = {} if not rows else {"next": "ccx reviews them once somebody can; now: `ccx owed --run`"} if owed.on(cfg) \
            else {"next": "[review] late is off, so nothing happens by itself: `ccx owed --run`"}
        _out({"not_reviewed_yet": rows, **said})
        return 0
    if latereview.agent_around(p):        # its run would be refused, and count as a try that failed
        if a.due:
            return 0
        raise ValueError("a sub-agent does not start the reviews that are waiting: the lead or the person does")
    if a.id and not owed.is_owed(ledger.load_run(p, a.id)):
        raise ValueError(f"no review of {a.id} is waiting (`ccx owed` lists them)")
    if a.due and not owed.on(cfg):
        return 0
    try:
        done = latereview.pay_all(p, cfg, only=a.id, due=a.due, then=lambda run_id: _lists(p, run_id, a.due))
    except oslock.Busy:
        _out({"reviewed": [], "next": "another ccx is making these reviews right now"})
        return 0
    _out({"reviewed": done})
    return 0


def register(sub) -> None:
    ow = sub.add_parser("owed", help="work that is not reviewed yet; ccx reviews it once somebody can (--run: now)")
    ow.add_argument("id", nargs="?", help="only this run (default: all of them)")
    ow.add_argument("--run", action="store_true", help="make the reviews that can be made now (uses quota)")
    ow.add_argument("--due", action="store_true", help="the same for what is due, as ccx does in the background")
    ow.set_defaults(fn=cmd_owed)
