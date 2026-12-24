"""`ccx api v1 NAME '{…}'`: the shared interface (docs/api.md) on the command line. One JSON answer on stdout."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from ..config import paths

WAITS = 4                    # the exit code when it waits for a yes; 2 and 3 are ccx's for what is wrong with a command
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


def _given(text: str) -> object:
    """The arguments; a text that says what is wrong when they are no JSON, which the interface turns down."""
    try:
        if text == "-":                                   # a shell that eats quotes, or a long text; as bytes: on Windows stdin has another encoding
            raw = getattr(sys.stdin, "buffer", None)
            text = raw.read(4 * LIMIT + 1).decode("utf-8-sig") if raw else sys.stdin.read(LIMIT + 1)
        if len(text) > LIMIT:
            raise ValueError(f"longer than {LIMIT} characters")
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        return f"not JSON: {exc or type(exc).__name__}"


def cmd_api(a) -> int:
    from .. import api
    args = _given(a.json)
    if a.trial and isinstance(args, dict):
        args.setdefault("trial", True)
    try:
        p = paths()
        it = api.Api(p)
        out = it.call(a.name, args, _who(p))
    except KeyboardInterrupt:                              # most often while it waits for news: nothing is lost
        return 130
    except Exception as exc:  # noqa: BLE001 — whoever asks reads one answer, whatever is wrong here
        out = api.broke(a.name, exc)
    if isinstance(args, str) and "error" in out:
        out["error"]["say"] += f" ({args[:200]})"
    text = json.dumps(out, ensure_ascii=False, indent=1)
    try:
        text.encode(sys.stdout.encoding or "ascii")
    except (UnicodeError, LookupError):
        text = json.dumps(out, indent=1)
    print(text)
    if not out["ok"]:
        return 1
    return WAITS if (out["data"].get("done") or {}).get("did") is False else 0


def register(sub) -> None:
    ap = sub.add_parser("api", help="the shared interface of pages and tools, on trial (docs/api.md): one JSON question, one JSON answer")
    ap.add_argument("version", choices=("v1",))
    ap.add_argument("name", metavar="NAME", help="look, changes, job, text, plan, start, go_on, stop, accept, undo, answer or confirm")
    ap.add_argument("json", nargs="?", default="{}", metavar="JSON", help="its arguments as one JSON object; - reads them from standard input")
    ap.add_argument("--trial", action="store_true", help="needed with a call that is still on trial: it may change with any release")
    ap.set_defaults(fn=cmd_api)
