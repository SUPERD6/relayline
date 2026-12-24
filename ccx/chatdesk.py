"""The chat page of `ccx ui --chat` (experimental, off by default): one box to say what is wanted, one screen of who is
doing what (docs/chat-page.md). It only passes things on: what a sentence asks for is read by fixed rules
(chatdesk_hear.py), everything else (who, cost, start, stop, accept, undo) is asked of a `source`. There is no choosing or
starting of an AI here. The one source so far is made-up data (chatdesk_sample.py).

A source has `overview()`, `job(id)`, `plan(text, project, want)`, `start(plan, tell_first)` and `act(what, id, value)`.
Starting is two requests, as everywhere in `ccx ui`: `plan` answers what would happen with a one-time nonce, `start`
takes only that nonce."""
from __future__ import annotations

import re
import secrets
import threading
import time

from . import transcript
from .chatdesk_hear import hear

FILES = {"chat.html": "text/html; charset=utf-8", "chat.css": "text/css; charset=utf-8",
         "chat.js": "text/javascript; charset=utf-8", "chat-strings.json": "application/json; charset=utf-8"}
TEXT_MAX = 8000
PLAN_TTL_S = 900             # a plan is read by a person, who may be called away; what it says is checked again at the start
PLANS_MAX = 20
ACTS = {"stop", "stop_project", "stop_all", "go_on", "accept", "undo", "undo_back", "more", "answer"}
# None: "choose for me", also where the sentence named one
PICKS = {"to": str, "model": str, "reviewer": str, "split": bool, "auto": bool}   # auto: "you choose", when a name was unclear
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NAME = re.compile(r"[A-Za-z0-9][\w.@+-]{0,63}")


class Bad(ValueError):
    """The request cannot be used; `code` is a key the page has words for."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code, self.status = code, status


class Page:
    def __init__(self, source, now=time.time):
        self.source, self.now = source, now
        self.plans: dict[str, tuple[float, dict]] = {}
        self.lock = threading.Lock()

    def get(self, path: str) -> dict:
        if path == "/api/chat-page":
            return self.source.overview()
        if (m := re.fullmatch(r"/api/chat-page/job/(.+)", path)) and _ID.fullmatch(m[1]):
            return self.source.job(m[1])
        raise Bad("not_found", 404)

    def post(self, path: str, body: dict) -> dict:
        step = {"/api/chat-page/plan": self._plan, "/api/chat-page/start": self._start,
                "/api/chat-page/act": self._act}.get(path)
        if not step:
            raise Bad("not_found", 404)
        return step(body)

    @staticmethod
    def _text(body: dict, key: str) -> str:
        text = body.get(key)
        if not isinstance(text, str) or not text.strip():
            raise Bad("empty")
        if len(text) > TEXT_MAX:
            raise Bad("too_long")
        if transcript.redact(text) != text:              # refused, not blanked: the person should know it was there
            raise Bad("secret")
        return text.strip()

    def _plan(self, body: dict) -> dict:
        text = self._text(body, "text")
        project, pick = body.get("project"), body.get("pick", {})
        if project is not None and not isinstance(project, str):
            raise Bad("bad_request")
        if not isinstance(pick, dict) or any(k not in PICKS or (v is not None and type(v) is not PICKS[k]) or
                                             (type(v) is str and not _NAME.fullmatch(v)) for k, v in pick.items()):
            raise Bad("bad_request")
        want = hear(text)
        if want["ask"] and not self._settled(want["ask"]["about"], pick):
            return {"kind": "ask", **want["ask"], "said": text, "heard": {k: want[k] for k in ("to", "model", "reviewer")}}
        want = {**want, "ask": None, **({"model": None} if "to" in pick else {}), **pick,      # what was clicked wins
                "insist": pick.get("split") is True}
        out = self.source.plan(text, project, want)
        if out["kind"] != "plan":
            return out
        nonce = secrets.token_urlsafe(16)
        with self.lock:
            now = self.now()
            self.plans = {k: v for k, v in self.plans.items() if v[0] > now}
            while len(self.plans) >= PLANS_MAX:
                del self.plans[next(iter(self.plans))]
            self.plans[nonce] = (now + PLAN_TTL_S, out)
        return {**out, "nonce": nonce, "asked": {k: want[k] for k in ("to", "model", "reviewer", "split")}}

    @staticmethod
    def _settled(about: str, pick: dict) -> bool:
        return about in ("who", "unknown", "reviewer", "same") and bool({"to", "reviewer", "auto"} & pick.keys())

    def _start(self, body: dict) -> dict:
        nonce, first = body.get("nonce"), body.get("tell_first", False)
        if not isinstance(nonce, str) or type(first) is not bool:
            raise Bad("bad_request")
        with self.lock:
            until, plan = self.plans.pop(nonce, (0, None))
        if plan is None or until <= self.now():
            raise Bad("plan_gone", 409)
        return self.source.start(plan, first)

    def _act(self, body: dict) -> dict:
        what, job, value = body.get("what"), body.get("id"), body.get("value")
        if not isinstance(what, str) or what not in ACTS or (job is not None and not (isinstance(job, str) and _ID.fullmatch(job))):
            raise Bad("bad_request")
        if what == "more":
            value = self._text(body, "value")
        elif what == "answer":
            if type(value) is not int and not isinstance(value, str):
                raise Bad("bad_request")
            value = self._text(body, "value") if isinstance(value, str) else value
        return self.source.act(what, job, value)
