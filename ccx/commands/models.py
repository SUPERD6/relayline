"""`ccx models`: which model each tool runs, and changing it without a new ccx (ccx/modeltable.py)."""
from __future__ import annotations

import sys

from .. import modeltable
from ..config import load_config, paths
from .common import _out


def cmd_models(a) -> int:
    p = paths()
    cfg = load_config(p)
    try:
        if a.models_cmd == "use":
            got = modeltable.use(p, cfg, a.model, a.old, a.agent)
            _out({**got, "undo": f"ccx models back --agent {got['agent']}",
                  **({} if got["price"] else {"note": "no published price found: what its runs cost shows as unknown"})})
        elif a.models_cmd == "back":
            _out(modeltable.back(p, a.agent))
        else:
            modeltable.read(p)                 # a damaged file is said, not shown as "nothing replaced"
            rows = modeltable.rows(p, cfg)
            if a.json:
                _out({"models": rows})
                return 0
            for r in rows:
                print(f"{r['agent']}: " + " · ".join(f"{t} {m}" for t, m in r["tiers"].items()))
                for old, new in r["replaced"].items():
                    print(f"  {new} runs in place of {old} (ccx models back --agent {r['agent']})")
    except (ValueError, OSError) as e:
        print(f"ccx models: {e}", file=sys.stderr)
        return 1
    return 0


def register(sub) -> None:
    ap = sub.add_parser("models", help="which model each tool runs; use a newer one, or go back, without updating ccx")
    ap.add_argument("--json", action="store_true")
    ap.set_defaults(fn=cmd_models, models_cmd="show")
    commands = ap.add_subparsers(dest="models_cmd")
    use = commands.add_parser("use", help="run MODEL wherever ccx's tables name OLD")
    use.add_argument("model", metavar="MODEL", help="the name its own tool takes, e.g. from its model picker")
    use.add_argument("--for", dest="old", metavar="OLD", required=True)
    use.add_argument("--agent", help="whose model it is, when more than one tool has an OLD")
    back = commands.add_parser("back", help="take the last change back; again for the one before it")
    back.add_argument("--agent", help="the last change of this tool only")
