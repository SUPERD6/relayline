"""ccx discuss — models from different vendors talk a costly decision through (ccx/discuss.py)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from .. import discuss
from ..config import load_config, paths, require_hub
from .common import _caller, answer_out as _out, detach, read_user_text


def started_by_agent() -> str | None:
    """Who runs this command when it is not the person at a terminal: the lead tool (from its environment, not from
    --from, which a lead may set to anything) or a ccx sub-agent. None = the person typed it."""
    if int(os.environ.get("CCX_DEPTH", "0") or 0) > 0:
        return "a ccx sub-agent"
    who = _caller(None)
    return None if who == "user" else who


def cmd_discuss(a) -> int:
    p = paths()
    if a.show:
        _out(discuss.view(discuss.load(p, a.show)))
        return 0
    if a.list:
        _out({"discussions": [{k: d.get(k) for k in ("id", "state", "question", "ts", "usd")}
                              for d in discuss.recent(p)[:20]]})
        return 0
    require_hub()
    question = " ".join(a.question).strip()
    if a.question_file:
        question = read_user_text(a.question_file, "--question-file", or_text=True).strip()
    if not question:
        raise ValueError("give the question: ccx discuss --question-file FILE, or one line in quotes")
    cfg = load_config(p)
    context = read_user_text(a.context_file, "--context-file") if a.context_file else ""
    names = discuss.participants(cfg, a.with_.split(",") if a.with_ else None)
    from ..agents import unsafe_to_read
    from ..delegate import require_installed
    for name in names:                            # #1663: before the first turn is paid for
        require_installed(cfg, name)
        if unsafe := unsafe_to_read(p, cfg, name):
            raise ValueError(f"not started, a discussion only reads: {unsafe}. Fix: leave {name} out of --with")
    tiers, why = discuss.tiers(p, names, a.tier)
    discuss.check_listed(cfg, names, tiers)       # #1059: before the estimate, the dry run and every turn
    discuss.check_quota(p, cfg, names, tiers)     # the same, for a plan that is nearly used up and goes on for money
    est = discuss.estimate(p, names, a.rounds, tier=tiers, cfg=cfg, question=question, context=context)
    if why:
        est["tier_why"] = why
    if a.dry_run:
        _out({"would_run": True, **est, "rounds_max": a.rounds,
              "next": "ask the person; on their yes run the same command with --confirmed instead of --dry-run"})
        return 0
    agent = started_by_agent()
    if agent and not a.confirmed:      # H4: several paid model calls only on the person's yes
        _out({"ran": False, "why": f"started by {agent} without --confirmed: a discussion runs only after the "
              "person says yes", **est, "rounds_max": a.rounds,
              "next": "tell the person the question and this estimate; on their yes run the same command with "
                      "--confirmed"})
        return 0
    mine = os.environ.pop("CCX_DISCUSS_ID", None)      # the detached half: it holds the discussion, however --bg was written (#2331)
    if a.bg and not mine:               # the same command, detached; the id is fixed now so --show works at once
        did = discuss.new_id()
        log = discuss._dir(p) / f"{did}.log"
        discuss.save(p, {"id": did, "ts": time.time(), "state": "starting", "question": question, "roles": est["roles"],
                         "tiers": tiers, "rounds": a.rounds, "turns": [], "usd": 0.0, "log": str(log)})
        detach(sys.argv[1:], log, {"CCX_DISCUSS_ID": did})
        _out({"id": did, "state": "started", **{k: est[k] for k in ("usd_max_est", "usd_min_est", "models")},
              "check": f"ccx discuss --show {did}", "log": str(log),
              "next": "poll with `ccx discuss --show ID` (turns appear as they finish) or watch `ccx ui --overview`"})
        return 0
    d = discuss.run(p, question, names, rounds=a.rounds, caller=_caller(a.caller), context=context,
                    cwd=Path(a.cwd) if a.cwd else None, tier=tiers, did=mine)
    out = discuss.view(d)
    out["next"] = "the turns as a conversation: `ccx ui --overview` (Discussions)"
    _out(out)
    return 0 if d["state"] == "done" else 1


def register(sub) -> None:
    d = sub.add_parser("discuss", help="2-3 models from different vendors talk a costly decision through: one "
                       "proposes, one finds faults, one judges; consensus, disagreements, reasons, recommendation")
    d.add_argument("question", nargs="*")
    d.add_argument("--question-file")
    d.add_argument("--context-file", help="facts the models should start from (cut to 4000 characters)")
    d.add_argument("--with", dest="with_", metavar="A,B[,C]",
                   help="who takes part, in role order (proposer, critic, judge); default: installed, one per vendor")
    d.add_argument("--rounds", type=int, default=discuss.MAX_ROUNDS, choices=range(1, discuss.MAX_ROUNDS + 1))
    d.add_argument("--tier", default="auto", help="model tier for every turn; auto (default): T2, but T1 for an "
                   "agent whose quota would run past 100%% before it resets")
    d.add_argument("--cwd")
    d.add_argument("--from", dest="caller")
    d.add_argument("--dry-run", action="store_true", help="who would take part and what it may cost; runs nothing")
    d.add_argument("--confirmed", action="store_true",
                   help="the person said yes (H4): needed when a lead or a sub-agent starts the discussion; without "
                        "it they only get the estimate")
    d.add_argument("--bg", action="store_true", help="run detached; follow it with --show ID or in `ccx ui --overview`")
    d.add_argument("--show", metavar="ID", help="print a discussion, also one still going (--bg)")
    d.add_argument("--list", action="store_true", help="recent discussions")
    d.set_defaults(fn=cmd_discuss)
