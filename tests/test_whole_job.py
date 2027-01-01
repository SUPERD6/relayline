"""A job of several runs says of itself what its work came to (ccx/wholejob.py): a question asked after a review found problems
does not make it look done, and work that a person edited in between is not reviewed as a whole because its last part was.
Every place that shows or settles a job is asked: the receipt, `ccx show`, `ccx now`, what waits for the person, the MCP
tools, the interface of the pages, `ccx q accept`. Real git and the real command line, fake AIs."""
import json
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import accept, apijobs, assessment, coverage, delegate, handoff_store, ledger, needsyou, review, review_task, ui, wholejob, workbench
from ccx.config import Paths
from ccx.mcp_jobs import Jobs
from test_api_writes import Writes

FOUND = "[must] a.py:3 — off by one in the loop"             # what the fake reviewer says when it finds something
CHECK = ("--check", "python -c pass")


class Whole(Writes):
    def setUp(self):
        super().setUp()
        with (self.p.user_tiers).open("a", encoding="utf-8", newline="") as f:
            f.write("[output]\nlead = \"full\"\n")
        self.state = self.work.parent / "room"
        handoff_store.init(self.state, "one", self.work, ["claude", "codex"])

    def run_it(self, *args, write="", review=""):
        """A `ccx run` or `resume` to its end: its receipt."""
        (self.log.parent / "fake-review-count").unlink(missing_ok=True)
        r = self.ccx(*args, env={"FAKE_WRITE": write, "FAKE_REVIEW": review})
        return json.loads(r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1])

    def work_with_problems(self, *more, review="issues,issues", write="a.py=x = 1"):
        return self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "on", *CHECK, *more,
                           "make x in a.py", write=write, review=review)

    def edited(self, rid):
        (Path(self.rec(rid)["cwd"]) / "old.py").write_text("old = 2\n", encoding="utf-8", newline="")

    def no_fix_rounds(self):
        with (self.p.user_tiers).open("a", encoding="utf-8", newline="") as f:
            f.write("[review]\nfix_rounds = 0\n")

    def ask_about(self, rid):
        got = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "read", "--review", "off", "--new", "--after", rid, "what did you change?")
        self.assertEqual(self.rec(got["run_id"])["mode"], "read")
        return got

    def rec(self, rid):
        return json.loads((self.p.runs / rid / "run.json").read_text(encoding="utf-8"))

    def show(self, rid):
        r = self.ccx("show", rid)
        return json.loads(r.stdout)

    def mcp(self, rid):
        with mock.patch.dict(os.environ, self.env):
            jobs = Jobs(self.state, "one", "claude", "write")
            return jobs._short(rid, *jobs._follow(rid))

    def told(self, rid):
        """What every place says of the job whose last run is `rid`."""
        show, mcp = self.show(rid), self.mcp(rid)
        page, = self.ask("look")["jobs"]
        now = self.ccx("now").stdout
        return {"show": (show["headline"], show["ok"]), "assessment": show["assessment"]["review"],
                "mcp": (mcp["state"], mcp["review"].split(" (")[0]), "page": (page["state"], page["proof"], page["review"], page["mode"]),
                "now": "Stuck or failed" in now and "review found problems" in now, "waits": len(needsyou.waiting_runs(self.p))}

    # (two wait: ccx lists the run whose review found it, and the fix round that did not get past the review)
    OPEN = {"show": ("REVIEW_ISSUES", False), "assessment": "issues", "mcp": ("review found problems", "issues"),
            "page": ("review_found_problems", "failed", "issues", "write"), "now": True, "waits": 2}


class TestAQuestionAfterTheReview(Whole):
    def test_what_the_review_found_is_still_said(self):
        first = self.work_with_problems("--worktree")
        self.assertEqual(self.told(first["run_id"]), self.OPEN)                # before the question: the same words
        asked = self.ask_about(first["run_id"])
        self.assertEqual((asked["headline"], asked["ok"], asked["work_run"]["run"]), ("REVIEW_ISSUES", False, first["run_id"]))
        self.assertIn("fake codex done", asked["summary"])                     # its own answer
        self.assertEqual(self.told(asked["run_id"]), self.OPEN)
        full = json.loads(self.ccx("show", asked["run_id"], "--full").stdout.split("\n\nlogs")[0])
        self.assertEqual((full["ok"], full["headline"], full["work_run"]), (False, "REVIEW_ISSUES", first["run_id"]))
        kept = self.rec(asked["run_id"])                                        # its record stays its own
        self.assertEqual((kept["mode"], kept["ok"], "review" in kept, "work_run" in kept), ("read", True, False, False))

        out = json.loads(self.ccx("q", "accept", asked["run_id"], "--into-protected").stdout)
        self.assertEqual(([], False), (out["accepted"], (self.work / "a.py").exists()), out)

    def test_a_job_that_passed_stays_reviewed(self):
        first = self.work_with_problems(review="pass")
        before = self.told(first["run_id"])
        self.assertEqual((before["show"], before["page"]), (("DONE", True), ("done", "reviewed", "passed", "write")))
        self.assertEqual(self.told(self.ask_about(first["run_id"])["run_id"]), before)

    def test_why_it_was_reviewed_is_still_said_and_the_question_is_the_last_that_happened(self):
        first = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "auto", "make x", write="a.py=x = 1", review="pass")
        jobs = [self.ask("job", id=self.ask("look")["jobs"][0]["id"])]
        asked = self.ask_about(first["run_id"])
        jobs.append(self.ask("job", id=self.ask("look")["jobs"][0]["id"]))
        self.assertEqual([j["why_review"] for j in jobs], ["no_check"] * 2)
        self.assertEqual(jobs[1]["job"]["ended_at"], max(jobs[0]["job"]["ended_at"], apijobs.worked_until(self.rec(asked["run_id"]))))

    def test_a_word_on_the_question_is_one_on_the_work(self):
        """The page's button and `ccx verify` settle the job, once."""
        first = self.work_with_problems()
        asked = self.ask_about(first["run_id"])
        page, = self.ask("look")["jobs"]
        self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id="1")
        self.assertIs(self.rec(first["run_id"])["verdict"]["ok"], True)
        page, = self.ask("look")["jobs"]
        self.assertEqual((page["taken"], needsyou.waiting_runs(self.p)), ("yes", {}))
        again = self.ask_about(asked["run_id"])                                 # asked after it was settled: about nothing open
        self.assertNotIn("work_run", again)
        self.assertEqual(again["ok"], True)

    def test_verify_of_the_question(self):
        """A yes to an answer is none to the work it was about: that one still waits, until somebody says something of it."""
        for ok in "10":
            work = self.work_with_problems()["run_id"]
            waited = needsyou.waiting_runs(self.p)
            asked = self.ask_about(work)
            self.ccx("verify", asked["run_id"], "--ok", ok, "--note", "n")
            self.assertEqual(set(needsyou.waiting_runs(self.p)), set(waited))
            self.assertIn("Stuck or failed", self.ccx("now").stdout)
            self.ccx("verify", self.ask_about(asked["run_id"])["run_id"], "--ok", "1")
            self.assertEqual(set(needsyou.waiting_runs(self.p)), set(waited))
            for run in waited:
                self.ccx("verify", run, "--ok", "1")
            self.assertEqual(needsyou.waiting_runs(self.p), {})

    def test_a_later_correction_may_write(self):
        """"Change it again" after a question: the job is one that changes files, so what is sent is no question."""
        asked = self.ask_about(self.work_with_problems()["run_id"])
        page, = self.ask("look")["jobs"]
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "a.py=x = 2", "FAKE_REVIEW": "pass"}):
            self.ask("go_on", job=page["id"], seen=page["rev"], say="start at 2", request_id="1")
            row = self.ended(page["id"])
        self.assertEqual((row["mode"], (self.work / "a.py").read_text()), ("write", "x = 2"))
        self.assertEqual(max(map(self.rec, self.rounds()), key=lambda r: r["ts"])["mode"], "write")
        with mock.patch.dict(os.environ, self.env):
            jobs = Jobs(self.state, "one", "claude", "write")
            self.assertEqual(wholejob.mode_of_job(jobs.p, self.rec(asked["run_id"])), "write")

    def test_a_later_correction_may_write_whatever_became_of_the_question(self):
        first = self.work_with_problems()["run_id"]
        page, = self.ask("look")["jobs"]
        self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id="1")
        self.ask_about(first)                                                   # about work that is settled
        page, = self.ask("look")["jobs"]
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "a.py=x = 2", "FAKE_REVIEW": "pass"}):
            self.ask("go_on", job=page["id"], seen=page["rev"], say="start at 2", request_id="2")
            self.ended(page["id"])
        self.assertEqual((self.work / "a.py").read_text(), "x = 2")

    def test_a_question_that_broke_off_goes_on_as_a_question(self):
        """One press, or the answer to what it asks: nobody asked for a change. Other words are a correction, as after any question."""
        first = self.work_with_problems(review="pass")["run_id"]
        for i, (how, words, mode) in enumerate((("quota", {}, "read"), ("blocked", {}, "read"), ("quota", {"say": "start at 2"}, "write"))):
            with self.subTest(how, **words):
                with mock.patch.dict(self.env, {"FAKE_STATUS": how}):
                    self.assertFalse(self.ask_about(first)["ok"])
                look = self.ask("look")
                page, = look["jobs"]
                with mock.patch.dict(os.environ, {"FAKE_STATUS": "done"}):
                    if how == "blocked":
                        need, = [n for n in look["needs"] if n["in_words"]]
                        self.ask("answer", need=need["id"], say="a.py", request_id=str(i))
                    else:
                        self.ask("go_on", job=page["id"], seen=page["rev"], request_id=str(i), **words)
                    self.ended(page["id"])
                first = max(map(self.rec, self.rounds()), key=lambda r: r["ts"])
                self.assertEqual(first["mode"], mode)
                first = first["run_id"]

    def test_the_answer_to_the_work_goes_to_the_work_also_after_a_question(self):
        """The work asks something, somebody asks about that and is answered: the need is still the work's."""
        with mock.patch.dict(self.env, {"FAKE_STATUS": "blocked"}):
            first = self.work_with_problems("--review", "off")["run_id"]
        self.ask_about(first)
        look = self.ask("look")
        page, = look["jobs"]
        need, = [n for n in look["needs"] if n["in_words"]]
        with mock.patch.dict(os.environ, {"FAKE_STATUS": "done", "FAKE_WRITE": "a.py=x = 2"}):
            self.ask("answer", need=need["id"], say="start at 2", request_id="1")
            self.ended(page["id"])
        self.assertEqual((max(map(self.rec, self.rounds()), key=lambda r: r["ts"])["mode"], (self.work / "a.py").read_text()), ("write", "x = 2"))

    def test_after_the_answer_the_work_goes_on_also_when_it_was_taken_back(self):
        first = self.work_with_problems(review="pass")["run_id"]
        self.ccx("undo", first, "--apply")
        self.ask_about(first)
        page, = self.ask("look")["jobs"]
        self.ask("go_on", job=page["id"], seen=page["rev"], request_id="1")
        self.ended(page["id"])
        self.assertEqual(max(map(self.rec, self.rounds()), key=lambda r: r["ts"])["mode"], "write")

    def test_the_cards_ask_once(self):
        first = self.work_with_problems()["run_id"]
        asked = self.ask_about(first)["run_id"]
        rd = ui.Reader(self.p)
        acts = {rid: ui.piece_of_run(rd, self.rec(rid), None, 2.0, "t")["act"] for rid in (first, asked)}
        self.assertEqual((acts[first]["what"], acts[asked]), ("a_review_failed", None))


class TestAQuestionThatStopped(Whole):
    """It waits for an answer, or its AI has no quota left. To hear that and to take the files of the work are two things."""

    def stopped(self, rid, status):
        (self.log.parent / "fake-review-count").unlink(missing_ok=True)
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "read", "--review", "off", "--new", "--no-fallback", "--no-escalate",
                     "--after", rid, "why did you do it?", env={"FAKE_STATUS": status, "FAKE_QUESTION": "which one do you mean?"})
        return json.loads(r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1])["run_id"]

    def page(self):
        page, = self.ask("look")["jobs"]
        return page, self.ask("job", id=page["id"])

    def test_the_page_offers_the_files_as_what_they_are(self):
        """No "Got it", which is for a job that only read: the button says what it takes, and the problems are beside it."""
        for status, kind in (("blocked", "question"), ("quota", "out_of_quota")):
            for where in ("--worktree", "--in-place"):
                with self.subTest(status, where=where):
                    first = self.work_with_problems(*([where] if where == "--worktree" else []), write=f"{status}{where[2:4]}.py=x = 1")["run_id"]
                    asked = self.stopped(first, status)
                    page = next(j for j in self.ask("look")["jobs"] if j["id"] in (first, self.rec(first).get("review_of")))
                    self.assertEqual((page["mode"], page["proof"], page["review"], "accept" in page["can"]), ("write", "failed", "issues", True))
                    self.assertEqual([n["kind"] for n in self.ask("look")["needs"] if n.get("job") == page["id"]], [kind])
                    self.assertEqual([f["fixed"] for f in self.ask("job", id=page["id"])["findings"]][-1], "no")
                    self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id=asked)       # it says "Accept", with the problems shown
                    self.assertTrue((self.work / f"{status}{where[2:4]}.py").exists())
                    self.assertEqual((self.rec(first)["verdict"]["ok"], self.rec(asked).get("verdict")), (True, None))
                    self.assertEqual([n for n in self.ask("look")["needs"] if n.get("job") == page["id"]], [])        # that drops the question
                    self.assertNotIn(asked, needsyou.waiting_runs(self.p))
                    rows = {r["run_id"]: r for r in workbench.Desk(self.p, self.work, 7).snapshot()["tasks"]}
                    self.assertEqual((rows[asked]["status"], "answer_with" in rows[asked]), ("history", False))
                    self.assertNotEqual(rows[first]["status"], "history")                 # the work stands for both
                    if where == "--in-place":
                        self.assertEqual(rows[first]["status"], "accepted")
                        rec = self.rec(first)                                        # a review that came later found something
                        ledger.write_record(self.p.runs / first, {**rec, "fix_round_not_started": "x", "review": {
                            "by": "claude", "verdict": "issues", "issues": ["[must] x"], "late": True, "at": time.time() + 60}})
                        rows = {r["run_id"]: r for r in workbench.Desk(self.p, self.work, 7).snapshot()["tasks"]}
                        self.assertEqual(rows[first]["status"], "rework")
                        ledger.write_record(self.p.runs / first, rec)

    def test_the_work_stands_for_questions_in_a_row(self):
        """One was answered, the next one stopped, then the work was judged: that is what is left to see, and what a later review finds in it."""
        rows = lambda: {r["run_id"]: r for r in workbench.Desk(self.p, self.work, 7).snapshot()["tasks"]}
        for status, more in (("blocked", {}), ("quota", {}), ("quota", {"kind": "user_stopped", "stop_requested": True})):
            with self.subTest(status, **more):
                first = self.work_with_problems(review="pass", write=f"{status}{len(more)}.py=x = 1")["run_id"]
                answered = self.ask_about(first)["run_id"]
                asked = self.stopped(answered, status)
                ledger.write_record(self.p.runs / asked, {**self.rec(asked), **more})
                self.assertNotEqual(rows()[asked]["status"], "history")
                self.ccx("verify", first, "--ok", "1")
                now = rows()
                self.assertEqual([(now[i]["status"], now[i]["actions"]) for i in (first, answered, asked)], [("accepted", []), ("history", []), ("history", [])])
                rec = self.rec(first)
                ledger.write_record(self.p.runs / first, {**rec, "fix_round_not_started": "x", "review": {
                    "by": "claude", "verdict": "issues", "issues": ["[must] x"], "late": True, "at": time.time() + 60}})
                self.assertEqual(rows()[first]["status"], "rework")

    def test_a_dropped_question_whose_work_is_not_on_the_page(self):
        first = self.work_with_problems(review="pass")["run_id"]
        asked = self.stopped(first, "blocked")
        rows = lambda: {r["run_id"]: r for r in workbench.Desk(self.p, self.work, 7).snapshot()["tasks"]}
        for more in ({"result": {"status": "partial", "summary": "half"}}, {"kind": "check_failed", "result": {"status": "done", "summary": "x"}}):
            ledger.write_record(self.p.runs / asked, {**self.rec(asked), "ok": False, **more})
            self.assertNotEqual(rows()[asked]["status"], "history")
        self.ccx("verify", first, "--ok", "1")
        long_ago = time.time() - 30 * 86400
        os.utime(self.p.runs / first / "run.json", (long_ago, long_ago))
        for more in ({"kind": None, "result": {"status": "partial", "summary": "half"}}, {"kind": "check_failed", "result": {"status": "done", "summary": "x"}}):
            ledger.write_record(self.p.runs / asked, {**self.rec(asked), "ok": False, **more})
            now = rows()
            self.assertNotIn(first, now)
            self.assertEqual((now[asked]["status"], now[asked]["actions"]), ("history", []))

    def test_a_question_that_was_stopped(self):
        """Nothing waits for the person then, and the button is there all the same: so are the problems."""
        first = self.work_with_problems("--worktree")["run_id"]
        asked = self.stopped(first, "quota")
        ledger.write_record(self.p.runs / asked, {**self.rec(asked), "kind": "user_stopped", "stop_requested": True})
        page, more = self.page()
        self.assertEqual((page["state"], page["mode"], page["proof"], "accept" in page["can"]), ("stopped", "write", "failed", True))
        self.assertEqual({f["fixed"] for f in more["findings"]}, {"unknown", "no"})

    def test_work_accepted_while_it_was_in_its_copy(self):
        """Its files still wait to go in: what is known of them stays on the page, whatever became of the question."""
        for ask in (self.ask_about, lambda rid: self.stopped(rid, "blocked")):
            for review, proof in (("issues,issues", "failed"), ("pass", None)):
                with self.subTest(proof=proof, ask=ask):
                    name = f"{len(self.ask('look')['jobs'])}.py"
                    first = self.work_with_problems("--worktree", review=review, write=f"{name}=x = 1")["run_id"]
                    self.ccx("verify", first, "--ok", "1")
                    ask(first)
                    page = next(j for j in self.ask("look")["jobs"] if j["id"] in (first, self.rec(first).get("review_of")))
                    self.assertEqual((page["mode"], page["in_folder"], page["taken"], "accept" in page["can"]), ("write", "no", "yes", True))
                    self.assertEqual((page["proof"], page["review"]), ("failed", "issues") if proof else
                                     ("unfinished" if page["state"] == "blocked" else "reviewed", "passed"))
                    self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id=f"r-{name}")
                    self.assertTrue((self.work / name).exists())
                    now = next(j for j in self.ask("look")["jobs"] if j["id"] == page["id"])
                    self.assertEqual((now["in_folder"], "accept" in now["can"]), ("yes", False))

    def test_a_question_that_was_judged_between(self):
        """A word on a question is none on the files that wait in their copy."""
        for word in (None, "0"):
            for ask in (self.ask_about, lambda rid: self.stopped(rid, "blocked")):
                with self.subTest(word=word, ask=ask):
                    name = f"{len(self.ask('look')['jobs'])}.py"
                    first = self.work_with_problems("--worktree", write=f"{name}=x = 1")["run_id"]
                    if word:
                        self.ccx("verify", first, "--ok", word)
                    self.ccx("verify", self.ask_about(first)["run_id"], "--ok", "1")
                    ask(first)
                    page = next(j for j in self.ask("look")["jobs"] if j["id"] in (first, self.rec(first).get("review_of")))
                    self.assertEqual((page["mode"], page["proof"], page["review"], page.get("taken"), "accept" in page["can"]),
                                     ("write", "failed", "issues", "no" if word else None, not word))

    def test_a_question_that_was_judged_itself(self):
        """The work is as good as it was: it is neither unfinished nor something that cannot be read."""
        for where in ("--worktree", "--in-place"):
            for review, proof in (("pass", "reviewed"), (None, "not_reviewed")):
                with self.subTest(where=where, review=review):
                    name = f"{len(self.ask('look')['jobs'])}.py"
                    first = self.work_with_problems(*(["--worktree"] if where == "--worktree" else []), *([] if review else ["--review", "off"]),
                                                    review=review or "", write=f"{name}=x = 1")["run_id"]
                    self.ccx("verify", self.ask_about(first)["run_id"], "--ok", "1")
                    page = next(j for j in self.ask("look")["jobs"] if j["id"] == first)
                    self.assertEqual((page["mode"], page["proof"], page["state"], "accept" in page["can"]), ("write", proof, "done" if review else "said_done", True))

    def test_one_that_was_blocked_and_then_judged(self):
        first = self.work_with_problems("--worktree", review="pass")["run_id"]
        self.ccx("verify", self.stopped(first, "blocked"), "--ok", "0")
        self.assertEqual((self.page()[0]["mode"], self.page()[0]["proof"]), ("write", "reviewed"))

    def test_a_question_whose_own_check_failed(self):
        """Nobody found problems in the work, and the page says so."""
        first = self.work_with_problems("--worktree", review="pass")["run_id"]
        asked = self.stopped(first, "blocked")
        ledger.write_record(self.p.runs / asked, {**self.rec(asked), "kind": "check_failed", "result": {"status": "done", "summary": "x"},
                                                  "check": {"passed": False, "exit": 1, "cmd": "t"}})
        page, _ = self.page()
        self.assertEqual((page["state"], page["proof"], page["review"]), ("check_failed", "failed", "passed"))
        self.assertNotRegex(page["proof_why"], "审出|found")

    def test_a_question_that_never_began(self):
        first = self.work_with_problems("--worktree", review="pass")["run_id"]
        asked = self.stopped(first, "blocked")
        ledger.write_record(self.p.runs / asked, {**self.rec(asked), "kind": "refused", "result": None, "attempts": []})
        page, _ = self.page()
        self.assertEqual((page["state"], page["mode"], page["proof"], "accept" in page["can"]), ("not_started", "write", "unfinished", True), page)

    def test_an_undo_that_was_cut_off(self):
        """`accept` puts the files back: what the review found stands there too."""
        first = self.work_with_problems("--worktree")["run_id"]
        page, _ = self.page()
        self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id="r-1")
        self.ask_about(first)
        note = self.p.runs / first / "taken.json"
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "in": True, "to": False}), encoding="utf-8", newline="")
        page, _ = self.page()
        self.assertEqual((page["in_folder"], page["can"][:2], page["proof"], page["review"]), ("unknown", ["accept", "undo"], "failed", "issues"))

    def test_work_that_was_done_in_part(self):
        first = self.work_with_problems("--worktree", "--review", "off")["run_id"]
        ledger.write_record(self.p.runs / first, {**(rec := self.rec(first)), "ok": False, "result": {**rec["result"], "status": "partial"}})
        self.stopped(first, "blocked")
        page, more = self.page()
        self.assertEqual((page["proof"], page["review"], page["mode"], "accept" in page["can"]), ("unfinished", "missing", "write", True))
        out = self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id="r-1")
        self.assertEqual((self.page()[0]["taken"], "No other AI has reviewed it" in out["done"]["say"]), ("unreviewed", True), out)

    def test_work_that_was_not_finished_is_not_offered(self):
        """It was stopped itself: a question about it that stopped too makes it no more finished."""
        first = self.work_with_problems("--worktree", "--review", "off")["run_id"]
        ledger.write_record(self.p.runs / first, {**self.rec(first), "kind": "user_stopped", "ok": False, "stop_requested": True})
        before, _ = self.page()
        self.stopped(first, "blocked")
        page, _ = self.page()
        self.assertEqual([(x["proof"], "accept" in x["can"]) for x in (before, page)], [("unfinished", False)] * 2)

    def test_work_that_nobody_reviewed_or_that_passed(self):
        for review, proof, said in ((None, "not_reviewed", "missing"), ("pass", "unfinished", "passed")):
            with self.subTest(review):
                work = self.work_with_problems("--worktree", *([] if review else ["--review", "off"]), review=review or "", write=f"{said}.py=x = 1")["run_id"]
                asked = self.stopped(work, "blocked")
                page = next(j for j in self.ask("look")["jobs"] if j["id"] == work)
                self.assertEqual((page["mode"], page["proof"], page["review"], page["state"], "answer" in page["can"]), ("write", proof, said, "blocked", True))
                self.assertIn(asked, needsyou.waiting_runs(self.p))

    def test_turned_down_or_judged_itself(self):
        first = self.work_with_problems("--worktree")["run_id"]
        self.ccx("verify", first, "--ok", "0")
        asked = self.stopped(first, "blocked")
        page, _ = self.page()
        self.assertEqual((page["taken"], "accept" in page["can"], page["need"] is not None), ("no", False, True))      # the question has its own answer
        self.ccx("verify", asked, "--ok", "1")
        page, _ = self.page()
        self.assertEqual((page.get("need"), page["taken"]), (None, "no"))                    # that was about the question, and not the files

    def test_a_question_about_nothing_open_is_only_a_question(self):
        first = self.work_with_problems(review="pass")["run_id"]
        self.ccx("verify", first, "--ok", "1")
        self.stopped(first, "blocked")
        page, _ = self.page()
        self.assertEqual((page["mode"], page["proof"]), ("read", "unfinished"))


class TestRecordsOfAnEarlierCcx(Whole):
    """They have no `open_before`: what it would say is looked up in the runs before."""

    def earlier(self, rid):
        rec = self.rec(rid)
        self.assertIn("open_before", rec)
        rec.pop("open_before")
        ledger.write_record(self.p.runs / rid, rec)

    def second(self, *more, n="b", review="pass", of=None):
        first = of or self.work_with_problems("--worktree")["run_id"]
        (Path(self.rec(first)["cwd"]) / "old.py").write_text(f"old = '{n}'\n", encoding="utf-8", newline="")
        last = self.run_it("resume", first, *more, f"and y in {n}.py", write=f"{n}.py=y = 1", review=review)["run_id"]
        self.earlier(last)
        return first, last

    def accepted(self, rid):
        return bool(json.loads(self.ccx("q", "accept", rid, "--into-protected").stdout)["accepted"])

    def test_problems_found_before_are_still_open(self):
        first, last = self.second()
        self.assertEqual(self.told(last), {**Whole.OPEN, "waits": 3})
        self.assertEqual((self.accepted(last), (self.work / "a.py").exists()), (False, False))
        refused, = json.loads(self.ccx("q", "accept", last, "--into-protected").stdout)["refused"]
        self.assertEqual(refused["assessment"]["review"], "issues", refused)
        third = self.run_it("resume", last, "and z", write="c.py=z = 1", review="pass")          # whoever goes on is told too
        self.assertEqual((third["headline"], third["open_issues"]["run"]), ("REVIEW_ISSUES", first))
        self.ccx("verify", third["run_id"], "--ok", "1")
        self.assertTrue(self.accepted(third["run_id"]))

    def test_a_yes_to_an_answer_in_between_settles_no_work(self):
        """`old`: the record of an earlier ccx; one of this one has it written when the run begins."""
        for old in (False, True):
            with self.subTest(old=old):
                n = f"{old}".lower()
                first = self.work_with_problems("--worktree", write=f"{n}.py=x = 1")["run_id"]
                asked = self.ask_about(first)["run_id"]
                self.ccx("verify", asked, "--ok", "1")
                (Path(self.rec(first)["cwd"]) / "old.py").write_text(f"old = '{n}'\n", encoding="utf-8", newline="")
                last = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "on", *CHECK, "--after", asked,
                                   "and y", write=f"{n}-y.py=y = 1", review="pass")["run_id"]
                if old:
                    self.earlier(last)
                self.assertEqual((self.show(last)["headline"], self.show(last)["open_issues"]["run"]), ("REVIEW_ISSUES", first))
                self.assertEqual((self.accepted(last), (self.work / f"{n}.py").exists()), (False, False))
                again = self.ask_about(last)["run_id"]
                self.ccx("verify", again, "--ok", "1")
                self.assertEqual(self.show(self.ask_about(again)["run_id"])["headline"], "REVIEW_ISSUES")     # nor for the next question
                self.ccx("verify", first, "--ok", "1")
                self.assertNotIn("open_issues", self.show(last) if old else {})
                self.ccx("verify", last, "--ok", "1")
                self.assertTrue(self.accepted(last))

    def test_through_several_of_them(self):
        first, last = self.second()
        _, last = self.second(n="c", of=last)
        self.assertEqual(self.show(last)["open_issues"]["run"], first)
        asked = self.ask_about(last)["run_id"]
        self.assertEqual(self.show(asked)["headline"], "REVIEW_ISSUES")

    def test_settled_or_taken_back_since(self):
        first, last = self.second()
        self.ccx("verify", first, "--ok", "1")
        self.assertNotIn("open_issues", self.show(last))
        self.assertEqual(self.show(last)["assessment"]["review"], "part")

    def test_taken_back_since(self):
        self.no_fix_rounds()
        first = self.work_with_problems(review="issues")["run_id"]
        _, last = self.second(of=first)
        self.assertIn("open_issues", self.show(last))
        self.ccx("undo", first, "--apply")
        self.assertFalse((self.work / "a.py").exists())
        self.assertNotIn("open_issues", self.show(last))

    def test_what_was_done_in_between(self):
        """Gone on with by the first name: problems of the one in between are found, and those that its fix settled are not."""
        first = self.work_with_problems("--worktree", review="pass")["run_id"]
        between = self.run_it("resume", first, "more", write="m.py=m = 1", review="issues,issues")["run_id"]
        _, last = self.second(of=first)
        self.assertEqual((self.show(last)["open_issues"]["run"], self.accepted(last)), (between, False))
        self.ccx("verify", last, "--ok", "1")
        fixed = self.work_with_problems(review="issues,pass", write="n.py=n = 1")["run_id"]
        _, last = self.second(of=self.rec(fixed)["review_of"], n="d")
        self.assertNotIn("open_issues", self.show(last))

    def test_one_that_was_turned_down_hides_no_older_problems(self):
        first, last = self.second()
        self.ccx("verify", last, "--ok", "0")
        third = self.run_it("resume", last, "again", write="c.py=z = 1", review="pass")
        self.assertEqual(third["open_issues"]["run"], first)

    def test_nobody_calls_it_probably_right(self):
        first, last = self.second("--check", "python -c 'assert 1'")
        rows = [r for r in ledger.rows(self.p) if r.get("run_id") == last]
        self.assertTrue(rows)
        from ccx import verdicts
        self.assertNotIn(last, [x["run_id"] for x in verdicts.soft_verdicts(self.p, now=time.time() + 9e5)])

    def test_what_settles_a_piece_looks_too(self):
        """A late review that passed, and several pieces accepted at once (`ccx q done q1 q2 --ok 1`)."""
        from ccx import latereview, queuerules
        first, last = self.second()
        rec = {k: v for k, v in self.rec(last).items() if k not in ("check", "files_before")}
        ledger.write_record(self.p.runs / last, rec)
        items = {i: {"id": i, "status": "unverified", "run": last} for i in ("q1", "q2")}
        with mock.patch.dict(os.environ, self.env), self.assertRaisesRegex(ValueError, "needs evidence"):
            queuerules.done_notes(self.p, {"items": items}, ["q1", "q2"], True, [])
        ledger.write_record(self.p.runs / last, {**rec, "review": {"verdict": "not-run", "owed": True, "waiting_for": "claude"}})
        with mock.patch.dict(os.environ, self.env), mock.patch.object(queuerules, "_verdict_queues", side_effect=AssertionError("settled")), \
                mock.patch.object(queuerules, "late_review", wraps=queuerules.late_review) as settle:
            latereview._settle(self.p, last, {"verdict": "pass", "by": "claude", "independent": True}, None)
        self.assertEqual(settle.call_args[0][0]["open_before"]["run"], first)

    def test_a_list_follows_a_word_on_the_run_before(self):
        first, last = self.second()
        rd = ui.Reader(self.p)
        line = lambda: next(r["headline"] for r in ui.runs_view(rd)["runs"] if r["run_id"] == last)
        self.assertEqual(line(), "REVIEW_ISSUES")
        self.ccx("verify", first, "--ok", "1")
        self.assertNotEqual(line(), "REVIEW_ISSUES")

    def test_a_damaged_one_hides_no_other(self):
        for more, joined in (({"resumed_from": 7}, False), ({"ts": "x"}, True), ({"resumed_from": "r1", "review_of": ["x"]}, True), ({"snapshots": 3}, True)):
            rec = {**_rec("r2", resumed_from="r1"), **more}
            got = wholejob.Earlier(P, {"r1": _rec("r1", review=BAD), "r2": rec})(rec)
            with self.subTest(more):
                self.assertEqual((bool(got.get("open_before")), "files_before_error" in got), (joined, not joined))
        self.assertTrue(wholejob.Earlier(P, {"r1": {k: v for k, v in _rec("r1", review=BAD).items() if k != "run_id"}})(_rec("r2", resumed_from="r1"))["files_before_error"])

    def test_what_is_lost_from_before_accepted_work(self):
        """That was settled with it, as for a new run."""
        runs = {"r2": _rec("r2", resumed_from="r1", verdict={"ok": True}, ts=2.0), "r3": _rec("r3", resumed_from="r2", ts=3.0)}
        self.assertNotIn("files_before_error", wholejob.Earlier(P, runs)(runs["r3"]))
        for more in ({"verdict": None}, {"mode": "read"}, {"resume_chain": 0}):              # no yes, or one to an answer
            runs["r2"] |= more
            self.assertIn("files_before_error", wholejob.Earlier(P, runs)(runs["r3"]), more)
            runs["r2"] = _rec("r2", resumed_from="r1", verdict={"ok": True}, ts=2.0)

    def test_many_of_them_are_read_once(self):
        runs = {f"r{i:03}": {**_rec(f"r{i:03}", ts=float(i)), **({"resumed_from": f"r{i - 1:03}"} if i else {"review": BAD})} for i in range(45)}
        with mock.patch.object(wholejob.ledger, "load_run", side_effect=AssertionError("at hand")), \
                mock.patch.object(wholejob.ledger, "look_record", side_effect=AssertionError("at hand")), \
                mock.patch.object(wholejob, "_snap", wraps=wholejob._snap) as snaps:
            earlier = wholejob.Earlier(P, runs)
            self.assertEqual({earlier(r)["open_before"]["run"] for r in [*runs.values()][1:]}, {"r000"})
        self.assertLess(snaps.call_count, 200)

    def test_each_folder_is_read_once(self):
        named = [time.strftime("%Y%m%d-%H%M%S", time.localtime(1.8e9 + i)) + f"-{i:04}" for i in range(30)]
        runs = {rid: {**_rec(rid, ts=1.8e9 + i), **({"resumed_from": named[i - 1]} if i else {"review": BAD})} for i, rid in enumerate(named)}
        for rid, rec in runs.items():
            (self.p.runs / rid).mkdir(parents=True)
            ledger.write_record(self.p.runs / rid, rec)
        (self.p.runs / (named[4] + "x")).mkdir()                # and one without a record is not waited for each time
        read = []
        earlier = wholejob.Earlier(self.p, load=lambda f: read.append(f.parent.name) or runs.get(f.parent.name))
        for rec in runs.values():
            earlier(rec)
        self.assertEqual((len(read), earlier(runs[named[-1]])["open_before"]["run"]), (len(set(read)), named[0]))

    def test_a_review_of_the_whole_and_no_problems(self):
        fix = self.work_with_problems("--worktree")["run_id"]
        whole = self.run_it("resume", fix, "correct it", write="a.py=x = 2", review="pass")["run_id"]
        self.earlier(whole)
        self.assertEqual((self.show(whole)["headline"], self.show(whole)["assessment"]["review"]), ("DONE", "passed"))

    def test_the_runs_before_it_are_gone(self):
        first, last = self.second()
        ledger.write_record(self.p.runs / last, {**self.rec(last), "resumed_from": "20200101-000000-0000"})
        self.assertEqual(self.show(last)["assessment"]["review"], "part")
        self.assertIn("files_before_error", self.show(last))


class TestEditedInBetween(Whole):
    def setUp(self):
        super().setUp()
        self.commit(old_py="old = 1\n")

    def test_problems_found_before_are_still_open(self):
        first = self.work_with_problems("--worktree")["run_id"]
        self.edited(first)
        got = self.run_it("resume", first, "and y in b.py", write="b.py=y = 1", review="pass")
        self.assertEqual((got["headline"], got["ok"], got["open_issues"]["run"], got["open_issues"]["issues"]), ("REVIEW_ISSUES", False, first, [FOUND]))
        self.assertEqual(self.rec(got["run_id"])["review"]["verdict"], "pass")          # of its own part, as it is
        self.assertEqual(self.told(got["run_id"]), {**self.OPEN, "waits": 3})
        found = self.ask("job", id=self.ask("look")["jobs"][0]["id"])["findings"]
        self.assertEqual({f["fixed"] for f in found}, {"unknown"})

        out = json.loads(self.ccx("q", "accept", got["run_id"], "--into-protected").stdout)
        self.assertEqual((out["accepted"], (self.work / "a.py").exists()), ([], False), out)
        self.assertIn(first, out["refused"][0]["why"])
        self.ccx("verify", got["run_id"], "--ok", "1")                          # the person's word lets it in
        out = json.loads(self.ccx("q", "accept", got["run_id"], "--into-protected").stdout)
        self.assertTrue((self.work / "a.py").exists(), out)

    def test_it_stays_open_through_what_follows(self):
        first = self.work_with_problems()["run_id"]
        self.edited(first)
        second = self.run_it("resume", first, "and y in b.py", write="b.py=y = 1", review="pass")["run_id"]
        third = self.run_it("resume", second, "and z in c.py", write="c.py=z = 1", review="pass")
        self.assertEqual((third["headline"], third["open_issues"]["run"]), ("REVIEW_ISSUES", first))      # its review began at the second
        self.ccx("verify", third["run_id"], "--ok", "1")
        fourth = self.run_it("resume", third["run_id"], "and w in d.py", write="d.py=w = 1", review="pass")
        self.assertNotIn("open_issues", fourth)

    def test_a_pass_of_the_last_part_only(self):
        first = self.work_with_problems("--review", "off")["run_id"]
        self.edited(first)
        got = self.run_it("resume", first, "--review", "on", "and y in b.py", write="b.py=y = 1", review="pass")
        self.assertEqual((got["ok"], got["assessment"]["review"]), (True, "part"))
        self.assertIn("only what this run changed", got["recap"])
        page, = self.ask("look")["jobs"]
        self.assertEqual((page["state"], page["proof"], page["review"]), ("said_done", "not_reviewed", "part"))
        self.assertIn("a.py", page["proof_why"])
        self.assertIn("only what this run changed", self.mcp(got["run_id"])["review"])
        act = needsyou._asks(self.rec(got["run_id"]), None, 2.0, None)
        self.assertEqual((act["what"], act["why"][0], act["why"][1]["files"]), ("a_review", "w_part", "a.py"))
        said = self.ask("accept", job=page["id"], seen=page["rev"], ok=True, request_id="1")["done"]["say"]
        self.assertIn("only the last part", said)
        self.assertEqual(self.ask("look")["jobs"][0]["taken"], "unreviewed")

    def test_gone_on_with_by_the_first_name(self):
        """ccx prints the first run's id; the fix it sent itself, which passed, is what is there."""
        fix = self.work_with_problems(review="issues,pass")["run_id"]
        self.edited(fix)
        got = self.run_it("resume", self.rec(fix)["review_of"], "and y in b.py", write="b.py=y = 1", review="pass")
        self.assertNotIn("open_issues", got)
        self.assertNotIn("files_before", got)
        self.assertEqual((got["headline"], got["ok"], got["assessment"]["review"]), ("DONE", True, "passed"))

    def test_gone_on_with_twice_by_the_first_name(self):
        """The second time ccx is told the first id again: what was done in between is there all the same."""
        for how, said in (({"review": "issues,issues"}, "issues"), ({}, "part"), ({"review": "pass"}, "passed")):
            with self.subTest(said):
                n = {"issues": "i", "part": "h", "passed": "p"}[said]
                first = self.work_with_problems(review="pass", write=f"{n}.py=x = 1")["run_id"]
                self.run_it("resume", first, "--review", "on" if how else "off", "and more", write=f"{n}2.py=y = 1", **how)
                got = self.run_it("resume", first, "--review", "on", "and z", write=f"{n}3.py=z = 1", review="pass")
                self.assertEqual((got["assessment"]["review"], "open_issues" in got), (said, said == "issues"))

    def test_a_fix_round_of_the_second_names_the_one_in_between(self):
        first = self.work_with_problems(review="pass")["run_id"]
        self.run_it("resume", first, "--review", "off", "and more", write="b.py=y = 1")
        for n in "cd":                                  # the next one finds it as well: that fix round has settled nothing of it
            got = self.run_it("resume", first, "--review", "on", f"and {n}", write=f"{n}.py=z = 1", review="issues,pass")
            self.assertEqual(got["assessment"]["review"], "part")
            self.assertIn("b.py", got["files_before"]["files"])
            self.assertTrue(self.rec(got["run_id"])["review_round"])

    def test_one_in_between_that_was_killed_or_has_a_damaged_record(self):
        first = self.work_with_problems(review="pass")["run_id"]
        between = self.run_it("resume", first, "--review", "off", "and more", write="b.py=y = 1")["run_id"]
        file = self.p.runs / between / "run.json"
        ledger.write_record(file.parent, {**self.rec(between), "state": "running", "pid": None, "ccx_pid": None})
        got = self.run_it("resume", first, "--review", "on", "and z", write="c.py=z = 1", review="pass")
        self.assertEqual(got["assessment"]["review"], "part")
        self.assertIn("b.py", got["files_before"]["files"])
        file.write_text("{", encoding="utf-8")
        for n, review in ("d", "pass"), ("e", "issues,pass"):           # the second time its fix round passes
            got = self.run_it("resume", first, "--review", "on", f"and {n}", write=f"{n}.py=w = 1", review=review)
            self.assertEqual(got["assessment"]["review"], "part")
            self.assertIn(between, got["files_before_error"])

    def test_the_first_ones_undo_leaves_what_came_after_a_question(self):
        self.no_fix_rounds()
        first = self.work_with_problems(review="pass")["run_id"]
        last = self.after_a_question(first, "b.py=y = 1", "issues")
        self.ccx("undo", first, "--apply")
        self.assertEqual([(self.work / n).exists() for n in ("a.py", "b.py")], [False, True])
        asked = self.ask_about(last)
        self.assertEqual((asked["headline"], asked["ok"]), ("REVIEW_ISSUES", False))

    def test_a_question_in_between_breaks_no_chain(self):
        self.no_fix_rounds()
        first = self.work_with_problems(review="issues")["run_id"]
        last = self.after_a_question(first, "a.py=x = 2", "issues")
        self.assertEqual(self.fixed(), {"no", "unknown"})
        self.ccx("undo", last, "--apply")
        self.assertFalse((self.work / "a.py").exists())
        got = self.run_it("resume", last, "another way", write="b.py=y = 1", review="pass")
        self.assertNotIn("open_issues", got)
        self.assertEqual(got["headline"], "DONE")

    def test_a_question_in_between_and_then_a_pass(self):
        self.no_fix_rounds()
        self.after_a_question(self.work_with_problems(review="issues")["run_id"], "a.py=x = 2", "pass")
        self.assertEqual(self.fixed(), {"yes"})

    def after_a_question(self, rid, write, review):
        asked = self.ask_about(rid)["run_id"]
        return self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "on", *CHECK, "--new", "--after", asked,
                           "start at 2", write=write, review=review)["run_id"]

    def fixed(self):
        return {f["fixed"] for f in self.ask("job", id=self.ask("look")["jobs"][0]["id"])["findings"]}

    def test_a_check_alone_was_no_review_of_the_first_part(self):
        """The first part was DONE by a real check, with no review; the second has one. Nor does it count a part later."""
        (self.work / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
        for args in (["add", "test_a.py"], ["commit", "-qm", "a test"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.work, check=True)
        check = ("--check", "python -m pytest -q -p no:cacheprovider test_a.py")
        first = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "off", *check, "make x in a.py", write="a.py=x = 1")
        self.assertEqual(first["headline"], "DONE")
        last = first["run_id"]
        for n in ("b", "c"):
            (self.work / "old.py").write_text(n, encoding="utf-8")
            got = self.run_it("resume", last, "--review", "on", f"and y in {n}.py", write=f"{n}.py=y = 1", review="pass")
            self.assertEqual((got["assessment"]["review"], self.told(got["run_id"])["page"][1]), ("part", "not_reviewed"), n)
            self.assertIn("a.py", got["files_before"]["files"])
            last = got["run_id"]

    def test_reviewed_before_and_after(self):
        """Each part had its review: nothing was left out."""
        first = self.work_with_problems(review="pass")["run_id"]
        self.edited(first)
        got = self.run_it("resume", first, "and y in b.py", write="b.py=y = 1", review="pass")
        self.assertEqual((got["headline"], got["assessment"]["review"]), ("DONE", "passed"))

    def test_what_was_taken_back_has_no_problems(self):
        for undo_the_fix in (True, False):                 # `ccx undo` takes back both, and notes it at the one it was told
            with self.subTest(undo_the_fix=undo_the_fix):
                fix = self.work_with_problems()["run_id"]
                first = self.rec(fix)["review_of"]
                self.ccx("undo", fix if undo_the_fix else first, "--apply")
                self.assertFalse((self.work / "a.py").exists())
                asked = self.ask_about(fix)
                self.assertNotIn("open_issues", self.show(asked["run_id"]))
                got = self.run_it("resume", fix, "another way", write=f"b.py=y = {undo_the_fix}", review="pass")
                self.assertNotIn("open_issues", got)
                self.assertEqual((got["headline"], got["ok"], got["assessment"]["review"]), ("DONE", True, "passed"))

    def test_a_review_of_the_whole_settles_it(self):
        """Nobody edited: the next review sees the first change too, and its word counts."""
        first = self.work_with_problems()["run_id"]
        got = self.run_it("resume", first, "correct it", write="a.py=x = 2", review="pass")
        self.assertNotIn("open_issues", got)
        self.assertEqual((got["headline"], got["assessment"]["review"]), ("DONE", "passed"))
        self.assertEqual(self.rec(got["run_id"])["open_before"]["joined"], True)
        page, = self.ask("look")["jobs"]
        self.assertEqual((page["proof"], {f["fixed"] for f in self.ask("job", id=page["id"])["findings"]}), ("reviewed", {"yes"}))

    def test_no_review_of_the_correction_leaves_it_open(self):
        first = self.work_with_problems()["run_id"]
        got = self.run_it("resume", first, "--review", "off", "correct it", write="a.py=x = 2")
        self.assertEqual((got["headline"], got["ok"]), ("REVIEW_ISSUES", False))


class TestTheReviewerIsToldTheWholeTask(Whole):
    def test_a_run_that_went_on(self):
        first = self.work_with_problems(review="pass")["run_id"]
        self.run_it("resume", first, "and y in b.py", write="b.py=y = 1", review="issues,pass")
        reviews = [t for c in self.calls() if "[ccx review" in (t := str(c.get("prompt") or c.get("stdin") or ""))]
        self.assertEqual(len(reviews), 3)
        for prompt in reviews[1:]:                                              # also the one of the fix round
            task = prompt.split("## The task it was given")[1].split("\n## ")[0]
            self.assertIn("make x in a.py", task)
            self.assertIn("Asked after that:\nand y in b.py", task)
            self.assertNotIn("An independent review of your change", task)

    def test_what_was_asked_when_another_took_over(self):
        """Somebody edited before that, so the reviewed change begins there: with what was asked there, and not only since."""
        first = self.work_with_problems(review="pass")["run_id"]
        (self.work / "old.py").write_text("old = 2\n", encoding="utf-8", newline="")
        over = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "off", "--new", "--after", first,
                           "it must keep Y", write="b.py=y = 1")["run_id"]
        self.assertTrue(self.rec(over)["went_on_from"])
        self.run_it("resume", over, "--review", "on", "and a file more", write="c.py=z = 1", review="pass")
        prompt = [t for c in self.calls() if "[ccx review" in (t := str(c.get("prompt") or c.get("stdin") or ""))][-1]
        task = prompt.split("## The task it was given")[1].split("\n## ")[0]
        self.assertIn("it must keep Y", task)
        self.assertIn("and a file more", task)
        self.assertIn("b.py", prompt.split("## The task it was given")[1])

    def test_a_long_task_keeps_its_beginning_and_the_newest_words(self):
        from ccx.review import _task_shown
        task = "FIRST " + "a" * 5000 + review_task.ASKED_THEN + "MIDDLE " + "b" * 3000 + review_task.ASKED_THEN + "LAST words"
        shown = _task_shown(task)
        self.assertTrue("FIRST" in shown and "LAST words" in shown and len(shown) < 4600, len(shown))
        self.assertEqual(shown.count("not shown from here on"), 2)
        self.assertEqual(_task_shown("short" + review_task.ASKED_THEN + "more"), "short" + review_task.ASKED_THEN + "more")


def _rec(rid="r1", **more):
    return {"run_id": rid, "state": "finished", "ok": True, "kind": "ok", "mode": "write", "ts": 1.0,
            "result": {"status": "done", "summary": "x"}, **more}


BAD = {"verdict": "issues", "issues": [FOUND], "by": "claude:haiku:low"}
P = mock.Mock(runs=Path("no such folder"))
LEFT = {"run": "r0", "by": "claude:haiku:low", "issues": [FOUND]}
PASS = {"verdict": "pass", "by": "claude:haiku:low"}


@pytest.mark.parametrize("review, joined, status, ok", [
    (PASS, True, "passed", True), (PASS, False, "issues", False), (None, True, "issues", False),
    ({"verdict": "not-run", "error": "no reviewer"}, True, "issues", False),
    ({**PASS, "independent": False}, True, "not-independent", True), (BAD, True, "issues", True)])
def test_what_an_earlier_review_found(review, joined, status, ok):
    rec = _rec(open_before={**LEFT, "joined": joined}, **({"review": review} if review else {}))
    assert (assessment.review_status(rec), assessment.receipt_ok(rec)) == (status, ok)
    assert (assessment.open_issues(rec) is None) is ok


@pytest.mark.parametrize("more", [{"files_before": {"run": "r0", "files": ["a.py"]}}, {"files_before_error": "x"}])
def test_a_pass_of_one_part_is_no_review_of_the_whole(more):
    rec = _rec(review=PASS, **more)
    said = assessment.assess(rec)
    assert (said["review"], assessment.why_stop(said, ok=True)) == ("part", None)
    assert assessment.review_status(_rec(review=PASS, files_before={})) == "passed"


@pytest.mark.parametrize("left, open_", [(None, False), ({**LEFT, "joined": False}, True), ({**LEFT, "joined": True}, True)])
def test_owed_a_review_the_problems_found_before_keep_it_out(left, open_):
    rec = _rec(open_before=left, review={"verdict": "not-run", "owed": True, "error": "quota"})
    said = assessment.assess(rec)
    assert (said["review"], accept.problems_open(rec, said)) == ("owed", open_)


def test_who_speaks_for_a_job():
    work, ask = _rec("r1", review=BAD, kind="review_failed", ok=False), _rec("r2", mode="read", ts=2.0, resumed_from="r1")
    assert wholejob.speaks([work, ask]) is work
    assert wholejob.speaks([work]) is None and wholejob.speaks([ask]) is None
    for own in ({"state": "running"}, {"ok": False, "kind": "error"}, {"result": {"status": "blocked"}}, {"verdict": {"ok": False}}):
        assert wholejob.speaks([work, {**ask, **own}]) is None, own                     # there is something about the question itself
    assert wholejob.speaks([{**work, "verdict": {"ok": True, "ts": 1.5}}, ask]) is None
    assert wholejob.speaks([{**work, "verdict": {"ok": True, "ts": 2.5}}, ask]) is not None
    assert wholejob.speaks([work, {**work, "run_id": "r3", "kind": "never_began"}, ask]) is work
    assert wholejob.speaks([work, {**ask, "verdict": {"ok": True, "ts": 2.5}}, {**ask, "run_id": "r3", "ts": 3.0}]) is work      # a yes to an answer


@pytest.mark.parametrize("own", [{"ok": False, "kind": "quota"}, {"result": {"status": "blocked"}}, {"verdict": {"ok": False}}])
def test_a_question_that_failed_hides_no_problems(own):
    work, ask = _rec("r1", review=BAD, kind="review_issues"), {**_rec("r2", mode="read", ts=2.0, resumed_from="r1"), **own}
    got = wholejob.whole_of(P, [work, ask])
    assert (assessment.review_status(got), assessment.open_issues(got)["run"], got["run_id"]) == ("issues", "r1", "r2")
    assert {k: got[k] for k in own} == own and "work_run" not in got                    # and it stays what it is itself
    assert wholejob.whole_of(P, [{**work, "review": PASS, "kind": "ok"}, ask]) is ask
    assert wholejob.whole_of(P, [work, {**ask, "state": "running"}]).get("open_before") is None


def test_the_newer_check_counts():
    """A question that ran the check again says how the files are now; what the review found stays."""
    failed = {"cmd": "t", "passed": False, "exit": 1}
    work, ask = _rec("r1", check=failed, kind="check_failed", ok=False), _rec("r2", mode="read", ts=2.0, resumed_from="r1")
    assert wholejob.carried(ask, work)["kind"] == "check_failed"
    got = wholejob.carried({**ask, "check": {**failed, "passed": True, "exit": 0}}, work)
    assert (got["ok"], got["kind"], got["check"]["passed"]) == (True, "ok", True)
    other = wholejob.carried({**ask, "check": {"cmd": "true", "passed": True, "exit": 0}}, work)          # says nothing about that one
    assert (other["ok"], other["kind"], other["check"]) == (False, "check_failed", failed)


def test_a_check_of_its_own_and_a_review_of_one_part():
    rec = _rec(kind="ok_self_checked", review={**PASS, "self_checked": True})
    assert coverage.reviewed_ok(rec) and not coverage.reviewed_ok({**rec, "files_before": {"run": "r0", "files": ["a.py"]}})


def test_a_damaged_record_before_it_fails_no_run():
    record = {"run_id": "r2"}
    wholejob.note_before(P, record, [{**_rec(), "run_id": None, "review": BAD}], {}, None, None)
    assert record["files_before_error"]
    assert assessment.review_status({**_rec("r2", review=PASS), **record}) != "passed"


@pytest.mark.parametrize("more, joined", [({}, True), ({"attempts": [{"agent": "codex"}]}, False)])
def test_a_run_without_a_snapshot_breaks_the_chain_only_if_it_worked(tmp_path, more, joined):
    records = {"r1": _rec("r1", review=BAD), "r2": {**_rec("r2", resumed_from="r1", kind="error", ok=False), **more}}
    record = {"run_id": "r3"}
    with mock.patch.object(wholejob.ledger, "load_run", side_effect=lambda p, rid: records[rid]), \
            mock.patch.object(wholejob, "last_that_ran", side_effect=lambda p, r: r):
        wholejob.note_before(mock.Mock(runs=tmp_path), record, wholejob.work_so_far(None, record, records["r2"], []), {"chain_from": "r1"}, None, None)
    assert record["open_before"]["joined"] is joined


@pytest.mark.parametrize("later, fixed", [
    ({"review_round": 1, "resumed_from": "r1"}, "yes"), ({"review_round": 1, "resumed_from": "r9"}, "unknown"), ({}, "unknown")])
def test_what_is_called_fixed(tmp_path, later, fixed):
    """Only by a review that had that change before it: of its own fix, or of a run whose change begins where it did."""
    runs = [_rec("r1", review=BAD), _rec("r2", review=PASS, ts=2.0, **later)]
    facts = mock.Mock(p=mock.Mock(runs=tmp_path), job=mock.Mock(runs=runs), check="passed")
    facts._joined = lambda *a: apijobs.Facts._joined(facts, *a)
    assert [f["fixed"] for f in apijobs.Facts.findings(facts)] == [fixed]


def test_a_message_answered_in_the_session_is_no_part_of_the_work(tmp_path):
    record = {"run_id": "r2"}
    delegate._note_the_ones_before(None, record, _rec("r1", review=BAD, mode="read"), {"repo": "."}, True)
    assert record == {"run_id": "r2", "files_before": {}}


@pytest.mark.parametrize("stage, open_", [({"stage": "build (fix)", "run": "r2"}, False), ({"stage": "build (fix)", "run": "r1"}, True)])
def test_the_fix_of_a_pipeline_is_reviewed_by_its_next_stage(tmp_path, stage, open_):
    """The second: somebody went on by hand from such a run, whose record has the pipeline's name."""
    p, record = mock.Mock(runs=tmp_path), {"run_id": "r2", "pipeline": {"id": "w-1", **stage}}
    wholejob.note_before(p, record, [_rec("r1", review=BAD)], {"chain_from": "r1"}, lambda *_: {}, review.fix_passed)
    assert bool(record["open_before"]) is open_


def test_problems_known_are_kept_when_what_was_left_cannot_be_told(tmp_path):
    p, bad = Paths(tmp_path), _rec("r1", review=BAD)
    p.runs.mkdir(parents=True)
    record = {"run_id": "r2", "mode": "write"}
    with mock.patch.object(delegate, "_left_by_the_ones_before", side_effect=OSError("git took too long")):
        delegate._note_the_ones_before(p, record, bad, {"repo": "."}, False)
    assert "git took too long" in record["files_before_error"]
    assert record["open_before"]["run"] == "r1"


def test_the_task_of_one_after_a_new_session_that_ccx_began(tmp_path):
    p = Paths(tmp_path)
    for rid, name, text, more in (("r1", "brief.md", "add b.py", {}), ("r2", "follow-up.md", "call it c.py", {"resumed_from": "r1"}),
                                  ("r3", "brief.md", "add b.py\n\nGo on with this task", {"resumed_from": "r2", "fresh_session": True, "went_on": {"n": 1}}),
                                  ("r4", "follow-up.md", "and d.py", {"resumed_from": "r3"})):
        (p.runs / rid).mkdir(parents=True)
        (p.runs / rid / name).write_text(text, encoding="utf-8")
        ledger.write_record(p.runs / rid, {"run_id": rid, **more})
    then = "\n\nAsked after that:\n"
    said = f"add b.py{then}call it c.py"
    assert delegate.all_asked(p, ledger.load_run(p, "r3")) == said
    assert delegate.all_asked(p, ledger.load_run(p, "r4")) == f"{said}{then}and d.py"


@pytest.mark.parametrize("words", ["", "and leave a.py alone"])
def test_the_task_of_one_that_a_person_began_anew_after_ccx_had(tmp_path, words):
    """#2044: neither of the two before it got a session; what ccx told the first of them is not what anybody asked for."""
    p, then = Paths(tmp_path), "\n\nAsked after that:\n"

    def run(rid, name, text, **more):
        (p.runs / rid).mkdir(parents=True)
        (p.runs / rid / name).write_text(text, encoding="utf-8")
        ledger.write_record(p.runs / rid, {"run_id": rid, "mode": "write", **more})
        return ledger.load_run(p, rid)
    run("r1", "brief.md", "add b.py")
    first = run("r2", "follow-up.md", "call it c.py", resumed_from="r1")
    began = run("r3", "brief.md", delegate._restart_brief(p, first, "Go on with this task"), resumed_from="r2", fresh_session="so", went_on={"n": 1})
    last = run("r4", "brief.md", delegate._restart_brief(p, began, words), resumed_from="r3", fresh_session="so")
    said = f"add b.py{then}call it c.py" + (then + words if words else "")
    assert "Go on with this task" in delegate.task_text(p, last)
    assert delegate.all_asked(p, last) == said
    assert delegate.asked_here(p, last, {"chain_broken": "edited"}) == said
    assert delegate.all_asked(p, run("r5", "follow-up.md", "and d.py", resumed_from="r4")) == f"{said}{then}and d.py"
