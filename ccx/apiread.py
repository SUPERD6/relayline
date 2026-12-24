"""What the one interface answers when it is only asked (docs/api.md): `look`, `changes`, `job` and `text`. No model is asked,
and no record of a job is written. The one thing kept is which version of each row was last seen (state/api.db), so that
`changes` can say what is new whoever asks."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import agents, available, ledger, projects, queue, review_tests, viewdata
from .apijobs import LANES, Facts, clean, collect, kept, line, recent, unreadable, when
from .decisions import describe
from .lang import say
from .leadview import waits_for_the_person
from .viewreader import Reader

PARTS = ("projects", "agents", "spend", "jobs", "needs")
LIMIT, MOST, NEWS = 30, 200, 100
TEXT = 20000
NEED_DAYS = 7                   # an older job waits for nobody any more, as in `ccx ui`
POLL = 1.5
MINUTES = {name: n for n, name in available.WINDOWS.items()}


def signed_in(login: dict) -> str:
    """A login file or a key that is there may be long expired: only the tool's own answer or a job that worked says yes."""
    return "unknown" if login["state"] == "yes" and login["source"] not in ("official_cli", "last_run") else login["state"]


class Refused(Exception):
    """A call that is turned down: one of the words of `word:error`, and a sentence."""

    def __init__(self, code: str, text: str, then: str | None = None):
        super().__init__(text)
        self.code, self.then = code, then


class Seen:
    """The digest each part of the answers had when it was last read, and a number that goes up with every change. One file
    for all callers, so none of them has to remember anything but its `upto`."""

    def __init__(self, p):
        self.file = p.state / "api.db"

    def _db(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.file, timeout=10, isolation_level=None)
        db.execute("CREATE TABLE IF NOT EXISTS store (id TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS went_on (run TEXT PRIMARY KEY, after TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS came (job TEXT, call TEXT, at REAL, came TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS seen (kind TEXT, key TEXT, project TEXT, digest TEXT, n INTEGER, at REAL, PRIMARY KEY(kind, key))")
        return db

    def note(self, kind: str, rows: dict[str, tuple[str | None, object]], whole: bool = False) -> dict[str, float]:
        """Note {key: (project, value)}; when each last changed. whole: what is not named here is gone."""
        with closing(self._db()) as db:
            old = {k: (d, at) for k, d, at in db.execute("SELECT key, digest, at FROM seen WHERE kind=?", (kind,))}
            new = {k: (pid, hashlib.sha256(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()) for k, (pid, v) in rows.items()}
            changed = [k for k in new if old.get(k, ("",))[0] != new[k][1]]
            gone = [k for k in old if whole and k not in new and old[k][0]]
            now = time.time()
            if changed or gone:
                db.execute("BEGIN IMMEDIATE")              # another caller may be at it: numbers are given out under the lock
                if not db.execute("SELECT id FROM store").fetchone():
                    db.execute("INSERT INTO store VALUES (?)", (uuid.uuid4().hex[:8],))
                for k in (*changed, *gone):
                    pid, digest = new.get(k, (None, ""))
                    db.execute("INSERT INTO seen SELECT ?,?,?,?,coalesce(max(n),0)+1,? FROM seen WHERE true ON CONFLICT(kind, key) DO "
                               "UPDATE SET project=excluded.project, digest=excluded.digest, n=excluded.n, at=excluded.at "
                               "WHERE digest<>excluded.digest", (kind, k, pid, digest, now))
                db.execute("COMMIT")
            return {k: now if k in changed else old[k][1] for k in new}

    def came(self) -> dict[str, dict[str, list]]:
        """{job: {call: [(when, where from)]}}: what was asked for through this interface."""
        out: dict = {}
        with closing(self._db()) as db:
            for job, call, at, who in db.execute("SELECT job, call, at, came FROM came ORDER BY at"):
                out.setdefault(job, {}).setdefault(call, []).append((at, who))
        return out

    def went_on(self) -> dict[str, str]:
        with closing(self._db()) as db:
            return dict(db.execute("SELECT run, after FROM went_on"))

    def note_went_on(self, run: str, after: str) -> None:
        with closing(self._db()) as db:
            db.execute("INSERT OR IGNORE INTO went_on VALUES (?,?)", (run, after))

    def note_came(self, job: str, call: str, who: str) -> None:
        with closing(self._db()) as db:
            db.execute("INSERT INTO came VALUES (?,?,?,?)", (job, call, time.time(), who))

    def upto(self) -> str:
        with closing(self._db()) as db:
            store = db.execute("SELECT id FROM store").fetchone()
            return f"{store[0] if store else '0'}.{db.execute('SELECT coalesce(max(n),0) FROM seen').fetchone()[0]}"

    def since(self, upto: str) -> list[tuple[str, str, int]] | None:
        """[(kind, key, number)] of what changed after it, oldest first; None when `upto` is not from here."""
        store, _, n = str(upto).partition(".")
        with closing(self._db()) as db:
            here = db.execute("SELECT id FROM store").fetchone()
            last = db.execute("SELECT coalesce(max(n),0) FROM seen").fetchone()[0]
            if not n.isdecimal() or len(n) > 15 or store != (here[0] if here else "0") or int(n) > last:
                return None
            return db.execute("SELECT kind, key, n FROM seen WHERE n>? ORDER BY n", (int(n),)).fetchall()


class Caller:
    """Who asks, told from the connection and never from an argument. kind: `person` (at the page of this computer), `line`
    (the command line, where an AI can type too) or `ai`, which sees its own project and may do less."""

    def __init__(self, kind: str, name: str | None = None, project: Path | None = None, far: bool = False):
        if kind not in ("person", "line", "ai") or kind == "ai" and not (name and project):
            raise ValueError("no such caller")
        self.kind, self.name, self.far = kind, name, far
        self.project = viewdata._pid(viewdata.shown_project(project)) if project else None

    def scope(self, asked: str | None) -> str | None:
        """The one project an answer is about; None: all."""
        if self.kind != "ai":
            return asked
        if asked and asked != self.project:
            raise Refused("not_allowed", say("api_other_project"))
        return self.project


class Reads:
    """One of these answers many calls: files that did not change are not read again."""

    def __init__(self, p, *, does=()):
        self.p, self.rd, self.seen = p, Reader(p), Seen(p)
        self.queues, self.about = {}, {}                   # about: {id of a need: what an answer to it goes to}
        self.ended = {}                                    # how many jobs had ended when the AIs were last looked at
        self.does = set(does)                              # does: the calls that do something and are built; no other button is named

    # ---- everything as it is now ----

    def _facts(self, lang) -> tuple[dict, dict]:
        """({id: Facts}, {id: Job that cannot be read})"""
        from . import recover
        self.rd.every("api-sweep", 10, lambda: recover.sweep(self.p) or True)          # a job whose ccx process died is closed
        cfg, jobs = self.rd.cfg(), collect(self.rd, self.seen.went_on())
        verdicts = ledger.last_verdicts(self.rd.ledger_rows())
        review_on = review_tests.trigger(cfg.get("review") or {}) != "off"
        self.queues = self._queues(jobs)
        landed = {it.get("run") for q in self.queues.values() for it in q["items"].values() if it.get("merged")}
        came = self.seen.came()
        good, bad = {}, {}
        for job in jobs.values():
            try:
                if job.unreadable:
                    raise ValueError
                good[job.id] = Facts(self.rd, job, verdicts, landed, review_on, lang, came.get(job.id))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):      # a damaged one hides no other
                bad[job.id] = job
        return good, bad

    def _queues(self, jobs) -> dict[Path, dict]:
        out = {}
        for root in {*viewdata._catalog(self.rd), *(j.root for j in jobs.values() if j.root)}:
            try:
                q = queue.from_events(root, self.rd.records(queue.journal(root), queue.read_event))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue
            if q["items"]:
                out[root] = q
        return out

    def _now(self, lang, *, fresh: bool = False) -> dict:
        """All parts, the same for every caller: {part: value}, with `rows` {id: (project, row)}."""
        good, bad = self._facts(lang)
        ais = self._agents(good, lang, fresh)
        needs = self._needs(good, ais, lang)
        of = {n["job"]: n["id"] for n in needs if n.get("job")}
        rows = {}
        for jid, f in good.items():
            try:
                rows[jid] = f.job.project, f.row(of.get(jid))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                rows[jid] = f.job.project, unreadable(f.job, lang, self.p)
        rows.update({jid: (None, unreadable(job, lang, self.p)) for jid, job in bad.items()})
        everything = {"facts": good, "rows": rows, "agents": ais, "needs": needs, "spend": self._spend(good),
                      "projects": self._projects(good, rows)}
        at = self.seen.note("jobs", {jid: (pid, self._neutral(good.get(jid), row)) for jid, (pid, row) in rows.items()}, whole=True)
        for jid, (_, row) in rows.items():
            row["changed_at"] = round(at[jid])
        said = ("why", "fix", "ask", "title")              # sentences in the caller's language are no news
        for part in ("agents", "needs", "spend", "projects"):
            value = everything[part]
            self.seen.note("part", {part: (None, value if part == "spend" else [
                {k: v for k, v in x.items() if k not in said} for x in value])})
        everything["upto"] = self.seen.upto()
        return everything

    @staticmethod
    def _neutral(f: Facts | None, row: dict) -> dict:
        """The row without its sentences, which two callers may read in two languages; with what they are made from."""
        rest = {k: v for k, v in row.items() if k not in ("proof_why", "step")}
        return rest | ({"at": f.rec.get("current"), "doing": f.doing()} if f and f.running else {})

    def _projects(self, good, rows) -> list[dict]:
        last, open_, roots = {}, {}, {}
        for f in good.values():
            pid = f.job.project
            roots[pid] = f.job.root
            last[pid] = max(last.get(pid, 0), *(when(r.get("ts")) or 0 for r in f.job.runs))
            open_[pid] = open_.get(pid, 0) + (rows[f.job.id][1]["lane"] != "ended")
        named = {}
        for folder, e in viewdata._catalog(self.rd).items():
            root = viewdata.shown_project(folder)
            pid = viewdata._pid(root)
            roots.setdefault(pid, root)
            last[pid] = max(last.get(pid, 0), when(e.get("last_active")) or 0)
            if root == folder or pid not in named:
                named[pid] = str(e.get("name") or "")
        return sorted((kept({"id": pid, "name": line(named.get(pid) or root.name, 80) or str(root), "folder": str(root),
                             "last_at": last.get(pid) or None, "git": (root / ".git").exists(), "open": open_.get(pid, 0)})
                       for pid, root in roots.items()), key=lambda x: (-x.get("last_at", 0), x["name"].casefold()))

    def _agents(self, good, lang, fresh: bool) -> list[dict]:
        cfg = self.rd.cfg()
        cfg = {**cfg, "ui": {**(cfg.get("ui") or {}), "lang": lang}} if lang else cfg
        key = f"api-agents-{lang}"
        ended = len(self.rd.ledger_rows())                 # a job that just ended may have found an AI signed out or out of quota
        if fresh or self.ended.get(key) != ended:          # their own commands, never a request to a model
            self.rd._timed.pop(key, None)
        self.ended[key] = ended
        rows = self.rd.every(key, 30, lambda: available.survey(self.p, cfg, ask=fresh, refresh=fresh, probe=False)["agents"])
        best = [r["agent"] for group in available.by_preference([r for r in rows if r["agent"] in agents.NAMES], cfg) for r in group]
        rows = sorted(rows, key=lambda r: (not r["installed"]["ok"], best.index(r["agent"]) if r["agent"] in best else len(best)))
        doing, moves = {}, {}
        for f in sorted(good.values(), key=lambda f: when(f.job.runs[0].get("ts")) or 0):
            if f.running:
                for who, part in ((f.reviewer(), "reviews"),) if f.job.reviewer else ((f.by(), "does"),):
                    if who:
                        doing.setdefault(who["agent"], []).append({"job": f.job.id, "title": f.title(), "part": part})
            if move := f.moved():
                moves[move["from"]["agent"]] = {"job": f.job.id, **move}
        now, limit = time.time(), float((cfg.get("quota") or {}).get("avoid_above", 0.8))
        out = []
        for r in rows:
            quota = [kept({"minutes": MINUTES.get(q["window"]), "models": q.get("group"),
                           "left_pct": round(100 * (1 - q["used"])) if q["used"] is not None and (q["resets_at"] or now) >= now else None,
                           "resets_at": when(q["resets_at"]), "read_at": when(q["at"]), "old": bool(q.get("old"))}) for q in r["quota"]]
            fix = r.get("set_model") and r["usable"] == "no" and say("api_fix_model", self.p, lang=lang, file=r["set_model"]["file"])
            back = [q["resets_at"] for q in quota if q.get("left_pct") == 0 and q.get("resets_at")]
            out.append(kept({
                "agent": r["agent"], "installed": r["installed"]["ok"], "version": r["installed"]["version"], "signed_in": signed_in(r["login"]), "checked_at": when(r["login"]["at"]),
                "usable": r["usable"], "last": bool(r.get("tight")), "why": clean(r["why"]), "fix": fix or None,
                "back_at": max(back) if back and r["usable"] == "no" else None, "quota": quota, "models": [str(m) for m in r["models"]["list"]],
                "no_new_work_below": round(100 * (1 - limit)) if r["installed"]["ok"] else None,
                "doing": doing.get(r["agent"], []), "handed_to": moves.get(r["agent"]) if r["usable"] == "no" else None}))
        return out

    def _spend(self, good) -> dict:
        """Since midnight on this computer: what is booked, and what running jobs have used so far."""
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        usd, unknown, priced = {}, {}, set()
        for r in self.rd.ledger_rows():
            if r.get("type") or (when(r.get("ts")) or 0) < day.timestamp():
                continue
            for name, x in (r.get("ae_by_agent") or {}).items():
                if ledger._is_finite_num(x):
                    usd[name] = usd.get(name, 0) + x
                    priced.add(name)
            if n := r.get("ae_unknown"):
                who = str(r.get("to") or "?") if len(r.get("ae_by_agent") or {}) < 2 else "?"
                unknown[who] = unknown.get(who, 0) + n
        for f in good.values():
            for rec in f.job.runs:
                if rec.get("state") == "running" and (when(rec.get("ts")) or 0) >= day.timestamp():
                    for a in ledger.attempts_of(rec):
                        who = str(a.get("agent") or "?")
                        if ledger._is_finite_num(a.get("ae_usd")):
                            usd[who] = usd.get(who, 0) + a["ae_usd"]
                            priced.add(who)
                    who = (f.by() or {}).get("agent", "?")
                    unknown[who] = unknown.get(who, 0) + 1

        def money(names) -> dict:
            some, n = [x for x in names if x in priced], sum(unknown.get(x, 0) for x in names)
            return {**({"usd": round(sum(usd[x] for x in some), 4)} if some or not n else {}), **({"unpriced": n} if n else {})}
        names = sorted({*usd, *unknown}, key=lambda x: (-usd.get(x, 0), x))
        cap = (self.rd.cfg().get("run") or {}).get("max_usd")
        return kept({"day": day.strftime("%Y-%m-%d"), "spent": money(names),
                     "job_cap": cap if ledger._is_finite_num(cap) and cap > 0 else None,
                     "by_agent": [{"agent": x, "spent": money([x])} for x in names]})

    def _needs(self, good, ais, lang) -> list[dict]:
        """What waits for the person, oldest first. Its id is made from what it is about, so it stays the same."""
        out = []

        self.about = {}

        def need(kind, about, key, to=None, **more):
            asks = [key if more.get("said") else "", *(o["key"] for o in more.get("options", []))]        # other words: another need
            nid = "n-" + hashlib.sha256(json.dumps([kind, about, asks]).encode()).hexdigest()[:10]
            self.about[nid] = to
            out.append(kept({"id": nid, "kind": kind,
                             "ask": key if more.pop("said", False) else say("api_need_" + key, self.p, lang=lang, **more.pop("words", {})),
                             "options": [], **more}))
        for a in ais:
            if a["installed"] and a["signed_in"] == "no":
                need("sign_in", a["agent"], "sign_in", words={"who": a.get("name") or a["agent"]}, yourself=a["why"])
        for f in good.values():
            rec, rid = f.rec, f.rec["run_id"]
            if f.running or f.verdict or f.undone or not recent(rec, NEED_DAYS):
                continue
            of = {"project": f.job.project, "job": f.job.id, "since": f.ended_at() or when(rec.get("ts"))}
            cap = rec.get("max_usd") or rec.get("kind") in ("over_budget", "max_usd")
            if f.state == "needs_the_person":
                need("look", rid, "look", **of, why=clean(rec.get("error")), yourself=clean(waits_for_the_person(rec) or rec.get("error")))
            elif asked := f._asks():
                need("question", rid, " ".join(asked), said=True, to=("job", f.job.id), **of, yourself=f'ccx resume {rid} "..."')
            elif cap:
                need("cap", rid, "cap", **of, yourself=f"ccx resume {rid} --max-usd N")
            elif rec.get("kind") == "quota":
                need("out_of_quota", rid, "quota", **of, yourself=f"ccx resume {rid}")
        of_run = {rid: f.job.id for f in good.values() for rid in f.job.ids}
        for root, q in self.queues.items():
            for it in q["items"].values():
                if held := queue.open_question(it):
                    need("question", f"{root} {held['id']}", clean(held.get("question")) or describe(held), said=True, to=("queue", root, held["id"]),
                         options=[{"key": o, "say": clean(o)} for o in held.get("options") or []], project=viewdata._pid(viewdata.shown_project(root)),
                         job=of_run.get(it.get("run")), since=when(it.get("updated")), why=line(it.get("title"), 200),
                         yourself=f'ccx q decide {held["id"]} --answer "..."')
        return sorted(out, key=lambda n: n.get("since", 0))

    # ---- for one caller ----

    @staticmethod
    def own(caller: Caller, f: Facts) -> bool:
        """Did this AI ask for the job?"""
        first = f.job.runs[0]
        return caller.name in (first.get("asked_by"), first.get("caller"))

    def _row(self, caller: Caller, f: Facts | None, row: dict) -> dict:
        can = [x for x in row["can"] if ("undo" if x == "bring_back" else x) in self.does]
        if caller.kind == "ai":                            # its own jobs only, and nothing that is the person's
            can = [x for x in can if x == "accept" or x == "stop" and f and self.own(caller, f)]
        return {**row, "can": can}

    def _shown(self, caller: Caller, everything: dict, scope: str | None) -> list[dict]:
        rows = [self._row(caller, everything["facts"].get(jid), row) for jid, (pid, row) in everything["rows"].items()
                if scope is None or pid == scope]
        return sorted(rows, key=lambda r: (LANES.index(r["lane"]), -r.get("started_at", 0), r["id"]))

    def _known(self, everything: dict, scope: str | None) -> None:
        if scope and scope not in {x["id"] for x in everything["projects"]}:
            raise Refused("not_found", say("api_no_project"))

    def look(self, a: dict, caller: Caller) -> dict:
        only, lang = a.get("only") or PARTS, a.get("lang")
        limit = a.get("limit", LIMIT)
        if not 1 <= limit <= MOST or limit != int(limit):
            raise Refused("bad_request", f"limit: 1 to {MOST}")
        scope = caller.scope(a.get("project"))
        everything = self._now(lang, fresh=bool(a.get("fresh")))
        if a.get("project"):
            self._known(everything, scope)
        out: dict = {"upto": everything["upto"]}
        if "projects" in only:
            out["projects"] = [{k: v for k, v in x.items() if k != "folder" or not caller.far} for x in everything["projects"]
                               if caller.kind != "ai" or x["id"] == scope]
        if "agents" in only:
            out["agents"] = [self._agent(x, caller, everything) for x in everything["agents"]]
        if "spend" in only:
            out["spend"] = everything["spend"]
        if "needs" in only:
            out["needs"] = [n for n in everything["needs"] if scope is None or n.get("project") == scope]
        if "jobs" in only:
            rows = self._shown(caller, everything, scope)
            out["counts"] = {lane: sum(r["lane"] == lane for r in rows) for lane in LANES}
            rows = [r for r in rows if a.get("lane") in (None, r["lane"])]
            if a.get("before"):
                place = next((i for i, r in enumerate(rows) if r["id"] == a["before"]), None)
                if place is None:                          # it moved to another lane meanwhile, or this never was a `more`
                    raise Refused("changed", say("api_list_moved", self.p, lang=lang))
                rows = rows[place + 1:]
            out["jobs"] = rows[:int(limit)]
            if len(rows) > limit:
                out["more"] = out["jobs"][-1]["id"]
        return out

    @staticmethod
    def _agent(x: dict, caller: Caller, everything: dict) -> dict:
        """An AI is not told the titles of other projects' jobs."""
        if caller.kind != "ai":
            return x
        mine = {jid for jid, (pid, _) in everything["rows"].items() if pid == caller.project}
        x = {**x, "doing": [d for d in x["doing"] if d["job"] in mine]}
        if x.get("handed_to", {}).get("job") not in mine:
            x.pop("handed_to", None)
        return x

    def changes(self, a: dict, caller: Caller, stop=None) -> dict:
        wait = a.get("wait", 0)
        if not 0 <= wait <= 50:
            raise Refused("bad_request", "wait: 0 to 50")
        scope, until = caller.scope(a.get("project")), time.monotonic() + wait
        while True:
            everything = self._now(a.get("lang"))
            if a.get("project"):
                self._known(everything, scope)
            news = self.seen.since(a["since"])
            if news is None:
                return {"jobs": [], "again": list(PARTS), "upto": self.seen.upto(), "more": False}
            page, more = news[:NEWS], len(news) > NEWS
            rows = everything["rows"]
            jobs = [self._row(caller, everything["facts"].get(k), rows[k][1]) for kind, k, _ in page
                    if kind == "jobs" and k in rows and (scope is None or rows[k][0] == scope)]
            again = [part for part in PARTS if any(kind == "part" and k == part for kind, k, _ in page)]
            if any(kind == "jobs" and k not in rows for kind, k, _ in page):           # one is gone: the list has to say so
                again.append("jobs")
            left = until - time.monotonic()
            if jobs or again or left <= 0 or (stop and stop.is_set()):
                store = a["since"].partition(".")[0] if page else None
                return {"jobs": jobs, "again": again, "more": more,
                        "upto": f"{store}.{page[-1][2]}" if page else a["since"]}
            (stop.wait if stop else time.sleep)(min(POLL, left))

    def _one(self, jid: str, caller: Caller, lang) -> tuple[Facts, dict]:
        scope = caller.scope(None)
        everything = self._now(lang)
        f = everything["facts"].get(jid) or next((f for f in everything["facts"].values() if jid in f.job.ids), None)
        if f is None and jid in everything["rows"] and scope is None:
            raise Refused("unreadable", say("api_why_unreadable", self.p, lang=lang))
        if f is None or scope not in (None, f.job.project):            # the same words: an AI is not told that it exists elsewhere
            raise Refused("not_found", say("api_no_job", self.p, lang=lang))
        return f, self._row(caller, f, everything["rows"][f.job.id][1])

    def job(self, a: dict, caller: Caller) -> dict:
        f, row = self._one(a["id"], caller, a.get("lang"))
        out = f.detail()
        if caller.far:
            out.pop("folder", None)
        return {"job": row, **out}

    def text(self, a: dict, caller: Caller) -> dict:
        mark = re.fullmatch(r"c(\d{1,12})", a.get("from", "c0"))
        if not mark:
            raise Refused("bad_request", "from: the `next` of the part before, as it was")
        f, _ = self._one(a["id"], caller, a.get("lang"))
        try:
            whole = f.text(a["what"])
        except LookupError as exc:
            raise Refused("cannot", str(exc.args[0])) from None
        start = int(mark[1])
        end = start + TEXT
        return {"text": whole[start:end], **({"next": f"c{end}"} if len(whole) > end else {})}
