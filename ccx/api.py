"""The one way in: every call of docs/api.md, whoever makes it. The command line, the web page and the MCP tools hand over
the call's name, its arguments and who is calling, and pass the envelope on as it is.

A call or argument that is not in ccx/data/api.json is turned down here, before anything looks at it."""
from __future__ import annotations

import contextlib
import sqlite3
import sys
import time
import traceback
from pathlib import Path

from . import apispec, lead, viewdata
from .apidoes import Does
from .apiread import Caller, Reads, Refused, Seen, Shared
from .config import hub_away
from .lang import LANGS, current, say

__all__ = ["Api", "At", "Caller", "broke"]

DESKS = 4                   # kept with what they have read; more calls at once get one for the moment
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


def broke(name: str, exc: Exception, p=None, lang: str | None = None) -> dict:
    """The answer when ccx itself failed. Its words may hold a path or a key: where it was goes to stderr, not to the caller."""
    spec = apispec.load()
    rule, at = spec["calls"].get(name), (traceback.extract_tb(exc.__traceback__) or [None])[-1]
    with contextlib.suppress(OSError, ValueError, AttributeError):           # no stderr: the answer still goes out
        print(f"ccx api {name}: {type(exc).__name__}" + (f" at {Path(at.filename).name}:{at.lineno}" if at else ""), file=sys.stderr)
    return {"version": spec["version"], "at": round(time.time()), **({"stage": rule["stage"]} if rule else {}), "ok": False,
            "error": {"code": "unreadable", "say": say("api_broke", p, lang=lang, what=type(exc).__name__)}}


class Desk:
    """What answers one call at a time: it remembers the files it has read, so two calls at once need one each."""

    def __init__(self, p, checks: dict | None, shared: Shared):
        self.reads = Reads(p, does=("start", "go_on", "stop", "accept", "undo", "answer"), shared=shared)
        self.does = Does(self.reads, checks)
        self.calls = {"look": self.reads.look, "changes": self.reads.changes, "text": self.reads.text, "plan": self.does.plans.plan,
                      **{name: getattr(self.does, name) for name in ("job", "start", "go_on", "stop", "accept", "undo", "answer", "confirm")}}


class Api:
    def __init__(self, p, checks: dict | None = None, here: Path | None = None):
        """checks: {name: command}, the checks a caller of this connection may name. here: the project the page was opened in."""
        self.p, self.checks, self.spec, self.shared = p, checks, apispec.load(), Shared(here)
        self.free = [Desk(p, checks, self.shared)]

    @contextlib.contextmanager
    def _desk(self):
        try:
            desk = self.free.pop()                         # one step, so that no two threads get the same one
        except IndexError:
            desk = Desk(self.p, self.checks, self.shared)
        try:
            yield desk
        finally:
            if len(self.free) < DESKS:
                self.free.append(desk)

    def at(self, caller: Caller) -> At:
        return At(self, caller)

    def call(self, name: str, args, caller: Caller) -> dict:
        """The whole answer, envelope and all. It never raises: what went wrong is in `error`."""
        rule = self.spec["calls"].get(name) if isinstance(name, str) else None
        answer = {"version": self.spec["version"], "at": round(time.time()), **({"stage": rule["stage"]} if rule else {}), "ok": False}
        lang = args.get("lang") if isinstance(args, dict) and args.get("lang") in LANGS else None
        try:
            if viewdata.is_demo(self.p):
                answer["made_up"] = True
            answer |= {"ok": True, "data": self._data(name, rule, args, caller, lang)}
        except Refused as exc:
            answer["error"] = {"code": exc.code, "say": str(exc), **({"next": exc.then} if exc.then else {})}
        except sqlite3.DatabaseError as exc:
            answer |= broke(name, exc, self.p, lang)
            if Seen(self.p).damaged():                     # not when it is another file of ccx's, or somebody writes to it
                answer["error"]["say"] = say("api_store", self.p, lang=lang, file="state/api.db")
            elif "locked" in str(exc) and "unsure" in rule["errors"]:         # it cannot be told whether it was done
                answer["error"] = {"code": "unsure", "say": say("api_store_in_use", self.p, lang=lang)}
        except Exception as exc:  # noqa: BLE001 — a page or an AI gets an answer, not a broken connection
            answer |= broke(name, exc, self.p, lang)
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
        if why := hub_away(self.p):
            raise Refused("cannot", why)
        if name not in LOOKS and viewdata.is_demo(self.p):
            raise Refused("cannot", say("api_only_made_up", self.p, lang=lang))
        page = lead.acting_for(who="page") if caller.kind == "person" else contextlib.nullcontext()       # in what is written down
        with page, self._desk() as desk:
            return desk.calls[name]({**args, "lang": lang or current(self.p)}, caller)      # looked up once, not for each sentence
