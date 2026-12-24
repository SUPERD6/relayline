"""The server's side of the chat page, `ccx ui --chat` (experimental, off by default, docs/chat-page.md). It only passes
the page's calls on to the shared interface, `POST /api/v1/<call>`, and says what may not go through. Nothing here chooses
or starts an AI. What answers so far is made-up data (chatdesk_sample.py), in the interface's own words, so that the real
one can take its place."""
from __future__ import annotations

import time

from . import transcript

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
        return self.api.call(name, {k: v for k, v in asked.items() if k != "not_secret"})
