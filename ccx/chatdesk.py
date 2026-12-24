"""The server's side of the chat page, `ccx ui --chat` (experimental, off by default, docs/chat-page.md). It makes a wish of
what the person says (chatdesk_hear.py), asks back what is not clear, passes the page's calls on to the shared interface,
`POST /api/v1/<call>`, and says what may not go through. Nothing here chooses or starts an AI, and nothing of ccx's own work
needs it. What answers so far is made-up data (chatdesk_sample.py), in the interface's own words, so that the real one can
take its place."""
from __future__ import annotations

import re
import time

from . import chatdesk_hear, transcript

FILES = {"chat.html": "text/html; charset=utf-8", "chat.css": "text/css; charset=utf-8",
         "chat.js": "text/javascript; charset=utf-8", "chat-strings.json": "application/json; charset=utf-8"}
CALLS = {"look", "changes", "job", "plan", "start", "go_on", "stop", "accept", "undo", "answer", "confirm"}
TEXT_MAX = 8000
FIELD_MAX = 300              # anything that is not the person's own words: an id, a name, a language


def holds_secret(text: str) -> bool:
    return transcript.redact(text, *transcript.COMMAND_SECRETS) != text


def problem(code: str, say: str) -> dict:
    return {"version": 1, "at": time.time(), "ok": False, "error": {"code": code, "say": say}}


def _odd(value, depth: int = 0) -> bool:
    """Is it more than a call has: a long name, a deep or a big thing?"""
    if isinstance(value, dict):
        return depth > 4 or len(value) > 20 or any(_odd(v, depth + 1) for v in (*value, *value.values()))
    if isinstance(value, list):
        return depth > 4 or len(value) > 50 or any(_odd(v, depth + 1) for v in value)
    return isinstance(value, str) and len(value) > FIELD_MAX


def _wish(wish) -> bool:
    """Is it written so that it can be read here? Whether there is such an AI is for the interface to say."""
    if not isinstance(wish, dict) or not isinstance(barred := wish.get("not_these", []), list) or not all(isinstance(a, str) for a in barred):
        return False
    named = [wish[k] for k in ("to", "reviewer") if k in wish]
    return all(isinstance(w, dict) and isinstance(w.get("agent"), str) and isinstance(w.get("model", ""), str) for w in named)


class Page:
    def __init__(self, api):
        self.api = api           # .call(name, asked) -> the interface's envelope

    def call(self, name: str, asked: dict) -> dict:
        if name not in CALLS:
            return problem("not_found", f"the chat page does not use {name}")
        wish = asked.get("wish")
        words = [asked[k] for k in ("text", "say") if k in asked] + ([wish["task"]] if isinstance(wish, dict) and "task" in wish else [])
        rest = {k: v for k, v in asked.items() if k not in ("text", "say", "not_secret", "wish")}
        rest["wish"] = {k: v for k, v in wish.items() if k != "task"} if isinstance(wish, dict) else wish
        if any(not isinstance(w, str) for w in words) or _odd(rest) or type(asked.get("not_secret", False)) is not bool:
            return problem("bad_request", "this call is not written as the interface has it")
        if any(len(w) > TEXT_MAX for w in words):
            return problem("bad_request", f"more than {TEXT_MAX} characters")
        if not asked.get("not_secret") and any(map(holds_secret, words)):       # refused, not blanked: the person should know
            return problem("secret", "this looks like it holds a password or a key")
        return self._plan(asked) if name == "plan" and "text" in asked else self.api.call(name, asked)

    def _plan(self, asked: dict) -> dict:
        """The interface hears no sentences: it gets the whole wish. What the sentence leaves open is asked here first, with keys
        that begin with a number; any other key answers a question of the interface's own."""
        wish, picked = asked.get("wish") or {}, asked.get("picked")
        mine = isinstance(picked, str) and re.match(r"\d+/", picked)
        try:
            if not asked["text"].strip() or not _wish(wish):
                raise ValueError
            got = chatdesk_hear.understand(asked["text"], wish, picked if mine else None)
        except ValueError:
            return problem("bad_request", "this call is not written as the interface has it")
        rest = {k: v for k, v in asked.items() if k not in ("text", "wish") and not (mine and k == "picked")}
        if got["ask"]:
            seen = self.api.call("look", {"only": ["agents"], **{k: asked[k] for k in ("lang",) if k in asked}})
            if not seen["ok"]:
                return seen
            say = chatdesk_hear.question(got["wish"], got["ask"], [a["agent"] for a in seen["data"].get("agents", []) if a.get("installed", True)])
            lang = "zh" if asked.get("lang") == "zh" else "en"
            return {**{k: seen[k] for k in ("version", "at", "made_up") if k in seen}, "ok": True, "data": {
                "wish": got["wish"], **({"project": asked["project"]} if asked.get("project") else {}),
                "ask": {"id": "ask", "kind": "unclear", "ask": say["ask"][lang], "options": [{**o, "say": o["say"][lang]} for o in say["options"]]}}}
        out = self.api.call("plan", {**rest, "wish": got["wish"]})
        if got.get("in_task") and "plan" in out.get("data", {}):        # a name in the text that was neither heard nor asked about is told of
            plan = out["data"]["plan"]
            out = {**out, "data": {**out["data"], "plan": {**plan, "notes": [*plan["notes"], "names_in_task"]}}}
        return out
