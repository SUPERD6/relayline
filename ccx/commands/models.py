"""`ccx models`: which model each tool runs, and changing it without a new ccx (ccx/modeltable.py)."""
from __future__ import annotations

import sys
import time

from .. import modeltable
from ..config import keep_hub_words, load_config, paths
from .common import _out


SHOWN = 6


def cmd_models(a) -> int:
    p = paths()
    cfg = load_config(p)
    try:
        if a.models_cmd in ("use", "back"):
            keep_hub_words(p)
        if a.models_cmd == "use":
            got = modeltable.use(p, cfg, a.model, a.old, a.agent)
            _out({**got, "undo": f"ccx models back --agent {got['agent']}"})
        elif a.models_cmd == "back":
            _out(modeltable.back(p, cfg, a.agent))
        else:
            from .. import newmodels
            modeltable.read(p)                 # a damaged file is said, not shown as "nothing replaced"
            asked = {}
            if a.check:
                from .. import available
                asked = available.ask_models(p, cfg)
            rows = newmodels.rows(p, cfg)
            if a.json:
                _out({"models": rows, **({"asked": asked} if a.check else {})})
                return 0
            for agent, said in asked.items():
                if said != "ok":
                    print(f"{agent}: {said}")
            from .. import allowlist
            allowed = allowlist.predicate(cfg)
            for r in rows:
                print(f"{r['agent']}: " + (" · ".join(f"{t} {m}" for t, m in r["tiers"].items()) or "no tiers"))
                for old, new in r["replaced"].items():
                    print(f"  {new} runs in place of {old} ({r['undo'][old]})")
                    print("    " + (newmodels.said(got, r["undo"][old]) if (got := r["compared"].get(old)) else
                                    f"compared with the one before it after {newmodels.LOOK_EVERY} judged pieces of work like it did"))
                left = r["not_used"] or {}
                for m, at in (left.get("new") or {}).items():
                    how = (f"Try it: ccx run --to {r['agent']} --model {m}; put it in use: ccx models use {m} --for OLD"
                           if allowed is None or allowed(r["agent"], m) else
                           "It is not in security.allowed_models: only the person adds one to that list")
                    print(f"  to try: {m}, in its own list since {time.strftime('%Y-%m-%d', time.localtime(at))}. "
                          f"No tier, routing table or reviewer names it. {how}")
                if other := left.get("other"):
                    print(f"  also in its own list: {', '.join(other[:SHOWN])}"
                          + (f" and {len(other) - SHOWN} more (--json)" if len(other) > SHOWN else ""))
    except (ValueError, OSError) as e:
        print(f"ccx models: {e}", file=sys.stderr)
        return 1
    return 0


def register(sub) -> None:
    ap = sub.add_parser("models", help="which model each tool runs; use a newer one, or go back, without updating ccx")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true",
                    help="first ask each tool's own program which models the account has (no model is asked)")
    ap.set_defaults(fn=cmd_models, models_cmd="show")
    commands = ap.add_subparsers(dest="models_cmd")
    use = commands.add_parser("use", help="run MODEL wherever ccx's tables name OLD")
    use.add_argument("model", metavar="MODEL", help="the name its own tool takes, e.g. from its model picker")
    use.add_argument("--for", dest="old", metavar="OLD", required=True)
    use.add_argument("--agent", help="whose model it is, when more than one tool has an OLD")
    back = commands.add_parser("back", help="take the last change back; again for the one before it")
    back.add_argument("--agent", help="the last change of this tool only")
