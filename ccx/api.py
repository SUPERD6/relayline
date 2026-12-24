"""The one way in: every call of docs/api.md, whoever makes it. The command line, the web page and the MCP tools hand over
the call's name, its arguments and who is calling, and pass the envelope on as it is.

A call or argument that is not in ccx/data/api.json is turned down here, before anything looks at it."""
from __future__ import annotations

import time

from . import apispec, viewdata
from .apidoes import Does
from .apiread import Caller, Reads, Refused
from .lang import LANGS, say

__all__ = ["Api", "Caller"]


class Api:
    def __init__(self, p, checks: dict | None = None):
        """checks: {name: command}, the checks a caller of this connection may name."""
        self.p, self.spec = p, apispec.load()
        self.reads = Reads(p, does=("start",))
        self.does = Does(self.reads, checks)
        self.calls = {"look": self.reads.look, "changes": self.reads.changes, "job": self.does.job, "text": self.reads.text,
                      "plan": self.does.plans.plan, "start": self.does.start}

    def call(self, name: str, args, caller: Caller) -> dict:
        """The whole answer, envelope and all. It never raises: what went wrong is in `error`."""
        answer = {"version": self.spec["version"], "at": round(time.time()), "ok": False}
        if viewdata.is_demo(self.p):
            answer["made_up"] = True
        lang = args.get("lang") if isinstance(args, dict) and args.get("lang") in LANGS else None
        try:
            answer |= {"ok": True, "data": self._data(name, args, caller, lang)}
        except Refused as exc:
            answer["error"] = {"code": exc.code, "say": str(exc), **({"next": exc.then} if exc.then else {})}
        except Exception as exc:  # noqa: BLE001 — a page or an AI gets an answer, not a broken connection; the words may hold a path or a key
            answer["error"] = {"code": "unreadable", "say": say("api_broke", self.p, lang=lang, what=type(exc).__name__)}
        return answer

    def _data(self, name: str, args, caller: Caller, lang: str | None) -> dict:
        rule = self.spec["calls"].get(name) if isinstance(name, str) else None
        if rule is None:
            raise Refused("bad_request", say("api_no_call", self.p, lang=lang))
        if bad := apispec.asked_faults(self.spec, name, args):
            raise Refused("bad_request", "; ".join(bad)[:400])
        if args.get("lang") not in (None, *LANGS):
            raise Refused("bad_request", "lang: en or zh")
        if rule["who"] == "person" and caller.kind == "ai":
            raise Refused("not_allowed", say("api_not_yours", self.p, lang=lang))
        if name not in self.calls:
            raise Refused("not_built", say("api_not_built", self.p, lang=lang))
        return self.calls[name](args, caller)
