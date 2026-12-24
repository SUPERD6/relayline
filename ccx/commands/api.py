"""`ccx api v1 NAME '{…}'`: the shared interface (docs/api.md) on the command line. One JSON answer on stdout."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from ..config import paths

LIMIT = 256 * 1024           # characters of the arguments, as one line of the MCP protocol


def _who(p):
    """An AI ccx recognizes calls as an AI, from its own folder. Anyone else at a terminal is `line`: nothing proves who types."""
    from .. import nested
    from ..api import Caller
    from ..lead import lead_identity
    name = lead_identity()
    if name == "user" and not nested.inside_job(p):
        return Caller("line")
    return Caller("ai", "subagent" if name == "user" else name, Path.cwd())


def cmd_api(a) -> int:
    from ..api import Api
    text = a.json
    if text == "-":                                       # a shell that eats quotes, or a long text
        text = sys.stdin.read(LIMIT + 1)
    try:
        if len(text) > LIMIT:
            raise ValueError(f"longer than {LIMIT} characters")
        args = json.loads(text)
        if a.trial and isinstance(args, dict):
            args.setdefault("trial", True)
    except (ValueError, RecursionError) as exc:
        args = f"not JSON: {exc}"                         # the interface turns down what is no object, in its own words
    p = paths()
    out = Api(p).call(a.name, args, _who(p))
    print(json.dumps(out, ensure_ascii=not (sys.stdout.encoding or "").lower().startswith("utf"), indent=1))
    if not out["ok"]:
        return 1
    return 3 if (out["data"].get("done") or {}).get("did") is False else 0


def register(sub) -> None:
    ap = sub.add_parser("api", help="the shared interface of pages and tools, on trial (docs/api.md): one JSON question, one JSON answer")
    ap.add_argument("version", choices=("v1",))
    ap.add_argument("name", metavar="NAME", help="look, changes, job, text, plan, start, go_on, stop, accept, undo, answer or confirm")
    ap.add_argument("json", nargs="?", default="{}", metavar="JSON", help="its arguments as one JSON object; - reads them from standard input")
    ap.add_argument("--trial", action="store_true", help="needed with a call that is still on trial: it may change with any release")
    ap.set_defaults(fn=cmd_api)
