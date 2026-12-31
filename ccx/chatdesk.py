"""The server's side of the chat page, `ccx ui` (docs/chat-page.md). It makes a wish of
what the person says (chatdesk_hear.py), asks back what is not clear, and passes everything else on to the shared interface
(docs/api.md) as it is. Nothing here chooses or starts an AI, and nothing of ccx's own work needs it."""
from __future__ import annotations

import re
import time

from . import apispec, chatdesk_hear
from .chatdesk_files import SAID, Files, Trouble

FILES = {"chat.html": "text/html; charset=utf-8", "chat.css": "text/css; charset=utf-8",
         "chat.js": "text/javascript; charset=utf-8", "chat-strings.json": "application/json; charset=utf-8", "chat.ico": "image/x-icon"}
TEXT_MAX = 8000
LAST = 5                                         # so many jobs are offered to go on with


def _lang(asked: dict) -> str:
    return "zh" if asked.get("lang") == "zh" else "en"


class Page:
    def __init__(self, api):
        """api: .call(name, args) -> the interface's envelope, and what the page's server asks about a call (ccx.api.At)."""
        self.api, self.kind, self.not_you = api, api.kind, api.not_you
        self.files = Files()
        self.waiting: dict[str, list] = {}       # plan -> its files, put into the project when it starts

    @staticmethod
    def _answer(**more) -> dict:
        return {"version": apispec.load()["version"], "at": round(time.time()), "ok": "error" not in more, **more}

    def _no(self, asked: dict, exc: Trouble) -> dict:
        return self._answer(error={"code": exc.code, "say": SAID[exc.what][_lang(asked)]})

    def attach(self, asked: dict, data: bytes) -> dict:
        """asked: name, lang, not_secret."""
        try:
            return self._answer(data={"id": self.files.take(str(asked.get("name") or "file"), data, bool(asked.get("not_secret")))})
        except Trouble as exc:
            return self._no(asked, exc)

    def call(self, name: str, asked: dict) -> dict:
        """As the interface has it, and with `attached` (ids of `attach`) and, for a plan, `text`: those two stay here."""
        ids, asked = asked.get("attached") or [], {k: v for k, v in asked.items() if k != "attached"}
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return self._answer(error={"code": "bad_request", "say": "attached: a list of ids"})
        try:
            if name == "plan" and "text" in asked:
                return self._plan(asked, ids)
            if name == "start":
                self.files.put(self.waiting.get(str(asked.get("plan")), []))
                out = self.api.call(name, asked)
                if out["ok"]:
                    self.waiting.pop(asked["plan"], None)
                return out
            elif ids and name in ("go_on", "answer"):
                asked = self._more(name, asked, ids)
        except Trouble as exc:
            return self._no(asked, exc)
        return self.api.call(name, asked)

    def _look(self, asked: dict, *parts: str) -> dict:
        return self.api.call("look", {"only": list(parts), **{k: asked[k] for k in ("lang", "trial") if k in asked}})

    @staticmethod
    def _here(seen: dict) -> list[str]:
        return [a["agent"] for a in seen.get("agents", []) if a.get("installed", True)]

    @staticmethod
    def _go_on(seen: dict) -> list[tuple]:
        """The last few jobs that can go on, newest first: (id, what to call it)."""
        names = {p["id"]: p["name"] for p in seen.get("projects", [])}
        rows = sorted((j for j in seen.get("jobs", []) if "go_on" in j["can"]), key=lambda j: j.get("ended_at") or j.get("started_at") or 0, reverse=True)[:LAST]

        def words(j):
            at = j.get("ended_at") or j.get("started_at")
            try:
                when = time.strftime("%m-%d %H:%M", time.localtime(at)) if at else ""
            except (OSError, OverflowError, ValueError, TypeError):          # a damaged record; Windows takes no time before 1970
                when = ""
            return " · ".join(x for x in (j["title"], names.get(j.get("project"), ""), when) if x)
        return [(j["id"], dict.fromkeys(("zh", "en"), words(j))) for j in rows]

    def _more(self, name: str, asked: dict, ids: list[str]) -> dict:
        """What is said about a job that is there, with its files put beside the others."""
        about = self.api.call("job", {"id": asked.get("job"), **{k: asked[k] for k in ("lang", "trial") if k in asked}}).get("data", {}).get("job", {}) if name == "go_on" else {}
        seen = self._look(asked, "projects", "needs").get("data", {})
        project = about.get("project") or next((n.get("project") for n in seen.get("needs", []) if n["id"] == asked.get("need")), None)
        if not project:                          # no such job or need: for the interface to say
            return asked
        places = self.files.places(ids, next((p.get("folder") for p in seen.get("projects", []) if p["id"] == project), None))
        if places[0][0].is_absolute():
            self.files.put(places)
        return {**asked, "say": self.files.named(str(asked.get("say") or ""), places, _lang(asked))}

    def _plan(self, asked: dict, ids: list[str]) -> dict:
        """The interface hears no sentences: it gets the whole wish. What the sentence leaves open is asked here first, with keys
        that begin with a number; any other key answers a question of the interface's own."""
        text, wish, picked, spec = asked["text"], asked.get("wish", {}), asked.get("picked"), apispec.load()
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            return self._answer(error={"code": "bad_request", "say": f"text: 1 to {TEXT_MAX} characters"})
        args = {**{k: v for k, v in asked.items() if k != "text"}, "wish": {"task": text, **wish} if isinstance(wish, dict) else wish}
        mine = isinstance(picked, str) and re.match(r"\d+/", picked)
        try:
            if faults := apispec.asked_faults(spec, "plan", args):
                raise ValueError("; ".join(faults)[:400])
            got = chatdesk_hear.understand(text, wish, picked if mine else None)
        except ValueError as exc:
            return self._answer(error={"code": "bad_request", "say": str(exc) or "wish"})
        rest = {k: v for k, v in asked.items() if k not in ("text", "wish") and not (mine and k == "picked")}
        if got["ask"]:
            going = got["ask"]["about"] == "which"
            seen = self._look(asked, *(("jobs", "projects") if going else ("agents",)))
            if not seen["ok"]:
                return seen
            say, lang = chatdesk_hear.question(got["wish"], got["ask"], self._here(seen["data"]), self._go_on(seen["data"]) if going else ()), _lang(asked)
            return {**seen, "data": {"wish": got["wish"], **({"project": asked["project"]} if asked.get("project") else {}),
                                     "ask": {"id": "ask", "kind": "unclear", "ask": say["ask"][lang], "options": [{**o, "say": o["say"][lang]} for o in say["options"]]}}}
        if got.get("only"):                      # "only Claude": nobody else takes part, but whoever is named to review
            seen = self._look(asked, "agents")
            if not seen["ok"]:
                return seen
            in_it = {got["wish"][k]["agent"] for k in ("to", "reviewer") if k in got["wish"]}
            if out := [a for a in dict.fromkeys([*got["wish"].get("not_these", []), *self._here(seen["data"])]) if a not in in_it]:
                got["wish"]["not_these"] = out
        out = self.api.call("plan", {**rest, "wish": got["wish"]})
        if not (plan := out.get("data", {}).get("plan")):
            return out
        if ids:                                  # the same once more, with the files named where they will be in its project
            wish, places = out["data"]["wish"], self.files.places(ids, plan["project"].get("folder"))
            again = self.api.call("plan", {**{k: v for k, v in rest.items() if k != "picked" or v == "as_typed"}, "project": plan["project"]["id"],
                                           "wish": {**wish, "task": self.files.named(wish["task"], places, _lang(asked)), "mode": plan["mode"]}})
            if not (plan := again.get("data", {}).get("plan")):
                return {**again, "data": {**again["data"], "wish": wish}} if again.get("data") else again
            if places[0][0].is_absolute():
                self.waiting = {**dict(list(self.waiting.items())[-50:]), plan["id"]: places}
        if got.get("in_task"):                   # a name in the text that was neither heard nor asked about is told of
            plan = {**plan, "notes": [*plan["notes"], "names_in_task"]}
        return {**out, "data": {**out["data"], "plan": plan}}
