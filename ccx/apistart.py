"""`plan` and `start` of the one interface (docs/api.md): from a wish to the line that says what would happen, and from
that line to the job. No model is asked. Who does it, with what and why is what `ccx run --dry-run` says; the job starts
through mcp_jobs.Jobs, which holds the rules of a second call, a second writer in the folder and a crash in between."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import time
import uuid
from contextlib import closing, suppress
from pathlib import Path
from statistics import quantiles

from . import firstchange, handoff_store, holds, joblimits, lead, learn, personcheck, pipeline, projects, review_tests, testcmd, viewdata
from .agents import NAMES, find_bin, vendor
from .apijobs import Facts, clean, kept, line, state_word, told, when, worker
from .apiread import DAMAGED, Caller, Reads, Refused
from .lang import Keyed, current, say
from .printed import in_a_window
from .mcp_jobs import SAME_ENDED, TASK, WHO, Jobs, Unsure, _held
from .folders import in_git
from .gitpaths import worktree_repo
from .modes import infer_mode
from .notin import taken_back, taken_in
from .pickable import auto_agents
from .plan import reasons_text
from .review import NoModel, at_full_effort, named_reviewer, reviewers, same_vendor_reviewers, weak_left, with_room_first
from .transcript import COMMAND_SECRETS, redact
from .wholejob import said as judged
from .writers import Writer

VALID = 900                  # seconds a plan can be started
KEPT = 86400                 # seconds it is known at all
ASKED = 5                    # projects to choose from
SAME = 86400                 # seconds in which the same words again may be a slip, and are not taken for a new wish without a word
PAST = 50                    # earlier runs that say what the next one may cost
NOTHING = ("failed", "stopped", "interrupted", "not_started")              # a job in this state came to nothing
SAY_FIRST = {"en": "Say what you mean to do and how, and what you are unsure about. Change nothing yet.",
             "zh": "先说说你打算怎么做、哪里拿不准。现在什么都不要改。"}


def place(caller: Caller) -> str:
    return {"person": "page", "line": "line"}.get(caller.kind) or str(caller.name)


def source(caller: Caller) -> str:
    """The word of `word:who` for this caller."""
    return place(caller) if caller.kind != "ai" else "ai"


def named(who: dict) -> str:
    """AGENT[:MODEL[:EFFORT]] of a worker."""
    return ":".join(str(who.get(k) or "") for k in ("agent", "model", "effort")).rstrip(":")


def request(a: dict) -> str:
    """The caller's request_id as the table of jobs takes one: any text may be an id here."""
    return "r-" + hashlib.sha256(a["request_id"].encode()).hexdigest()[:32]


def in_folder(p, root: Path, checks: dict, cap: float | None = None) -> dict:
    """{place: Starts} for one project. Its room is made when it is first needed."""
    state, room = p.state / joblimits.ROOMS, viewdata.project_key(root)
    handoff_store.init(state, room, root, joblimits.PLACES)
    return {x: Starts(state, room, x, "write", checks=checks, max_usd=cap, rules_ok=True) for x in joblimits.PLACES}


class Starts(Jobs):
    """Jobs asked for at the page or the command line: starting a plan that was shown is the yes which the project's level and
    its own rules ask for (`--approved` puts it on record). A repository whose git settings wait for a look still waits, and
    so does one that no AI has changed yet, unless the plan said so and the person started it (`Plans.start`)."""

    def _consent(self, mode, last):
        for folder in dict.fromkeys((self.project, *([Path(last["cwd"]).resolve()] if last else []))):
            if hold := holds.held(folder, "git"):
                return _held(holds.said(hold, "git"))
            if mode == "write" and firstchange.needed(folder):
                return _held(firstchange.stop(folder))
        return None

    def _behind(self) -> str:
        return "page" if self.actor == "page" else lead.hand_on()

    def _argv(self, a, mode, last, *, apart=False):
        argv = super()._argv(a, mode, last, apart=apart)
        new = argv[0] == "run"                             # --force: "too small, do it yourself" is no answer to a person
        return [argv[0], *a.get("flags", ()), *(["--force"] if new else []), *(["--approved"] if "--project" in argv else []), *argv[1:]]

    def dry(self, a: dict, lang: str | None = None) -> dict:
        """What `ccx run --dry-run` answers to it; a refusal is Refused."""
        try:
            argv = self._argv(a, a["mode"], None)
            try:
                out = self._ccx(*argv, "--dry-run")
            finally:
                Path(argv[argv.index("--brief-file") + 1]).unlink(missing_ok=True)
        except handoff_store.Rejected as exc:
            raise Refused("cannot", told(exc, self.p, lang)) from None
        except subprocess.TimeoutExpired:
            raise Refused("busy", say("api_no_answer", self.p, lang=lang)) from None
        if not out.get("first_rung"):
            raise Refused("cannot", told(self._refused(out).get("why") or "ccx would not start it", self.p, lang))
        return out


def _called(row: dict) -> set[str]:
    """What people call a project: "shop" also where the list says "client/shop", because another one has that name too."""
    folder = Path(row["folder"]).name
    return {row["name"], *([folder] if Path(row["name"]).name == folder else [])}


def _review_said(a: dict) -> tuple:
    """What these arguments tell the run of its review: the reviewer, and what follows --review."""
    flags = a.get("flags") or []
    return a.get("reviewer"), [v for f, v in zip(flags, flags[1:]) if f == "--review"]


class Plans:
    def __init__(self, reads: Reads, checks: dict | None = None):
        self.reads, self.p, self.checks, self.starts = reads, reads.p, dict(checks or {}), {}

    def _db(self):
        return self.reads.seen._db("plans (id TEXT PRIMARY KEY, at REAL, caller TEXT, root TEXT, args TEXT, shown TEXT)",
                                   "wished (caller TEXT, request TEXT, wish TEXT, PRIMARY KEY(caller, request))")

    # ---- what was said of a whole job: who takes no part, who reviews, what checks it ----

    def hold(self, caller: Caller, request: str, wish: dict) -> None:
        """Noted before the job begins, under the request that begins it: a crash in between loses none of it."""
        kept_ = {k: wish[k] for k in joblimits.WISHES if wish.get(k)}       # with the command that was clicked, where that is the check
        if cmd := self.checks.get(kept_.get("check")):     # for whoever goes on with it elsewhere, where the name says nothing
            kept_["check_cmd"] = cmd
        with closing(self._db()) as db:
            db.execute("INSERT OR REPLACE INTO wished VALUES (?,?,?)", (place(caller), request, json.dumps(kept_)))

    def held(self, runs: list[dict]) -> dict | None:
        """What holds for the job of these runs, oldest first, wherever the last of them was asked for. None: that is not on record."""
        return joblimits.noted(self.p, reversed(runs))

    def jobs(self, root: Path, caller: Caller) -> Starts:
        if caller.kind == "ai":                            # an AI's jobs come from its own connection (ccx/mcp_jobs.py)
            raise Refused("not_built", say("api_not_built", self.p))
        # Pages and the API have no connection-specific amount. Jobs reads the setting when it starts.
        try:
            was = self.tests(root)
        except Refused:                                    # said where the command is asked for: this may be a job that needs none
            was = None
        checks = self.checks | ({testcmd.NAME: was["check_cmd"]} if was else {})
        if self.starts.get(root, (None,))[0] != checks:
            self.starts[root] = checks, in_folder(self.p, root, checks)
        return self.starts[root][1][place(caller)]

    # ---- the project's tests, as the person clicked them (ccx/testcmd.py) ----

    def tests(self, root: Path) -> dict | None:
        """What a job there is checked with, as `hold` notes it."""
        try:
            was = testcmd.agreed(self.p, root)
        except Keyed as exc:
            raise Refused("cannot", told(exc, self.p, None)) from None
        return {"check": testcmd.NAME, "check_cmd": was["cmd"], "check_means": was["means"]} if was else None

    def _tests_shown(self, root: Path, project: str, caller: Caller, lang) -> dict:
        got = testcmd.look(self.p, root)
        first = got["pick"][0] if got["pick"] else {}

        def text(x):
            return clean("\n".join([in_a_window(x["cmd"]), *filter(None, [x["behind"].shown, ", ".join(x["behind"].files)])]))
        moved = [say("api_tests_place", self.p, lang=lang) if x == testcmd.PLACE else in_a_window(x) for x in got["moved"]]
        moved = moved[:20] + ([f"(+{len(moved) - 20})"] if moved[20:] else [])
        out = {"state": got["state"], "cmd": clean(in_a_window(first.get("cmd") or "")) or None, "means": clean(first["behind"].shown) if first else None, "files": first["behind"].files or None if first else None,
               "all_scripts": first["behind"].open or None if first else None, "moved": moved or None, "where": clean(first.get("where"))}
        if self.is_person(caller):
            options = [{"key": x["key"], "say": text(x)} for x in got["pick"][got["state"] == "agreed":]]
            if got["state"] in ("agreed", "changed"):
                options.append({"key": testcmd.OFF, "say": say("api_tests_stop", self.p, lang=lang)})
            out["ask"] = {"id": testcmd.NEED + project, "kind": "tests", "ask": say("api_tests_" + got["state"], self.p, lang=lang), "options": options, "in_words": True}
        return kept(out)

    @staticmethod
    def is_person(caller: Caller) -> bool:
        """Does a click there say that it is the person? Not from a terminal, where an AI can type, and not on a page that an AI
        opened, unless Windows checks who it is."""
        return caller.kind == "person" and (not caller.opened_by or personcheck.asks())

    # ---- plan ----

    def plan(self, a: dict, caller: Caller) -> dict:
        lang, wish = a.get("lang"), dict(a["wish"])
        task = wish["task"]
        if not task.strip():
            raise Refused("bad_request", "wish.task: empty")
        self.no_secret((task,), a, caller, lang)
        self.fits({k: named(wish[k]) for k in ("to", "reviewer") if wish.get(k)} | {"task": task, "check": wish.get("check")}, a)
        everything = self.reads._now(lang)
        rows = {x["id"]: x for x in everything["projects"]}
        picked = a.get("picked")
        project = caller.scope(picked if picked in rows else a.get("project"), lang)
        if project and project not in rows:
            raise Refused("not_found", say("api_no_project", self.p, lang=lang))
        if not project and self.reads.look_for(task, rows):
            everything = self.reads._now(lang)
            rows = {x["id"]: x for x in everything["projects"]}
        project = project or self._which(task, a.get("open"), rows)
        if not project:                                    # first, so that every later answer goes back with it
            return {"wish": wish, "ask": self._ask_project(task, rows, lang, a.get("open"))}
        ask = self._unclear(wish, everything["agents"], caller, lang)
        if picked not in (None, *rows):
            if not ask or picked not in [o["key"] for o in ask["options"]]:
                raise Refused("bad_request", "picked: not one of the options")
            wish = self._picked(wish, picked)
            ask = self._unclear(wish, everything["agents"], caller, lang, as_typed=picked == "as_typed")
        if caller.kind == "ai" and wish.get("no_review"):
            raise Refused("not_allowed", say("api_ai_no_review", self.p, lang=lang))
        return {"wish": wish, "project": project,
                **({"ask": ask} if ask else {"plan": self._line(wish, rows[project], everything, caller, lang)})}

    def fits(self, args: dict, a: dict) -> None:
        """What the table of jobs would take: task, to, reviewer, check."""
        if len(args["task"]) > TASK - 1000:
            raise Refused("bad_request", f"more than {TASK - 1000} characters")
        if any(not re.fullmatch(WHO, args[k]) for k in ("to", "reviewer") if args.get(k)):
            raise Refused("bad_request", "to, reviewer: agent, model, effort")
        if args.get("check") and args["check"] not in self.checks:
            raise Refused("bad_request", say("api_no_check", self.p, lang=a.get("lang")))

    def reviewer(self, who: dict, lang) -> str:
        """The reviewer the caller named, as ccx takes it: an effort counts only beside a model, so that is filled in."""
        if who.get("model"):
            return named(who)
        self.reads.rd._timed.pop("cfg", None)              # the person may just have chosen one
        try:
            model = named_reviewer(self.reads.rd.cfg(), who["agent"], find_bin)[1]
            return named({**who, "model": model}) if who.get("effort") else who["agent"]
        except NoModel:
            raise Refused("cannot", say("api_reviewer_model", self.p, lang=lang, agent=who["agent"], file=str(self.p.user_tiers))) from None
        except ValueError:                                 # what else is wrong with it ccx says when the job is to start
            return who["agent"]

    def no_secret(self, words, a: dict, caller: Caller, lang) -> None:
        """Refused, not blacked out: the person should know. Only a person can say that it is none."""
        if a.get("not_secret") and caller.kind != "ai":
            return
        if any(redact(w, *COMMAND_SECRETS) != w for w in words if w):
            raise Refused("secret", say("api_secret", self.p, lang=lang))

    def _need(self, about: str, key: str, options: list[dict], lang, **words) -> dict:
        return {"id": "ask-" + hashlib.sha256(json.dumps([about, options]).encode()).hexdigest()[:8], "kind": "unclear",
                "ask": say("api_ask_" + key, self.p, lang=lang, **words), "options": options}

    def _unclear(self, wish: dict, agents: list[dict], caller: Caller, lang, *, as_typed: bool = False) -> dict | None:
        """What cannot be done as it was wished, as a question: nobody is swapped, and no review left out, without a word.
        The keys of its options say what `_picked` does with the wish."""
        barred, rows = wish.get("not_these") or [], {x["agent"]: x for x in agents if x["installed"] and x["signed_in"] != "no"}
        free = [x for x in rows if rows[x]["usable"] != "no" and x in NAMES and x not in barred]
        alone = auto_agents(self.reads.rd.cfg(), free)     # the options name all of `free`: a person picks from them
        does, reviews = wish.get("to") or {}, wish.get("reviewer") or {}
        writes = not wish.get("tell_first") and (wish.get("mode") or infer_mode(wish["task"])[0]) == "write"
        unreviewed = [] if caller.kind == "ai" else ["no_review"]          # that is the person's to say

        def ask(key, options, **words):
            said = [{"key": k, "say": say("api_pick_" + k.partition(":")[0], self.p, lang=lang, who=k.partition(":")[2])} for k in options]
            return self._need(key, key, said, lang, **words)
        for key, who in (("to", does), ("reviewer", reviews)):
            if who and who["agent"] in barred:
                raise Refused("bad_request", f"wish: `{key}` is one of `not_these`")
        for part, who in (("do", does), ("review", reviews)):
            other = [f"{part}:{x}" for x in free if x != (reviews if part == "do" else does).get("agent")]
            if who and who["agent"] not in rows:
                return ask("gone", [*other, *(["any"] if part == "do" else unreviewed)], names=who["agent"])
        if reviews and writes and not wish.get("no_review") and reviews["agent"] in ([does["agent"]] if does else alone if len(alone) == 1 else []):
            return ask("same", [*(f"review:{x}" for x in free if x != reviews["agent"]), *unreviewed], names=reviews["agent"])
        for part, who in (("do", does), ("review", reviews)):          # last: `as_typed` is no part of the wish
            listed = rows[who["agent"]]["models"] if who.get("model") and not as_typed else []
            if listed and who["model"] not in listed:
                return ask("model", [*(f"{part}:{who['agent']}:{m}" for m in listed[:ASKED]), "as_typed"], who=who["agent"], model=who["model"])
        return None

    @staticmethod
    def _picked(wish: dict, key: str) -> dict:
        what, _, who = key.partition(":")
        agent, _, model = who.partition(":")
        part = {"do": "to", "any": "to", "review": "reviewer", "no_review": "reviewer"}.get(what)
        return {**{k: v for k, v in wish.items() if k != part}, **({part: kept({"agent": agent, "model": model or None})} if who else {}),
                **({"no_review": True} if what == "no_review" else {})}

    def _which(self, text: str, open_: str | None, rows: dict) -> str | None:
        """The project the task names, else the one the page has open, else the one the text is clearly about."""
        catalog = {viewdata.project_key(viewdata.shown_project(f)): e for f, e in self.reads.catalog().items()}
        spots = [(i, j, pid) for pid, x in rows.items() for name in {*_called(x), *((catalog.get(pid) or {}).get("aliases") or [])}
                 for i, j in projects._said_at(str(name), text)]
        said = {pid for i, j, pid in spots                 # "shop" inside "old shop" is not said on its own
                if not any(x <= i and j <= y and y - x > j - i for x, y, _ in spots)}
        if said:                                           # a folder without any mark of a project may be a plain word of the task
            return said.pop() if len(said) == 1 and not said & self.reads.guessed else None
        if open_ in rows:
            return open_
        if len(rows) == 1:
            return next(iter(rows))
        guess = projects.where({"projects": list(catalog.values())}, text)["pick"]
        return next((pid for pid, e in catalog.items() if guess and e.get("name") == guess and pid in rows), None)

    def _ask_project(self, text: str, rows: dict, lang, open_: str | None = None) -> dict:
        if not rows:                                       # how to add one: nothing here can
            return {**self._need("project", "no_project", [], lang), "yourself": say("api_do_project", self.p, lang=lang)}
        said = [pid for pid, x in rows.items() if any(projects._said_at(name, text) for name in _called(x))]
        first = list(dict.fromkeys([*said[:ASKED - 1], *([open_] if open_ in rows else []), *said, *rows]))[:ASKED]
        return self._need("project", "project", [{"key": pid, "say": rows[pid]["name"]} for pid in first], lang)

    def _same(self, facts: dict, project: str, task: str, mode: str) -> list[Facts]:
        """The jobs of this project that were asked for in the very same words within a day, newest first. One that came to nothing,
        was turned down or was undone is none: that is to be done again. Nor is one that only looked, when files are to change now."""
        def words(text):
            for said in SAY_FIRST.values():
                text = text.strip().removesuffix(said)
            return clean(text)
        out = []
        for f in sorted(facts.values(), key=lambda f: when(f.job.runs[0].get("ts")) or 0, reverse=True):
            if (when(f.job.runs[0].get("ts")) or 0) < time.time() - SAME:
                break
            if f.job.project == project and f.work.get("mode") == mode and f.taken != "no" and not f.undone:
                with suppress(*DAMAGED):
                    if words(f.asked()) == words(task) and (f.work_state not in NOTHING or self._was_done(f, mode)):
                        out.append(f)
        return out

    def _was_done(self, f: Facts, mode: str) -> bool:
        """Did an earlier round of this job come to something that still stands, although its last one was stopped or broke off?"""
        from .stillthere import taken_out
        among, root = [r["run_id"] for r in f.job.runs], worktree_repo(f.work["cwd"]) if f.apart else None
        for r in reversed(f.job.runs):
            if r.get("mode") == mode:
                if judged(r) is False:                     # what was before it was turned down with it
                    return False
                if (judged(r) or state_word(Jobs._state(r, False)) not in NOTHING) and taken_in(self.p.runs / r["run_id"]) != "out" and not (
                        taken_back(self.p.runs, r, among) or root and taken_out(self.p, root, [r["run_id"]], None)):
                    return True
        return False

    def _line(self, wish: dict, project: dict, everything: dict, caller: Caller, lang) -> dict:
        agents = everything["agents"]
        root, barred, cfg = Path(project["folder"]), wish.get("not_these") or [], self.reads.rd.cfg()
        jobs = self.jobs(root, caller)
        first, notes = bool(wish.get("tell_first")), []
        mode = "read" if first else wish.get("mode") or infer_mode(wish["task"])[0]
        said_in = lang or current(self.p)
        a = {"task": wish["task"] + ("\n\n" + SAY_FIRST[said_in if said_in in SAY_FIRST else "en"] if first else ""), "mode": mode, "flags": []}
        if wish.get("to"):
            a["to"] = named(wish["to"])
        if not (wish.get("to") or {}).get("model"):
            a["flags"] += {"fast": ["--tradeoff", "fast"], "cheap": ["--tradeoff", "cheapest"], "best": ["--tier", "T4"]}.get(wish.get("pace"), [])
        # also where it only says first what it means to do: it goes on from there
        will_write = mode == "write" or first and (wish.get("mode") or infer_mode(wish["task"])[0]) == "write"
        tests = None if wish.get("check") else self.tests(root)
        if mode == "write" and (check := wish.get("check") or tests and tests["check"]):
            a["check"] = check
        if wish.get("no_review"):                          # also when it only says what it means to do: going on keeps it
            a["flags"] += ["--review", "off"]
        elif mode == "write" and wish.get("reviewer"):
            a["reviewer"] = self.reviewer(wish["reviewer"], lang)
        if barred:
            a["flags"].append("--no-fallback")             # else one of them could take over
        able = [x["agent"] for x in agents if x["installed"] and x["usable"] != "no" and x["agent"] not in barred and x["agent"] in NAMES]
        out = jobs.dry(a, lang)
        judge = wish["reviewer"]["agent"] if a.get("reviewer") and not wish.get("to") else None          # it does not judge its own work
        if out["to"] in (*barred, judge):
            others = [x for x in auto_agents(cfg, able) if x != judge]
            if not others:
                raise Refused("cannot", say("api_nobody_left", self.p, lang=lang))
            a["to"] = others[0]
            out = jobs.dry(a, lang)
        by = worker(out["first_rung"])
        if (wish.get("to") or {}).get("effort") and not wish["to"].get("model"):       # an effort counts only beside a model
            a["to"] = named({**by, "effort": wish["to"]["effort"]})
            out = jobs.dry(a, lang)
            by = worker(out["first_rung"])
        bare = {**a, "flags": list(a["flags"])}
        reviewer, why_review = self._reviewer(a, out, wish, barred, cfg, in_git(root))
        row = next((x for x in agents if x["agent"] == by["agent"]), {})
        costs = self._costs(by, mode, (out.get("route") or {}).get("expected_usd"))
        new = will_write and firstchange.needed(root)
        undo = "yes" if mode == "read" or project.get("git") or (cfg.get("snapshots") or {}).get("no_git") else "no"
        alike = self._same(everything["facts"], project["id"], wish["task"], mode)
        same = alike[0] if alike else None
        if any(f.running for f in alike):                          # who starts it was told (`start` looks again): ccx is not to turn it down for that
            a["flags"].append("--again")
        note_first = "first_change" if self.is_person(caller) else "first_typed"
        for name, applies in ((note_first, new), ("same_running", same and same.running), ("same_done", same and not same.running), ("not_split", wish.get("split")), ("says_first", first), ("quota_out", self.reads.used_up(by["agent"])),
                              ("signed_out", row.get("signed_in") == "no"),
                              ("quota_low", row.get("usable") != "no" and row.get("last")), ("no_undo", undo == "no"), ("cost_unknown", not costs["cost"])):
            if applies:
                notes.append(name)
        tier = (out.get("route") or {}).get("tier")
        why = ("named" if wish.get("to") else "read" if mode == "read" else "only_one" if able == [by["agent"]] else
               "small" if tier == "T1" else "big" if tier in ("T3", "T4") else "best_placed")
        now = time.time()
        plan = kept({
            "id": "plan-" + uuid.uuid4().hex[:10], "project": project,
            "title": line(next((x for x in wish["task"].splitlines() if x.strip()), ""), 80), "mode": mode, "by": by, "why": why,
            "why_say": line(reasons_text(out.get("rung_why") or {}), 400) if said_in != "zh" else None, "reviewer": reviewer, "why_review": why_review,
            "check": a.get("check"), "tests": self._tests_shown(root, project["id"], caller, lang) if will_write and not wish.get("check") else None, **costs, "can_undo": undo, "notes": notes,
            "same_as": same.job.id if same else None, "until": round(now + VALID)})
        with closing(self._db()) as db:
            db.execute("DELETE FROM plans WHERE at<?", (now - KEPT,))
            db.execute("INSERT INTO plans VALUES (?,?,?,?,?,?)", (plan["id"], now, place(caller), str(root), json.dumps(a), json.dumps(
                {"rung": out["first_rung"], "review": [reviewer, why_review], "asked": [bare, wish, barred], "tests": tests, "first": note_first if new else "", "same": [project["id"], same.job.id if same else None]})))
        return plan

    def _costs(self, by: dict, mode: str, usd) -> dict:
        """`cost` and where it comes from: what routing expects; else what this model's last runs cost; else why nobody can tell."""
        if isinstance(usd, (int, float)) and 0 <= usd < float("inf"):
            return {"cost": {"usd": round(usd, 4)}, "why_cost": "expected"}
        model = f"{by['agent']}:{by.get('model') or ''}"
        try:
            ran = [x for x in pipeline.past_runs(self.p, jobs_only=True).get((model, mode), []) if x > 0][-PAST:]
        except DAMAGED:                                    # a price is no reason not to start
            ran = []
        if len(ran) >= pipeline.MIN_PAST_RUNS:
            low, mid, high = (round(x, 4) for x in quantiles(ran, n=4, method="inclusive"))
            return {"cost": {"usd": mid}, "why_cost": "earlier", "cost_low": low, "cost_high": high, "cost_runs": len(ran)}
        priced = learn.price_usd(self.p, by["agent"], by.get("model") or "", {"input_tokens": 1000, "output_tokens": 1000})
        return {"cost": {}, "why_cost": "no_price" if priced is None else "too_few"}

    def goes_on(self, args: dict, a: dict, held: dict | None, who: str, wrote: set[str], root: Path, was_off: bool, typed: bool = False) -> dict:
        """Puts into `args`, with which `who` goes on with a job, what was `held` of the job and is not said anew in `a`. Returns
        what holds from now on. wrote: who changed files in it so far. was_off: its last round ran with no review. typed: it has a check that
        was not clicked here, which stays."""
        lang, writes = a.get("lang"), args["mode"] == "write"
        wish = {**(held or {}), **{k: a[k] for k in ("reviewer", "check") if a.get(k)}}
        tests = None
        if a.get("check"):
            wish.pop("check_means", None)
        elif wish.get("check") in (None, testcmd.NAME) and not typed:    # as it was clicked last, also for a job that began before that
            tests = self.tests(root)
            wish |= tests or {}
            # else it stays what was clicked for this job, and does not run where the project makes something else of it (testcmd.refused)
        if a.get("reviewer"):
            wish.pop("no_review", None)
        if a.get("to"):                                    # named now, it takes part after all
            wish["not_these"] = [x for x in wish.get("not_these") or [] if x != who]
        barred = wish.get("not_these") or []
        if any(x in barred for x in (who, (wish.get("reviewer") or {}).get("agent"))):
            raise Refused("cannot", say("api_takes_no_part", self.p, lang=lang, who=", ".join(barred)))
        if writes and wish.get("check") and not args.get("check") and (tests or wish["check"] != testcmd.NAME):
            if not tests and wish["check"] not in self.checks:
                raise Refused("cannot", say("api_no_check", self.p, lang=lang))
            args["check"] = wish["check"]
        flags = args.setdefault("flags", [])
        if barred:
            flags.append("--no-fallback")
        if not writes:
            return wish
        if wish.get("no_review"):
            flags += [] if "--review" in flags else ["--review", "off"]
        elif wish.get("reviewer") and (a.get("reviewer") or wish["reviewer"]["agent"] != who):       # it does not judge its own work
            args["reviewer"] = self.reviewer(wish["reviewer"], lang)
        elif barred:
            self.reads.rd._timed.pop("cfg", None)
            self._reviewer(args, {"to": who}, {}, barred, self.reads.rd.cfg(), in_git(root), tuple(sorted(wrote - {who})))
        elif was_off and held is not None:                 # nobody said so: it was only for want of one who may review
            flags += ["--review", "auto"]
        return wish

    def _reviewer(self, a: dict, out: dict, wish: dict, barred: list, cfg: dict, git: bool, wrote: tuple[str, ...] = ()) -> tuple[dict | None, str]:
        """Who would review, and why, as ccx/review.py picks. Puts into `a` what keeps those out who take no part. wrote: who
        else has a part in the work."""
        if a["mode"] == "read":
            return None, "read"
        if wish.get("no_review"):
            return None, "told_not_to"
        if not git:                                        # a review gets what git says has changed, also with [snapshots] no_git
            return None, "no_git"
        if a.get("reviewer"):
            return worker(out.get("reviewer")) or wish["reviewer"], "named"
        rc = cfg.get("review") or {}
        when = review_tests.trigger(rc)
        if when == "off":
            return None, "told_not_to"
        tests = review_tests.mode(rc) == "tests"
        if tests:
            cfg = joblimits.within(cfg, {"not_these": barred})
        cands = at_full_effort(self.p, cfg, reviewers(cfg, out["to"], find_bin, self.p, coauthors=wrote))
        if not (tests and rc.get("tests_model")):
            cands = with_room_first(self.p, cfg, cands)[0]
        if tests:
            # Keep the trigger without turning a preview into --reviewer, which overrides tests_model.
            if barred:
                a["flags"] += ["--review", "on"]
            writers = tuple(Writer(agent, vendor(agent, cfg)) for agent in (out["to"], *wrote))
            selected, reasons = review_tests.select_reviewer(self.p, cfg, cands, writers)
            if reasons or not selected:
                return None, "none_free"
            others = [selected]
        else:
            others = [c for c in cands if c[0] not in barred]
        if not others:
            same = [] if cands else [c for c in same_vendor_reviewers(cfg, out["to"], find_bin, p=self.p) if c[0] not in barred]
            if barred and same:
                a["reviewer"] = ":".join(same[0])
            elif barred:                                   # only one who is to take no part could, now or when it is done
                a["flags"] += ["--review", "off"]
            return (worker(":".join(same[0])), "same_company") if same else (None, "none_free")
        who = worker(":".join(others[0]))
        if barred and not tests:                           # who is free, signed in or first is another when the work is done
            a["reviewer"] = ":".join(others[0])            # named, it reviews every change
            out["reviewer"] = a["reviewer"]
        if barred or when == "on":
            return who, "always"
        # ccx/review.py: without a check that proves something, a small change is reviewed too, up to so many a day
        return who, "no_check" if not a.get("check") and weak_left(self.p, rc) else "if_big"

    # ---- start ----

    def start(self, a: dict, caller: Caller) -> dict:
        lang = a.get("lang")
        with closing(self._db()) as db:
            row = db.execute("SELECT at, root, args, shown FROM plans WHERE id=? AND caller=?", (a["plan"], place(caller))).fetchone()
        if not row:
            raise Refused("changed", say("api_plan_old", self.p, lang=lang))
        at, root, args, shown = row[0], Path(row[1]), json.loads(row[2]), json.loads(row[3])
        jobs = self.jobs(root, caller)

        def still():
            if time.time() > at + VALID:
                raise Refused("changed", say("api_plan_old", self.p, lang=lang))
            if "tests" in shown and not shown["asked"][1].get("check") and self.tests(root) != shown["tests"]:
                raise Refused("changed", say("api_tests_moved", self.p, lang=lang))
            now = jobs.dry(args, lang)
            if now["first_rung"] != shown["rung"]:
                raise Refused("changed", say("api_plan_changed", self.p, lang=lang, who=now["first_rung"]))
            bare, wish, barred = shown["asked"]
            self.reads.rd._timed.pop("cfg", None)          # as the settings are now, not as they were read a moment ago
            review = self._reviewer(bare, dict(now), wish, barred, self.reads.rd.cfg(), in_git(root))
            # Even with the same visible name, switching review modes can change whether it is pinned, or reviewed at all.
            if list(review) != shown["review"] or _review_said(bare) != _review_said(args):
                raise Refused("changed", say("api_review_changed", self.p, lang=lang))
            if "same" in shown:                            # begun since: by another tab, or by this very plan when its answer was lost
                project, told_of = shown["same"]
                alike = self._same(self.reads._now(lang)["facts"], project, wish["task"], args["mode"])
                if alike and alike[0].job.id != told_of:
                    raise Refused("changed", say("api_plan_same", self.p, lang=lang))
            if caller.kind == "person" and firstchange.needed(root):
                if shown.get("first"):                     # what they started said so: that is the yes
                    if said := firstchange.window(root):
                        raise Refused("cannot", say("api_no_window", self.p, lang=lang, why=said))
                    if said is None and not caller.opened_by and shown["first"] != "first_change":      # that said a click is no yes
                        raise Refused("changed", say("api_plan_old", self.p, lang=lang))
                    if said is None and caller.opened_by:
                        firstchange.stop(root)
                        raise Refused("cannot", say("api_first_typed", self.p, lang=lang, cmd=firstchange.line(firstchange.project(root))))
                    firstchange.settle(root)
                elif args["mode"] == "write":
                    raise Refused("changed", say("api_plan_old", self.p, lang=lang))
            self.hold(caller, request(a), wish | (shown.get("tests") or {}))
        return self.begin(jobs, args | {"request_id": request(a)}, still, lang)

    @staticmethod
    def begin(jobs: Starts, args: dict, first, lang: str | None = None) -> dict:
        """{job, again}. `first` is asked just before it starts, and not when the same request has its job already."""
        try:
            got = jobs._known(args)
            if not got:
                first()
                got = jobs.run(args, threading.Event())
        except Unsure as exc:
            raise Refused("unsure", told(exc, jobs.p, lang)) from None
        except handoff_store.Rejected as exc:
            raise Refused("cannot", told(exc, jobs.p, lang)) from None
        if got.get("same_as"):
            raise Refused("cannot", say("api_same_ended" if got.get("why") == SAME_ENDED else "api_same_now", jobs.p, lang=lang))
        if got["state"] in ("not started", "needs the person") or not got.get("id"):
            raise Refused("cannot", told(" ".join(filter(None, (got.get("why"), got.get("next")))) or "nothing was started", jobs.p, lang))
        return {"job": got["id"], "again": bool(got.get("repeated"))}
