"""The calls of the one interface that do something (docs/api.md). Each notes the caller's `request_id` with what it was for,
so that the same request sent again does nothing twice and answers how it stands now."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import socket
import sqlite3
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from pathlib import Path, PurePosixPath

from . import (accept, agents, decisions, filemoves, handoff_store, landed, ledger, listwake, nod, notin, onlyperson, oslock, printed, runners, stillthere,
               stop, testcmd, viewdata, waitlist, workspace, without)
from .apijobs import Facts, clean, line, told
from .apiread import Caller, Reads, Refused
from .apistart import Plans, named, place, request, source
from .assessment import asks, left_open
from .commands import list_on
from .fixrounds import NOTHING_RAN
from .lang import Keyed, current, say
from .runroot import in_folder
from .swap import few
from .wholejob import only_looked

GO_ON = {"en": "Go on where you stopped, and finish the task.", "zh": "从断的地方接着做，把这件活做完。"}
ALLOWED = {"en": "The person allows the changes to files that you asked for. Make those and nothing beyond them, and finish the task.",
           "zh": "你要改文件的请求，主人同意了。只改你说要改的，不多改，把这件活做完。"}
YES_FOR = 600                # seconds a yes can be given after it was asked for
STOP_WAIT = 3                # seconds a stop waits for each job to end
CHECKS = re.compile(r"(^|/)(conftest\.py|pytest\.ini|tox\.ini|setup\.cfg|pyproject\.toml|package\.json|makefile|\.gitlab-ci\.yml|"
                    r"\.pre-commit-config\.yaml|\.gitattributes|noxfile\.py|\.mcp\.json|\.envrc|\.cursorrules|claude\.local\.md)$|(^|/)(git)?hooks/", re.I)
UNDO_LISTS = ("restore", "move_aside", "unstage", "aliases", "also_undone")
NOT_BACK = ("cannot_undo", "not_checked")           # what an undo says of files it has no copy of
SAID = (*NOT_BACK, "joined_note", "staged_lost_note")      # and of those that were changed or staged again since


def touchy(names: list[str]) -> list[str]:
    """Those that decide what is checked, what runs by itself, or what an AI is told."""
    told = {agents.get(a).context_file.casefold() for a in agents.NAMES if agents.get(a).context_file}
    return [n for n in names if CHECKS.search(n) or PurePosixPath(n).name.casefold() in told
            or any(part.startswith(".") for part in PurePosixPath(n).parts[:-1])]


class Does:
    def __init__(self, reads: Reads, checks: dict | None = None):
        self.reads, self.p = reads, reads.p
        self.plans = Plans(reads, checks)

    # ---- the same request again ----

    def _db(self):
        return self.reads.seen._db(
            "asked (caller TEXT, request_id TEXT, call TEXT, digest TEXT, at REAL, job TEXT, kept TEXT, PRIMARY KEY(caller, request_id))",
            "yes (token TEXT PRIMARY KEY, caller TEXT, request_id TEXT, until REAL, job TEXT, say TEXT, shown TEXT, state TEXT)")

    def _before(self, call: str, a: dict, caller: Caller) -> tuple[str | None, object]:
        """What this request came to when it was sent before: (its job once it was done, what was kept for doing it). The
        same id for something else is turned down."""
        digest = hashlib.sha256(json.dumps([call, {k: v for k, v in a.items() if k not in ("request_id", "lang", "seen", "trial")}],
                                           sort_keys=True).encode()).hexdigest()
        with closing(self._db()) as db:
            db.execute("INSERT OR IGNORE INTO asked VALUES (?,?,?,?,?,NULL,NULL)", (place(caller), a["request_id"], call, digest, time.time()))
            old, job, kept = db.execute("SELECT digest, job, kept FROM asked WHERE caller=? AND request_id=?",
                                        (place(caller), a["request_id"])).fetchone()
        if old != digest:
            raise Refused("bad_request", self._say("request_id", a))
        return job, json.loads(kept) if kept else None

    def _note(self, a: dict, caller: Caller, *, job: str | None = None, kept=None) -> None:
        with closing(self._db()) as db:
            db.execute("UPDATE asked SET job=coalesce(?, job), kept=coalesce(?, kept) WHERE caller=? AND request_id=?",
                       (job, json.dumps(kept) if kept is not None else None, place(caller), a["request_id"]))

    # ---- answers ----

    def _say(self, key: str, a: dict, **words) -> str:
        return say("api_" + key, self.p, lang=a.get("lang"), **words)

    def _told(self, what, a: dict) -> str:
        return told(what, self.p, a.get("lang"))

    def _done(self, job: str | None, caller: Caller, a: dict, key: str, **words) -> dict:
        return {"done": {"did": True, "say": self._say(key, a, **words), **({"job": self.reads._one(job, caller, a.get("lang"))[1]} if job else {})}}

    def _seen(self, a: dict, caller: Caller, key: str = "job") -> Facts:
        """The job as the caller saw it; `changed` when it has gone on since."""
        f, row = self.reads._one(a[key], caller, a.get("lang"))
        if row["rev"] != a["seen"]:
            raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
        return f

    def _over(self, f: Facts, a: dict) -> None:
        if f.running:
            raise Refused("cannot", self._say("still_at_work", a))
        if not f.began:
            raise Refused("cannot", self._say("never_began", a))

    def _whole(self, f: Facts, a: dict) -> None:
        """Only `accept` and `undo` go on where ccx was killed while files came in: anything else would build on half of them."""
        if f.cut_off:
            raise Refused("cannot", self._say("cut_off", a))

    def _readable(self, f: Facts, a: dict) -> None:
        """Nothing is moved into or out of the project while it cannot be told which rounds are in it."""
        if f.unread:
            raise Refused("cannot", self._say("unread", a, file=str(f.unread)))

    @contextlib.contextmanager
    def _alone(self, job: str, a: dict):
        """One word on a job at a time. Who finds a yes half done in here knows that nobody is at it any more."""
        lock = hashlib.sha256(job.encode()).hexdigest()[:16]
        try:
            with oslock.hold(self.p.state / f"api-job-{lock}.lock", 2, "this job"):
                yield
        except oslock.Busy:
            raise Refused("busy", self._say("yes_acting", a)) from None

    def job(self, a: dict, caller: Caller) -> dict:
        if ("id" in a) == ("request_id" in a):
            raise Refused("bad_request", "give id or request_id")
        if "request_id" in a:
            with closing(self._db()) as db:
                row = db.execute("SELECT job FROM asked WHERE caller=? AND request_id=?", (place(caller), a["request_id"])).fetchone()
            if not row or not row[0]:
                raise Refused("not_found", self._say("no_job", a))
            a = {**a, "id": row[0]}
        return self.reads.job(a, caller)

    # ---- start and go on ----

    def start(self, a: dict, caller: Caller) -> dict:
        known, _ = self._before("start", a, caller)
        if known:
            return self._done(known, caller, a, "started_before")
        return self._began(self.plans.start(a, caller), caller, a, "started")

    def _began(self, got: dict, caller: Caller, a: dict, key: str) -> dict:
        until = time.monotonic() + 5
        while True:                                        # its record comes a moment after it began
            try:
                f, _ = self.reads._one(got["job"], caller, a.get("lang"))
                break
            except Refused:
                if time.monotonic() > until:
                    self._note(a, caller, job=got["job"])
                    raise Refused("unsure", self._say("no_record_yet", a, job=got["job"])) from None
                time.sleep(0.2)
        self._note(a, caller, job=f.job.id)
        return self._done(f.job.id, caller, a, "started_before" if got["again"] else key, who=(f.by() or {}).get("agent", "?"))

    def go_on(self, a: dict, caller: Caller) -> dict:
        known, args = self._before("go_on", a, caller)
        if known:
            return self._done(known, caller, a, "went_on_before")
        return self._go_on(a, caller, args)

    def _go_on(self, a: dict, caller: Caller, args: dict | None) -> dict:
        """args: what an earlier try of the same request was going to start."""
        lang = a.get("lang")
        self.plans.no_secret((a.get("say"),), a, caller, lang)
        f, row = self.reads._one(a["job"], caller, lang)
        # _one refreshed the needs. Their ids include both the run and its question. Never turn a stale
        # answer into an ordinary follow-up, which could take the mode of earlier work that changed files.
        gone = "need" in a and self.reads.about.get(a["need"]) not in (("job", f.job.id), ("write", f.job.id))
        if gone and not args:                            # a repeated request may already have started (Plans.begin)
            raise Refused("changed", self._say("need_gone", a), self._say("look_again", a))
        if f.no_folder:
            raise Refused("cannot", self._say("no_folder", a))
        if f.listed and not args:
            raise Refused("cannot", self._say("its_list", a), self._say("do_go_on", a, cmd=f.listed))
        jobs, wish = self.plans.jobs(f.job.root, caller), None
        if not args:
            began = f.real or f.job.last                   # nothing can go on from a round whose AI was never started
            rec, said_in = f.rec if began is f.job.last else began, lang or current(self.p)
            # what broke off, or waits for an answer, is taken up as it was, a question too. After its answer, or with words for one that
            # broke off, it is the work that goes on. A round that only read and stopped because files have to change, or that the
            # person stopped at its question, stays one that reads: words alone let nobody write. A round that never began did nothing, so
            # it is the one before it that is gone on from; its words are gone, and with them what they let: at most it stays one that reads
            last = f.job.last if not a.get("say") and f.job.last.get("mode") == "read" else began
            held_back = last.get("kind") == "needs_write" or last.get("kind") == "user_stopped" and left_open(last)
            as_was = last if not only_looked(last) and (f.asks() or asks(last) or held_back or not a.get("say")) else f.work
            args = {"task": a.get("say") or GO_ON.get(said_in, GO_ON["en"]), "after": began["run_id"], "mode": a.get("mode") or as_was.get("mode") or "read"}
            if a.get("to"):
                args["to"] = named(a["to"])
            elif args["mode"] != began.get("mode"):        # another mode is a new session; the same one goes on in it
                args["to"] = named({"agent": rec.get("agent") or rec.get("to")})
            args |= {k: v for k, v in (("reviewer", named(a["reviewer"]) if a.get("reviewer") else None), ("check", a.get("check"))) if v}
            held = self.plans.held(f.job.runs)
            was_off = f.work.get("review_mode") == "off"
            if held is None and was_off and args["mode"] == "write" and not a.get("reviewer") and caller.kind != "ai":
                args["flags"] = ["--review", "off"]        # the person said so of this job; an AI's own going on is looked at
            self.plans.fits(args, a)
            who = (a.get("to") or {}).get("agent") or str(rec.get("agent") or rec.get("to") or "")
            wrote = {str(x.get("agent") or r.get("agent") or "") for r in f.job.runs if r.get("mode") == "write" and r.get("kind") not in NOTHING_RAN for x in ledger.attempts_of(r) or [r]}
            wish = self.plans.goes_on(args, a, held, who, wrote - {""}, f.job.root, was_off,
                                      typed=bool(f.work.get("check_cmd")) and not (held or {}).get("check_means"))

        def first():
            if gone or row["rev"] != a.get("seen", row["rev"]):
                raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
            if (f.real or f.job.last)["run_id"] != args["after"]:           # sent again after somebody else's word went on with it
                raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
            if f.running:
                raise Refused("cannot", self._say("not_heard", a))
            if not f.goes_on:
                raise Refused("cannot", self._say("never_began", a))
            self._whole(f, a)
            if wish is not None:                           # else an earlier try of this request did
                self.plans.hold(caller, request(a), wish)
            self._note(a, caller, kept=args)
        got = self.plans.begin(jobs, args | {"request_id": request(a)}, first, a.get("lang"))
        self.reads.seen.note_went_on(got["job"], args["after"])
        return self._began(got, caller, a, "went_on")

    # ---- stop ----

    def stop(self, a: dict, caller: Caller) -> dict:
        given = [k for k in ("job", "project", "all") if a.get(k)]
        if len(given) != 1:
            raise Refused("bad_request", "give exactly one of job, project, all")
        if caller.kind == "ai" and a.get("all"):
            raise Refused("not_allowed", self._say("not_yours", a))
        with self.reads.seen.hurry():
            return self._stop(a, caller)

    def _stop(self, a: dict, caller: Caller) -> dict:
        def note(kept):
            with contextlib.suppress(sqlite3.Error):       # a stop waits for no record of it
                self._note(a, caller, kept=kept)
        try:
            _, before = self._before("stop", a, caller)
        except sqlite3.Error:
            before = None
        out: dict = {"stopped": [], "stopping": [], "failed": []}
        everything = self.reads._now(a.get("lang"))
        good, lists, waiting, off = everything["facts"], [], {}, {}
        with contextlib.suppress(OSError):                 # then `not_by_itself` says so
            later = {*waitlist.listed(self.p)}
            off = {jid: rids for jid, f in good.items() if (rids := sorted(later & {*f.job.ids}))}
        waits = {jid for jid in off if not good[jid].running}
        if before:
            meant = before["jobs"]                         # {job: the round that was at work}
        elif a.get("job"):
            f, _ = self.reads._one(a["job"], caller, a.get("lang"))
            if caller.kind == "ai" and not self.reads.own(caller, f):
                raise Refused("not_allowed", self._say("not_your_job", a))
            meant = {f.job.id: f.rec["run_id"] if f.running else None}
        else:
            scope = caller.scope(a.get("project"), a.get("lang"))
            self.reads._known(everything, scope, a.get("lang"))
            meant = {jid: f.rec["run_id"] if f.running else None for jid, f in good.items() if (f.running or jid in waits)
                     and (scope is None or f.job.project == scope) and (caller.kind != "ai" or self.reads.own(caller, f))}
        if not before and not a.get("job") and caller.kind != "ai":     # a list between two of its pieces has no job at work
            lists = [q for q, root in stop.queue_runners(self.p).items() if self._meant(a, root)]
            waiting = self._waiting(a)                     # nor has one that waits to go on by itself
        if not before:                                     # sent again, it is about the rounds and lists of then
            before, first = {"jobs": meant, "waits": sorted(waits & {*meant}), "lists": lists, "waiting": waiting,
                             "off": {jid: sorted({good[jid].rec["run_id"], *off.get(jid, ())}) for jid in meant}}, True
            if a.get("all"):
                before["paused"] = stop.dispatch_mark(self.p).exists()
            note(before)
        else:
            first = False
        waits = {*before["waits"]}
        now = [f for jid, rid in meant.items() if (f := good.get(jid)) and f.running and f.goes_on_by_itself(rid)]
        with contextlib.suppress(sqlite3.Error):
            for f in now:
                self.reads.seen.note_came(f.job.id, "stop", source(caller))
        try:
            said = self._stop_all() if first and a.get("all") else self._stop_each(now, bool(a.get("project") or a.get("all")), before["lists"])
            still, new = self._not_by_itself(before["off"], first and bool(a.get("all")))
            if new:                                        # ccx goes on with those right now
                said |= self._stop_runs([*new.values()])
            left = {**{rid: x for rid, x in before.get("left", {}).items() if self._still_there(rid, x)}, **self._left_behind(said, good)}
            if left != before.get("left", {}):
                before["left"] = left
                note(before)
            if before.get("waiting", {}) is None:          # it could not be read then
                before["waiting"] = self._waiting(a)
                note(before)
            self._lists_off(before.get("waiting", {}), first, said, a)
        finally:
            if "paused" in before:                         # `ccx stop --all` keeps new jobs out; asked for here, only while it works
                if not before.pop("paused"):
                    stop.dispatch_mark(self.p).unlink(missing_ok=True)
                note(before)
        for q in {*before["lists"], *said}:
            if q.startswith("q-") and stop.queue_runs(self.p, q) and not stop.queue_request(self.p, q).exists():
                raise Refused("cannot", self._say("list_not_stopped", a), f"ccx stop {q}")
        after = self.reads._now(a.get("lang"))["facts"]
        both, ending = set(), {}                           # ending: {job: the round of it that is `stopping`}
        for jid, rid in meant.items():
            f = after.get(jid)
            why = still.get(jid) or jid in waits and still.get("")
            if jid in new and said[new[jid]].get("why") != stop.NOT_RUNNING and not said[new[jid]].get("stopped"):
                at = said[new[jid]].get("run_id") or new[jid]          # as in _left_behind
                if said[new[jid]].get("requested"):
                    ending[jid] = at
                    out["stopping"].append(jid)
                else:
                    both |= {jid} if at not in left else set()
                    out["failed"].append({"job": jid, "why": self._told(said[new[jid]].get("why"), a) or self._say("not_stopped", a), "yourself": f"ccx stop {new[jid]}"})
            elif why or rid is None and jid in waits and f and f.running:            # ccx had gone on with it by then
                both.add(jid)
                out["failed"].append({"job": jid, "why": self._told(why, a) or self._say("not_stopped", a)})
            elif rid is None and jid in waits:
                out["stopped"].append(jid)
            elif rid is None:
                out["failed"].append({"job": jid, "why": self._say("was_over", a)})
            elif f and (not f.running or not f.goes_on_by_itself(rid)):
                out["stopped"].append(jid)
            elif f and self._will_stop(said.get(f.rec["run_id"], {})) and (self.p.runs / f.rec["run_id"] / "stop.request").exists():
                ending[jid] = f.rec["run_id"]
                out["stopping"].append(jid)
            else:
                got = said.get(f.rec["run_id"], {}) if f else {}
                if not f or f.rec["run_id"] not in left:   # of this round it is not known; what is left is of another
                    both.add(jid)
                out["failed"].append({"job": jid, "why": self._told(got.get("why"), a) or self._say("not_stopped", a),
                                      **({"yourself": self._told(got["hint"], a)} if got.get("hint") else {})})
        whose, rows = {rid: jid for jid, f in after.items() for rid in f.job.ids}, {}
        for rid, x in left.items():
            rows.setdefault(whose.get(rid, rid), []).append(x)
        for jid, runs in rows.items():
            if jid in out["stopping"]:                     # each job is in one list
                if not left.get(ending[jid], {}).get("left_running", {}).get("sub_agent_ended"):
                    continue                               # the next stop names what its earlier rounds left
                out["stopping"].remove(jid)                # its AI has ended, only the record is not closed yet: what goes on is said now
            row, was = self._goes_on(jid, runs, a), next((x for x in out["failed"] if x["job"] == jid and jid in both), None)
            out["stopped"] = [x for x in out["stopped"] if x != jid]
            out["failed"] = [x for x in out["failed"] if x["job"] != jid] + [
                {**row, **was, "why": f"{was['why']} {row['why']}"} if was else row]
        return out

    @staticmethod
    def _left_behind(said: dict[str, dict], good: dict[str, Facts]) -> dict[str, dict]:
        """{run: what a stop said of it} for those of which something still runs, whether the job was at work or over long before
        (#2079): programs its AI, which has ended, had started; or, of a run that was over, perhaps the AI itself."""
        over = {rid for f in good.values() for rid in f.job.ids} - {f.rec["run_id"] for f in good.values() if f.running}
        # (`run_id`: asked to stop a round that had just ended, `stop` stops the fix round after it)
        return {x.get("run_id") or rid: {k: x[k] for k in ("why", "hint", "left_running") if k in x} for rid, x in said.items()
                if not x.get("stopped") and (on := x.get("left_running")) and (on.get("sub_agent_ended") or rid in over)} | {
            # what a list had started after ccx looked is only among what the stop of that list says (#2136)
            r["run_id"]: {k: r[k] for k in ("why", "hint", "left_running") if k in r} for q, x in said.items() if q.startswith("q-")
            for r in x.get("children") or () if r["run_id"] not in said and not r.get("stopped") and r.get("left_running")}

    def _still_there(self, rid: str, x: dict) -> bool:
        """The same stop, sent again: does what it left still run? Only looked at; what runs on another computer is not."""
        try:
            if ledger.load_run(self.p, rid).get("host") not in (None, socket.gethostname()):
                return True
        except (OSError, ValueError):
            pass
        on = x["left_running"]
        return any(runners.pid_alive(pid) for pid in ([y["pid"] for y in on.get("others") or ()] or [on.get("pid")]) if type(pid) is int)

    def _goes_on(self, jid: str, runs: list[dict], a: dict) -> dict:
        unsure = next((x for x in runs if not x["left_running"].get("sub_agent_ended")), None)
        on = [*{y["pid"]: y for x in runs for y in x["left_running"].get("others") or ()}.values()]
        which = ", ".join(f"{y['name'] or '?'} ({y['pid']})" for y in on[:3]) + (" ..." if on[3:] else "")
        why = self._told(unsure.get("why"), a) or self._say("not_stopped", a) if unsure else self._say("goes_on", a, which=clean(which))
        return {"job": jid, "why": why, **({"yourself": self._told(hint, a)} if (hint := (unsure or runs[0]).get("hint")) else {})}

    @staticmethod
    def _will_stop(said: dict) -> bool:
        """Has its own ccx been told, on this computer, as far as its record shows? It is still getting ready, say, or at its
        check. A stop of everything calls that `stop_unknown` too, as it is not over yet. The runs it started have to end too
        when it was named (`children`); in a stop of everything each has a row of its own, and the job it is says it."""
        return said.get("status") != "stop_unknown" or bool(said.get("requested") and "host" not in said and all(
            r.get("stopped") or Does._will_stop(r) for r in said.get("children") or ()))

    def _stop_all(self) -> dict:
        got = stop.stop_all(self.p, STOP_WAIT)
        return {r["run_id"]: r for r in (*got["stopped"], *got["stop_unknown"])}

    def _not_by_itself(self, off: dict[str, list[str]], everything: bool) -> tuple[dict[str, str], dict[str, str]]:
        """What was stopped does not go on when its limit is over either (docs/go-on.md): these runs of each job, or `everything`.
        -> ({job: why it still may}, {job: the run with which it goes on already})"""
        why, gone = {}, {}
        for jid, rids in ({"": [None]} if everything else off).items():
            try:
                for rid in rids:
                    gone |= stop.not_by_itself(self.p, rid)
            except (OSError, oslock.Busy) as exc:
                why[jid] = clean(exc)
        return why, {jid: gone[rid]["new"] for jid, rids in off.items() for rid in rids if gone.get(rid, {}).get("new")}

    @staticmethod
    def _meant(a: dict, root) -> bool:
        return bool(a.get("all")) or viewdata.project_key(viewdata.shown_project(Path(root))) == a["project"]

    def _waiting(self, a: dict) -> dict[str, list] | None:
        """The lists of work under one yes that go on by themselves (ccx/listwake.py): {folder: [its path, when a person started it]}.
        None: that cannot be read now."""
        try:
            return {k: [e["root"], e.get("said")] for k, e in waitlist.lists(self.p).items() if self._meant(a, e["root"])}
        except OSError:
            return None

    def _lists_off(self, waiting: dict[str, list] | None, first: bool, said: dict, a: dict) -> None:
        """They do not any more, and one that began again meanwhile is stopped. `said`: what a stop of each run said, more is added."""
        off, left = set(), [] if waiting is not None else [""]
        for k, (root, since) in (waiting or {}).items():
            try:
                e = waitlist.lists(self.p).get(k)
                if e.get("said") == since if e else first:     # sent again: not one a person started since
                    waitlist.clear(self.p, k)
                    if first or e.get("at") is None:       # else a runner there is one that a person started, without the yes
                        off.add(k)
            except (OSError, oslock.Busy):
                left.append(root)
        if off:
            said |= self._stop_runs([q for q, root in stop.queue_runners(self.p).items() if q not in said and listwake.key(root) in off])
        if left:
            raise Refused("cannot", self._say("list_not_stopped", a), "; ".join(f"ccx q{in_folder(root)} nod --off" for root in left))

    def _stop_each(self, jobs: list[Facts], whole: bool, lists: list[str]) -> dict:
        """whole: the queues that started them too, or the next piece would begin."""
        ids = [f.rec["run_id"] for f in jobs]
        if whole:
            ids = [*dict.fromkeys((*lists, *(q for f in jobs if str(q := f.rec.get("parent_run") or "").startswith("q-")
                                             and stop.queue_runs(self.p, q)))), *ids]
        return self._stop_runs(ids)

    def _stop_runs(self, ids: list[str]) -> dict:
        def one(rid):
            try:
                return stop.stop_for_cli(self.p, rid, STOP_WAIT)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                return {"why": str(exc)}
        with ThreadPoolExecutor(8) as pool:                # each knows who asked, as this thread does
            return dict(zip(ids, [t.result() for t in [pool.submit(copy_context().run, one, rid) for rid in ids]]))

    # ---- accept ----

    def accept(self, a: dict, caller: Caller) -> dict:
        ok = a["ok"]
        if not ok and not str(a.get("say") or "").strip():
            raise Refused("bad_request", self._say("say_why", a))
        self.plans.no_secret((a.get("say"),), {}, caller, a.get("lang"))
        if caller.kind == "ai":
            return self._view(self._before("accept", a, caller)[0], a, caller)
        f, _ = self.reads._one(a["job"], caller, a.get("lang"))
        with self._alone(f.job.id, a):                    # of two at the same moment the second hears `changed`
            known, begun = self._before("accept", a, caller)
            if known:
                key, words = ("taken_before" if ok else "turned_down"), {}
                late = (begun or {}).get("not_updated")
            else:
                f, key, words, late = self._decide(a, caller, begun)
        out = self._done(known or f.job.id, caller, a, key, **words)
        if not known and ok and f.unseen:
            out["done"]["say"] += self._say("taken_part" if f.review == "part" else "taken_unreviewed", a)
        if late:
            out["done"]["say"] += self._say("queue_not_updated", a)
        return out

    def _decide(self, a: dict, caller: Caller, begun: dict | None) -> tuple[Facts, str, dict, bool]:
        """begun: what an earlier try of the same request that did not come to its end was about."""
        ok = a["ok"]
        f, row = self.reads._one(a["job"], caller, a.get("lang"))
        # what that try did itself is no news: its files are there, or its word is. Another word given since is, and so is an undo
        # that was cut off
        its_own = begun and f.rec["run_id"] == begun["run"] and f.copy.get("to") is not False and (f.copy.get("to") or f.landed and not f.cut_off and not begun["landed"] or f.verdict)
        if row["rev"] != a["seen"] and not (its_own and (f.taken == begun["taken"] or (f.verdict or {}).get("ok") is ok)):
            raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
        self._over(f, a)
        rec, key, words = f.rec, "turned_down", {}
        if ok:
            self._readable(f, a)
            if f.taken_out:
                raise Refused("cannot", self._say("is_undone", a), f.revert)
        if not ok:
            self._whole(f, a)
        if not begun:
            self._note(a, caller, kept={"run": rec["run_id"], "landed": f.landed, "taken": f.taken})
        if ok:
            key = "taken_read" if f.work.get("mode") != "write" else "taken_here"
            if f.partly and not (f.waits or f.cut_off):
                key, words = "partly", {"files": ", ".join(f.partly)[:300]}
            elif f.waits or f.cut_off or begun and f.apart:
                n = self._bring_in(f, a, caller)
                key, words = "taken_merged" if n is None else "taken_in", {"n": n, "where": f.job.root.name}
        self.reads.seen.note_came(f.job.id, "accept", source(caller))
        try:
            got = self._ccx(f, caller, "verify", f.judged, "--ok", "1" if ok else "0", *([f"--note={a['say']}"] if a.get("say") else []))
            if got.get("error") or got.get("refused"):
                raise Refused("cannot", self._told(got.get("error") or got.get("why") or got["refused"], a))
        except Refused as exc:
            if key not in ("taken_in", "taken_merged"):
                raise
            raise Refused("unsure", self._say("in_not_noted", a, why=str(exc))) from None
        if key in ("taken_in", "taken_merged") and (still := got.get("not_in_project")):
            raise Refused("cannot", self._say("not_taken", a, why=self._told(still.get("why"), a)))
        # The verdict is on record even when the queue could not follow it. Keep the warning for a lost reply.
        late = bool(got.get("not_updated"))
        self._note(a, caller, job=f.job.id, kept={"not_updated": True} if late else None)
        return f, key, words, late

    def _view(self, known: str | None, a: dict, caller: Caller) -> dict:
        """An AI's word on a result is written down for the person and changes nothing."""
        if not known:
            f = self._seen(a, caller)
            self._over(f, a)
            ledger.append_event(self.p, {"type": "mcp_view", "run_id": f.rec["run_id"], "by": caller.name, "ts": time.time(),
                                         "decision": "accept" if a["ok"] else "reject", "note": a.get("say")})
            self._note(a, caller, job=f.job.id)
            known = f.job.id
        return self._done(known, caller, a, "view_noted")

    def _ccx(self, f: Facts, caller: Caller, *argv: str) -> dict:
        try:
            return self.plans.jobs(f.job.root, caller)._ccx(*argv)
        except (handoff_store.Rejected, subprocess.TimeoutExpired) as exc:
            raise Refused("unsure" if isinstance(exc, subprocess.TimeoutExpired) else "cannot", f.told(exc)) from None

    def _bring_in(self, f: Facts, a: dict, caller: Caller) -> int | None:
        """What was made in a copy, into the project folder: a queue's piece as `ccx q accept` merges it, any other job's as
        changes that are not committed; how many files. So is what came after a merge. None: git merged it."""
        rid, merged = f.work["run_id"], set()
        if not f.copy and notin.merged(self.p.runs / rid):                       # by an earlier try, and its yes was not noted
            return None
        earlier = [r["run_id"] for r in f.job.runs[:f.job.runs.index(f.work)] if r.get("cwd") == f.work["cwd"]]
        if why := stillthere.not_wanted_back(self.p, notin.project_of(f.work), [rid], f"ccx verify {rid} --ok 0", earlier=earlier, some=True):
            raise Refused("cannot", self._told(why, a))            # only what came after it would come in, and it would say all of it did
        for root, q in self.reads.queues.items():
            rows = [it for it in q["items"].values() if it.get("run") in f.job.ids and it.get("worktree")]
            row = next((it for it in rows if it["run"] == rid), None) or next((it for it in rows if not it.get("merged")), None)
            merged |= {it["run"] for it in rows if it.get("merged")}
            if row and not row.get("merged"):
                name = row["id"] if row["run"] == rid else rid               # of an earlier round: git takes along what came since
                try:
                    accept.as_it_ended(self.p, root, row)
                except (filemoves.Cannot, OSError) as exc:             # who put it right by hand says so in a terminal
                    raise Refused("cannot", self._say("not_taken", a, why=f"{self._told(exc, a)} ({root})"), f'ccx q accept {name} --cwd {printed.folder(root)}') from None
                got = self._ccx(f, caller, "q", "accept", name, "--cwd", str(root))
                if not got.get("accepted"):
                    why = "; ".join(str(x.get("why")) for x in got.get("refused") or []) or got.get("error") or "not merged"
                    allow = f'ccx q accept {name} --cwd {printed.folder(root)} --into-protected' if "--into-protected" in why else None
                    raise Refused("cannot", self._told(why, a), allow)
                with contextlib.suppress(OSError):         # not noted: asked again, `take` finds nothing more
                    notin.merged_with(self.p.runs, rid, row["run"])
            if row:
                onlyperson.settled(self.p, set(earlier))
                return None
        with self._moving(a, "not_taken"):
            got = filemoves.take(self.p, f.job.runs[:f.job.runs.index(f.work) + 1], merged)
        onlyperson.settled(self.p, {rid, *earlier})
        return got

    @contextlib.contextmanager
    def _moving(self, a: dict, key: str | None = None):
        """What moving files may come to, in the words of the interface."""
        try:
            yield
        except filemoves.Busy as exc:
            raise Refused("busy", self._told(exc, a)) from None
        except filemoves.Cannot as exc:
            raise Refused("cannot", self._say(key, a, why=self._told(exc, a)) if key else self._told(exc, a)) from None
        except filemoves.Halfway as exc:
            raise Refused("unsure", self._told(exc, a)) from None
        except OSError as exc:                             # before any file was moved
            why = self._told(exc.strerror or type(exc).__name__, a)
            raise Refused("cannot", self._say(key, a, why=why) if key else why) from None

    # ---- undo, and the yes it asks for ----

    def undo(self, a: dict, caller: Caller) -> dict:
        known, _ = self._before("undo", a, caller)
        if a.get("back"):
            return self._bring_back(known, a, caller)
        with closing(self._db()) as db:
            row = db.execute("SELECT token FROM yes WHERE caller=? AND request_id=?", (place(caller), a["request_id"])).fetchone()
        if row:
            return self._stands(row[0], a, caller)
        if known:                                          # its question is long forgotten; it was done
            return self._done(known, caller, a, "undone_before")
        f = self._seen(a, caller)
        self._over(f, a)
        shown = self._undo_shown(f, a)
        names = [*shown["restore"], *shown["move_aside"]] if not f.copy else filemoves.names_in(self.p, [
            *(f.came_in or [f.work]), *({"run_id": r} for r in f.copy.get("rounds") or [] if f.cut_off)])
        n = len(names)
        text = self._say("undo_last" if f.stays else "undo_ask", a, n=n, files=line(", ".join(names[:5]) + ("…" if n > 5 else ""), 400))
        if rules := touchy(names):
            text += self._say("undo_rules", a, files=line(", ".join(rules[:5]) + ("…" if len(rules) > 5 else ""), 400))
        if shown.get("joined"):
            text += self._say("undo_joined", a, files=line(few(shown["joined"]), 400))
        text += "".join(f" {self._told(shown[k], a)}." for k in (NOT_BACK if shown.get("joined") else SAID) if shown[k])
        text += self._say("undo_named", a, title=f.title())                # an AI may have written it: last, and as a quote
        token = "c-" + uuid.uuid4().hex
        with closing(self._db()) as db:
            db.execute("DELETE FROM yes WHERE until<?", (time.time() - 86400,))
            db.execute("INSERT INTO yes VALUES (?,?,?,?,?,?,?,?)", (token, place(caller), a["request_id"], time.time() + YES_FOR, f.job.id, text,
                                                                    json.dumps({"run": f.work["run_id"], "rev": f.rev(), "plan": shown}), "yours"))
        return self._stands(token, a, caller)

    def _undo_shown(self, f: Facts, a: dict) -> dict:
        """What an undo would do now; Refused when it is not to be had here."""
        if f.by_git and not f.can_undo:                     # that takes a commit, which this page does not make
            raise Refused("cannot", self._say("undo_by_line", a), f"ccx undo {f.by_git}")
        self._readable(f, a)
        if f.taken_out:
            raise Refused("cannot", self._say("is_undone", a), f.revert)
        if f.half_in:
            raise Refused("cannot", self._say("half_in", a))
        if not f.can_undo:
            twice = f.came_in is None                                  # what git merged the first time is under it
            raise Refused("cannot", self._say("undo_twice" if twice else "no_undo", a))
        if f.copy:
            with self._moving(a):
                others = filemoves.also_changed(self.p, f.work, (f.came_in or [])[1:])
            return {**dict.fromkeys((*UNDO_LISTS, *SAID), []), "joined": others, **({"joined_note": without.note(few(others))} if others else {})}
        from .runpreview import undo_preview
        try:
            got = undo_preview(self.p, f.work["run_id"], full=True)
        except LookupError as exc:
            raise Refused("cannot", self._told(exc.args[0], a)) from None
        return {k: got.get(k) or [] for k in (*UNDO_LISTS, *SAID)}

    def _stands(self, token: str, a: dict, caller: Caller) -> dict:
        with closing(self._db()) as db:
            row = db.execute("SELECT until, job, say, state FROM yes WHERE token=? AND caller=?", (token, place(caller))).fetchone()
        if not row:
            raise Refused("changed", self._say("yes_old", a))
        until, jid, text, state = row
        if state == "done":
            return self._done(jid, caller, a, "undone_before")
        if state == "yours" and time.time() > until:
            raise Refused("changed", self._say("yes_old", a))
        return {"done": {"did": False, "say": self._say("undo_waits", a), "job": self.reads._one(jid, caller, a.get("lang"))[1],
                         "confirm": {"token": token, "kind": "tap", "state": "yours", "say": text, "until": round(max(until, time.time() + 60))}}}

    def confirm(self, a: dict, caller: Caller) -> dict:
        token = a["token"]
        with closing(self._db()) as db:
            row = db.execute("SELECT job, shown, request_id FROM yes WHERE token=? AND caller=?", (token, place(caller))).fetchone()
        if not row:
            return self._stands(token, a, caller)
        jid, shown = row[0], json.loads(row[1])
        with self._alone(jid, a):
            with closing(self._db()) as db:
                state, until = db.execute("SELECT state, until FROM yes WHERE token=?", (token,)).fetchone()
                if state == "done" or state == "yours" and time.time() > until:
                    return self._stands(token, a, caller)
                db.execute("UPDATE yes SET state='acting' WHERE token=?", (token,))
            f, _ = self.reads._one(jid, caller, a.get("lang"))
            if not (state == "acting" and f.work["run_id"] == shown["run"] and "undone" in f.undo):       # else it was cut off after that
                self.reads.seen.note_came(jid, "undo", source(caller))
                try:
                    self._undo_now(f, shown, a, state == "acting")
                except Refused as exc:
                    if exc.code != "unsure":               # nothing was undone, and the question stands as it did
                        self._yes(token, "yours")
                    raise
            self._yes(token, "done")
            self._note({"request_id": row[2]}, caller, job=jid)
        f, _ = self.reads._one(jid, caller, a.get("lang"))
        if left := f.undo.get("undo_left"):
            names = [n for v in left.values() if isinstance(v, list) for n in v]
            return self._done(jid, caller, a, "undone_part", files=line(", ".join(names), 400))
        no_copy, unsure = (self._told(shown["plan"].get(k), a) for k in NOT_BACK)
        if no_copy:
            return self._done(jid, caller, a, "undone_part", files=line(no_copy, 600))
        out = self._done(jid, caller, a, "undone_last" if f.stays else "undone" if f.can_back else "undone_before")
        out["done"]["say"] += f" {line(unsure, 400)}." if unsure else ""
        return out

    def _yes(self, token: str, state: str) -> None:
        with closing(self._db()) as db:
            db.execute("UPDATE yes SET state=? WHERE token=?", (state, token))

    def _undo_now(self, f: Facts, shown: dict, a: dict, begun: bool) -> None:
        def same(plan):
            if {k: plan.get(k) or [] for k in shown["plan"]} != shown["plan"]:
                raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
        if begun and f.copy.get("to") is False and f.work["run_id"] == shown["run"]:
            with self._moving(a):
                filemoves.move_taken(self.p, f.work, False)
            return
        if f.rev() != shown["rev"] or f.running:           # it was taken, or went on, since the question
            raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
        same(self._undo_shown(f, a))
        if f.copy:
            with self._moving(a):
                filemoves.move_taken(self.p, f.work, False, (f.came_in or [])[1:])
            return
        rid = f.work["run_id"]
        try:
            repo = Path((workspace.run_snapshot(self.p, f.work, stored=True) or {})["repo"])
            out = landed.undo(self.p, rid, apply=True, authorize=lambda not_locked, _: workspace._undo(self.p, rid, True, check_plan=lambda plan: same(landed.said_whole(plan))))
            if not out.get("applied"):
                raise Refused("cannot", self._told(out.get("refused") or out.get("nothing_to_undo") or out.get("git_error") or "nothing was undone", a))
            filemoves.note_undo(self.p, rid, out, repo)
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            raise Refused("unsure", self._told(exc, a)) from None

    def _bring_back(self, known: str | None, a: dict, caller: Caller) -> dict:
        if known:
            return self._done(known, caller, a, "back_before")
        with self._alone(self.reads._one(a["job"], caller, a.get("lang"))[0].job.id, a):
            _, begun = self._before("undo", a, caller)
            f, row = self.reads._one(a["job"], caller, a.get("lang"))
            self._readable(f, a)
            mine = begun and begun["run"] == f.work["run_id"]
            goes_on = mine and f.copy.get("to")
            if "undone" not in f.undo and not goes_on:
                if mine and not f.cut_off:                 # the files came back, and only noting that had failed
                    self._note(a, caller, job=f.job.id)
                    return self._done(f.job.id, caller, a, "back_before")
                raise Refused("cannot", self._say("not_undone", a))
            if f.taken_from:
                raise Refused("cannot", self._say("back_by_line", a), f.revert)
            if row["rev"] != a["seen"] and not goes_on:
                raise Refused("changed", self._say("moved_on", a), self._say("look_again", a))
            self._note(a, caller, kept={"run": f.work["run_id"]})
            with self._moving(a):
                n = filemoves.move_taken(self.p, f.work, True) if f.copy else filemoves.bring_back(self.p, f.work["run_id"])
            self._note(a, caller, job=f.job.id)
        return self._done(f.job.id, caller, a, "brought_back", n=n)

    # ---- answer ----

    def answer(self, a: dict, caller: Caller) -> dict:
        lang = a.get("lang")
        known, args = self._before("answer", a, caller)
        if known:
            return self._done(known if known != "-" else None, caller, a, "answered_before")
        self.plans.no_secret((a.get("say"),), a, caller, lang)
        if a["need"].startswith(testcmd.NEED):
            return self._tests(a, caller)
        if args:                                           # the job it answers has begun, maybe: the same go_on once more
            return self._go_on({"job": args["after"], **a}, caller, args)

        def find_need():
            return next((n for n in self.reads._now(lang)["needs"] if n["id"] == a["need"]), None)

        need = find_need()
        if not need:
            valid = re.fullmatch(r"n-[0-9a-f]{10}", a["need"])
            if valid and self.reads.queues:
                # Another reader may have shown a newer question after a sync that looked like an append.
                # The id alone doesn't identify the queue. Refresh once before declaring the question gone.
                self.reads.shared.queue_refresh.update(dict.fromkeys(self.reads.queues, object()))
                need = find_need()
            if not need:
                raise Refused("changed" if valid else "not_found", self._say("need_gone", a), self._say("look_again", a))
        to, option, own = self.reads.about.get(need["id"]), a.get("option"), str(a.get("say") or "").strip()
        if option and option not in [o["key"] for o in need["options"]]:
            raise Refused("bad_request", "option: not one of them")
        if not to:
            raise Refused("cannot", self._say("do_it_yourself", a), need.get("yourself"))
        if to[0] == "write":
            if not option:                                 # words alone let nobody change files, whatever they say
                raise Refused("cannot", self._say("pick_one", a), need.get("yourself"))
            if option == "no":
                return self._not_needed(to[1], own, a, caller)
            said_in = lang or current(self.p)
            return self._go_on({**a, "job": to[1], "mode": "write", "say": "\n".join(filter(None, (ALLOWED.get(said_in, ALLOWED["en"]), own)))}, caller, None)
        if not option and not own:
            raise Refused("bad_request", "give option or say")
        if to[0] == "job":
            return self._go_on({"job": to[1], **{k: v for k, v in a.items() if k != "say"}, "say": "\n".join(filter(None, (option, own)))}, caller, None)
        if option and own:
            raise Refused("bad_request", self._say("one_of_two", a))
        try:
            decisions.decide(to[1], to[2], option or " ".join(own.split()), expected=to[3])
        except ValueError as exc:
            if str(exc) == "answer_conflict":              # answered or replaced since the look
                self.reads.shared.queue_refresh[to[1]] = object()
                raise Refused("changed", self._say("need_gone", a), self._say("look_again", a)) from None
            raise Refused("cannot", self._told(exc, a), need.get("yourself")) from None
        self._note(a, caller, job=need.get("job") or "-")
        q = self.reads.queues[to[1]]
        if list_on.news(to[1]):
            return self._done(need.get("job"), caller, a, "answer_goes_on")
        it = next(q["items"][i] for i, asked in decisions.held(q).items() if asked["id"] == to[2])
        return self._done(need.get("job"), caller, a, "answer_kept" if not (moved := list_on.held_up(to[1])) else "answer_waits" if moved["itself"] else "answer_branch", cmd=self.reads.list_goes_on(to[1], nod.standing(q), it))

    def _tests(self, a: dict, caller: Caller) -> dict:
        """The click on the command that tests a project, or the person's own words for it (ccx/testcmd.py). It runs nothing."""
        if not self.plans.is_person(caller):
            raise Refused("not_allowed", self._say("tests_yours", a))
        row = next((x for x in self.reads._now(a.get("lang"))["projects"] if x["id"] == a["need"].removeprefix(testcmd.NEED)), None)
        if not row:
            raise Refused("not_found", self._say("no_project", a))
        root, option, own = Path(row["folder"]), a.get("option"), str(a.get("say") or "").strip()
        if bool(option) == bool(own):
            raise Refused("bad_request", self._say("one_of_two", a) if own else "give option or say")
        try:
            if option == testcmd.OFF:
                testcmd.forget(self.p, root)
                cmd = None
            elif own:
                cmd = testcmd.typed(own)
                testcmd.agree(self.p, root, cmd, testcmd.means(cmd, root).held)
            else:                                          # what was shown, or it has to be looked at again
                x = next((x for x in testcmd.look(self.p, root)["pick"] if x["key"] == option), None)
                if not x:
                    raise Refused("changed", self._say("tests_moved", a), self._say("look_again", a))
                testcmd.agree(self.p, root, cmd := x["cmd"], x["behind"].held)
        except (Keyed, ValueError) as exc:
            raise Refused("cannot", self._told(exc, a)) from None
        self._note(a, caller, job="-")
        return self._done(None, caller, a, "tests_kept" if cmd else "tests_off", cmd=clean(cmd))

    def _not_needed(self, job: str, why: str, a: dict, caller: Caller) -> dict:
        """The files a round that only read wanted to change stay as they are. Said of that round: what the job did before is not judged."""
        with self._alone(job, a):
            f, _ = self.reads._one(job, caller, a.get("lang"))
            if self.reads.about.get(a["need"]) != ("write", f.job.id):             # answered meanwhile
                raise Refused("changed", self._say("need_gone", a), self._say("look_again", a))
            got = self._ccx(f, caller, "verify", (f.real or f.rec)["run_id"], "--ok", "0", "--reason", "other", f"--note={why or 'not needed'}")
            if got.get("error") or got.get("refused"):
                raise Refused("cannot", self._told(got.get("error") or got.get("why") or got["refused"], a))
            self._note(a, caller, job=f.job.id)
        out = self._done(f.job.id, caller, a, "write_not_needed")
        if at := self.reads.piece_that_asked(f):
            out["done"]["say"] += self._say("piece_not_needed", a, id=at[1], cmd=f"ccx q{in_folder(at[0])} done {at[1]} --ok 0")
        return out
