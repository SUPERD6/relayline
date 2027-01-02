"""Jobs as the one interface tells them (docs/api.md): the runs that are one job, its row and its details, read from ccx's
records. Reads only.

A job is a run with everything that went on from it: fix rounds, another AI that took over, corrections. It keeps the id of
the first one. A new task in the same conversation is a job of its own; a message answered in it belongs to the job, but
never speaks for its result. Pieces of a queue that have not started have no record yet, so they are not jobs here."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import beside, check_reach, filemoves, handdown, keptgit, leadview, ledger, notin, outside, own_files, projects, recover, remotemain, viewdata
from .assessment import asks, check_status, files_before, missed, missed_by_script, open_issues, own_review, review_gap, review_of, review_status, scripts_of
from .fixrounds import NOTHING_RAN
from .folders import in_git
from .gitpaths import _group, worktree_repo
from .jsonfile import read_json
from .lang import current, say
from .mcp_jobs import Jobs, _moved
from .metering import cost_unknown
from .printed import one_line
from .rungs import split_spec
from .safely import as_dict, as_list
from .takeover_run import LEFT, hands
from .transcript import redact_agreed, redact_all
from .usage import _ts
from .wholejob import files_of, is_side, parent, said, whole_of
from .workspace import left_as_it_was, run_snapshot

UNFINISHED = ("partial", "blocked", "failed", "stopped", "interrupted")
NOT_BEGUN = ("needs_the_person", "not_started")
LANES = ("needs_you", "doing", "reviewing", "ended")
FILES = 200


def clean(value, commits: bool = False) -> str:
    """Whole text for an answer, keys blacked out. A file name that is not UTF-8 can still be sent. `commits`: for what the
    person agrees to or types themselves, where a commit's number has to stay."""
    text = str(value or "").encode("utf-8", "replace").decode("utf-8")
    return (redact_agreed if commits else redact_all)(text).strip()


def _line(text: str, size: int, commits: bool) -> str:
    return one_line(clean(text, commits), size)


_short_line = lru_cache(maxsize=20_000)(_line)


def line(value, size: int, commits: bool = False) -> str:
    """The page asks for the title of every job each time it looks: the answer for a short text is kept, since finding keys
    in it takes most of that."""
    text = str(value or "")
    return (_short_line if len(text) < 1000 else _line)(text, size, commits)


def told(what, p, lang: str | None) -> str:
    """What the rest of ccx says, an error or a line of text, for the person: in the words of the interface where it has a key for
    them (`lang.Keyed`), else as it stands, and called ccx's own words where the reader's language is another one."""
    if key := getattr(what, "key", None):
        return say("api_" + key, p, lang=lang, **{k: clean(v) for k, v in what.words.items()})
    text = clean(what)
    return say("api_own_words", p, lang=lang, text=text) if text and (lang or current(p)) == "zh" and _english(text) else text


def _english(text: str) -> bool:
    """No Chinese in it, or none but a name: some lines of ccx say it in both, the Chinese in brackets."""
    return not re.search("[\u4e00-\u9fff]", text) or bool(re.search(r"[A-Za-z]+(?: [A-Za-z]+){3}", text)) and not re.search("[(（][^()（）]*[\u4e00-\u9fff]", text)


def word(said: str) -> str:
    """A word of ccx's records as this interface spells it."""
    return said.replace(" ", "_").replace("-", "_")


def state_word(said: str) -> str:
    """A state of mcp_jobs.STATES. "not reviewed yet" and "not verified" are jobs that are done here: `review` and `proof` say the rest."""
    return "done" if said in ("not reviewed yet", "not verified") else word(said)


def review_word(rec: dict, status=review_status) -> str:
    """The review of this round in the words of this interface: one that comes later is not there yet, and companies that each
    reviewed what the other wrote all had a hand in it."""
    said = status(rec)
    return {"owed": "not_yet", "mutual": "not_independent"}.get(said) or word(said)


def kept(d: dict) -> dict:
    """Without what is not known: in this interface a missing field says so."""
    return {k: v for k, v in d.items() if v is not None and v != ""}


def when(value) -> int | None:
    """Seconds since 1970 of a time in a record: a number, or as text with its zone."""
    if isinstance(value, str):
        value = _ts(value)
    return round(value) if ledger.is_finite_num(value) and 0 < value < 1e12 else None


def worked_until(rec: dict) -> int | None:
    """When the last AI of this round, or its check, was done; no review counts."""
    times = [when(at + a[took]) for a in ledger.attempts_of(rec)
             for began, took in (("started_at", "seconds"), ("check_started_at", "check_seconds"))
             if (at := when(a.get(began))) and ledger.is_finite_num(a.get(took))]
    return max((t for t in times if t), default=None)


def worker(rung) -> dict | None:
    """{agent, model, effort} of a rung ccx recorded."""
    if not rung or not isinstance(rung, str):
        return None
    agent, model, effort = split_spec(rung)
    return kept({"agent": agent, "model": model if model not in ("None", "default") else None, "effort": effort}) if agent else None


def _reviewer_of(review: dict) -> dict | None:
    """A test pin refused before any call is a requested name, not a reviewer or a review step."""
    return None if review.get("reviewer_calls") == [] else worker(review.get("by"))


@dataclass
class Job:
    """The records of one job, oldest first; `last` speaks for its result."""
    id: str
    root: Path | None
    runs: list[dict] = field(default_factory=list)
    asides: list[dict] = field(default_factory=list)       # messages answered in its conversation
    reviewer: dict | None = None                           # the record of a review of it that is under way
    unreadable: bool = False
    awaiting_record: viewdata.BackgroundStart | None = None
    unknown_start: bool = False       # recent launch but no trustworthy project or run record

    @property
    def last(self) -> dict:
        return self.runs[-1]

    @property
    def ids(self) -> set[str]:
        return {r["run_id"] for r in (*self.runs, *self.asides)}

    @property
    def project(self) -> str | None:
        return viewdata.project_key(self.root) if self.root else None


def collect(rd, went_on: dict | None = None) -> dict[str, Job]:
    """Every job by its id. Tests, probes, reviews and dismissed runs are none. A record that is there and cannot be read
    is a job of which only that is known. went_on: {run: the run it goes on from} where `go_on` gave the job to another AI
    or mode, which starts a run whose record names none."""
    scratch, demo, places, homes = viewdata.scratch_roots(rd.p), viewdata.is_demo(rd.p), {}, {}
    seen, reviews, broken = {}, {}, []
    starts, now = {}, time.time()
    for f in ledger.record_files(rd.p):
        rid = f.parent.name
        try:
            st, start = viewdata.record_or_start(f.parent, now, float("-inf"), scratch)
            if st is None:
                if start:
                    starts[rid] = Job(rid, _group(start.root), unreadable=True, awaiting_record=start)
                continue
            rec = rd.json_file(f, stat=st)
            if rec is None:
                broken.append(rid)
                continue
            of = str(rec.get("label") or "")
            if of.startswith("review:") and rec.get("state") == "running":
                reviews[of[7:]] = rec
            if found := viewdata.visible_run(rd, rid, scratch, demo, places, rec):
                root = homes.get(found[0]) or homes.setdefault(found[0], _group(found[0]))
                seen[rid] = root, found[1]
        except viewdata.UnknownStart:
            starts[rid] = Job(rid, None, unreadable=True, unknown_start=True)
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            broken.append(rid)
    jobs: dict[str, Job] = {}
    depth: dict[str, int] = {}
    for rid, (root, rec) in sorted(seen.items(), key=lambda x: (when(x[1][1].get("ts")) or 0, x[0])):
        first, aside, path = rid, False, {rid}
        while True:
            r = seen[first][1]
            aside = aside or is_side(r)
            before = r.get("resumed_from") if is_side(r) else parent(r) or (went_on or {}).get(first)
            if not isinstance(before, str) or before in path or before not in seen:
                break
            path.add(before)
            first = before
        job = jobs.setdefault(first, Job(first, seen[first][0]))
        (job.asides if aside and first != rid else job.runs).append(rec)
        depth[rid] = len(path)
        if rid in reviews:
            job.reviewer = reviews[rid]
    for job in [j for j in jobs.values() if not j.runs]:      # what it began with has a later start than what followed: a clock set back
        job.runs = [job.asides.pop(0)]
    for job in jobs.values():                                 # begun in the same second: what goes on from a run comes after it
        job.runs.sort(key=lambda r: (when(r.get("ts")) or 0, depth[r["run_id"]]))
    jobs.update({rid: Job(rid, None, unreadable=True) for rid in broken})
    jobs.update(starts)
    return jobs


def last_of_each_chain(p, runs: list[dict]) -> list[dict]:
    """Of the rounds that could change files, those whose record of files no later one goes on with. An undo takes a whole
    chain (workspace.py), also through a round that only read; what somebody committed or edited in between begins another."""
    wrote = [r for r in runs if r.get("mode") == "write" and r.get("kind") not in NOTHING_RAN]
    if len(wrote) < 2:
        return wrote
    by = {r["run_id"]: r for r in runs}
    snaps = {i: s if isinstance(s := run_snapshot(p, r, stored=True), dict) else {} for i, r in by.items()}

    def begins(i: str) -> str:
        """The first run of its chain: named by its snapshot, or the one it goes on from when it has only that one's."""
        been = set()
        while i in by and i not in been:
            been.add(i)
            before = by[i].get("resumed_from")
            i = snaps[i].get("chain_from") or (before if snaps[i] and snaps[i] == snaps.get(before) else i)
        return i
    last = {}
    for r in wrote:
        root = begins(r["run_id"])
        last.pop(root, None)
        last[root] = r
    return list(last.values())


class Facts:
    """What the records say about one job, before anybody asks for it."""

    def __init__(self, rd, job: Job, verdicts: dict, landed: set, review_on: bool, lang: str | None, came: dict | None = None, tips: dict | None = None):
        self.rd, self.p, self.job, self.lang = rd, rd.p, job, lang
        self.listed: str | None = None                     # the command with which its list (`ccx q`) does this piece (again)
        self.came = came or {}                             # {call: [(when, page | line | ai)]} of what was asked for this job here
        wrote = [r for r in job.runs if r.get("mode") == "write" and r.get("kind") not in NOTHING_RAN]
        real = [r for r in job.runs if r.get("kind") not in NOTHING_RAN]
        self.real = real[-1] if real else None             # the last round whose AI was started: what comes next goes on from it
        self.work = (wrote or real or job.runs)[-1]        # the files are this round's, also when a later one only read
        self.parts = last_of_each_chain(self.p, [*job.asides, *job.runs])
        self.apart = bool(self.work.get("cwd") and worktree_repo(self.work["cwd"]))          # it worked in a copy of its own
        self.copy = filemoves.taken(self.p, self.work) if self.apart else {}
        self.merges = self._merges(landed, {} if tips is None else tips) if self.apart else []
        merged = {rid: out for rid, _, out in self.merges}
        if self.copy and not self.copy.get("in") and "to" not in self.copy and self.work["run_id"] in merged:
            self.copy = {}                                 # taken out here, and then git merged it: that is what counts
        self.came_in = []                                  # the rounds whose files are in the project, None when git merged one of them
        self.under, self.half_in = [], False               # the rounds before it that are there while this one is not
        its = job.runs[:job.runs.index(self.work) + 1]
        self.unread = filemoves.unread(self.p, its) if self.apart else None        # the note of a round, damaged or gone
        self.partly = filemoves.partly(self.p, its) if self.apart else []
        self.cut_off = "to" in self.copy                   # ccx was killed while its files were moved: `accept` or `undo` finishes that
        self.landed = self.work["run_id"] in landed or bool(self.copy.get("in")) or self.work["run_id"] in merged
        self.taken_from = merged.get(self.work["run_id"]) if not self.copy else None
        self.landed = self.landed and not self.taken_from
        out = self.taken_from or self.copy.get("moved") and not self.copy.get("in") and not self.cut_off and not self.copy.get("left")
        in_copy = self.apart and (self.cut_off or not self.landed and not out)
        rec = self.rec = whole_of(self.p, job.runs, in_copy)          # a question about the work does not speak for it
        self.beside = files_of(self.p, job.runs, in_copy)  # nor does one that stopped: what is said of the files is what this one came to
        self.of = self.beside or rec                       # whose check, review and verdict these are
        self.running = self._running()
        self.state = "blocked" if self.asks() and not self.running else state_word(Jobs._state(rec, self.running))
        self.work_state = state_word(Jobs._state(self.beside, False)) if self.beside else self.state
        self.check = self._check()
        self.review = self._review(review_on)
        self.verdict = next((v for v in (self.of.get("verdict"), verdicts.get(self.judged))
                             if isinstance(v, dict) and type(v.get("ok")) is bool and not v.get("soft")), None)
        self.can_undo, self.undo = viewdata.undo_state(rd, self.work)
        if self.apart:                                     # `ccx undo` would work in the copy; here the project folder counts
            out = self.copy.get("moved") and not self.copy["in"] and not self.cut_off
            self.came_in = filemoves.in_project(self.p, its, landed) if self.copy.get("in") else []
            self.under = [] if not self.copy or self.copy.get("in") else filemoves.in_project(self.p, its[:-1], landed) or []
            # it was cut off on its way in, over rounds that are there: they go out together, once all of it is in
            self.half_in = bool(self.copy.get("to") and (not self.copy.get("left") if self.copy.get("rounds") else self.under))
            self.can_undo = bool(self.came_in and filemoves.names_in(self.p, self.came_in)) or self.cut_off and not self.half_in
            self.undo = kept({"undone": self.copy["moved"], "undo_left": {"theirs": self.copy["left"]} if self.copy.get("left") else None,
                               "as_before": None if self.copy.get("left") or self.copy.get("joined") else True}) if out else {}
            if self.taken_from:
                self.undo = {"undone": self.taken_from["ts"]}
        if self.state == "done" and self.proof != "reviewed":
            self.state = "said_done"

    @property
    def judged(self) -> str:
        """The run a word on this job is about."""
        return self.of.get("work_run") or self.of["run_id"]

    @property
    def began(self) -> bool:
        return bool(self.beside) or self.state not in NOT_BEGUN

    @property
    def goes_on(self) -> bool:
        """Is there a round to go on from? The last one may have been refused before its AI began."""
        return self.began or bool(self.real)

    @property
    def settled(self) -> bool:
        """Did the person say what becomes of it? A question asked of work that was turned down has its own answer to wait for."""
        if self.beside and said(self.rec) is not None:
            return True
        said_at, asked_at = (_ts(t) if isinstance(t, str) else t for t in (as_dict(self.verdict).get("ts"), self.rec.get("ts")))
        return bool(self.verdict) and not (self.beside and ledger.is_finite_num(said_at) and ledger.is_finite_num(asked_at) and said_at < asked_at)

    def _merges(self, landed: set, tips: dict) -> list[tuple[str, str, dict | None]]:
        """[(run, the run whose merge that was, None | {commit, ts})] of the rounds that git merged into the project, the newest first; with
        the commit with which `ccx undo` on the command line took that merge out again, while that holds. `landed`: runs a queue
        says so of. `tips`: what one reading of all jobs asked git for, {(project, branch): commit}."""
        said, out, root = [], {}, worktree_repo(self.work["cwd"])
        for r in reversed(self.job.runs):
            rid = r["run_id"]
            if rid in landed or notin.merged(self.p.runs / rid):         # a note that cannot be read still says that it was merged
                said.append((rid, rid, notin.noted_merge(self.p.runs / rid, self.rd.json_file)))
        rid, since = self.work["run_id"], self.copy.get("moved") or (1 + ended if (ended := worked_until(self.work)) else None)
        timed = when((ledger.attempts_of(self.work) or [{}])[-1].get("started_at"))          # not one that was closed for a ccx that died
        if (rid not in [x[0] for x in said] and since and timed and self.work.get("state") != "running"
                and not (self.p.runs / rid / filemoves.UNDONE).exists()):
            # ccx merges all that is in the copy by then: a round that had ended a second before too. What a person merged is noted later
            said[:0] = [(rid, of, row) for _, of, row in said
                        if row.get("result") != "by_hand" and ledger.is_finite_num(row.get("ts")) and row["ts"] > since][:1]
        for of, noted in {of: x for _, of, row in said if (x := as_dict(row.get("taken_out"))).get("commit")}.items():       # by either name of one merge
            if root:
                from . import stillthere
                at = (root, noted.get("into"))
                tip = tips[at] = tips.get(at) or stillthere.tip_of(*at)
                known = self.rd.every(f"out {of} {noted['commit']}", 1e9, dict)
                if tip not in known:
                    known.clear()
                    known[tip] = stillthere.taken_out(self.p, root, [of], tip)
                if known[tip]:
                    out[noted.get("merge")] = {k: noted.get(k) for k in ("commit", "ts")}
        return [(rid, of, out.get(row.get("head") or 0)) for rid, of, row in said]

    @property
    def by_git(self) -> str | None:
        """The newest merge by git of what this job made that is in the project: the run it was made for."""
        return next((of for _, of, out in self.merges if not out), None)

    @property
    def revert(self) -> str | None:
        """The command that has it back, for what `ccx undo` took out of the project."""
        return f"git revert {self.taken_from['commit'][:12]}" if self.taken_from else None

    def say(self, key: str, **params) -> str:
        return say("api_" + key, self.p, lang=self.lang, **params)

    def told(self, what) -> str:
        return told(what, self.p, self.lang)

    def who(self, call: str, at) -> str:
        """Where the word for this came from: the last call that asked for it before it was on record."""
        return next((who for asked, who in reversed(self.came.get(call, [])) if asked - 2 <= (when(at) or 0) <= asked + 900), "unknown")

    def _running(self) -> bool:
        from .fixrounds import fix_round_due, fix_round_finishing
        rec = self.job.last
        return (rec.get("state") == "running" or fix_round_due(self.p, rec)
                or bool(rec.get("review_round")) and len(self.job.runs) > 1 and fix_round_finishing(self.p, rec))

    def goes_on_by_itself(self, run: str) -> bool:
        """Is what is at work now still that round, or a fix round ccx began by itself after it?"""
        ids = [r["run_id"] for r in self.job.runs]
        return run in ids and all(r.get("review_round") for r in self.job.runs[ids.index(run) + 1:])

    def asks(self) -> list[str]:
        """What the AI at work asks: it has stopped until somebody answers."""
        return [clean(q) for q in asks(self.rec)]

    def _check(self) -> str:
        rec = self.of
        if self.running or not self.began:
            return "not_yet" if rec.get("check_cmd") else "missing"
        return check_status(rec)

    @property
    def reached(self) -> str | None:
        """Did the check that passed run what was changed? None when nobody looked (`[check] sensitivity`), or it did not pass."""
        if missed(self.of) and not self.running and not missed_by_script(self.of):            # also of one piece among several done as one run
            return "no"
        looked = check_reach.of(as_dict(self.of.get("check"))) if as_dict(self.of.get("check")).get("reached") else None
        return None if looked is None or self.running else looked[0] if looked[0] in ("yes", "no") else "unknown"

    def _review(self, review_on: bool) -> str:
        rec, asked = self.of, self.of.get("review_mode")
        if self.running or not self.began:
            return "skipped" if rec.get("mode") == "read" else "missing" if asked == "off" or not review_on and asked != "on" else "not_yet"
        got = review_word(rec)
        if got != "missing":
            return got
        if rec.get("review"):                              # it was due, and nobody could do it
            return "not_run"
        # ccx writes nothing when its rules ask for no review. Only for a job that came to its end is that the reason
        quiet = self.work_state in ("done", "partial") and (rec.get("mode") == "read" or asked == "auto" and review_on)
        return "skipped" if quiet else "missing"

    # ---- how sure ----

    @property
    def proof(self) -> str:
        if self.running or not self.began:
            return "not_yet"
        if "unknown" in (self.check, self.review):
            return "unknown"
        if self.work_state in UNFINISHED and not open_issues(self.of):
            return "unfinished"
        if self.state in ("check_failed", "review_found_problems") or self.check == "failed" or self.review == "issues" or open_issues(self.of):
            return "failed"
        if missed(self.of) and not (self.verdict and self.verdict["ok"]):        # accepted: somebody looked
            return "not_tested"
        if self.review in ("not_yet", "not_run", "not_independent", "missing", "part"):
            return "not_reviewed"
        if self.beside and self.state not in ("done", "said_done") and said(self.rec) is None:      # the files are fine: what is not over is the question
            return "unfinished"
        return "reviewed" if self.review == "passed" else "own_word"

    def proof_why(self) -> str | None:
        if not self.listed:
            return self._proof_why()
        why = None if self.proof == "unfinished" else self._proof_why()        # None also: it never began
        return self.say("why_listed", why=why or self.say("why_open"), cmd=self.listed)

    def _proof_why(self) -> str | None:
        proof, by = self.proof, str(review_of(self.of).get("by") or "?").split(":")[0]
        if proof == "unfinished":
            return self.say("why_asks") if self.asks() and not (self.beside and self.work_state in UNFINISHED) else self.say("why_unfinished", what=self.say("state_" + (self.work_state if self.work_state in UNFINISHED else self.state)))
        if proof == "failed":
            return self.say("why_check_failed") if self.check == "failed" or self.state == "check_failed" else self.say(
                "why_review_open" if open_issues(self.of) else "why_review_issues", who=by)
        if proof == "not_reviewed":
            left = files_before(self.of) or {}
            names = [clean(x) for x in left.get("files") or []]
            return self.say("why_review_" + self.review.replace("-", "_"), who=by, files=line(", ".join(names[:5]), 300) + (
                " …" if len(names) > 5 or left.get("more") else "") or "?")
        if proof == "not_tested" and missed_by_script(self.of):
            return self.say("why_script_changed", files=line(", ".join(scripts_of(self.of)[:5]), 300) or "?")
        if proof == "not_tested":
            return self.say("why_not_tested_" + ("reviewed" if self.review == "passed" else "unseen" if self.unseen else "alone"), who=by)
        if proof == "reviewed":
            return self.say("why_reviewed", who=by)
        if proof == "own_word" and self.of.get("mode") == "read":
            return self.say("why_read")
        if proof == "own_word":
            return self.say("why_check_" + ("reached" if self.check == "passed" and self.reached == "yes" else self.check))
        return self.say("why_unknown") if proof == "unknown" else None

    # ---- the row ----

    @property
    def taken(self) -> str | None:
        if not self.verdict:
            return None
        if not self.verdict["ok"]:
            return "no"
        return "unreviewed" if self.unseen else "yes"

    @property
    def unseen(self) -> bool:
        """Are there changes that nobody reviewed, as far as they should have been?"""
        return self.proof == "not_reviewed" or self.review not in ("passed", "skipped") and (
            self.proof == "not_tested" or self.proof == "unfinished" and self.of.get("mode") == "write")

    @property
    def taken_out(self) -> bool:
        """An undo of its last round went through as a whole."""
        return "undone" in self.undo and "undo_left" not in self.undo

    @property
    def can_back(self) -> bool:
        return self.taken_out and not self.unread if self.copy else "undone" in self.undo and bool(filemoves.can_bring_back(self.p, self.work["run_id"]))

    @property
    def stays(self) -> bool:
        """Do changes of earlier rounds, of another AI for one, stay in the folder when the last round is undone?"""
        return bool(self.by_git or self.under) if self.apart else any(
            r.get("diffstat") != "no changes" and not (self.p.runs / r["run_id"] / filemoves.UNDONE).exists() for r in self.parts[:-1])

    @property
    def undone(self) -> bool:
        return self.taken_out and not self.stays and not self.unread

    @property
    def as_before(self) -> bool:
        """Was every file compared, in each part of the job that was undone on its own?"""
        return self.undo.get("as_before") is True and (self.apart or all(
            as_dict(read_json(self.p.runs / r["run_id"] / filemoves.UNDONE)[0]).get("as_before") is True for r in self.parts[:-1]))

    @property
    def waits(self) -> bool:
        """Is there work in its copy that is not in the project folder?"""
        return self.apart and self.work.get("mode") == "write" and not self.landed and not self.taken_out

    def in_folder(self) -> str | None:
        if self.work.get("mode") != "write" or not self.began:
            return None
        if self.cut_off or self.unread or self.partly or self.undo.get("undo_unreadable"):
            return "unknown"
        if self.taken_out:
            return "yes" if self.stays else "no"
        return "yes" if self.landed or not self.apart else "no"

    def files(self) -> int | None:
        """How many files it changed, by git's own count when it ended; None too when several rounds counted for themselves."""
        if self.work.get("mode") == "read":
            return 0 if not self.running else None
        said = [s for r in self.parts if (s := str(r.get("diffstat") or "")) != "no changes"]
        if not said:
            return 0
        counts = re.findall(r"(\d+) (?:new untracked |changed )?files?\b", said[0])          # workspace.diffstat's words
        return sum(map(int, counts)) if counts and len(said) == 1 else None

    def rev(self) -> str:
        rec = self.rec
        what = [rec["run_id"], self.state, rec.get("diffstat"), self.check, self.review, self.taken, self.undo, self.landed, self.copy.get("to"),
                self.undone, self.in_folder(), self.by_git]
        return "r" + hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:12]

    def by(self) -> dict | None:
        rec, tried = self.rec, ledger.attempts_of(self.rec)
        now = as_dict(rec.get("current")) if self.running else {}
        return worker(now.get("rung") or (tried[-1].get("rung") if tried else None) or rec.get("actual_first_rung") or rec.get("first_rung"))

    def reviewer(self) -> dict | None:
        if live := self.job.reviewer:
            return worker(as_dict(live.get("current")).get("rung") or live.get("first_rung"))
        return _reviewer_of(review_of(self.of)) or (worker(self.of.get("reviewer")) if self.review == "not_yet" else None)

    def moves(self) -> list[dict]:
        """Every change to another AI, oldest first."""
        def who(tried, name, last):
            of = [a for a in tried if a.get("agent") == name]
            return of and worker(of[-1 if last else 0].get("rung")) or {"agent": str(name)}
        out = {}
        for rec in self.job.runs:
            tried, had, last = ledger.attempts_of(rec), hands(rec), _moved(rec)
            ends = {str(x["agent"]): x["end"] for x in had}
            steps = [(a["agent"], b["agent"]) for a, b in zip(had, had[1:], strict=False) if a["end"] in LEFT]
            if last and last["to"] not in [new for _, new in steps]:              # the new one is at its first step
                steps.append((last.get("from") or "?", last["to"]))
            for old, new in steps:
                at = when(next((a for a in tried if a.get("agent") == new), {}).get("started_at"))
                key, end = (str(old), str(new)), ends.get(str(old))
                if at or key not in out:                                          # a fix round names those before it once more
                    out.pop(key, None)
                    out[key] = kept({"from": who(tried, old, True), "to": who(tried, new, False), "at": at,
                                     "named": True if rec.get("model_named") or rec.get("pinned") else None,
                                     "why": self.say("left_" + end) if end in LEFT else self.told(line(last.get("why"), 200))})
        return list(out.values())

    def moved(self) -> dict | None:
        return next(reversed(self.moves()), None)

    def spent(self) -> dict:
        usd, unknown, priced = 0.0, 0, False
        for rec in (*self.job.runs, *self.job.asides):
            for a in ledger.attempts_of(rec):
                number = ledger.is_finite_num(a.get("ae_usd"))
                if number:                                 # of one cut off, too: that much it surely cost
                    usd, priced = usd + a["ae_usd"], True
                if cost_unknown(a) or a.get("ae_usd") is not None and not number:         # no number: it cost something
                    unknown += 1
            for review in map(as_dict, (rec.get("review"), rec.get("review_dropped"))):
                if ledger.is_finite_num(review.get("usd")):
                    usd, priced = usd + review["usd"], True
                unknown += review.get("usd_unknown") if type(review.get("usd_unknown")) is int else 0
            if rec.get("state") == "running" and as_dict(rec.get("current")).get("n", -1) == len(ledger.attempts_of(rec)):
                unknown += 1                               # the step it is at: its cost comes with its end
        return {**({"usd": round(usd, 4)} if priced else {}), **({"unpriced": unknown} if unknown else {})}

    def doing(self) -> str:
        return viewdata.doing(self.rd, self.p.runs / self.rec["run_id"], self.rec)

    def step(self) -> str | None:
        if not self.running:
            return None
        rec, now = self.rec, as_dict(self.rec.get("current"))
        if live := self.job.reviewer:
            return self.say("step_review", who=(worker(live.get("first_rung")) or {}).get("agent") or live.get("to"))
        tried, who = ledger.attempts_of(rec), now.get("agent")
        if not who or now.get("n", len(tried)) < len(tried):
            return self.say("step_between")
        moved = _moved(rec)
        said = (self.say("step_fix", who=who) if rec.get("review_round") else
                self.say("step_after", who=who, old=moved.get("from")) if moved.get("to") == who else self.say("step_doing", who=who))
        seen = self.doing()
        return said + (self.say("step_seen", what=seen) if seen else "")

    def ended_at(self) -> int | None:
        return None if self.running or not self.began else self._round_ended(self.rec) or self._round_ended(self.of)

    def _round_ended(self, rec: dict) -> int | None:
        known = [when(as_dict(rec.get("review")).get("ended_at")), worked_until(rec)]
        # the last AI has no start in the record when it was closed for a ccx that died: those before it do not tell the end
        if not any(known) or not when((ledger.attempts_of(rec) or [{}])[-1].get("started_at")):
            marks = []                                     # who wrote its end claimed that first; a ccx that died was found later, its beat had stopped
            for name in ("final.lock", *(() if rec.get("kind") == "user_stopped" else ("beat",))):          # a stop ended it, whenever it last beat
                with contextlib.suppress(OSError):
                    marks.append(when((self.p.runs / rec["run_id"] / name).stat().st_mtime))
            known.append(min((t for t in marks if t), default=None))
        return max((t for t in known if t), default=None)

    def can(self) -> list[str]:
        """What the person may do; `for_ai` takes away what an AI may not."""
        if self.running:
            return ["stop"]
        if self.cut_off:
            return [] if self.unread else ["accept"] if self.half_in else ["accept", "undo"]
        out = []
        if self.began:
            if self.waits or self.of.get("mode") == "write" and not self.verdict and not self.taken_out:
                if self.work_state not in ("interrupted", "stopped") and self.taken != "no" and not self.unread:
                    out.append("accept")
        if self.goes_on and not self.no_folder and not self.listed:        # a listed one: both would do the work twice
            out.append("go_on")
        if self.began:
            if self.can_undo and not self.undo and not self.unread:
                out.append("undo")
            elif self.can_back:
                out.append("bring_back")
        return out

    @property
    def folders(self) -> list[Path]:
        """Where going on with it would work: its project, and the folder of its last round where that is another."""
        return [Path(x) for x in dict.fromkeys((str(self.job.root or ""), str(self.rec.get("cwd") or ""))) if x]

    @property
    def no_folder(self) -> bool:
        return not all(x.is_dir() for x in self.folders)

    def lane(self, need: str | None) -> str:
        return ("needs_you" if need else "reviewing" if self.running and self.job.reviewer else "doing" if self.running
                else "ended")

    def row(self, need: str | None = None, answers: bool = False) -> dict:
        """answers: whether the call `answer` can answer that need."""
        rec, first = self.rec, self.job.runs[0]
        cap = rec.get("max_usd_cap")
        by = first.get("asked_by") or first.get("caller")
        return kept({
            "id": self.job.id, "rev": self.rev(), "project": self.job.project, "title": self.title(), "state": self.state,
            "lane": self.lane(need), "proof": self.proof, "proof_why": self.proof_why(), "by": self.by(), "reviewer": self.reviewer(),
            "asked_by": line(by, 60) if by else None, "mode": mode if (mode := (self.work if self.of.get("kind") in NOTHING_RAN else self.of).get("mode")) in ("read", "write") else None,
            "check": self.check, "review": self.review, "spent": self.spent(), "cap": cap if ledger.is_finite_num(cap) and cap > 0 else None,
            "started_at": when(first.get("ts")), "ended_at": self.ended_at(), "step": self.step(),
            "stopping": True if self.running and (self.p.runs / rec["run_id"] / "stop.request").exists() else None,
            "moved": self.moved(), "need": need, "files": self.files(), "in_folder": self.in_folder(), "taken": self.taken,
            "undone": True if self.undone else None, "as_before": True if self.undone and self.as_before else None, "can": [*(["answer"] if answers else []), *self.can()]})

    def title(self) -> str:
        first = self.job.runs[0]
        label = str(first.get("label") or "")
        said = label if label and not label.startswith("q:") else projects.without_header(viewdata.brief_of(self.p.runs / first["run_id"], self.rd))
        return line(next((x for x in said.splitlines() if x.strip()), ""), 80) or self.job.id

    # ---- one job in full ----

    def asked(self) -> str:
        """The task as the person or AI gave it, without what ccx put around it."""
        d = self.p.runs / self.job.runs[0]["run_id"]
        try:
            return clean(projects.without_header((d / "brief.md").read_text(encoding="utf-8", errors="replace")))
        except OSError:
            return clean(projects.without_header(viewdata.brief_of(d, self.rd)))

    def why_review(self) -> str | None:
        rec, review = self.of, as_dict(self.of.get("review"))
        if rec.get("mode") == "read":
            return "read"
        if rec.get("review_mode") == "off" and not rec.get("reviewer"):
            return "told_not_to"
        if self.review in ("skipped", "missing", "not_run") and (cwd := Path(str(rec.get("cwd") or "."))).is_dir() and not in_git(cwd):
            return "no_git"
        if rec.get("reviewer"):
            return "named"
        if self.review in ("passed", "issues"):
            return "big" if "lines" in str(review.get("reason")) or rec.get("risk") in ("visible", "critical") else \
                "no_check" if review.get("reason") in ("no acceptance command", "only the sub-agent's own check") else None
        return {"not_independent": None if review_status(rec) == "mutual" else "same_company", "skipped": "small"}.get(self.review)

    def _joined(self, rec: dict, later: dict) -> bool:
        """Did the review of the later round have what this one changed?"""
        return notin.begins(self.p.runs / rec["run_id"]) == notin.begins(self.p.runs / later["run_id"])

    def findings(self) -> list[dict] | None:
        """Problems the reviews and the last check found; None when nobody looked. `yes` only when a later review passed."""
        out, runs = [], self.job.runs
        if self.check != "failed" and not any(review_word(r) in ("passed", "issues", "not_independent") for r in runs):
            return None
        for i, rec in enumerate(runs):
            review = as_dict(rec.get("review"))
            later = [r for r in runs[i + 1:] if r.get("mode") == "write"]                      # a question corrects nothing
            fixed = "yes" if any(review_status(r) == "passed" and (r.get("review_round") and r.get("resumed_from") == rec["run_id"]
                                                                            or self._joined(rec, r)) for r in later) else "unknown" if later else "no"
            for text in as_list(review.get("issues_full")) or as_list(review.get("issues")):
                said = clean(text)
                mark, _, rest = said.partition("]")
                marked = mark.lower() in ("[must", "[should")
                out.append(kept({"say": (rest.strip() if marked else said) or "?", "found_by": worker(review.get("by")),
                                 "must": mark.lower() == "[must" if marked else None, "fixed": fixed}))
        if self.check == "failed":
            out.append({"say": self.say("why_check_failed"), "must": True, "fixed": "no"})
        return out

    def steps(self) -> list[dict]:
        out = []

        def add(what, who, text, **more):
            out.append(kept({"what": what, "who": who, "say": text, **more}))
        for rec in self.job.runs:
            before = None
            for a in ledger.attempts_of(rec):
                who, at = worker(a.get("rung")) or {"agent": str(a.get("agent") or "?")}, when(a.get("started_at"))
                if before and before["agent"] != who["agent"]:
                    add("handed_over", "ccx", self.say("ev_handed", who=who["agent"], old=before["agent"]), at=at, by=who)
                fix = bool(rec.get("review_round"))
                add("fixed" if fix else "wrote", "ai", self.say("ev_fixed" if fix else "ev_wrote", who=who["agent"]), at=at, by=who)
                before = who
            got = check_status(rec)
            if rec.get("check") and got != "missing":
                add("checked", "ccx", self.say("ev_check_" + ("passed" if got in ("passed", "self_checked", "weak") else "failed" if got == "failed" else "unclear")),
                    ok=True if got == "passed" else False if got == "failed" else None)
            review, got = as_dict(rec.get("review")), review_word(rec, own_review)          # what that reviewer said
            if (who := _reviewer_of(review)) and got not in ("missing", "skipped", "not_run", "not_yet"):
                add("reviewed", "ai", self.say("ev_review_" + {"passed": "passed", "issues": "issues"}.get(got, "unclear"), who=who["agent"]),
                    at=when(review.get("ended_at")), by=who, ok=True if got == "passed" else False if got == "issues" else None)
            if rec.get("state") != "running" and rec.get("kind") in ("user_stopped", "interrupted") or rec.get("max_usd"):
                add("stopped", self.who("stop", self._round_ended(rec)) if rec.get("kind") == "user_stopped" else "ccx", self.say("ev_stopped" if rec.get("kind") == "user_stopped" else
                                        "ev_broke_off" if rec.get("kind") == "interrupted" else "ev_cap"))
        by_git = self.say("ev_by_git", run=self.by_git) if self.by_git and not self.can_undo else None
        if self.verdict:
            ok = self.verdict["ok"]
            add("taken" if ok else "turned_down", self.who("accept", self.verdict.get("ts")), " ".join(filter(None, (self.say("ev_taken" if ok else "ev_turned_down"),
                                                                         line(self.verdict.get("note"), 300), by_git if ok else None))), at=when(self.verdict.get("ts")))
        if by_git and not (self.verdict and self.verdict["ok"]):
            add("taken", "ccx", by_git)
        for gone in {x["commit"]: x for _, _, x in self.merges if x and x is not self.taken_from}.values():      # of an earlier round
            add("undone", "line", self.say("ev_undone_by_line", commit=gone["commit"][:12]), at=when(gone["ts"]), ok=False)
        if "undone" in self.undo:
            left = [n for k, v in as_dict(self.undo.get("undo_left")).items() if isinstance(v, list) for n in v]
            unsure = self.undo.get("undo_unsure")
            if self.taken_from:
                add("undone", "line", self.say("ev_undone_by_line", commit=self.taken_from["commit"][:12]), at=when(self.undo["undone"]), ok=not self.stays)
                return out
            add("undone", self.who("undo", self.undo["undone"]), self.say("ev_undone_part", files=line(", ".join(left), 300)) if left
                else self.say("ev_undone_unsure", files=line(", ".join(unsure), 300)) if unsure else self.say("ev_undone"),
                at=when(self.undo["undone"]), ok=not left)
        return out

    def changed_files(self) -> tuple[list[dict] | None, str | None]:
        lists = [handdown.files_of(self.p, r, self.job.root) for r in self.parts or [self.work]]
        names, source = sorted({n for part, _ in lists for n in part}), next((s for _, s in lists if s), None)
        if not names and source is None and self.files() is None:
            return None, None                              # nothing recorded: not known, not none
        return ([{"path": line(n, 400)} for n in names[:FILES]],
                "record" if source is None else "now" if source.startswith("git now") else "own_word")

    def views(self) -> list[dict]:
        return [kept({"by": line(r.get("by"), 60) or "?", "ok": r.get("decision") == "accept", "say": clean(r.get("note"))})
                for r in self.rd.ledger_rows() if r.get("type") == "mcp_view" and r.get("run_id") in self.job.ids]

    def sessions(self) -> list[dict]:
        out = {}
        for rec in self.job.runs:
            for a in (*ledger.attempts_of(rec), {"agent": rec.get("agent") or rec.get("to"), "session_id": rec.get("session_id")}):
                if a.get("session_id") and a.get("agent"):
                    key = str(a["agent"]), str(a["session_id"])
                    out.pop(key, None)
                    out[key] = {"agent": key[0], "id": key[1]}
        return list(out.values())[::-1]

    def heed(self) -> str:
        """What the receipts of its runs tell the person to know, however well it went."""
        out = [self.say("unread", file=str(self.unread))] if self.unread else []
        if self.partly:
            out.append(self.say("partly", files=line(", ".join(self.partly), 300)))
        if no := as_dict(self.of.get("check")).get("not_agreed"):
            out.append(self.say("heed_tests_" + str(no)))
        if own_files.TESTS in (self.of.get("own_files_longer") or ()):
            out.append(self.say("heed_tests_clicked"))
        for rec in (*self.job.asides, *self.job.runs):
            if why := rec.get("paid_overflow"):
                out.append(self.say("heed_paid", why=self.told(line(why, 400))))
            out += [self.told(line(x, 300)) for x in (rec.get("agent_not_proven"), as_dict(rec.get("review")).get("reviewer_not_proven")) if x]
            if rec.get("stay_in_folder", "on") != "on":
                out.append(self.told("stay_in_folder is " + line(rec["stay_in_folder"], 300)))
            both = beside.told(rec)
            if any(x.get("changed") or x.get("new") or x.get("unknown") for x in both[1:]):
                out.append(self.say("heed_second", folder=line(both[1]["folder"], 300), cmd=f"ccx undo {rec['run_id']}"))
            remotemain.note(main := {}, rec)
            if rec.get("kind") in (remotemain.MOVED, outside.CHANGED) and rec.get("error") == self.rec.get("error"):        # `problem` says it
                main.pop("needs_lead", None)
            out += [self.told(line(x, 700)) for x in main.values()]
        return "\n".join(dict.fromkeys(out))

    def detail(self) -> dict:
        rec, res = self.rec, as_dict(self.rec.get("result"))
        files, source = self.changed_files() if self.work.get("mode") == "write" and not self.running else (None, None)
        problem = None if self.running or self.state in ("done", "said_done") or not rec.get("error") else (
            self.told(rec["error"]) if self.state != "interrupted" or not str(rec["error"]).startswith(recover.BROKE_OFF) else self._broke_off(str(rec["error"])))
        return kept({
            "asked": self.asked(), "said": clean(res.get("summary")), "problem": problem, "heed": self.heed() or None, "why_review": self.why_review(), "files": files,
            "files_from": source, "check_ran": clean(None if (ran := as_dict(self.of.get("check"))).get("not_agreed") else ran.get("cmd")), "reached": self.reached, "findings": self.findings(),
            "review_gap": review_gap(self.of) if self.began and not self.running else None,
            "acceptance_hint": leadview.acceptance_hint(self.of) if self.began and not self.running else None,
            "reviewer_said": clean(review_of(self.of).get("summary")), "views": self.views() or None, "steps": self.steps() or None,
            "folder": self.work["cwd"] if self.apart else None, "sessions": self.sessions() or None})

    def _broke_off(self, error: str) -> str:
        """Without the command that goes on with it, which is a button here; what it says of an AI that is still at work stays."""
        rest = error.removeprefix(recover.BROKE_OFF)
        return self.say("broke_off") + ("" if rest.startswith("continue with ") else "\n" + self.told(rest))

    def text(self, what: str) -> str:
        """One long text in full, keys blacked out."""
        rec = self.rec
        if what == "answer":
            return clean(as_dict(rec.get("result")).get("summary") or rec.get("error"))
        if what == "check":
            return clean(as_dict(self.of.get("check")).get("tail"))
        if what == "review":
            rounds = [[f"- {x}" for x in as_list(v.get("issues_full")) or as_list(v.get("issues"))] or [v.get("summary") or v.get("error") or ""]
                      for r in self.job.runs if (v := as_dict(r.get("review")))]
            return clean("\n\n".join("\n".join(map(str, x)) for x in rounds))
        from . import holds
        from .review import beside, changes
        cwd = Path(self.work["cwd"])
        first = next((r for r in self.parts if r.get("cwd") == self.work["cwd"]), self.work)          # all rounds that worked there
        if not cwd.is_dir():
            raise LookupError(self.say("no_folder"))
        if hold := holds.held(cwd, "git"):
            raise LookupError(self.told(holds.said(hold, "git")))
        try:
            snap = run_snapshot(self.p, first, stored=True)
            here = [r for r in self.parts if r.get("cwd") == self.work["cwd"]] or [self.work]
            lists = [handdown.files_of(self.p, r, self.job.root) for r in here]
            its = {n for names, _ in lists for n in names}
            # when git kept what each round left, what others changed since is not the job's
            known = not self.running and all(not source and (names or r.get("mode") == "read" or r.get("diffstat") == "no changes") for r, (names, source) in zip(here, lists))
            with keptgit.kept(snap):
                # new files outside its folder may be another's: in a copy of its own they are its, else they are only named
                failed: list[str] = []
                out = [n for n in beside(cwd, snap, failed) if not known or n in its]
                own = out if worktree_repo(cwd) else []
                text = clean(changes(cwd, snap, failed, also=own, only=its if known else None)[1])
                ends = [run_snapshot(self.p, r, stored=True) for r in here] if known else [None]
                # edited between two rounds: what others wrote then is in the change
                between = any(s and s.get("chain_broken") and not s.get("chain_gap") for s in ends[1:])
                same = self.running or (None if between else left_as_it_was(cwd, ends[-1]))
            if failed:                                     # a part of it would pass for the whole
                raise ValueError(failed[0])
            if text and not same:
                text = self.say("diff_edited" if known and same is False else "diff_unsure") + "\n" + text
            return text if own or not out else self.say("diff_beside", files=clean(", ".join(out[:20]) + (" …" if len(out) > 20 else ""))) + "\n" + text
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            raise LookupError(self.say("no_diff")) from exc


def unreadable(job: Job, lang: str | None, p) -> dict:
    """The row of a job whose record cannot be read: nothing else about it is certain."""
    return {"id": job.id, "rev": "r-unreadable", "title": job.id, "state": "unreadable", "lane": "ended", "proof": "unknown",
            "proof_why": say("api_why_unreadable", p, lang=lang), "check": "unknown", "review": "unknown", "spent": {}, "can": []}


def recent(rec: dict, days: float) -> bool:
    return (when(rec.get("ts")) or 0) > time.time() - days * 86400
