"""The one way in: every call of docs/api.md, whoever makes it. The command line, the web page and the MCP tools hand over
the call's name, its arguments and who is calling, and pass the envelope on as it is.

A call or argument that is not in ccx/data/api.json is turned down here, before anything looks at it."""
from __future__ import annotations

import contextlib
import sys
import time
import traceback
from pathlib import Path

from . import apispec, viewdata
from .apidoes import Does
from .apiread import Caller, Reads, Refused
from .lang import LANGS, current, say

__all__ = ["Api", "At", "Caller"]

LOOKS = ("look", "changes", "job", "text", "plan")          # change nothing


class At:
    """The interface as one connection has it: whoever calls through it is the same all along."""

    def __init__(self, api: Api, caller: Caller):
        self.api, self.caller = api, caller

    def call(self, name: str, args) -> dict:
        return self.api.call(name, args, self.caller)

    def kind(self, name: str) -> str | None:
        """What the person says yes to with this call, in the words of the page's person check; None: nothing."""
        return None if name in (*LOOKS, "stop") or name not in self.api.spec["calls"] else "spend" if name in ("start", "go_on") else "accept"

    def not_you(self, name: str, args) -> dict:
        return self.api.not_you(name, args)


class Api:
    def __init__(self, p, checks: dict | None = None):
        """checks: {name: command}, the checks a caller of this connection may name."""
        self.p, self.spec = p, apispec.load()
        self.reads = Reads(p, does=("start", "go_on", "stop", "accept", "undo"))
        self.does = Does(self.reads, checks)
        self.calls = {"look": self.reads.look, "changes": self.reads.changes, "text": self.reads.text, "plan": self.does.plans.plan,
                      **{name: getattr(self.does, name) for name in ("job", "start", "go_on", "stop", "accept", "undo", "answer", "confirm")}}

    def at(self, caller: Caller) -> At:
        return At(self, caller)

    def call(self, name: str, args, caller: Caller) -> dict:
        """The whole answer, envelope and all. It never raises: what went wrong is in `error`."""
        rule = self.spec["calls"].get(name) if isinstance(name, str) else None
        answer = {"version": self.spec["version"], "at": round(time.time()), **({"stage": rule["stage"]} if rule else {}), "ok": False}
        if viewdata.is_demo(self.p):
            answer["made_up"] = True
        lang = args.get("lang") if isinstance(args, dict) and args.get("lang") in LANGS else None
        try:
            answer |= {"ok": True, "data": self._data(name, rule, args, caller, lang)}
        except Refused as exc:
            answer["error"] = {"code": exc.code, "say": str(exc), **({"next": exc.then} if exc.then else {})}
        except Exception as exc:  # noqa: BLE001 — a page or an AI gets an answer, not a broken connection; the words may hold a path or a key
            at = traceback.extract_tb(exc.__traceback__)[-1]
            with contextlib.suppress(OSError, ValueError, AttributeError):           # no stderr: the answer still goes out
                print(f"ccx api {name}: {type(exc).__name__} at {Path(at.filename).name}:{at.lineno}", file=sys.stderr)
            answer["error"] = {"code": "unreadable", "say": say("api_broke", self.p, lang=lang, what=type(exc).__name__)}
        return answer

    def not_you(self, name: str, args) -> dict:
        """The answer where the computer is to check who it is first, and the caller's page cannot have that done."""
        lang = args.get("lang") if isinstance(args, dict) and args.get("lang") in LANGS else None
        return {"version": self.spec["version"], "at": round(time.time()), "stage": self.spec["calls"][name]["stage"], "ok": False,
                "error": {"code": "not_allowed", "say": say("api_person_check", self.p, lang=lang)}}

    def _data(self, name: str, rule: dict | None, args, caller: Caller, lang: str | None) -> dict:
        if rule is None:
            raise Refused("bad_request", say("api_no_call", self.p, lang=lang))
        if bad := apispec.asked_faults(self.spec, name, args):
            raise Refused("bad_request", "; ".join(bad)[:400])
        if args.get("lang") not in (None, *LANGS):
            raise Refused("bad_request", "lang: en or zh")
        if rule["stage"] == "trial" and not args.get("trial"):
            raise Refused("bad_request", say("api_on_trial", self.p, lang=lang, call=name))
        if rule["who"] == "person" and caller.kind == "ai":
            raise Refused("not_allowed", say("api_not_yours", self.p, lang=lang))
        if name not in self.calls:
            raise Refused("not_built", say("api_not_built", self.p, lang=lang))
        if name not in LOOKS and viewdata.is_demo(self.p):
            raise Refused("cannot", say("api_only_made_up", self.p, lang=lang))
        return self.calls[name]({**args, "lang": lang or current(self.p)}, caller)          # looked up once, not for each sentence
