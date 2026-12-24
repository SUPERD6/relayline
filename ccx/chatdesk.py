"""The server's side of the chat page, `ccx ui --chat` (experimental, off by default, docs/chat-page.md). It makes a wish of
what the person says (chatdesk_hear.py), asks back what is not clear, and passes everything else on to the shared interface
(docs/api.md) as it is. Nothing here chooses or starts an AI, and nothing of ccx's own work needs it."""
from __future__ import annotations

import re
import time

from . import apispec, chatdesk_hear

FILES = {"chat.html": "text/html; charset=utf-8", "chat.css": "text/css; charset=utf-8",
         "chat.js": "text/javascript; charset=utf-8", "chat-strings.json": "application/json; charset=utf-8"}
TEXT_MAX = 8000


class Page:
    def __init__(self, api):
        """api: .call(name, args) -> the interface's envelope, and what the page's server asks about a call (ccx.api.At)."""
        self.api, self.kind, self.not_you = api, api.kind, api.not_you

    def call(self, name: str, asked: dict) -> dict:
        return self._plan(asked) if name == "plan" and "text" in asked else self.api.call(name, asked)

    def _plan(self, asked: dict) -> dict:
        """The interface hears no sentences: it gets the whole wish. What the sentence leaves open is asked here first, with keys
        that begin with a number; any other key answers a question of the interface's own."""
        text, wish, picked, spec = asked["text"], asked.get("wish", {}), asked.get("picked"), apispec.load()
        bad = {"version": spec["version"], "at": round(time.time()), "ok": False, "error": {"code": "bad_request", "say": f"text: 1 to {TEXT_MAX} characters"}}
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            return bad
        args = {**{k: v for k, v in asked.items() if k != "text"}, "wish": {"task": text, **wish} if isinstance(wish, dict) else wish}
        mine = isinstance(picked, str) and re.match(r"\d+/", picked)
        try:
            if faults := apispec.asked_faults(spec, "plan", args):
                raise ValueError("; ".join(faults)[:400])
            got = chatdesk_hear.understand(text, wish, picked if mine else None)
        except ValueError as exc:
            return {**bad, "error": {"code": "bad_request", "say": str(exc) or "wish"}}
        rest = {k: v for k, v in asked.items() if k not in ("text", "wish") and not (mine and k == "picked")}
        if got["ask"]:
            seen = self.api.call("look", {"only": ["agents"], **{k: asked[k] for k in ("lang", "trial") if k in asked}})
            if not seen["ok"]:
                return seen
            say = chatdesk_hear.question(got["wish"], got["ask"], [a["agent"] for a in seen["data"].get("agents", []) if a.get("installed", True)])
            lang = "zh" if asked.get("lang") == "zh" else "en"
            return {**{k: seen[k] for k in ("version", "at", "stage", "made_up") if k in seen}, "ok": True, "data": {
                "wish": got["wish"], **({"project": asked["project"]} if asked.get("project") else {}),
                "ask": {"id": "ask", "kind": "unclear", "ask": say["ask"][lang], "options": [{**o, "say": o["say"][lang]} for o in say["options"]]}}}
        out = self.api.call("plan", {**rest, "wish": got["wish"]})
        if got.get("in_task") and "plan" in out.get("data", {}):        # a name in the text that was neither heard nor asked about is told of
            plan = out["data"]["plan"]
            out = {**out, "data": {**out["data"], "plan": {**plan, "notes": [*plan["notes"], "names_in_task"]}}}
        return out
