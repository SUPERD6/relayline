"""What the one interface answers when it is only asked (docs/api.md): `look`, `changes`, `job` and `text`. No model is asked,
and nothing is written to a job's record, but that a job whose ccx process died is closed first, as everywhere (snapshots.sweep).
The one thing kept is which version of each row was last seen (state/api.db), so that `changes` can say what is new whoever asks."""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import agents, apispec, available, holds, jobcost, joblimits, ledger, livecap, nod, project, projects, queue, queueruns, review_tests, viewdata, waiting
from .apijobs import LANES, Facts, clean, collect, kept, line, recent, told, unreadable, when
from .config import hub_away
from .decisions import describe, shown
from .gitpaths import worktree_repo
from .lang import say
from .leadview import waits_for_the_person
from .metering import cost_unknown
from .needsyou import answer_line, raised_cap
from .runroot import capped_piece, in_folder, project_root, queue_piece
from .viewreader import Reader

PARTS = ("projects", "agents", "spend", "jobs", "needs")
KINDS = {"job": "only_you", "big": "only_you", "held": "look", "queue": "look", "issue": "question"}        # what waiting.asks lists
LIMIT, MOST, NEWS = 30, 200, 100
TEXT = 20000
DAMAGED = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, sqlite3.Error)
NEED_DAYS = 7                   # a job that stopped longer ago waits for nobody any more, unless it asks something
POLL = 1.5
MINUTES = {name: n for n, name in available.WINDOWS.items()}


def signed_in(login: dict) -> str:
    """A login file or a key that is there may be long expired: only the tool's own answer or a job that worked says yes."""
    return "unknown" if login["state"] == "yes" and login["source"] not in ("official_cli", "last_run") else login["state"]


def unsaid(row: dict) -> dict:
    """Without the sentence in a change of hands."""
    return {k: {n: x for n, x in v.items() if n != "why"} if k in ("moved", "handed_to") and isinstance(v, dict) else v for k, v in row.items()}


def _piece_runs(it: dict, *, attempts: set[str] | None = None) -> set[str]:
    """All references when checking a piece. When looking for owners, live and previous
    attempts can put an old queue copy in doubt, but cannot claim an independent run."""
    ids = [it.get("live")]
    if isinstance(tries := it.get("tries"), list):
        ids.extend(t.get("run") for t in tries if isinstance(t, dict))
    refs = {rid for rid in ids if isinstance(rid, str) and rid and (attempts is None or rid in attempts)}
    if isinstance(rid := it.get("run"), str) and rid:
        refs.add(rid)
    return refs


class Refused(Exception):
    """A call that is turned down: one of the words of `word:error`, and a sentence."""

    def __init__(self, code: str, text: str, then: str | None = None):
        super().__init__(text)
        self.code, self.then = code, then


# Two versions of ccx may answer at once (a page that was open during an update). They make a row in two ways, so each would find
# all rows of the other changed, for ever (#2029): each way has digests and numbers of its own. Read when this file is loaded.
def _form() -> str:
    files = sorted([*Path(__file__).parent.rglob("*.py"), apispec.FILE])
    return hashlib.sha256(repr([(str(f), s.st_size, s.st_mtime_ns) for f in files for s in (f.stat(),)]).encode()).hexdigest()[:8]


FORM = _form()
FORMS = 4                       # kept; an older one that comes back finds every row changed once


class Seen:
    """The digest each part of the answers had when it was last read, and a number that goes up with every change. One file
    for all callers, so none of them has to remember anything but its `upto`."""
    form = FORM

    def __init__(self, p):
        self.p, self.file, self.patience = p, p.state / joblimits.SEEN, 10.0          # seconds, when another process writes to it

    @contextlib.contextmanager
    def hurry(self):
        self.patience = 0.5
        try:
            yield
        finally:
            self.patience = 10.0

    def damaged(self) -> bool:
        try:
            with closing(sqlite3.connect(self.file, timeout=1)) as db:
                return db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
        except sqlite3.OperationalError:                   # somebody writes to it, or it cannot be opened
            return False
        except sqlite3.DatabaseError:
            return True

    def _db(self, *more: str):
        """A connection, with its own tables and those the caller names."""
        if why := hub_away(self.p):
            raise sqlite3.OperationalError(why)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.file, timeout=self.patience, isolation_level=None)
        try:
            for table in ("store (id TEXT)", "went_on (run TEXT PRIMARY KEY, after TEXT)", "came (job TEXT, call TEXT, at REAL, came TEXT)",
                          "noted (form TEXT, kind TEXT, key TEXT, project TEXT, digest TEXT, n INTEGER, at REAL, PRIMARY KEY(form, kind, key))", *more):
                db.execute(f"CREATE TABLE IF NOT EXISTS {table}")
        except BaseException:                              # left open, Windows would let nobody move or delete the file
            db.close()
            raise
        return db

    def note(self, parts: list[tuple[str, dict[str, tuple[str | None, object]], bool]], since: str | None = None) -> tuple[dict, str, list | None]:
        """Note [(kind, {key: (project, value)}, whole)]; whole: what is not named here is gone. Returns when each row last
        changed, {(kind, key): when}, the number they stand at, and what changed after `since`, [(kind, key, number)] oldest first
        (None when `since` is not from here). All of it is read and written in one step: another process that saw something newer
        meanwhile gets a number of its own, which is never given to a caller who was not told of it."""
        new = {(kind, k): (pid, hashlib.sha256(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest())
               for kind, rows, _ in parts for k, (pid, v) in rows.items()}
        whole = {kind for kind, _, all_ in parts if all_}
        with closing(self._db()) as db:
            for begin in ("BEGIN", "BEGIN IMMEDIATE"):     # most often nothing changed, and then nobody is kept waiting
                db.execute(begin)
                old = {(kind, k): (d, at) for kind, k, d, at in db.execute("SELECT kind, key, digest, at FROM noted WHERE form=?", (self.form,))}
                changed = [x for x in new if old.get(x, ("",))[0] != new[x][1]]
                gone = [x for x in old if x[0] in whole and x not in new and old[x][0]]
                if not changed and not gone or begin != "BEGIN":
                    break
                db.execute("ROLLBACK")
            now = time.time()
            if (changed or gone) and not db.execute("SELECT id FROM store").fetchone():
                db.execute("INSERT INTO store VALUES (?)", (uuid.uuid4().hex[:8],))
            n = db.execute("SELECT coalesce(max(n), 0) FROM noted").fetchone()[0]
            db.executemany("INSERT OR REPLACE INTO noted VALUES (?,?,?,?,?,?,?)",
                           [(self.form, *x, *new.get(x, (None, "")), n + i, now) for i, x in enumerate((*changed, *gone), 1)])
            if changed and not old:
                db.execute("DELETE FROM noted WHERE form NOT IN (SELECT form FROM noted GROUP BY form ORDER BY max(at) DESC, max(n) DESC LIMIT ?)", (FORMS,))
            store, _, last = self._stands(db).partition(".")
            news = None
            if since is not None:
                of, _, n = str(since).partition(".")
                if n.isdecimal() and len(n) <= 15 and of == store and int(n) <= int(last):
                    news = db.execute("SELECT kind, key, n FROM noted WHERE form=? AND n>? ORDER BY n", (self.form, int(n))).fetchall()
            db.execute("COMMIT")
            return {x: now if x in changed else old[x][1] for x in new}, f"{store}.{last}", news

    def _stands(self, db) -> str:
        store, n = db.execute("SELECT (SELECT id FROM store), coalesce(max(n), 0) FROM noted WHERE form=?", (self.form,)).fetchone()
        return f"{store}-{self.form}.{n}" if store else f"0.{n}"

    def upto(self) -> str:
        """The number everything stands at, as it was last noted by anybody."""
        with closing(self._db()) as db:
            return self._stands(db)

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


class Caller:
    """Who asks, told from the connection and never from an argument. kind: `person` (at the page of this computer), `line`
    (the command line, where an AI can type too) or `ai`, which sees its own project and may do less. `opened_by`: the AI that
    opened the person's page, "" when none did."""

    def __init__(self, kind: str, name: str | None = None, project: Path | None = None, opened_by: str = ""):
        if kind not in ("person", "line", "ai") or kind == "ai" and not (name and project):
            raise ValueError("no such caller")
        self.kind, self.name, self.opened_by = kind, name, opened_by
        self.root = (viewdata.shown_root(str(project)) or viewdata.shown_project(project)) if project else None
        self.project = viewdata.project_key(self.root) if self.root else None

    def scope(self, asked: str | None, lang: str | None = None) -> str | None:
        """The one project an answer is about; None: all."""
        if self.kind != "ai":
            return asked
        if asked and asked != self.project:
            raise Refused("not_allowed", say("api_other_project", lang=lang))
        return self.project


class Shared:
    """What those who answer at the same time tell each other."""

    def __init__(self, here: Path | None = None):
        self.turn = threading.Lock()                       # of those who wait for news one looks, for all of them
        self.looked = 0.0                                  # when the last look at everything began, once it is over
        self.agents: dict = {"at": -1e9, "ended": None, "rows": {}}        # rows: {language: what `available` said}, all of the same moment
        self.here: Path | None = here                      # the project the page was opened in
        self.found: dict[str, tuple[Path, bool]] = {}      # folders a sentence named that no scan has seen, and whether each looks like a project


class Reads:
    """One of these answers many calls, one at a time: files that did not change are not read again."""

    def __init__(self, p, *, does=(), shared: Shared | None = None):
        self.unread: set[str] = set()                      # the parts of the last answer that hold something ccx could not read
        self.p, self.rd, self.seen, self.shared = p, Reader(p, keep_last=False), Seen(p), shared or Shared()
        self.listed: dict[str, str] = {}                   # the projects every caller has, by the name they have for all
        self.guessed: set[str] = set()                     # projects known only because a sentence named a folder without any mark of one
        self.queues, self.about = {}, {}                   # about: {id of a need: what an answer to it goes to}
        self.standing = {}                                # the standing yes of each readable queue
        self._queue_read: dict[Path, bool] = {}            # every project checked, even if empty, and whether its queue was read in full
        self._uncertain: set[str] = set()                  # jobs with a conflicting or damaged claim in their own queue
        self._piece_owners: dict[str, Path] = {}           # displayed project folder by queue need id
        self._where: dict[Path, str] = {}                  # only for one look: a context file can redirect a command
        self.does = set(does)                              # does: the calls whose buttons are named

    # ---- everything as it is now ----

    def _try(self, part: str, make, instead):
        """One damaged file hides that one thing, not everything beside it."""
        try:
            return make()
        except DAMAGED:
            self.unread.add(part)
            return instead

    def cfg(self) -> dict:
        return self._try("agents", self.rd.cfg, {})        # a mistake in tiers.toml: which AIs there are cannot be told

    def _catalog(self) -> dict:
        """Keep the original entries until the caller has chosen how to group them."""
        file = projects.store(self.p)
        got = self.rd.json_file(file)
        if not (isinstance(got, dict) and isinstance(got.get("projects") or [], list)):
            if file.exists():
                self.unread.add("projects")
            return {}
        if not all(isinstance(e, dict) and e.get("path") for e in got.get("projects") or []):
            self.unread.add("projects")
        return got

    def catalog(self) -> dict[Path, dict]:
        return self._try("projects", lambda: viewdata.catalog_of(self.rd), {}) if self._catalog() else {}

    def _ledger(self) -> list[dict]:
        rows = self.rd.ledger_rows()
        if any(n and f == self.p.ledger for f, n in self.rd.skipped.items()) or not all(isinstance(r, dict) for r in rows):
            self.unread.add("spend")
        return [r for r in rows if isinstance(r, dict)]

    def _facts(self, lang) -> tuple[dict, dict]:
        """({id: Facts}, {id: Job that cannot be read})"""
        from . import snapshots
        self._try("jobs", lambda: self.rd.every("api-sweep", 10, lambda: snapshots.sweep(self.p) or True), None)          # a job whose ccx process died is closed
        tops = {}
        cfg, jobs = self.cfg(), collect(self.rd, self._try("jobs", self.seen.went_on, {}), tops=tops)
        self.booked = self._try("spend", self._ledger, [])
        verdicts = self._try("jobs", lambda: ledger.last_verdicts(self.booked), {})
        review_on = self._try("jobs", lambda: review_tests.trigger(cfg.get("review") or {}) != "off", True)
        self.queues, listed = self._queues(jobs, tops)
        self._where.clear()
        landed = {it.get("run") for q in self.queues.values() for it in q["items"].values() if it.get("merged")}
        adopted = {it["run"]: (str(root), it["id"]) for root, q in self.queues.items()
                   for it in q["items"].values() if it.get("adopted") is True and it.get("run") and it.get("worktree")}
        listed.update((rid, (root, cmd)) for root in self.queues for rid, cmd in self._held(root).items())
        came = self._try("jobs", self.seen.came, {})
        good, bad, tips = {}, {}, {}
        for job in jobs.values():
            try:
                if job.unreadable:
                    raise ValueError
                f = good[job.id] = Facts(self.rd, job, verdicts, landed, review_on, lang, came.get(job.id), tips)
                folders = (job.queue_folders[r["run_id"]] for r in job.runs if r["cwd"] == f.work["cwd"])
                if f.apart and (job.id in self._uncertain or any(not roots or not all(self._queue_read.get(r) for r in roots) for roots in folders)):
                    f.adoptions = None
                    self.unread.add("needs")
                elif adopted:
                    f.adoptions = sorted((rid, adopted[rid]) for rid in job.ids if rid in adopted)
                if not f.running:
                    f.queue_root, f.listed = next((listed[rid] for rid in job.ids if rid in listed and f.goes_on_by_itself(rid)), (None, None))
                    if not f.queue_root and f.apart:
                        self._hold_older_copy(f)
            except DAMAGED:                                # a damaged one hides no other
                bad[job.id] = job
        return good, bad

    def _hold_older_copy(self, f: Facts) -> None:
        """A terminal continuation has its own id. The queue verified by _older_copy
        still holds the copy, but its command would resume the earlier dispatch."""
        job = f.job
        rid = job.last["run_id"]
        if job.last.get("asked_in") or not (piece := job.pieces.get(rid)):
            return
        root = job.homes[rid]
        item = self.queues.get(root, {}).get("items", {}).get(piece, {})
        if (item.get("status") not in ("todo", "doing") or item.get("worktree") != job.last["cwd"]
                or job.pieces.get(item.get("run")) != piece):
            return
        f.queue_root = root
        if item["run"] != rid:
            queued = clean((queue.open_question(item) or {}).get("question"))
            f.held_question = " ".join(q for q in f.asks() if q != queued)

    def _held(self, root: Path) -> dict[str, str | None]:
        """{run: the command with which that list goes on with it}, for the runs it takes up again by itself: of the pieces to be
        done (once more) and of those cut off under a yes. The earlier tries of a piece it is at work on are not gone on with either."""
        q, out = self.queues[root], {}
        yes = self.standing[root]
        for it in q["items"].values():
            if it["status"] in ("todo", "doing"):
                last = it.get("run") if it["status"] == "todo" else it.get("live") if yes else None
                runs = [rid for rid in (last, *(t.get("run") for t in it.get("tries") or ())) if rid]
                if runs:
                    where = self._queue_folder(root)
                    out |= dict.fromkeys(runs, self.list_goes_on(where, yes, it) if where else None)
        return out

    @staticmethod
    def list_goes_on(where: str, yes, it: dict) -> str:
        """The command with which that list (`ccx q`) goes on with this piece: under a yes that does not cover it, a new one first."""
        return f"ccx q{where} {'nod' if yes and not yes.allows(it) else 'run'}"

    def _queue_roots(self, jobs) -> set[Path]:
        """Queues belong to folders, including worktrees that a scan lists only under their repository. Never
        follow a stale entry into another project, nor look beyond the scan and recorded checkouts."""
        roots = {j.root for j in jobs.values() if j.root}
        roots.update(home for j in jobs.values() for home in j.homes.values())
        for entry in projects.by_folder(self._catalog()).values():
            try:
                root = Path(entry["path"]).resolve()
                if "worktree_of" in entry:
                    main = Path(entry["worktree_of"])
                    if (not main.is_absolute() or not main.is_dir() or not root.is_dir()
                            or viewdata.shown_project(root) != main.resolve()):
                        self.unread.add("needs")
                        continue
                roots.add(root)
            except (OSError, ValueError, RuntimeError, TypeError):
                self.unread.add("needs")
        return roots

    @staticmethod
    def _piece_jobs(root, owner, it, records) -> set[str] | None:
        """Jobs this piece can speak for. Sharing the project on screen does not mean sharing the queue."""
        if not queue.readable_piece(it):
            return None
        jobs = set()
        for rid in _piece_runs(it):
            if rid not in records:
                if rid == it.get("run"):
                    return None
                continue                                   # a live run need not have written its record yet
            job, rec = records[rid]
            piece = job.pieces.get(rid)
            adopted = it.get("adopted") is True and rid == it.get("run") and not piece
            home = job.homes[rid]
            if (job.homes[job.id] != home or root not in job.queue_folders[rid]
                    or rid == it.get("run") and it.get("worktree") and Path(it["worktree"]) != Path(rec["cwd"])):
                return None
            if root != home:
                # A different folder may hold the merge record. It cannot start or answer for the job.
                if not (adopted and it.get("worktree") and owner == root and it["status"] in ("done", "unverified")):
                    return None
            elif job.root != owner or not adopted and piece != it["id"]:
                return None
            if rec.get("asked_in") and Path(rec["asked_in"]) != root and not (adopted and it.get("worktree")):
                return None
            jobs.add(job.id)
        return jobs

    @staticmethod
    def _adoption_rounds(rows, records) -> bool:
        """A new adoption after a merge gets a new piece. Only its last round can still be pending."""
        _, first = rows[0]
        if not all(it.get("adopted") is True and it["status"] in ("done", "unverified")
                   and it.get("worktree") and it["worktree"] == first["worktree"]
                   and it.get("run") and not it.get("live") and not it.get("tries") for _, it in rows):
            return False
        # Each folder's journal has an order, but the order in which we
        # discover the folders says nothing about which round came last.
        claims = {it["run"]: it for _, it in rows}
        job = records[first["run"]][0]
        order = {r["run_id"]: i for i, r in enumerate(job.runs)
                 if r["run_id"] in claims and r["run_id"] not in job.pieces}
        if len(order) != len(rows):
            return False                              # duplicate or missing run
        previous = {}
        for root, it in rows:
            rank = order[it["run"]]
            if rank <= previous.get(root, -1):
                return False
            previous[root] = rank
        last = max(order, key=order.get)
        return all(isinstance(it.get("merged"), str) and it["merged"] for rid, it in claims.items() if rid != last)

    def _check_claims(self, queues, records):
        """A checkout and one of its subprojects can both name a copy. Neither wins by being read first."""
        claims, bad = {}, set()
        for root, q in queues.items():
            owner = viewdata.shown_project(root)
            for i, it in q["items"].items():
                jobs = self._try("needs", lambda: self._piece_jobs(root, owner, it, records), None)
                if jobs is None:
                    bad.add((root, i))
                else:
                    for job in jobs:
                        claims.setdefault(job, []).append((root, it))
        for rows in claims.values():
            if len(rows) > 1 and not self._adoption_rounds(rows, records):
                bad.update((root, it["id"]) for root, it in rows)
        for root, i in bad:
            self.unread.add("needs")
            rid = queues[root]["items"].pop(i).get("run")
            if isinstance(rid, str) and rid in records and root in (job := records[rid][0]).queue_folders[rid]:
                self._uncertain.add(job.id)
        return bad

    def _read_queue(self, root: Path) -> dict | None:
        """A fallback file or a cached question from a partial read cannot speak for a run."""
        journal, checked = queue.journal_status(root, self.p)
        if not checked:
            return None
        q = queue.from_events(root, self.rd.records(journal, queue.read_event))
        return None if self.rd.skipped.get(journal) else q

    def _older_copy(self, job, records, named, queues, visible):
        """Before asked_in, only a queue's own record of this exact run in this
        copy can distinguish a subproject from the surrounding checkout."""
        if job.id not in job.pieces:
            return
        first = records[job.id][1]
        if first.get("asked_in") or not worktree_repo(first["cwd"]):
            return
        candidates = [job.queue_folders[rid] for rid in job.pieces]
        claims = {root for rid in job.pieces for root in named.get(rid, ()) if root in job.queue_folders[rid]}
        complete = all(roots and all(root in queues for root in roots) for roots in candidates)
        if complete and len(claims) == 1 and claims <= visible:
            root, = claims
            it = queues[root]["items"].get(job.pieces[job.id], {})
            rid = it.get("run")
            if (isinstance(rid, str) and rid in job.pieces and root in job.queue_folders[rid]
                    and it.get("worktree") == records[rid][1]["cwd"]):
                job.root = viewdata.shown_project(root)
                for rid in job.pieces:
                    job.homes[rid] = root
                return
        # Even a run predating parent_run can have a queue dispatch. A label
        # alone with no other evidence stays readable as before, but it cannot
        # authorize a separate start or merge.
        self.unread.add("needs")
        job.unreadable = (not complete or any(rid in named for rid in job.pieces)
                          or any(queue_piece(r) or r.get("queue_dispatch_id") for r in (*job.runs, *job.asides)))
        for rid in job.pieces:
            job.queue_folders[rid] = ()

    def owns_older_copy(self, rec: dict, project: Path) -> bool:
        """Rebuild the CLI queue's claim before continuing a legacy copy. A label,
        a visible worktree or an old project selection alone cannot grant access."""
        rid = rec["run_id"]
        tops = {}
        jobs = collect(self.rd, tops=tops)
        job = next((j for j in jobs.values() if rid in j.pieces and rec in j.runs), None)
        if not job:
            return False
        queues, held = self._queues(jobs, tops)
        if ("projects" in self.unread or job.unreadable or job.id in self._uncertain
                or rid in held or job.homes[rid] != project):
            return False
        piece = job.pieces[rid]
        item = queues.get(project, {}).get("items", {}).get(piece, {})
        claimed = item.get("run")
        if (claimed not in job.pieces or project not in job.queue_folders[claimed]
                or item.get("worktree") != rec["cwd"] or item.get("status") in ("todo", "doing")):
            return False
        # A terminal resume leaves the queue pointing to its last dispatch.
        # Follow only links checked by piece_origin, never a sibling in the same copy.
        parents = {r["run_id"]: r.get("resumed_from") for r in job.runs if not r.get("continued")}
        while rid != claimed:
            rid = parents.pop(rid, None)
            if job.pieces.get(rid) != piece:
                return False
        return True

    def _queues(self, jobs, tops) -> tuple[dict[Path, dict], dict]:
        queues, out = {}, {}
        self.standing.clear()
        self._uncertain.clear()
        records = {rec["run_id"]: (job, rec) for job in jobs.values() for rec in job.runs}
        visible = self._queue_roots(jobs)
        # An ancestor of asked_in can hold a merge record without being a listed project. Looking for that
        # record must not make other pieces of its queue visible or answerable.
        candidates = {root for j in jobs.values() for folders in j.queue_folders.values() for root in folders}
        self._queue_read = dict.fromkeys(visible | candidates, False)
        for root in self._queue_read:
            q = self._try("needs", lambda: self._read_queue(root), None)
            if q is None:
                self.unread.add("needs")
            else:
                queues[root] = q
        # q accept can run in another listed subproject of the same checkout. A shared project name
        # is insufficient: require an explicit adoption and check its Git top, even for a known run.
        older = {rid for rid, (job, rec) in records.items() if rid in job.pieces and not rec.get("asked_in")}
        named = {}
        for root, q in queues.items():
            for it in q["items"].values():
                for rid in _piece_runs(it, attempts=older):
                    if rid in records:
                        named.setdefault(rid, set()).add(root)
        missing = self._queue_read.keys() - queues.keys()
        for rid, (job, rec) in records.items():
            home = job.homes[rid]
            extra = {r for r in (*named.get(rid, ()), *missing) if home in r.parents and r not in job.queue_folders[rid]}
            if extra:
                piece = job.pieces.get(rid)
                job.queue_folders[rid] = self._try("needs", lambda: queueruns.queue_folders(home, rec, tops, extra, piece=piece), ())
        for job in jobs.values():
            self._older_copy(job, records, named, queues, visible)
        bad = self._check_claims(queues, records)
        for root, q in queues.items():
            try:
                if root not in visible:
                    q["items"] = {i: it for i, it in q["items"].items() if it.get("adopted") is True and it.get("run")}
                q["order"] = [i for i in q["order"] if i in q["items"]]
                self.standing[root] = nod.standing(q)
                self._queue_read[root] = True
            except DAMAGED:
                self.unread.add("needs")
                continue
            if q["items"]:
                out[root] = q
        # A partial read cannot authorize a second start. The run itself identifies its original queue
        # and piece even if the queue's question, last attempt or standing permission is unreadable.
        held = {rid: (job.homes[rid], None) for rid, (job, _) in records.items()
                if rid in job.pieces and not job.queue_folders[rid]}
        if bad or not all(self._queue_read.values()):
            for rid, (job, _) in records.items():
                root = job.homes[rid]
                if (piece := job.pieces.get(rid)) and (not self._queue_read[root] or (root, piece) in bad):
                    held[rid] = root, None
        return out, held

    def _now(self, lang, *, since: str | None = None) -> dict:
        """All parts, the same for every caller: {part: value}, with `rows` {id: (project, row)} and `news`, what changed after
        `since`."""
        if why := hub_away(self.p):                            # moved while a caller waits
            raise Refused("cannot", why)
        self.unread, began = set(), time.monotonic()
        good, bad = self._facts(lang)
        ais = self._try("agents", lambda: self._agents(good, lang), [])
        needs = self._try("needs", lambda: self._needs(good, lang), [])
        # a stop until they have looked comes before a question of the same job: nothing goes on before that
        of = {n["job"]: (n["id"], bool(n["options"] or n.get("in_words"))) for n in sorted(needs, key=lambda n: n["kind"] == "look") if n.get("job")}
        rows = {}
        for jid, f in good.items():
            try:
                rows[jid] = f.job.project, f.row(*of.get(jid, ()))
            except DAMAGED:
                rows[jid] = f.job.project, unreadable(f.job, lang, self.p)
        rows.update({jid: (None, unreadable(job, lang, self.p)) for jid, job in bad.items()})
        everything = {"facts": good, "rows": rows, "agents": ais, "needs": needs,
                      "spend": self._try("spend", lambda: self._spend(good), {"day": datetime.now().strftime("%Y-%m-%d"), "spent": {"unpriced": 1}}),
                      "projects": self._try("projects", lambda: self._projects(good, rows), [])}
        said = ("why", "fix", "ask", "title", "yourself")              # sentences in the caller's language are no news
        parts = {part: (None, [part in self.unread, value if part == "spend" else [unsaid({k: v for k, v in x.items() if k not in said}) for x in value]])
                 for part, value in {**everything, "projects": self._same_for_all(everything["projects"])}.items() if part in PARTS}
        everything["upto"], everything["news"] = "0.0", None           # when nothing can be kept: `changes` then says "all of it again"
        try:
            at, everything["upto"], everything["news"] = self.seen.note(
                [("jobs", {jid: (pid, self._neutral(good.get(jid), row)) for jid, (pid, row) in rows.items()}, True), ("part", parts, False)], since)
            for jid, (_, row) in rows.items():
                row["changed_at"] = round(at["jobs", jid])
            self.shared.looked = max(self.shared.looked, began)
        except sqlite3.Error:
            self.unread.add("jobs")                        # what is new cannot be told
        everything["unread"] = [part for part in PARTS if part in self.unread]
        return everything

    @staticmethod
    def _neutral(f: Facts | None, row: dict) -> dict:
        """The row without its sentences, which two callers may read in two languages; with what they are made from."""
        rest = {k: v for k, v in row.items() if k not in ("proof_why", "step")}
        return unsaid(rest) | ({"list": f.listed} if f and f.queue_root else {}) | ({"at": f.rec.get("current"), "doing": f.doing()} if f and f.running else {})

    def _projects(self, good, rows) -> list[dict]:
        last, open_, roots = {}, {}, {}
        for f in good.values():
            pid = f.job.project
            roots[pid] = f.job.root
            last[pid] = max(last.get(pid, 0), *(when(r.get("ts")) or 0 for r in f.job.runs))
            open_[pid] = open_.get(pid, 0) + (rows[f.job.id][1]["lane"] != "ended")
        named = {}
        for folder, e in self.catalog().items():
            root = viewdata.shown_project(folder)
            pid = viewdata.project_key(root)
            roots.setdefault(pid, root)
            last[pid] = max(last.get(pid, 0), when(e.get("last_active")) or 0)
            if root == folder or pid not in named:
                named[pid] = str(e.get("name") or "")
        here = self.shared.here and viewdata.project_key(self.shared.here)
        self.guessed = {pid for pid, (root, marked) in self.shared.found.items() if not marked and pid not in (here, *roots) and not projects.is_one(root)}
        known = {*roots}
        for root in (*([self.shared.here] if here else []), *(root for root, _ in self.shared.found.values())):
            if root.is_dir():
                roots.setdefault(viewdata.project_key(root), root)
        names = {pid: line(named.get(pid) or root.name, 80) or str(root) for pid, root in roots.items()}
        self.listed = {pid: names[pid] for pid in known}
        for longer in (lambda root: line(f"{root.parent.name}/{root.name}", 80), str):       # two with one name cannot be told apart by it
            often = Counter(x.casefold() for x in names.values())
            names = {pid: longer(roots[pid]) if often[x.casefold()] > 1 else x for pid, x in names.items()}
        return sorted((kept({"id": pid, "name": names[pid], "folder": str(root),
                             "last_at": last.get(pid) or None, "git": (root / ".git").exists(), "open": open_.get(pid, 0), "here": pid == here or None})
                       for pid, root in roots.items()), key=lambda x: (-x.get("last_at", 0), x["name"].casefold()))

    def _same_for_all(self, rows: list[dict]) -> list[dict]:
        """The projects as every ccx on this computer lists them, for the digest: where this page was opened and what was named in
        it are its own, and two open pages would find each other's changed for ever."""
        return sorted(({**{k: v for k, v in x.items() if k != "here"}, "name": self.listed[x["id"]]} for x in rows if x["id"] in self.listed), key=lambda x: x["id"])

    def look_for(self, text: str, rows: dict) -> bool:
        """Does the text name a folder that is no known project yet? From now on it is one of the projects."""
        cfg = self.cfg()
        roots = projects.configured_roots(cfg) or [str(r) for r in projects.load(self.p).get("roots") or []]
        new = self._try("projects", lambda: projects.named_new(text, roots, [Path(x["folder"]) for x in rows.values()], projects.excluded(cfg)), [])
        self.shared.found.update({viewdata.project_key(root): (root, marked) for root, marked in new})
        return bool(new)

    def used_up(self, agent: str) -> bool:
        """Whether it has no quota left, as the rows of `_agents` were last read."""
        rows = next(iter((self.shared.agents or {}).get("rows", {}).values()), [])
        return any(r["agent"] == agent and r.get("used_up") for r in rows)

    def _agents(self, good, lang) -> list[dict]:
        cfg = self.cfg()
        known, now, ended = self.shared.agents, time.monotonic(), len(self.booked)
        # a job that just ended may have found an AI signed out or out of quota
        if lang not in known["rows"] or known["ended"] != ended or now - known["at"] >= 30:
            def look(lang):                                # no model is asked
                said = {**cfg, "ui": {**(cfg.get("ui") or {}), "lang": lang}} if lang else cfg
                return available.survey(self.p, said, ask=False, refresh=False, probe=False)["agents"]
            first = look(lang)
            known = self.shared.agents = {"at": now, "ended": ended, "rows": {**{x: look(x) for x in known["rows"] if x != lang}, lang: first}}
        rows = known["rows"][lang]
        best = [r["agent"] for group in available.by_preference([r for r in rows if r["agent"] in agents.NAMES], cfg) for r in group]
        rows = sorted(rows, key=lambda r: (not r["installed"]["ok"], best.index(r["agent"]) if r["agent"] in best else len(best)))
        doing, moves = {}, {}
        for f in sorted(good.values(), key=lambda f: when(f.job.runs[0].get("ts")) or 0):
            if f.running:
                for who, part in ((f.reviewer(), "reviews"),) if f.job.reviewer else ((f.by(), "does"),):
                    if who:
                        doing.setdefault(who["agent"], []).append({"job": f.job.id, "title": f.title(), "part": part})
            for move in f.moves():
                moves[move["from"]["agent"]] = {"job": f.job.id, **move}
        now = time.time()
        out = []
        for r in rows:
            quota = [kept({"minutes": MINUTES.get(q["window"]), "models": q.get("group"),
                           "left_pct": available.percent_left(q["used"]) if q["used"] is not None and (q["resets_at"] or now) >= now else None,
                           "resets_at": when(q["resets_at"]),
                           "old": bool(q.get("old")) and not (q["used"] is not None and q["used"] >= 1 and (q["resets_at"] or 0) > now)})
                     for q in r["quota"]]              # `old`: used up holds until it resets, however long ago that was read
            fix = r.get("set_model") and r["usable"] == "no" and not r.get("used_up") and say("api_fix_model", self.p, lang=lang, file=r["set_model"]["file"])
            back = [q["resets_at"] for q in quota if q.get("left_pct") == 0 and q.get("resets_at")]
            out.append(kept({
                "agent": r["agent"], "installed": r["installed"]["ok"], "version": r["installed"]["version"], "signed_in": signed_in(r["login"]),
                "usable": r["usable"], "last": bool(r.get("tight")), "why": clean(r["why"]), "fix": fix or None,
                "back_at": max(back) if back and r["usable"] == "no" else None, "left_pct": available.left(r), "quota": quota, "models": [str(m) for m in r["models"]["list"]],
                "doing": doing.get(r["agent"], []), "handed_to": moves.get(r["agent"]) if r["usable"] == "no" else None}))
        return out

    def _spend(self, good) -> dict:
        """Since midnight on this computer: what is booked, and what running jobs have used so far."""
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        usd, unpriced = None, 0
        for r in self.booked:
            if not r.get("type") and not when(r.get("ts")):        # it may be of today
                self.unread.add("spend")
                unpriced += 1
            if r.get("type") or ledger.day_of(r) < day.timestamp():
                continue
            by, n = r.get("ae_by_agent"), r.get("ae_unknown") or 0
            if not isinstance(by, dict) or type(n) is not int or n < 0:         # a damaged line: something was spent
                self.unread.add("spend")
                by, n = {}, 1
            for x in by.values():
                if ledger.is_finite_num(x) and x >= 0:
                    usd = (usd or 0) + x
                else:
                    self.unread.add("spend")
                    unpriced += 1
            unpriced += n
        for f in good.values():
            for rec in f.job.runs:
                if rec.get("state") == "running" and (when(rec.get("ts")) or day.timestamp()) >= day.timestamp():
                    for a in ledger.attempts_of(rec):
                        x = a.get("ae_usd")
                        number = ledger.is_finite_num(x) and x >= 0
                        if number:
                            usd = (usd or 0) + x
                        if cost_unknown(a) or x is not None and not number:
                            unpriced += 1
                    unpriced += 1                          # the step it is at
        if usd is not None and not math.isfinite(usd):
            self.unread.add("spend")
            usd, unpriced = None, unpriced + 1
        return {"day": day.strftime("%Y-%m-%d"), "spent": kept({"usd": round(usd or 0, 4) if usd is not None or not unpriced else None,
                                                                "unpriced": unpriced or None})}

    def _needs(self, good, lang) -> list[dict]:
        """What waits for the person, oldest first. Its id is made from what it is about, so it stays the same."""
        out = []

        self.about = {}
        self._piece_owners.clear()

        def need(kind, about, key, to=None, now=True, **more):         # now: an answer would be taken as things stand
            asks = [key if more.get("said") else "", *(o["key"] for o in more.get("options", []))]        # other words: another need
            nid = "n-" + hashlib.sha256(json.dumps([kind, about, asks]).encode()).hexdigest()[:10]
            self.about[nid] = to
            out.append(kept({"id": nid, "kind": kind,
                             "ask": key if more.pop("said", False) else say("api_need_" + key, self.p, lang=lang, **more.pop("words", {})),
                             "options": [], "in_words": True if to and now and not more.get("options") else None, **more}))
            return nid
        for r in (self.shared.agents or {}).get("rows", {}).get(lang, []):
            at = when(r["login"]["at"]) if r["login"]["source"] == "last_run" else None
            if "log_in" in r and (r["login"]["state"] == "no" or recent({"ts": at}, NEED_DAYS)):
                need("sign_in", r["agent"], "sign_in", words={"who": r["agent"]}, since=at, yourself=clean(r["log_in"]))
        for f in good.values():
            rec, rid = f.rec, f.rec["run_id"]
            if f.running or f.settled or f.undone or not recent(rec, NEED_DAYS) and (f.no_folder or not f.asks()):
                continue
            of = {"project": f.job.project, "job": f.job.id, "since": f.ended_at() or when(rec.get("ts"))}
            cap = rec.get("max_usd") or rec.get("kind") in ("over_budget", "max_usd")
            day = isinstance(cap, dict) and cap.get("day")
            if f.state == "needs_the_person":
                need("look", rid, "look", **of, why=f.told(rec.get("error")), yourself=f.told(waits_for_the_person(rec) or rec.get("error")))
            elif f.held_question:
                # Visible, with no answer target until the list releases the copy.
                need("question", rid, f.held_question, said=True, **of, yourself=self._to_type(f, lang, "answer"))
            elif f.queue_root and f.asks():
                continue                                   # its list has that question, or the answer
            elif asked := f.asks():
                goes_on = ("go_on" in f.can() and not f.no_folder and not raised_cap(rec)              # a higher cap is typed
                           and not any(holds.held(x, "git") for x in f.folders))
                need("question", rid, " ".join(asked), said=True, to=("job", f.job.id), now=goes_on, **of, yourself=self._to_type(f, lang, "answer"))
            elif cap:
                need("cap", rid, "day" if day else "cap", **of, yourself=self._to_type(f, lang, "cap"))
            elif rec.get("kind") == "quota":
                need("out_of_quota", rid, "quota", **of, yourself=self._to_type(f, lang, "go_on"))
        of_run = {rid: f.job.id for f in good.values() for rid in f.job.ids}
        owners = None
        labels = self._queue_labels()
        for root, q in self.queues.items():
            if not self._queue_read[root]:                # a cached question may have been answered already
                continue
            asking, stopped = [], []
            for it in q["items"].values():
                if held := queue.open_question(it):
                    asking.append((it, held))
                elif amount := self._piece_cap(it):
                    stopped.append((it, amount))
            if not asking and not stopped:
                continue
            if owners is None:
                owners = self._piece_projects()
            owner = viewdata.shown_project(root)
            pid = viewdata.project_key(owner)
            if owners.get(pid) != owner or not self._try("needs", owner.is_dir, False):
                self.unread.add("needs")
                continue
            if stopped and "projects" in self.unread:       # do not suggest raising a cap from an incomplete catalog
                self.unread.add("needs")
                stopped.clear()
            # If only a linked worktree is inaccessible, keep the reminder under its known project without a command.
            reachable = root == owner or self._try("needs", root.is_dir, False)
            where = self._queue_folder(root) if reachable else ""
            if asking and not reachable:
                self.unread.add("needs")
                asking.clear()
            for it, held in asking:
                title = line(it.get("title"), 200)
                # A card that accepts an answer hides the command, so the folder belongs in its visible text.
                if root in labels and title != labels[root]:
                    title = f"{labels[root]} · {title}" if title else labels[root]
                nid = need("question", [str(root), held["id"], bool(where)], clean(held.get("question")) or describe(held),
                           said=True, to=("queue", root, held["id"], it["id"]), project=pid,
                           options=[{"key": o, "say": clean(o)} for o in shown(held)["options"]],
                           job=of_run.get(it.get("run")), since=when(it.get("updated")), why=title,
                           yourself=say("api_do_answer", self.p, lang=lang, cmd=f'ccx q{where} decide {held["id"]} --answer "..."') if where else None)
                self._piece_owners[nid] = owner
            for it, amount in stopped:
                # Refresh the hint if the command would select a different queue, even without a new event.
                hint = self._piece_retry(it["id"], amount, where, lang)
                if not where and root in labels:
                    # In a manual hint the command cannot identify the folder. Keep names out of inline code.
                    hint = labels[root].replace("`", "ˋ") + " · " + hint
                nid = need("cap", [str(root), it["id"], amount, bool(where)], "piece_cap", project=pid,
                           since=when(it.get("updated")) or when(it.get("added")), why=line(it.get("title"), 200),
                           yourself=hint)
                self._piece_owners[nid] = owner
        # what is no run and no piece: `ccx now` and the workbench list the same
        asks, lost = waiting.asks(self.p, scratch=viewdata.scratch_roots(self.p))
        for x in asks:
            if not x["test"]:
                job = of_run.get(x["id"]) if x["kind"] == "held" else None
                need("only_you" if x["need"] == "held_first" else KINDS[x["kind"]], f"{x['kind']} {x['id']} {x['of']}", x["need"] if x["need"] == "held_main" else x["kind"], words={"what": line(x["title"], 200, commits=True), "who": x["who"] or "AI"},
                     project=viewdata.project_key(viewdata.shown_project(x["root"])) if x["root"] else None, since=when(x["at"]), why=clean(x["why"]) if x["kind"] == "issue" else told(x["why"] + (f"; speaks against it: {x['against']}" if x.get("against") else ""), self.p, lang),       # its title: somebody wrote that
                     job=job if job and not good[job].running else None, yourself=self._to_do(x, lang))
        if lost:
            self.unread.add("needs")
        return sorted(out, key=lambda n: n.get("since", 0))

    def _piece_projects(self) -> dict[str, Path | None]:
        """One project per display id, including projects without a queue. Linked worktrees count as one project."""
        owners = {}
        for folder in (*self._queue_read, self.shared.here, *(path for path, _ in self.shared.found.values())):
            if folder:
                owner = viewdata.shown_project(folder)
                pid = viewdata.project_key(owner)
                if owners.setdefault(pid, owner) != owner:
                    owners[pid] = None
        return owners

    def _queue_labels(self) -> dict[Path, str]:
        """Distinguish worktrees even when two folder names look alike after shortening or redaction."""
        linked = {root: main for root in self.queues if (main := viewdata.shown_project(root)) != root}
        names = {root: line(root.name, 80) for root in {*linked, *linked.values()} if root in self.queues}
        for longer in (lambda r, name: f"{line(r.parent.name, 80)}/{name}",
                       lambda r, name: f"{name} ({hashlib.sha256(str(r).encode('utf-8', 'surrogatepass')).hexdigest()[:8]})"):
            often = Counter(name.casefold() for name in names.values())
            names = {r: longer(r, name) if often[name.casefold()] > 1 else name for r, name in names.items()}
        return names

    @staticmethod
    def _piece_cap(it: dict) -> float | None:
        """A cap can block a start with no current run, even when an earlier attempt cost money."""
        if not queue.is_stopped(it) or it.get("run") or it.get("live"):
            return None
        hit = it.get("cap_hit")
        if not isinstance(hit, dict) or hit.get("day") or not queue.PIECE.fullmatch(it["id"]):
            return None
        n = hit.get("usd")                         # q run takes no token cap; zero would remove the cap
        return n if ledger.is_finite_num(n) and n > 0 else None

    def _queue_folder(self, root: Path) -> str:
        if root not in self._where:
            self._where[root] = self._piece_folder(root) if self._queue_read[root] else ""
        return self._where[root]

    def can_accept(self, root: Path, row: dict, f: Facts) -> bool:
        """Recheck the actual queue just before using or printing an accept command. A previous round can
        stand for the same copy, but the run id must not name a different piece in that queue."""
        rid = f.work["run_id"]
        try:
            owners = self._piece_projects()
            owner = viewdata.shown_project(root)
            if (root not in f.job.queue_folders[row["run"]] or viewdata.shown_project(f.job.homes[rid]) != f.job.root
                    or owners.get(f.job.project) != f.job.root or owners.get(viewdata.project_key(owner)) != owner
                    or Path(f.work["cwd"]) != Path(row["worktree"])):
                return False
            return self.copy_queue_unchanged(f, accepting=root) and self._selects_queue(root)
        except DAMAGED:
            return False

    def copy_queue_unchanged(self, f: Facts, *, accepting: Path | None = None) -> bool:
        """Recheck every queue that could own this copy, including one that was empty at the last look."""
        ids = f.job.ids
        older = {r["run_id"] for r in f.job.runs if r["run_id"] in f.job.pieces and not r.get("asked_in")}

        def claims(q):
            return {i: it for i, it in q.get("items", {}).items() if not ids.isdisjoint(_piece_runs(it, attempts=older))}

        try:
            checkout = project_root(f.work["cwd"])
            roots, tops = set(), {}
            # A previously empty listed subproject may have adopted the copy during the check. Only
            # compare queues that already belonged to this read, never search for other folders.
            checked, named, missing = {}, {}, set()
            runs = [r for r in f.job.runs if Path(r["cwd"]) == Path(f.work["cwd"])]
            if older or any(r["run_id"] not in f.job.pieces for r in runs):
                for root in self._queue_read:
                    if checkout not in root.parents:
                        continue
                    q = checked[root] = self._read_queue(root) if root.resolve() == root else None
                    if q is None:
                        missing.add(root)
                    else:
                        for it in q["items"].values():
                            for rid in ids & _piece_runs(it, attempts=older):
                                named.setdefault(rid, set()).add(root)
            for rec in runs:
                rid = rec["run_id"]
                if ledger.load_run(self.p, rid) != rec:
                    return False
                piece = f.job.pieces.get(rid)
                home = queueruns.piece_home(checkout, rec, tops, piece=piece)
                possible = missing.union(named.get(rid, ()), f.job.queue_folders[rid])
                folders = queueruns.queue_folders(home, rec, tops, possible, piece=piece)
                if not folders or folders != f.job.queue_folders[rid]:
                    return False
                roots.update(folders)
            for root in roots:
                q = checked[root] if root in checked else self._read_queue(root)
                if q is None or claims(q) != claims(self.queues.get(root, {})):
                    return False
                if root == accepting and queue.norm_id(f.work["run_id"], q["items"]) in q["items"]:
                    return False
            return accepting is None or accepting in roots
        except (*DAMAGED, RuntimeError):
            return False

    @staticmethod
    def typed_folder(root: Path) -> str:
        """Only for displaying a command. A literal argv element need not be safe to type in a shell."""
        where = in_folder(root)
        # The chat page collapses repeated spaces in inline code, even between quotes.
        if where == " --cwd FOLDER" or "  " in where or clean(root) != str(root):
            return ""
        return where

    @staticmethod
    def _selects_queue(root: Path) -> bool:
        try:
            # Same choice as queuerules.root_of, but keep a failed Git lookup distinct from a non-repository.
            dirs = project.git_dirs(root)
            if dirs.error or (root / ".git").exists() and (not dirs.top or dirs.top.resolve(strict=True) != root):
                return False
            selected = project.find_root(root, git=dirs) or root
            return selected.resolve(strict=True) == root
        except (OSError, ValueError, RuntimeError):
            return False

    def _piece_folder(self, root: Path) -> str:
        where = self.typed_folder(root)
        return where if where and self._selects_queue(root) else ""

    def _piece_retry(self, piece: str, n: float, where: str, lang) -> str:
        cap = say("api_piece_cap_amount", self.p, lang=lang, n=n)
        if not where:
            return say("api_do_piece_manually", self.p, lang=lang, piece=piece, cap=cap)
        cmd = f"ccx q{where} run --retry {piece} --max-usd {n}"
        return say("api_do_piece_cap", self.p, lang=lang, cap=cap, cmd=cmd)

    def _to_type(self, f: Facts, lang, what: str) -> str:
        """What the person types to go on with a job that stopped, as the "needs you" list of `ccx ui` has it, and what to fill in."""
        if f.no_folder:
            return say("api_no_folder", self.p, lang=lang)
        if f.queue_root and not f.listed:
            return say("api_list_no_command", self.p, lang=lang)
        rec, cmd, n = f.rec, f"ccx resume {f.rec['run_id']}", "N"
        if what == "answer":
            return say("api_do_answer_file", self.p, lang=lang, cmd=answer_line(rec))
        if what == "go_on":
            return say("api_do_go_on", self.p, lang=lang, cmd=f.listed or cmd)
        cap = rec["max_usd"] if isinstance(rec.get("max_usd"), dict) else {}
        flag = "--budget" if rec.get("kind") == "over_budget" else livecap.flag(cap)
        there = ""
        if cap and flag != "--max-tokens" and (piece := capped_piece(rec)):            # `ccx q run` takes no cap in tokens
            cmd, there = piece, "" if " --cwd " in piece else say("api_do_there", self.p, lang=lang)
        if day := cap.get("day"):
            name = isinstance(day, dict) and day.get("setting")
            if isinstance(day, dict) and day.get("unreadable"):
                return clean(say("api_do_day_unreadable", self.p, lang=lang, cmd=cmd) + there)
            return clean(say("api_do_day", self.p, lang=lang, cmd=cmd, setting=name or "daily_usd") + there)
        with contextlib.suppress(TypeError, ValueError, AttributeError, OverflowError):              # a damaged record
            more = jobcost.raised(rec)
            n = more[more.index(flag) + 1]
        return clean(say("api_do_" + flag[2:].replace("-", "_"), self.p, lang=lang, cmd=f"{cmd} {flag} {n}", n=n) + there)

    def _to_do(self, x: dict, lang) -> str:
        """All that the person does about a row of `waiting.asks`, in the words of the page, with the line to type."""
        words = {"w": x["who"] or "AI", "look": x["look_at"] or "", "do": x["do"], "path": x["path"] or ""}
        after = "ask_leave" if x["kind"] == "big" else "ask_again" if x["kind"] == "job" and x["need"] not in ("job_other", "job_again") else None
        return clean(" ".join(filter(None, (say("ask_" + x["need"], self.p, lang=lang, **words), x["cmd"] and f"`{x['cmd']}`",
                                            x["url"] or x["kind"] == "issue" and x["id"],
                                            after and say(after, self.p, lang=lang, **words)))), commits=True)

    # ---- for one caller ----

    @staticmethod
    def own(caller: Caller, f: Facts) -> bool:
        """Did this AI ask for what is or was last at work there? A round that ccx began by itself belongs to the one before."""
        last = next((r for r in reversed(f.job.runs) if not r.get("review_round")), f.job.runs[0])
        return caller.name in (last.get("asked_by"), last.get("caller"))

    def _row(self, caller: Caller, f: Facts | None, row: dict) -> dict:
        can = [x for x in row["can"] if ("undo" if x == "bring_back" else x) in self.does]
        if caller.kind == "ai":                            # its own jobs only, and nothing that is the person's
            can = [x for x in can if x == "accept" or x == "stop" and f and self.own(caller, f)]
        return {**row, "can": can}

    def _shown(self, caller: Caller, everything: dict, scope: str | None) -> list[dict]:
        rows = [self._row(caller, everything["facts"].get(jid), row) for jid, (pid, row) in everything["rows"].items()
                if scope is None or pid == scope]
        return sorted(rows, key=lambda r: (LANES.index(r["lane"]), -r.get("started_at", 0), r["id"]))

    def _known(self, everything: dict, scope: str | None, lang: str | None) -> None:
        if scope and scope not in {x["id"] for x in everything["projects"]}:
            raise Refused("not_found", say("api_no_project", self.p, lang=lang))

    def look(self, a: dict, caller: Caller) -> dict:
        only, lang = a.get("only", PARTS), a.get("lang")
        limit = a.get("limit", LIMIT)
        if not 1 <= limit <= MOST or limit != int(limit):
            raise Refused("bad_request", f"limit: 1 to {MOST}")
        scope = caller.scope(a.get("project"), lang)
        everything = self._now(lang)
        if a.get("project"):
            self._known(everything, scope, lang)
        lost = scope and any(pid is None for pid, _ in everything["rows"].values())        # a record nobody can tell the project of
        bad = [x for x in PARTS if x in only and (x in everything["unread"] or x == "jobs" and lost)]
        out: dict = {"upto": everything["upto"], **({"unread": bad} if bad else {})}
        if "projects" in only:
            out["projects"] = [x for x in everything["projects"]
                               if caller.kind != "ai" or x["id"] == scope]
        if "agents" in only:
            out["agents"] = [self._agent(x, caller, everything) for x in everything["agents"]]
        if "spend" in only:
            out["spend"] = everything["spend"]
        if "needs" in only:
            out["needs"] = [n for n in everything["needs"] if scope is None or n.get("project") == scope]
            if caller.kind == "ai":                       # the caller's project itself may be absent from the catalog
                safe = [n for n in out["needs"] if self._piece_owners.get(n["id"], caller.root) == caller.root]
                if len(safe) != len(out["needs"]):
                    out["needs"] = safe
                    if "needs" not in bad:
                        out.setdefault("unread", []).append("needs")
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

    def changes(self, a: dict, caller: Caller) -> dict:
        wait = a.get("wait", 0)
        if not 0 <= wait <= 50:
            raise Refused("bad_request", "wait: 0 to 50")
        scope, looked, since = caller.scope(a.get("project"), a.get("lang")), time.monotonic(), a["since"]
        until, everything = looked + wait, None

        def rest() -> bool:
            time.sleep(max(0, min(POLL, until - time.monotonic())))
            return until > time.monotonic()
        while True:
            with self.shared.turn:                         # somebody else who waits may have looked just now
                quiet = everything and self.shared.looked > looked and self._stands_at(since)
                if not quiet:
                    everything = self._now(a.get("lang"), since=since)
                looked = max(looked, self.shared.looked)
            if quiet:
                if rest():
                    continue
                return {"jobs": [], "again": [], "more": False, "upto": since}
            if a.get("project"):
                self._known(everything, scope, a.get("lang"))
            news, rows = everything["news"], everything["rows"]
            if news is None:
                if everything["upto"] == since == "0.0" and rest():        # nothing can be kept, and the caller has it all
                    continue
                return {"jobs": [], "again": list(PARTS), "upto": everything["upto"], "more": False}
            # a record that broke says no more whose it is: whoever asks for one project reads the list again
            news = [(kind, k, n) for kind, k, n in news if kind == "part" or k not in rows or scope is None or rows[k][0] in (scope, None)]
            page, more = news[:NEWS], len(news) > NEWS
            since = f"{since.partition('.')[0]}.{page[-1][2]}" if more else everything["upto"]
            if page or not rest():
                jobs = [self._row(caller, everything["facts"].get(k), rows[k][1]) for kind, k, _ in page
                        if kind == "jobs" and k in rows and scope in (None, rows[k][0])]
                again = [part for part in PARTS if ("part", part) in {(kind, k) for kind, k, _ in page}]
                if any(kind == "jobs" and (k not in rows or scope not in (None, rows[k][0])) for kind, k, _ in page):       # one is gone: the list has to say so
                    again.append("jobs")
                return {"jobs": jobs, "again": again, "more": more, "upto": since}

    def _stands_at(self, since: str) -> bool:
        try:
            return self.seen.upto() == since
        except sqlite3.Error:
            return False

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
        return {"job": row, **f.detail()}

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
