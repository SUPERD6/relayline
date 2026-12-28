"""The calls of the one interface that only ask (ccx/api.py): real jobs by fake AIs, and made-up records for what is hard to
bring about. Every answer is held against ccx/data/api.json. No model call."""
import contextlib
import json
import os
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from ccx import check_reach, apijobs, apiread, apispec, available, holds, ledger, mcp_jobs, projects, queue, queuecopy, runroot, viewdata
from ccx import api as interface
from ccx.api import Caller
from ccx.config import Paths
from test_adapters import AdapterEnv

SPEC = apispec.load()
ME = Caller("person")


class Api(interface.Api):
    """As a caller that knows that these calls are on trial."""

    def call(self, name, args, caller):
        return super().call(name, {"trial": True, **args} if isinstance(args, dict) else args, caller)


class TestReads(AdapterEnv):
    def setUp(self):
        super().setUp()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        self.p = Paths(self.hub)
        self.api = Api(self.p)

    def ask(self, name, args=None, caller=ME, api=None, **more):
        answer = (api or self.api).call(name, {**(args or {}), **more}, caller)
        self.assertEqual(apispec.answer_faults(SPEC, name, answer), [])
        self.assertTrue(answer["ok"], answer)
        return answer["data"]

    def no(self, code, name, args, caller=ME):
        answer = self.api.call(name, args, caller)
        self.assertFalse(answer["ok"], answer)
        if name in SPEC["calls"]:
            self.assertEqual(apispec.answer_faults(SPEC, name, answer), [])
        self.assertEqual(answer["error"]["code"], code, answer)
        return answer["error"]["say"]

    def go(self, *args, to="codex", mode="write", code=0, **env):
        """A job by a fake AI, to its end."""
        r = self.ccx("run", "--from", "claude" if to == "codex" else "codex", "--to", to, "--tier", "T2", "--new", "--mode", mode, *args, env=env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)["run_id"]

    def record(self, **more):
        rid = ledger.new_run_id(self.p)
        ledger.write_record(self.p.runs / rid, {
            "run_id": rid, "cwd": str(self.work), "to": "codex", "agent": "codex", "tier": "T2", "first_rung": "codex:gpt-x:low", "mode": "write",
            "state": "finished", "ok": True, "kind": None, "review_mode": "auto", "label": f"job {rid}", "caller": "claude",
            "result": {"status": "done", "summary": "added"}, "attempts": [], "ts": time.time() - 90, **more})
        return rid

    def row(self, rid, caller=ME):
        return self.ask("job", {"id": rid}, caller)["job"]

    # ---- real jobs ----

    def test_a_reviewed_change(self):
        rid = self.go("--review", "on", "--check", "exit 0", "add x to a.py", FAKE_WRITE="a.py=x = 1")
        look = self.ask("look")
        row, = look["jobs"]
        self.assertEqual((row["id"], row["state"], row["lane"], row["proof"], row["review"], row["title"]),
                         (rid, "done", "ended", "reviewed", "passed", "add x to a.py"))
        self.assertEqual((row["by"]["agent"], row["reviewer"]["agent"], row["files"], row["in_folder"]), ("codex", "claude", 1, "yes"))
        self.assertGreater(row["ended_at"], row["started_at"] - 1)
        self.assertEqual(look["counts"], {"needs_you": 0, "doing": 0, "reviewing": 0, "ended": 1})
        full = self.ask("job", {"id": rid})
        self.assertEqual(full["asked"], "add x to a.py")
        self.assertEqual((full["files"], full["files_from"]), ([{"path": "a.py"}], "record"))
        self.assertEqual([s["what"] for s in full["steps"]], ["wrote", "checked", "reviewed"])
        self.assertIn("+x = 1", self.ask("text", {"id": rid, "what": "diff"})["text"])
        self.assertEqual(look["spend"]["spent"].get("usd", 0) > 0 or look["spend"]["spent"].get("unpriced", 0) > 0, True)

        before = look["upto"]
        self.assertNotIn("taken", row)
        self.ccx("verify", rid, "--ok", "1", "--note", "good")
        news = self.ask("changes", {"since": before})
        self.assertEqual([(j["id"], j["taken"]) for j in news["jobs"]], [(rid, "yes")])
        self.assertNotEqual(news["jobs"][0]["rev"], row["rev"])
        self.assertEqual(self.ask("job", {"id": rid})["steps"][-1]["what"], "taken")

    def test_a_fix_round_and_a_correction_are_the_same_job(self):
        rid = self.go("--review", "on", "add x to a.py", FAKE_WRITE="a.py=x = 1", FAKE_REVIEW="issues,pass")
        rid = self.rec(rid)["resumed_from"]                              # the command tells of the last round
        row, = self.ask("look")["jobs"]
        self.assertEqual((row["id"], row["proof"]), (rid, "reviewed"))
        rounds = [d.parent.name for d in self.p.runs.glob("*/run.json") if self.rec(d.parent.name).get("resumed_from") == rid]
        self.assertEqual(self.row(rounds[0])["id"], rid)              # the id ccx gave the round means the same job
        full = self.ask("job", {"id": rid})
        self.assertEqual([(f["must"], f["fixed"], f["found_by"]["agent"]) for f in full["findings"]], [(True, "yes", "claude")])
        self.assertEqual([s["what"] for s in full["steps"]], ["wrote", "reviewed", "fixed", "reviewed"])
        self.assertGreater(len(self.ask("text", {"id": rid, "what": "review"})["text"]), 10)

        again = json.loads(self.ccx("resume", rounds[0], "and y", env={"FAKE_WRITE": "b.py=y = 1"}).stdout)["run_id"]
        row, = self.ask("look")["jobs"]
        self.assertEqual(row["id"], rid)
        self.assertEqual(self.row(again)["id"], rid)

    def test_what_others_changed_later_is_not_in_the_jobs_change(self):
        (self.work / "tests").mkdir()
        (self.work / "tests" / "old.txt").write_text("not in git\n", encoding="utf-8")
        (self.work / "a.py").write_text("x = 0\n", encoding="utf-8")
        for args in (["add", "a.py"], ["commit", "-qm", "a"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        rid = self.go("add x to a.py", FAKE_WRITE="new file.py=x = 1")
        diff = lambda **more: self.ask("text", {"id": rid, "what": "diff"}, **more)["text"]
        whole = diff()
        self.assertTrue(whole.lstrip().startswith("--- /dev/null"), whole)
        (self.work / "a.py").write_text("somebody = 2\n", encoding="utf-8")                  # git has it
        (self.work / "mine.py").write_text("theirs = 3\n", encoding="utf-8")                 # git does not
        (self.work / "tests" / "old.txt").write_text("other text\n", encoding="utf-8")
        text = diff()
        self.assertIn("+x = 1", text)
        for theirs in ("somebody", "a.py", "theirs", "mine.py", "old.txt"):
            self.assertNotIn(theirs, text)
        self.assertIn("edited after", text.splitlines()[0])                                  # the same file may be among what was edited
        self.assertIn("改过", diff(lang="zh").splitlines()[0])

    def test_a_new_file_of_the_job_that_was_edited_later_is_told(self):
        rid = self.go("add x to a.py", FAKE_WRITE="new.py=x = 1")
        self.assertNotIn("edited", self.ask("text", {"id": rid, "what": "diff"})["text"])
        (self.work / "new.py").write_text("x = 1\nsomebody = 2\n", encoding="utf-8")            # git has only its name, before and after
        text = self.ask("text", {"id": rid, "what": "diff"})["text"]
        self.assertIn("edited after", text.splitlines()[0])

    def test_a_commit_is_no_edit(self):
        (self.work / "a.py").write_text("x = 0\n", encoding="utf-8")
        git = lambda *args: subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        git("add", "a.py")
        git("commit", "-qm", "a")
        rid = self.go("add x to a.py", FAKE_WRITE="a.py=x = 1")
        git("commit", "-qam", "taken")
        self.assertTrue(self.ask("text", {"id": rid, "what": "diff"})["text"].startswith("diff --git"))

    def test_a_commit_of_a_new_file_is_no_edit(self):
        git = lambda *args: subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        rid = self.go("add x to a.py", FAKE_WRITE="new file.py=x = 1")
        git("add", "new file.py")
        git("commit", "-qm", "taken")
        text = lambda: self.ask("text", {"id": rid, "what": "diff"})["text"]
        self.assertIn("+x = 1", text())
        self.assertTrue(text().lstrip().startswith("diff --git"), text())
        (self.work / "new file.py").write_text("x = 2\n", encoding="utf-8")
        self.assertIn("edited after", text().splitlines()[0])
        git("commit", "-qam", "more")
        self.assertIn("edited after", text().splitlines()[0])

    def test_a_new_file_of_an_older_ccx_that_kept_no_text_of_it(self):
        rid = self.go("add x to a.py", FAKE_WRITE="new.py=x = 1")
        file = self.p.runs / rid / "undo.json"
        snap = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({k: v for k, v in snap.items() if k not in ("end_blobs", "end_ts", "end_stamps")}), encoding="utf-8")
        self.assertIn("not known how the job left", self.ask("text", {"id": rid, "what": "diff"})["text"].splitlines()[0])

    def test_a_new_file_outside_the_jobs_folder_is_named(self):
        for d in ("sub", "shared"):
            (self.work / d).mkdir()
            (self.work / d / "old.py").write_text("x = 0\n", encoding="utf-8")
        for args in (["add", "sub", "shared"], ["commit", "-qm", "a"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        rid = self.go("--cwd", str(self.work / "sub"), "add x", FAKE_WRITE="../shared/new.py=x = 1")
        (self.work / "shared" / "theirs.py").write_text("somebody = 3\n", encoding="utf-8")
        text = lambda **more: self.ask("text", {"id": rid, "what": "diff"}, **more)["text"]
        self.assertIn("shared/new.py", text().splitlines()[0])                      # not an empty change
        self.assertNotIn("+x = 1", text())                                          # whose it is nobody can say for certain
        self.assertNotIn("theirs", text())
        self.assertIn("没进 Git", text(lang="zh"))
        self.assertIn("shared/new.py", self.for_an_ai(rid))

    def for_an_ai(self, rid):
        jobs = SimpleNamespace(p=self.p, _later_edits=lambda rec: "", _apart=mcp_jobs.Jobs._apart)
        return mcp_jobs.Jobs._part(jobs, rid, ledger.load_run(self.p, rid), "diff")

    def test_a_new_file_outside_the_folder_in_a_copy_of_its_own_is_shown(self):
        for d in ("sub", "shared"):
            (self.work / d).mkdir()
            (self.work / d / "old.py").write_text("x = 0\n", encoding="utf-8")
        for args in (["add", "sub", "shared"], ["commit", "-qm", "a"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        copy = Path(ledger.load_run(self.p, self.go("--worktree", "add z", FAKE_WRITE="z.py=z = 1"))["cwd"])
        rid = self.go("--cwd", str(copy / "sub"), "add x", FAKE_WRITE="../shared/new.py=x = 1")
        for text in (self.ask("text", {"id": rid, "what": "diff"})["text"], self.for_an_ai(rid)):
            self.assertIn("+x = 1", text)
            self.assertFalse(text.startswith("("), text)

    def test_an_edit_between_two_rounds_is_told(self):
        rid = self.go("add x to a.py", FAKE_WRITE="a.py=x = 1")
        (self.work / "a.py").write_text("x = 1\nsomebody = 2\n", encoding="utf-8")
        self.ccx("resume", rid, "and y", env={"FAKE_WRITE": "b.py=y = 1"})
        text = self.ask("text", {"id": rid, "what": "diff"})["text"]
        self.assertIn("+y = 1", text)
        self.assertTrue(text.startswith("("), text[:200])

    def test_a_question_of_a_job_at_its_cap_is_answered_with_a_higher_one(self):
        rid = self.record(ok=False, result={"status": "blocked", "summary": "x", "open_questions": ["Which zone?"]},
                          max_usd_cap=1.0, attempts=[{"agent": "codex", "ae_usd": 1.2, "started_at": time.time() - 60}])
        need, = [n for n in self.ask("look")["needs"] if n["kind"] == "question"]
        self.assertNotIn("in_words", need)                               # it would be refused
        self.assertIn("--max-usd", need["yourself"])
        self.assertIn(rid, need["yourself"])

    def test_a_job_that_changed_nothing_has_no_change_of_others(self):
        rid = self.go("look at a.py", code=2)
        (self.work / "mine.py").write_text("theirs = 3\n", encoding="utf-8")
        self.assertEqual(self.ask("text", {"id": rid, "what": "diff"})["text"], "")

    def test_a_change_of_which_the_end_is_not_known_says_so(self):
        rid = self.go("add x to a.py", FAKE_WRITE="a.py=x = 1")
        file = self.p.runs / rid / "undo.json"
        snap = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({k: v for k, v in snap.items() if k != "after"}), encoding="utf-8")
        (self.work / "mine.py").write_text("later = 3\n", encoding="utf-8")
        text = self.ask("text", {"id": rid, "what": "diff"})["text"]
        self.assertIn("not known how the job left", text.splitlines()[0])
        self.assertIn("+x = 1", text)

    def test_rounds_that_began_in_the_same_second(self):
        for n in range(6):                                              # an id says nothing about which came first
            ts = 1798000000 + n * 60
            rids = [self.record(ts=ts)]
            for _ in range(3):
                rids.append(self.record(ts=ts, resumed_from=rids[-1], result={"status": "done", "summary": f"round of {rids[-1]}"}))
            job = self.ask("job", {"id": rids[-1]})
            self.assertEqual((job["job"]["id"], job["said"]), (rids[0], f"round of {rids[2]}"))

    def test_a_question_only_reads(self):
        rid = self.go("what is here?", mode="read")
        row = self.row(rid)
        self.assertEqual((row["proof"], row["review"], row["files"]), ("own_word", "skipped", 0))
        self.assertNotIn("in_folder", row)
        self.assertNotIn("files", self.ask("job", {"id": rid}))

    def test_no_model_is_asked(self):
        self.go("add x", FAKE_WRITE="a.py=x = 1")
        before = len(self.calls())
        self.ask("look")
        with mock.patch.object(available.quotaprobe, "refresh", side_effect=AssertionError("asks a model")):
            self.ask("look", api=Api(self.p))
        self.assertFalse([c for c in self.calls()[before:] if c.get("prompt")])

    # ---- how sure ----

    def test_how_sure_a_result_is(self):
        passed = {"passed": True, "exit": 0, "cmd": "t"}
        by = {"by": "claude:sonnet:medium"}
        for more, state, proof in (
                ({"state": "running", "ccx_pid": os.getpid()}, "running", "not_yet"),
                ({"kind": "refused", "ok": False, "result": None}, "not_started", "not_yet"),
                ({"kind": "interrupted", "ok": False, "result": None}, "interrupted", "unfinished"),
                ({"result": {"status": "partial", "summary": "half"}}, "partial", "unfinished"),
                ({"kind": "check_failed", "ok": False, "check": {**passed, "passed": False}}, "check_failed", "failed"),
                ({"kind": "review_failed", "review": {**by, "verdict": "issues", "issues": ["x"]}}, "review_found_problems", "failed"),
                ({"review": {**by, "verdict": "pass", "independent": False}, "check": passed}, "said_done", "not_reviewed"),
                ({"review": {"verdict": "not-run", "error": "nobody"}, "check": passed}, "said_done", "not_reviewed"),
                ({"review_mode": "off", "check": passed}, "said_done", "not_reviewed"),
                ({"review_mode": None, "check": passed}, "said_done", "not_reviewed"),            # an old record: nobody knows why not
                ({"check": passed}, "said_done", "own_word"),
                ({}, "said_done", "own_word"),
                ({"review": {**by, "verdict": "pass"}}, "done", "reviewed"),
                ({"review": {**by, "verdict": "odd"}}, "said_done", "unknown"),
                ({"mode": "read"}, "said_done", "own_word")):
            with self.subTest(more=more):
                row = self.row(self.record(**more))
                self.assertEqual((row["state"], row["proof"]), (state, proof))

    def test_reviewed_says_nothing_of_tests(self):
        """Two things, said apart; and whether the check runs what was changed is a third, where ccx looked."""
        passed, review = {"passed": True, "exit": 0, "cmd": "t"}, {"by": "claude:sonnet:medium", "verdict": "pass"}
        for more, proof, check, reached in (
                ({"review": review}, "reviewed", "missing", None),
                ({"review": review, "check": passed}, "reviewed", "passed", None),
                ({"review": review, "check": {**passed, "reached": "yes"}}, "reviewed", "passed", "yes"),
                ({"review": review, "check": {**passed, "reached": "no", "weak": check_reach.WEAK, "note": check_reach.NOTE}}, "reviewed", "weak", "no"),
                ({"check": {**passed, "reached": "unknown"}}, "own_word", "passed", "unknown"),
                ({"kind": "check_failed", "ok": False, "check": {**passed, "passed": False, "reached": "yes"}}, "failed", "failed", None)):
            with self.subTest(more=more):
                rid = self.record(**more)
                full = self.ask("job", id=rid)
                self.assertEqual((full["job"]["proof"], full["job"]["check"], full.get("reached")), (proof, check, reached))
                if proof == "reviewed":
                    self.assertNotIn("测试", full["job"]["proof_why"])

    def test_a_review_that_comes_later_and_one_of_each_other(self):
        late = self.record(review={"verdict": "not-run", "owed": True, "waiting_for": "claude"})
        both = self.record(review={"verdict": "pass", "by": "claude", "independent": False, "mutual": True})
        for rid, review, why in ((late, "not_yet", "还没审"), (both, "not_independent", "参与写的")):
            row = self.row(rid)
            self.assertEqual((row["state"], row["lane"], row["review"], row["proof"]), ("said_done", "ended", review, "not_reviewed"), row)
            self.assertIn(why, self.ask("job", {"id": rid, "lang": "zh"})["job"]["proof_why"])
        self.assertEqual(self.ask("job", {"id": both}).get("findings"), [])                  # somebody looked
        self.assertNotIn("why_review", self.ask("job", {"id": both}))
        self.assertNotIn("reviewed", [s["what"] for s in self.ask("job", {"id": late}).get("steps", [])])

    def test_what_the_receipts_say_to_heed(self):
        rid = self.record(paid_overflow="codex: it goes on for money; this run may have cost real money", stay_in_folder="partly: a hook opens more",
                          review={"verdict": "pass", "by": "acme:m", "reviewer_not_proven": "acme: not tried with a real account"})
        self.assertEqual(self.ask("job", {"id": rid})["heed"].split("\n"), [
            "About money: codex: it goes on for money; this run may have cost real money", "acme: not tried with a real account",
            "stay_in_folder is partly: a hook opens more"])
        self.assertNotIn("heed", self.ask("job", {"id": self.record(stay_in_folder="on")}))

    def test_taken_before_it_was_reviewed(self):
        verdict = {"ok": True, "note": "", "ts": time.time()}
        self.assertEqual(self.row(self.record(review={"verdict": "not-run"}, verdict=verdict))["taken"], "unreviewed")
        self.assertNotIn("taken", self.row(self.record(verdict={**verdict, "soft": True})))           # ccx's own guess
        self.assertEqual(self.row(self.record(verdict={**verdict, "ok": False}))["taken"], "no")

    def test_an_undo_that_left_something_is_not_called_undone(self):
        rid = self.record()
        d = self.p.runs / rid
        (d / "undone.json").write_text(json.dumps({"ts": time.time(), "not_undone": ["a.py"]}), encoding="utf-8")
        row = self.row(rid)
        self.assertNotIn("undone", row)
        self.assertEqual(row["in_folder"], "yes")
        step = self.ask("job", {"id": rid})["steps"][-1]
        self.assertEqual((step["what"], step["ok"]), ("undone", False))
        self.assertIn("a.py", step["say"])
        (d / "undone.json").write_text(json.dumps({"ts": time.time(), "not_undone": []}), encoding="utf-8")
        row = self.row(rid)
        self.assertEqual((row["undone"], row["in_folder"]), (True, "no"))
        self.assertNotIn("as_before", row)                     # undone by a ccx that did not compare
        (d / "undone.json").write_text(json.dumps({"ts": time.time(), "not_compared": ["b.sh"], "as_before": False}), encoding="utf-8")
        row, step = self.row(rid), self.ask("job", {"id": rid})["steps"][-1]
        self.assertEqual((row["undone"], "as_before" in row, step["ok"]), (True, False, True))
        self.assertIn("b.sh", step["say"])

    # ---- a job is what went on from it ----

    def test_a_new_task_in_the_same_conversation_is_another_job(self):
        first = self.record()
        follow, other = self.record(resumed_from=first, resume_chain=1), self.record(resumed_from=first, continued=True)
        aside = self.record(resumed_from=first, resume_chain=0, result={"status": "blocked", "summary": "x", "open_questions": ["?"]})
        self.assertEqual({j["id"] for j in self.ask("look")["jobs"]}, {first, other})
        self.assertEqual([self.row(x)["id"] for x in (follow, aside, other)], [first, first, other])
        self.assertEqual(self.row(first)["state"], "said_done")            # a message answered on the side says nothing of the result

    def test_records_that_name_each_other_in_a_ring_end(self):
        a = self.record()
        b = self.record(resumed_from=a, resume_chain=1)
        rec = self.rec(a)
        ledger.write_record(self.p.runs / a, {**rec, "resumed_from": b, "resume_chain": 1})
        self.assertTrue(self.ask("look")["jobs"])

    def test_one_damaged_record_hides_no_other(self):
        good, bad = self.record(), self.record()
        (self.p.runs / bad / "run.json").write_text('{"state": "runn', encoding="utf-8")
        rows = {j["id"]: j for j in self.ask("look", api=Api(self.p))["jobs"]}
        self.assertEqual((rows[good]["state"], rows[bad]["state"], rows[bad]["proof"]), ("said_done", "unreadable", "unknown"))
        self.no("unreadable", "job", {"id": bad})

    def test_strange_values_in_a_record_give_no_invalid_answer(self):
        rid = self.record(check={"cmd": "t", "exit": 0, "passed": True, "tail": "x"}, takeover={"from": "codex", "to": "claude"}, error="e",
                          review={"verdict": "pass", "by": "claude:sonnet:medium", "issues": ["x"]}, verdict={"ok": True, "ts": 1.0, "note": "n"},
                          attempts=[{"agent": "codex", "rung": "codex:g:low", "ae_usd": 0.1}], max_usd={"cap": 1}, session_id="s", max_usd_cap=1)
        whole = self.rec(rid)

        def places(at, before=()):
            for k, v in at.items() if isinstance(at, dict) else enumerate(at):
                yield (*before, k)
                yield from places(v, (*before, k)) if isinstance(v, (dict, list)) else ()
        for *way, last in places(whole):
            for odd in (5, [], {"a": [1]}, None, float("nan")):
                if [*way, last] == ["run_id"]:
                    continue
                rec = at = json.loads(json.dumps(whole))
                for k in way:
                    at = at[k]
                at[last] = odd
                ledger.write_record(self.p.runs / rid, rec)
                for name, args in (("look", {"only": ["jobs"]}), ("job", {"id": rid})):
                    answer = self.api.call(name, args, ME)
                    self.assertEqual(apispec.answer_faults(SPEC, name, answer), [], (way, last, odd))
                    self.assertNotIn("Error", json.dumps(answer.get("error")), (way, last, odd))

    # ---- who is at it, and what waits ----

    def test_a_job_that_changed_hands(self):
        rid = self.record(takeover={"from": "codex", "to": "claude", "why": "cut off"}, model_named=True, attempts=[
            {"agent": "codex", "rung": "codex:gpt-x:low", "ae_usd": 0.1}, {"agent": "claude", "rung": "claude:sonnet:medium", "started_at": 1798000000}])
        row = self.row(rid)
        self.assertEqual(row["moved"], {"from": {"agent": "codex", "model": "gpt-x", "effort": "low"}, "at": 1798000000, "why": "cut off",
                                        "to": {"agent": "claude", "model": "sonnet", "effort": "medium"}, "named": True})
        self.assertEqual((row["by"]["agent"], row["spent"]), ("claude", {"usd": 0.1, "unpriced": 1}))
        self.assertIn("handed_over", [s["what"] for s in self.ask("job", {"id": rid})["steps"]])
        for end, why in (("quota", "out of quota"), ("capacity", "its model was at capacity"), ("error", "stopped midway")):
            rid = self.record(attempts=[{"agent": "codex", "kind": end}, {"agent": "claude"}])             # who took over says it no more
            self.assertEqual(self.row(rid)["moved"], {"from": {"agent": "codex"}, "to": {"agent": "claude"}, "why": why})
        look = self.ask("look")
        rows = {j["id"]: j for j in self.ask("look", lang="zh")["jobs"]}
        self.assertEqual(rows[rid]["moved"]["why"], "中途停了")
        self.assertEqual(self.ask("changes", {"since": look["upto"]})["jobs"], [])                         # the same in two languages

    def test_everyone_who_had_a_job_is_said_to_have_handed_it_on(self):
        rid = self.record(attempts=[{"agent": "codex", "kind": "quota"}, {"agent": "claude", "kind": "error"}, {"agent": "antigravity", "started_at": 1798000000}])
        self.record(resumed_from=rid, review_round=1, hands_before=[{"agent": "codex", "end": "quota"}, {"agent": "claude", "end": "error"}],
                    attempts=[{"agent": "antigravity"}])
        self.assertEqual(self.row(rid)["moved"], {"from": {"agent": "claude"}, "to": {"agent": "antigravity"}, "at": 1798000000, "why": "stopped midway"})
        rows = available.survey(self.p, {}, ask=False, refresh=False, probe=False)["agents"]
        with mock.patch.object(available, "survey", return_value={"agents": [{**r, "usable": "no"} for r in rows]}):
            to = {a["agent"]: a.get("handed_to", {}).get("to", {}).get("agent") for a in self.ask("look", api=Api(self.p))["agents"]}
            self.assertEqual((to["codex"], to["claude"], to["antigravity"]), ("claude", "antigravity", None))
            upto = self.ask("look", api=Api(self.p))["upto"]
            self.assertEqual(self.ask("look", api=Api(self.p), lang="zh")["upto"], upto)                   # another language is no news

    def test_a_login_refused_on_the_way_waits_for_the_person(self):
        """Another AI went on and did the job: the login is still to be put right."""
        def asks(lang="en"):
            return [n for n in self.ask("look", api=Api(self.p), lang=lang)["needs"] if n["kind"] == "sign_in"]
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(asks(), [])
            began = time.time()
            rid = self.go("look", to="claude", mode="read", FAKE_STATUS_CLAUDE="auth")
            refused, last = self.rec(rid)["attempts"]
            self.assertEqual(last["agent"], "codex")
            self.assertTrue(began < refused["login_refused"] < time.time(), refused)       # rounded up it was still to come, and not counted
            need, = asks()
            self.assertIn("claude", need["ask"])
            self.assertIn("log in with its own tool: `claude`", need["yourself"])
            with mock.patch.object(time, "time", return_value=time.time() + 3 * 3600):                     # nobody was there meanwhile
                later, = asks("zh")
                self.assertEqual((later["id"], later["yourself"][:3]), (need["id"], "没登录"))
                self.assertEqual(later["since"], need["since"])
                self.assertLess(abs(later["since"] - self.rec(rid)["ts"]), 60)
            self.go("again", to="claude", mode="read")                                                     # it works again
            self.assertEqual(asks(), [])

    def test_what_to_type_at_a_cap(self):
        def said(lang="en", **more):
            rid = self.record(**{"ok": False, "kind": "max_usd", **more})
            need, = [n for n in self.ask("look", lang=lang)["needs"] if n.get("job") == rid]
            return need["ask"], need["yourself"].replace(rid, "RID")
        usd = {"cap": 1, "spent": 1.2, "stopped_before": "attempt"}
        spent = {"attempts": [{"agent": "codex", "ae_usd": 1.2}], "max_usd_cap": 1}
        self.assertEqual(said(max_usd=usd, **spent)[1], "To raise it, type in a terminal: `ccx resume RID --max-usd 2.2`. 2.2 at the end is the most "
                         "the whole job may cost in USD, what is spent included; put what you want.")
        self.assertIn("`ccx resume RID --max-usd N`。最后的 N 是", said("zh", max_usd=usd)[1])
        tokens = {"cap": 1000, "spent": 1200, "unit": "tokens", "stopped_before": "attempt"}
        self.assertIn("`ccx resume RID --max-tokens N`", said(max_usd=tokens)[1])
        self.assertIn("`ccx resume RID --budget N`", said(kind="over_budget")[1])
        day = {**usd, "day": {"with": ["codex"], "daily_usd": 2, "setting": "run.paid_daily_usd"}}
        ask, do = said(max_usd=day)
        self.assertIn("its part of today's money", ask)
        self.assertEqual(do, "To go on, type in a terminal: `ccx resume RID`. That takes a new part of what is left today; when nothing is, wait until "
                         "tomorrow or raise the setting run.paid_daily_usd.")
        piece = {"label": "q:k1", "parent_run": "q-1"}
        there = runroot.in_folder(str(self.work))                      # in quotes on Windows
        self.assertIn(f"`ccx q{there} run --retry k1 --max-usd 2.2`", said(max_usd=usd, **spent, **piece)[1])
        self.assertIn(f"`ccx q{there} run --retry k1`", said(max_usd=day, attempts=[{"agent": "codex"}], **piece)[1])
        self.assertIn("`ccx resume RID --max-tokens N`", said(max_usd=tokens, **piece)[1])                 # `ccx q run` has no such cap

    def test_a_split_piece_at_its_cap_before_its_first_run(self):
        import shlex
        from ccx import cli

        other = self.work.parent / "other project"
        other.mkdir()
        roots = [self.work.resolve(), other.resolve()]
        projects.save(self.p, {"projects": [{"path": str(root)} for root in roots]})
        for root in roots:
            parent = queue.add(root, "whole", "big")
            piece, = queue.add_split(root, parent, [{"title": "check docs", "brief": "small", "deps": []}])
            queue.update(root, piece, status="blocked", why=queue.STOPPED,
                         cap_hit={"said": "the parent used up its spending cap", "day": False, "usd": 0.5})
        look = self.ask("look", lang="en")
        self.assertEqual(look["jobs"], [])
        self.assertEqual(len({n["id"] for n in look["needs"]}), 2)       # same piece number, different queues
        for root in roots:
            pid = viewdata.project_key(root)
            need, = self.ask("look", lang="en", project=pid)["needs"]
            self.assertEqual((need["kind"], need["project"], need["why"]), ("cap", pid, "check docs"))
            self.assertEqual((need.get("job"), need.get("in_words"), need["options"]), (None, None, []))
            self.assertEqual(need["since"], round(queue.load(root)["items"][piece]["updated"]))
            cmd = need["yourself"].split("`")[1]
            self.assertEqual(cmd, f"ccx q{runroot.in_folder(root)} run --retry {piece} --max-usd 0.5")
            args = cli.parse(shlex.split(cmd)[1:])
            self.assertEqual((args.q_cmd, args.cwd, args.retry, args.max_usd), ("run", str(root), piece, 0.5))
            self.assertIn("0.5 USD applies only to this piece", need["yourself"])
            self.assertIn("parent and other pieces", need["yourself"])
            self.assertNotIn("whole job", need["yourself"])
            zh, = self.ask("look", caller=Caller("ai", "claude", root), lang="zh")["needs"]
            self.assertEqual(zh["id"], need["id"])
            self.assertIn("花费上限", zh["ask"])
            self.assertIn(f"`{cmd}`", zh["yourself"])
            self.assertIn("0.5 美元，只适用于这个子任务", zh["yourself"])
            self.assertIn("父任务和其他子任务的花费不计入", zh["yourself"])
            self.assertNotIn("整件活", zh["yourself"])
        self.no("cannot", "answer", {"need": need["id"], "say": "yes", "request_id": "1"})
        queue.update(other, piece, status="done")
        self.assertIn("needs", self.ask("changes", since=look["upto"])["again"])
        self.assertEqual(self.ask("look", project=viewdata.project_key(other))["needs"], [])

    def test_a_piece_cap_counts_earlier_spending_without_a_current_run(self):
        root = self.work.resolve()
        projects.save(self.p, {"projects": [{"path": str(root)}]})
        piece = queue.add(root, "check docs", "work")["id"]
        # Starting afresh can clear the run of a failed attempt without clearing its cost.
        queue.update(root, piece, failures=1, cost_usd=0.75, run=None, live=None, status="blocked", why=queue.STOPPED,
                     cap_hit={"said": "used up", "usd": 1.25})
        for lang, attempt, spent in (("en", "this attempt", "includes its previous spending"),
                                     ("zh", "这次", "包含它之前的花费")):
            with self.subTest(lang=lang):
                need, = self.ask("look", lang=lang)["needs"]
                self.assertIn(attempt, need["ask"])
                self.assertIn(spent, need["yourself"])
                self.assertIn(f"run --retry {piece} --max-usd 1.25", need["yourself"])

    def test_a_piece_retry_requires_a_readable_queue(self):
        from ccx import viewreader

        root, other = self.work.resolve(), self.work.parent / "other"
        other.mkdir()
        projects.save(self.p, {"projects": [{"path": str(r)} for r in (root, other)]})
        for r in (root, other):
            piece = queue.add(r, r.name, "work")["id"]
            queue.update(r, piece, status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        first = self.ask("look", only=["needs"])
        by = {n["why"]: n for n in first["needs"]}
        self.assertIn("run --retry q1", by[root.name]["yourself"])
        self.assertIn("run --retry q1", by["other"]["yourself"])
        journal = queue.journal(root, self.p)

        def locked(denied, read=open):
            def read_other(path, *args, **kwargs):
                if path == denied:
                    raise PermissionError
                return read(path, *args, **kwargs)
            return read_other

        # An unchanged copy can be served from cache. A fresh reader can open it while the project file is locked.
        for denied, api in ((journal, self.api), (queuecopy.in_project(root), Api(self.p))):
            with self.subTest(denied=denied.name), mock.patch.object(apiread.waiting, "asks", return_value=([], 0)):
                with (mock.patch.object(Path, "read_bytes", locked(denied, Path.read_bytes)),
                      mock.patch.object(viewreader, "open", locked(denied), create=True)):
                    partial = self.ask("look", only=["needs"], api=api)
                self.assertEqual(partial["needs"], [by["other"]])
                self.assertEqual(partial.get("unread"), ["needs"])
                self.assertCountEqual(self.ask("look", only=["needs"], api=api)["needs"], first["needs"])

        # The same reader can return its cached rows when it cannot open the changed journal.
        queue.update(root, "q1", status="done")
        with self.subTest("locked"), mock.patch.object(viewreader, "open", locked(journal), create=True):
            partial = self.ask("look", only=["needs"])
            self.assertEqual(partial.get("unread"), ["needs"])
            self.assertEqual(partial["needs"], [by["other"]])
        recovered = self.ask("look", only=["needs"])
        self.assertNotIn("unread", recovered)
        self.assertEqual(recovered["needs"], [by["other"]])

        # A skipped update could also have changed the cap or settled the piece.
        with queue.journal(other, self.p).open("ab") as f:
            f.write(b'{"ev":"update","id":"q1","status":\n')
        damaged = self.ask("look", only=["needs"])
        self.assertEqual(damaged.get("unread"), ["needs"])
        self.assertEqual(damaged["needs"], [])

    def test_an_unquotable_queue_folder_is_not_a_literal_retry_target(self):
        # An older catalog can list linked worktrees separately. They share a displayed project, but each has a q1.
        key = "sk-" + "a1b2" * 8
        # The chat page displays both "A  B" and "A B" as "A B" in inline code.
        roots = {"main": self.work.resolve(), "side": self.work.parent / "A B", "double": self.work.parent / "A  B",
                 "special": self.work.parent / "docs & tests", "private": self.work.parent / key}
        for name, root in roots.items():
            if name != "main":
                subprocess.run(["git", "worktree", "add", "-q", "--detach", str(root)], cwd=self.work, check=True, capture_output=True)
            piece = queue.add(root, name, "work")["id"]
            self.assertEqual(piece, "q1")
            queue.update(root, piece, status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        projects.save(self.p, {"projects": [{"path": str(root)} for root in roots.values()]})
        for lang, guidance in (("en", "original queue"), ("zh", "原队列")):
            look = self.ask("look", project=viewdata.project_key(self.work), lang=lang)
            by = {n["why"]: n["yourself"] for n in look["needs"]}
            self.assertEqual(set(by), set(roots))
            for name in ("main", "side"):
                self.assertIn(f"`ccx q{runroot.in_folder(roots[name].resolve())} run --retry q1 --max-usd 1.25`", by[name])
            for name in ("double", "special", "private"):
                with self.subTest(lang=lang, queue=name):
                    self.assertNotIn("ccx q", by[name])
                    self.assertNotIn(key, by[name])
                    self.assertIn(guidance, by[name])
                    self.assertIn("q1", by[name])
                    self.assertIn("1.25", by[name])

    def test_an_inaccessible_piece_folder_does_not_hide_other_needs(self):
        main = self.work.resolve()
        side, other = main.parent / "side", main.parent / "other"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(side)], cwd=main, check=True, capture_output=True)
        other.mkdir()
        projects.save(self.p, {"projects": [{"path": str(root)} for root in (side, other)]})
        for root in (side, other):
            piece = queue.add(root, root.name, "work")["id"]
            queue.update(root, piece, status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        rid = self.record(cwd=str(other), ok=False, kind="max_usd", max_usd={"cap": 1, "spent": 1.2})
        is_dir = Path.is_dir

        def check(path):
            if path == denied:
                raise PermissionError
            return is_dir(path)

        # Check the piece reader's own unread flag, independent of the scan for unrelated approvals.
        for denied in (main, side):
            with (self.subTest(denied=denied), mock.patch.object(Path, "is_dir", check),
                  mock.patch.object(apiread.waiting, "asks", return_value=([], 0))):
                look = self.ask("look", only=["needs"], lang="en")
                self.assertEqual(look.get("unread"), ["needs"])
                self.assertIn(rid, [n.get("job") for n in look["needs"]])
                by = {n["why"]: n["yourself"] for n in look["needs"] if not n.get("job")}
                self.assertIn("run --retry q1", by["other"])
                if denied == main:
                    self.assertNotIn("side", by)
                else:
                    self.assertNotIn("ccx q", by["side"])
                    self.assertIn("Do not retry", by["side"])

    def test_a_piece_retry_tracks_the_queue_selected_by_the_cli(self):
        import shlex
        from ccx import cli, queuerules

        main, side = self.work.resolve(), self.work.resolve().parent / "side"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(side)], cwd=main, check=True, capture_output=True)
        for root in (main, side):
            parent = queue.add(root, "whole", "big")
            piece, = queue.add_split(root, parent, [{"title": root.name, "brief": "small", "deps": []}])
            self.assertEqual(piece, "q2")
            queue.update(root, piece, status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        projects.save(self.p, {"projects": [{"path": str(main)}, {"path": str(side)}]})

        def target(hint):
            args = cli.parse(shlex.split(hint.split("`")[1])[1:])
            return queuerules.root_of(args)

        before = self.ask("look")
        hint = next(n["yourself"] for n in before["needs"] if n["why"] == "side")
        self.assertEqual(target(hint), side)
        (main / ".ccx" / "context.md").write_text("main", encoding="utf-8")
        self.assertEqual(target(hint), main)
        for lang, warning in (("en", "Do not retry"), ("zh", "不要重试")):
            by = {n["why"]: n["yourself"] for n in self.ask("look", lang=lang)["needs"]}
            self.assertEqual(target(by[main.name]), main)
            self.assertNotIn("ccx q", by["side"])
            self.assertIn(warning, by["side"])
            self.assertIn("q2", by["side"])
        self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        (side / ".ccx" / "context.md").write_text("side", encoding="utf-8")
        restored = self.ask("look")
        self.assertEqual(target(next(n["yourself"] for n in restored["needs"] if n["why"] == "side")), side)

    def test_a_piece_needs_one_matching_project(self):
        other = self.work.parent / "other"
        other.mkdir()
        piece = queue.add(self.work, "check docs", "brief")["id"]
        queue.update(self.work, piece, status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        with mock.patch.object(viewdata, "project_key", return_value="p0000000001"):
            projects.save(self.p, {"projects": [{"path": str(self.work)}, {"path": str(other)}]})
            for caller in (ME, Caller("ai", "claude", self.work), Caller("ai", "claude", other)):
                with self.subTest(caller=caller.kind):
                    look = self.ask("look", only=["needs"], caller=caller)
                    self.assertEqual(look["needs"], [])
                    self.assertEqual(look["unread"], ["needs"])
            projects.save(self.p, {"projects": [{"path": str(self.work)}]})
            mine = self.ask("look", only=["needs"], caller=Caller("ai", "claude", self.work))
            self.assertEqual([n["why"] for n in mine["needs"]], ["check docs"])
            self.assertNotIn("unread", mine)
            elsewhere = self.ask("look", only=["needs"], caller=Caller("ai", "claude", other))
            self.assertEqual(elsewhere["needs"], [])
            self.assertEqual(elsewhere["unread"], ["needs"])
            rid = self.record(cwd=str(other), ok=False, kind="max_usd", max_usd={"cap": 1, "spent": 1.2})
            with_job = self.ask("look", only=["needs"])
            self.assertEqual([n.get("job") for n in with_job["needs"]], [rid])
            self.assertEqual(with_job["unread"], ["needs"])

    def test_only_a_spending_stop_without_a_run_needs_a_queue_cap_reminder(self):
        root = self.work.resolve()
        rid = self.record(ok=False, kind="max_usd", max_usd={"cap": 1, "spent": 1.2}, label="q:q1", parent_run="q-1")
        hit = {"said": "used up", "day": False, "usd": 2.2}
        for fields in ({"run": rid, "cap_hit": hit}, {}, {"why": "partial", "cap_hit": hit}, {"status": "failed", "cap_hit": hit},
                       {"cap_hit": {"said": "daily limit", "day": True}}, {"cap_hit": {"said": "token limit", "day": False}},
                       {"cap_hit": {"said": "damaged", "usd": "bad"}}, {"cap_hit": {"said": "damaged", "usd": 0}}):
            item = queue.add(root, "piece", "work")
            queue.update(root, item["id"], **{"status": "blocked", "why": queue.STOPPED, **fields})
        need, = self.ask("look")["needs"]
        self.assertEqual((need["kind"], need["job"]), ("cap", rid))

    def test_a_job_whose_folder_is_gone_does_not_go_on(self):
        rid = self.record(cwd=str(self.work / "gone"), result={"status": "blocked", "summary": "x", "open_questions": ["Which?"]})
        self.assertNotIn("go_on", self.row(rid)["can"])
        need, = self.ask("look")["needs"]
        self.assertEqual(need["yourself"], "the folder it worked in is gone")

    def test_money_counts_for_the_day_it_was_spent(self):
        now = ledger.midnight()
        self.p.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.p.ledger.write_text("".join(json.dumps({"run_id": f"r{n}", "ts": ts, "day_ts": day, "ae_by_agent": {"codex": usd}}) + "\n" for n, (ts, day, usd) in
                                         enumerate([(now - 600, now + 1, 3), (now + 1, now - 5, 5)])), encoding="utf-8")
        self.assertEqual(self.ask("look")["spend"]["spent"], {"usd": 3})

    def test_the_known_part_of_a_cut_off_step_is_counted(self):
        """What a stopped step surely cost is a part of what the job cost; that there is more is said beside it."""
        steps = [{"agent": "codex", "ae_usd": 0.5}, {"agent": "codex", "ae_usd": 0.25, "usage_partial": True, "started_at": time.time() - 60}]
        rid = self.record(attempts=steps)
        self.assertEqual(self.row(rid)["spent"], {"usd": 0.75, "unpriced": 1})
        self.record(attempts=steps, state="running", ok=False, result=None, ccx_pid=os.getpid(), ts=max(ledger.midnight() + 1, time.time() - 90))
        self.assertEqual(self.ask("look")["spend"]["spent"], {"usd": 0.75, "unpriced": 2})             # and the step it is at

    def test_a_review_under_way(self):
        rid = self.record(state="running", ok=False, result=None, ccx_pid=os.getpid())
        self.record(state="running", label=f"review:{rid}", caller="ccx-review", ephemeral=True, to="claude", first_rung="claude:sonnet:medium",
                    ccx_pid=os.getpid(), mode="read")
        look = self.ask("look")
        row, = look["jobs"]                                            # the review is no job of its own
        self.assertEqual((row["lane"], row["reviewer"]["agent"], row["review"]), ("reviewing", "claude", "not_yet"))
        self.assertIn("claude is reviewing", row["step"])
        doing = {a["agent"]: a["doing"] for a in look["agents"]}
        self.assertEqual((doing["claude"][0]["part"], doing["codex"]), ("reviews", []))

    def test_what_waits_for_the_person(self):
        asks = self.record(result={"status": "blocked", "summary": "x", "open_questions": ["Which zone?"]})
        cap = self.record(max_usd={"cap": 1, "spent": 1.2, "stopped_before": "attempt"}, ok=False, ts=time.time() - 50)
        long_ago = {"ts": time.time() - 30 * 86400}
        old = self.record(result={"status": "blocked", "summary": "x", "open_questions": ["old"]}, **long_ago)
        others = [self.record(max_usd={"cap": 1, "spent": 1.2, "stopped_before": "attempt"}, ok=False, **long_ago),
                  self.record(result={"status": "blocked", "summary": "x", "open_questions": ["where?"]}, cwd=str(self.work / "gone"), **long_ago)]
        look = self.ask("look")
        needs = {n.get("job"): n for n in look["needs"]}
        self.assertEqual((needs[asks]["kind"], needs[asks]["ask"], needs[cap]["kind"]), ("question", "Which zone?", "cap"))
        self.assertEqual((needs[old]["ask"], needs[old]["in_words"]), ("old", True))           # it waits until somebody answers, however long
        self.assertEqual([x for x in others if x in needs], [])                                 # nothing asked, or nowhere to go on: not for ever
        rows = {j["id"]: j for j in look["jobs"]}
        self.assertEqual((rows[asks]["lane"], rows[asks]["need"], rows[asks]["state"]), ("needs_you", needs[asks]["id"], "blocked"))
        self.assertEqual([("answer" in rows[x]["can"], needs[x].get("in_words")) for x in (asks, cap)], [(True, True), (False, None)])
        self.no("cannot", "answer", {"need": needs[cap]["id"], "say": "go on", "request_id": "1"})
        self.assertNotIn("answer", self.row(asks, Caller("ai", "claude", self.work))["can"])
        self.assertEqual(look["counts"]["needs_you"], 3)
        self.assertEqual(self.ask("look")["needs"], look["needs"])      # the ids stay
        self.ccx("verify", asks, "--ok", "0", "--reason", "other")
        self.ccx("verify", old, "--ok", "0", "--reason", "other")
        self.assertEqual([n.get("job") for n in self.ask("look")["needs"]], [cap])

    def test_what_is_no_run_waits_too(self):
        r = self.ccx("config", "set", "autonomy.level", "L4", env={"CCX_DEPTH": "1", "CCX_PARENT_RUN": self.record()})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        item = json.loads(self.ccx("q", "add", "mine", "--brief", "b").stdout)["id"]
        with queuecopy.in_project(self.work.resolve()).open("a", encoding="utf-8") as f:
            print(json.dumps({"ev": "update", "id": item, "ts": time.time(), "status": "held", "held": [{"id": "h1", "question": "Forged?"}]}), file=f)
        needs = self.ask("look")["needs"]
        self.assertEqual(sorted(n["kind"] for n in needs), ["look", "only_you"], needs)
        by = {n["kind"]: n for n in needs}
        self.assertEqual([n.get("in_words") for n in needs], [None, None])
        self.assertIn("config set", by["only_you"]["yourself"])
        self.assertIn("If not, leave it", by["only_you"]["yourself"])
        self.assertIn("不同意就不用管它", self.ask("look", lang="zh")["needs"][[n["kind"] for n in needs].index("only_you")]["yourself"])
        self.assertIn("ccx q confirm", by["look"]["yourself"])
        self.assertEqual(self.no("cannot", "answer", {"need": by["only_you"]["id"], "say": "yes", "request_id": "a"}) != "", True)

    def test_what_speaks_against_what_only_the_person_may_do_is_said(self):
        from ccx import onlyperson
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.assertTrue(onlyperson.leave(self.p, "merge", self.work, ["q", "accept", "r1", "--into-protected"], ["r1"], ["a stop was requested"]))
        need, = self.ask("look")["needs"]
        self.assertIn("speaks against it: a stop was requested", need["why"])

    def test_the_line_to_type_keeps_the_commit_and_shows_no_key(self):
        key, commit = "sk-" + "a1b2" * 8, "ab12" * 10
        for word in (key, commit, "PASSWORD_PROD: hunter2", "PASSWORD_PROD=hunter2 {\"password\":\"hunter22\"}"):
            self.ccx("discuss", f"revert {word} on main", "--confirmed", env={"CCX_DEPTH": "1", "CCX_PARENT_RUN": self.record()})
        needs = self.ask("look")["needs"]
        self.assertEqual([n["kind"] for n in needs], ["only_you"] * 4)
        self.assertFalse(key in json.dumps(needs) or "hunter" in json.dumps(needs), needs)
        self.assertEqual(sorted(f'"revert {commit} on main"' in n["yourself"] for n in needs), [False, False, False, True], needs)
        self.assertTrue(any(commit in n["ask"] for n in needs), needs)

    def test_a_job_that_was_put_off_says_all_there_is_to_do(self):
        """After the line is typed the job does not begin by itself."""
        line = 'ccx autonomy set L2 --project "example"'
        with mock.patch.object(apiread.waiting, "asks", return_value=([{
                "kind": "job", "id": "r", "title": "Tidy", "why": "", "do": f"if you have not yet, run: {line}, then tell codex to send the job again",
                "need": "job_level", "cmd": line, "look_at": None, "of": None, "url": None, "who": "codex", "at": 1.0,
                "path": str(self.work), "root": self.work, "test": False}], 0)):
            need, = self.ask("look")["needs"]
        self.assertEqual(need["yourself"], f"If you agree, type in a terminal: `{line}` Then, or if you already did, have codex send the same job again: that starts it.")

    def test_the_title_of_an_issue_is_not_called_the_words_of_ccx(self):
        row = {"title": "Which colour?", "do": "answer in the issue x", "cmd": None, "look_at": None, "of": None, "url": None, "who": None, "at": 1.0, "path": None, "root": None, "test": False}
        with mock.patch.object(apiread.waiting, "asks", return_value=([
                {**row, "kind": "issue", "id": "o/r#1", "why": "Fix the footer", "need": "issue"},
                {**row, "kind": "held", "id": "h", "why": "its settings changed", "need": "held_unwritten", "look_at": "x"}], 0)):
            why = [n["why"] for n in self.ask("look", lang="zh")["needs"]]
        self.assertEqual(sorted(why), ["Fix the footer", "ccx 的原话（英文）：its settings changed"])

    def test_a_stop_for_git_settings_is_told_once_with_its_job(self):
        config = self.work / ".git" / "config"
        self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "x",
                 env={"FAKE_WRITE": f"{config}={config.read_text(encoding='utf-8')}[core]\n\tpager = other\n"})
        look = self.ask("look")
        need, = look["needs"]
        self.assertEqual((need["kind"], need["job"], look["jobs"][0]["need"], look["jobs"][0]["lane"]), ("look", look["jobs"][0]["id"], need["id"], "needs_you"))
        self.assertIn("ccx held", need["yourself"])
        self.assertIn(need["project"], [x["id"] for x in look["projects"]])
        rec = ledger.load_run(self.p, look["jobs"][0]["id"])            # it ended with a question of its own: both are told
        ledger.write_record(self.p.runs / rec["run_id"], {**rec, "result": {"status": "blocked", "open_questions": ["Which zone?"]}})
        needs = self.ask("look", api=Api(self.p))["needs"]
        self.assertEqual((sorted(n["kind"] for n in needs), {n["job"] for n in needs}), (["look", "question"], {rec["run_id"]}))
        # nothing goes on before they have looked, so the row names that, whichever is older, and offers no answer
        asks = next(n for n in needs if n["kind"] == "question")
        stop, = holds.holds()
        for at in (time.time() - 3600, time.time() + 3600):
            os.utime(stop["file"], (at, at))
            look = self.ask("look", api=Api(self.p))
            self.assertEqual((look["jobs"][0]["need"], "answer" in look["jobs"][0]["can"]), (need["id"], False))
            self.assertEqual([n.get("in_words") for n in look["needs"]], [None, None])
        self.no("cannot", "answer", {"need": asks["id"], "say": "the shop's", "request_id": "1"})

    # ---- who asks ----

    def test_an_ai_sees_its_own_project_only(self):
        other = self.work.parent / "other"
        (other / ".git").mkdir(parents=True)
        mine, theirs = self.record(), self.record(cwd=str(other), state="running", ccx_pid=os.getpid())
        ai = Caller("ai", "claude", self.work)
        look = self.ask("look", caller=ai)
        self.assertEqual(([j["id"] for j in look["jobs"]], len(look["projects"]), look["counts"]["doing"]), ([mine], 1, 0))
        self.assertNotIn(theirs, json.dumps(look))
        self.assertEqual(self.no("not_found", "job", {"id": theirs}, ai), self.no("not_found", "job", {"id": "20200101-000000-aaaa"}, ai))
        self.no("not_found", "text", {"id": theirs, "what": "answer"}, ai)
        self.no("not_allowed", "look", {"project": viewdata.project_key(other)}, ai)
        news = self.ask("changes", {"since": "x.0"}, ai)
        self.assertNotIn(theirs, json.dumps(news))
        self.assertEqual({j["id"] for j in self.ask("look")["jobs"]}, {mine, theirs})
        self.assertEqual([j["id"] for j in self.ask("look", project=viewdata.project_key(other))["jobs"]], [theirs])
        self.no("not_found", "look", {"project": "p-none"})

    def test_no_button_that_does_not_work_yet(self):
        rid = self.record()
        self.assertEqual(apiread.Reads(self.p).job({"id": rid}, ME)["job"]["can"], [])
        self.assertEqual(self.row(rid)["can"], ["accept", "go_on"])
        self.assertEqual(self.row(rid, Caller("ai", "claude", self.work))["can"], ["accept"])
        with self.assertRaises(ValueError):
            Caller("ai")

    def test_keys_are_blacked_out(self):
        key = "sk-ant-api03-" + "a1B2" * 12
        rid = self.record(label=f"use {key}", error=f"token={key}", ok=False, kind="error", result={"status": "failed", "summary": f"said {key}"},
                          check={"cmd": f"t --token {key}", "exit": 1, "passed": False, "tail": key}, verdict={"ok": False, "note": key, "ts": 1.0})
        told = [self.ask("look"), self.ask("job", {"id": rid}), *(self.ask("text", {"id": rid, "what": w}) for w in ("answer", "check", "review"))]
        self.assertNotIn(key, json.dumps(told))

    def test_a_new_way_to_number_the_rows_leaves_the_end_of_a_job_where_it_was(self):
        """An update of ccx may work `rev` out in another way: then every row counts as changed at the next look."""
        began = time.time() - 6 * 3600
        rid = self.record(ts=began, attempts=[{"rung": "codex:gpt-x:low", "agent": "codex", "started_at": began, "seconds": 60}])
        with mock.patch("ccx.apiread.time.time", return_value=began + 100):
            before = self.row(rid)
        rev = apijobs.Facts.rev
        with mock.patch.object(apijobs.Facts, "rev", lambda f: rev(f) + "-new"):
            after = self.row(rid)
        self.assertEqual((before["changed_at"], before["ended_at"]), (round(began + 100), round(began + 60)))
        self.assertGreater(after["changed_at"], before["changed_at"] + 3600)
        self.assertEqual(after["ended_at"], before["ended_at"])

    def test_one_that_broke_off_after_a_change_of_hands_ended_when_it_was_closed(self):
        began = time.time() - 6 * 3600
        rid = self.record(ts=began, ok=False, kind="interrupted", result=None, attempts=[
            {"rung": "codex:gpt-x:low", "agent": "codex", "started_at": began, "seconds": 60},
            {"rung": "claude:sonnet:low", "agent": "claude", "seconds": 7200, "recovered": True}])      # as recover.close_dead writes it
        lock = self.p.runs / rid / "final.lock"
        lock.write_text("{}", encoding="utf-8")
        os.utime(lock, (began + 7300, began + 7300))
        self.assertEqual(self.row(rid)["ended_at"], round(began + 7300))
        beat = self.p.runs / rid / "beat"                  # the computer went down: the end was written hours later, when somebody looked
        beat.write_text("", encoding="utf-8")
        os.utime(beat, (began + 5000, began + 5000))
        self.assertEqual(self.row(rid)["ended_at"], round(began + 5000))

    def test_one_that_was_stopped_before_its_ai_began_ended_with_the_stop(self):
        began = time.time() - 600
        rid = self.record(ts=began, ok=False, kind="user_stopped", result=None)
        for name, at in (("beat", began), ("final.lock", began + 41)):
            (self.p.runs / rid / name).write_text("{}", encoding="utf-8")
            os.utime(self.p.runs / rid / name, (at, at))
        with mock.patch("ccx.apiread.time.time", return_value=began + 40):
            apiread.Seen(self.p).note_came(rid, "stop", "page")
        full = self.ask("job", {"id": rid})
        self.assertEqual((full["job"]["ended_at"], [(s["what"], s["who"]) for s in full["steps"]]), (round(began + 41), [("stopped", "page")]))

    def test_two_versions_of_ccx_do_not_tell_each_other_of_changes_for_ever(self):
        """#2029: an older page that is still open makes the same rows in another way."""
        both = [apiread.Seen(self.p), apiread.Seen(self.p)]
        both[1].form = "older"

        def note(n, value, since=None):
            return both[n].note([("jobs", {"a": ("p", [n, value]), "b": ("p", [n, 0])}, True)], since)
        upto = [note(n, 1)[1] for n in (0, 1)]
        for _ in range(3):
            for n in (0, 1):
                self.assertEqual(note(n, 1, upto[n])[1:], (upto[n], []))
                self.assertEqual(both[n].upto(), upto[n])
        for n in (0, 1):                                   # a change is told to each of them once
            _, now, news = note(n, 2, upto[n])
            self.assertEqual(([k for _, k, _ in news], note(n, 2, now)[2]), (["a"], []))
        self.assertIsNone(note(1, 2, upto[0])[2])          # where the other stood says nothing here: all of it again
        for form in "vwxyz":                               # those of long ago go
            both[1].form = form
            note(1, 2)
        with contextlib.closing(both[0]._db()) as db:
            self.assertEqual({x for x, in db.execute("SELECT form FROM noted")}, set("wxyz"))

    def held_worktrees(self, *names):
        from ccx import decisions

        main = self.work.resolve()
        linked = [main.parent / name for name in names]
        for root in linked:
            subprocess.run(["git", "worktree", "add", "-q", "--detach", str(root)], cwd=main, check=True, capture_output=True)
        cat = projects.scan([str(main.parent)])
        entry, = cat["projects"]
        self.assertEqual(Path(entry["path"]), main)
        self.assertCountEqual([Path(w["path"]) for w in entry["worktrees"]], linked)
        projects.save(self.p, cat)
        for root in linked:
            piece = queue.add(root, root.name, "work")
            self.assertEqual(decisions.hold(root, piece["id"], "Which colour?", "blue,red")["id"], "q1.1")
        return cat, linked

    def test_catalog_worktree_questions_stay_with_their_queues(self):
        import shlex
        from ccx import cli, decisions, queuerules

        main = self.work.resolve()
        cat, (left, right) = self.held_worktrees("left side", "right")
        before = self.ask("look")
        self.assertEqual(before["jobs"], [])
        pid = viewdata.project_key(main)
        self.assertEqual([(r["id"], r["folder"]) for r in before["projects"]], [(pid, str(main))])
        self.assertEqual(len({n["id"] for n in before["needs"]}), 2)
        by = {n["why"]: n for n in before["needs"]}
        for root in (left, right):
            need = by[root.name]
            self.assertEqual((need["project"], need["kind"], need["ask"]), (pid, "question", "Which colour?"))
            self.assertNotIn("job", need)
            cmd = need["yourself"].split("`")[1]
            args = cli.parse(shlex.split(cmd)[1:])
            self.assertEqual((args.q_cmd, queuerules.root_of(args)), ("decide", root))
            self.assertIn("decide q1.1 ", cmd)
        self.assertCountEqual(self.ask("look", caller=Caller("ai", "claude", left))["needs"], before["needs"])
        self.assertEqual(self.ask("look", caller=Caller("ai", "claude", self.hub))["needs"], [])

        # An older catalog lists worktrees separately. A duplicate must not repeat a question.
        entry, = cat["projects"]
        for rows in ([{"path": str(d)} for d in (main, left, right)], [entry, {"path": str(left)}, {"path": str(main)}]):
            projects.save(self.p, {"projects": rows})
            self.assertCountEqual(self.ask("look", project=pid)["needs"], before["needs"])
        projects.save(self.p, cat)
        self.ask("answer", need=by[left.name]["id"], option="blue", request_id="answer-left")
        self.assertEqual(queue.load(left)["items"]["q1"]["questions"][0]["answer"], "blue")
        self.assertEqual(decisions.held(queue.load(right))["q1"]["id"], "q1.1")
        self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        self.assertEqual(self.ask("look", project=pid)["needs"], [by[right.name]])

    def test_only_current_questions_of_the_worktree_can_be_answered(self):
        from ccx import viewreader

        _, (left, right) = self.held_worktrees("left", "right")
        with mock.patch.object(apiread.waiting, "asks", return_value=([], 0)):
            before = self.ask("look", only=["needs"])
            other, = [n for n in before["needs"] if n["why"] == "right"]
            # A line the repository added is not a decision ccx asked for.
            with queuecopy.in_project(left).open("a", encoding="utf-8", newline="") as f:
                f.write(json.dumps({"ev": "update", "ts": time.time(), "id": "q1", "questions": []}) + "\n")
            self.assertCountEqual(self.ask("look", only=["needs"])["needs"], before["needs"])
            journal = queue.journal(left, self.p)

            def denied(path, *args, **kwargs):
                if path == journal:
                    raise PermissionError
                return open(path, *args, **kwargs)

            # A reader can return a cached question after a write if the changed file cannot be opened.
            queue.update(left, "q1", questions=[])
            with mock.patch.object(viewreader, "open", denied, create=True):
                partial = self.ask("look", only=["needs"])
            self.assertEqual(partial.get("unread"), ["needs"])
            self.assertEqual(partial["needs"], [other])
            # A malformed question or one pointing at another piece must not hide a valid one, or become a command.
            for bad in ([None], [{"id": "q2.1", "question": "Which?", "options": []}]):
                queue.update(left, "q1", questions=bad)
                partial = self.ask("look", only=["needs"])
                self.assertEqual(partial.get("unread"), ["needs"])
                self.assertEqual(partial["needs"], [other])

    def test_bad_worktree_entries_do_not_hide_the_other_queues(self):
        from ccx import decisions

        main = self.work.resolve()
        cat, (left, right) = self.held_worktrees("left", "right")
        entry, = cat["projects"]
        other = main.parent / "other"
        other.mkdir()
        decisions.hold(other, queue.add(other, "other", "work")["id"], "Not here?", None)
        # No rescan of the neighbourhood, even a sibling added to Git after the scan.
        extra = main.parent / "extra"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(extra)], cwd=main, check=True, capture_output=True)
        entry["also_at"] = [str(extra)]
        entry["worktrees"] = [None, {}, {"path": []}, {"path": str(other)}, {"path": extra.name},
                              {"path": str(main.parent / "gone")}, {"path": str(main) + "\0"},
                              *entry["worktrees"], {"path": str(left)}]
        projects.save(self.p, cat)
        is_dir = Path.is_dir

        def denied(path):
            if path == right:
                raise PermissionError
            return is_dir(path)

        # The unrelated scan for approvals can read every queue with a copy already. Check just the API's queue readers.
        with (contextlib.chdir(main.parent), mock.patch.object(apiread.waiting, "asks", return_value=([], 0)),
              mock.patch.object(queue, "from_events", wraps=queue.from_events) as read, mock.patch.object(Path, "is_dir", denied)):
            partial = self.ask("look", only=["needs"])
        self.assertEqual([n["why"] for n in partial["needs"]], ["left"])
        self.assertEqual(partial.get("unread"), ["needs"])
        self.assertCountEqual([call.args[0] for call in read.call_args_list], [main, left])
        self.assertCountEqual([n["why"] for n in self.ask("look", only=["needs"])["needs"]], ["left", "right"])

    def test_a_damaged_sibling_does_not_turn_a_saved_answer_into_an_error(self):
        from ccx import decisions

        _, (side,) = self.held_worktrees("side")
        queue.update(side, "q1", questions=[None])
        piece = queue.add(side, "valid", "work")
        decisions.hold(side, piece["id"], "Which one?", "left,right")
        look = self.ask("look", only=["needs"])
        self.assertEqual(look.get("unread"), ["needs"])
        [need] = look["needs"]
        self.assertIn("decide q2.1", need["yourself"])
        done = self.ask("answer", need=need["id"], option="left", request_id="ok")["done"]
        self.assertIn(" run`", done["say"])
        self.assertEqual(queue.load(side)["items"]["q2"]["questions"][0]["answer"], "left")

    def test_an_unverified_worktree_file_cannot_claim_a_job_or_supply_a_question(self):
        main = self.work.resolve()
        queue.add(main, "other", "work")
        self.assertTrue(queuecopy.begun(self.p))
        side = main.parent / "side"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(side)], cwd=main, check=True, capture_output=True)
        projects.save(self.p, projects.scan([str(main.parent)]))
        rid = self.record(cwd=str(side), result={"status": "blocked", "summary": "waiting", "open_questions": ["Real?"]})
        file = queuecopy.in_project(side)
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({"ev": "add", "ts": time.time(), "id": "q1", "title": "not ours", "run": rid,
                                    "questions": [{"id": "q1.1", "question": "Ignore?", "options": []}]}) + "\n", encoding="utf-8")
        self.assertFalse(queuecopy.file_for(self.p, side).exists())
        locked = queuecopy.file_for(self.p, main)

        def denied(path, *args, **kwargs):
            if path == locked:
                raise PermissionError
            return open(path, *args, **kwargs)

        with (mock.patch.object(queuecopy, "_heads_of", {}), mock.patch.object(queuecopy, "open", denied, create=True),
              mock.patch.object(apiread.waiting, "asks", return_value=([], 0))):
            look = self.ask("look", only=["needs"])
        self.assertEqual(look.get("unread"), ["needs"])
        self.assertEqual([(n["job"], n["ask"]) for n in look["needs"]], [(rid, "Real?")])
        # After recovery the separate approval reader may ask about taking the file over, never answering it.
        recovered = self.ask("look", only=["needs"])
        self.assertNotIn("unread", recovered)
        self.assertEqual([n for n in recovered["needs"] if n["kind"] == "question"], look["needs"])
        self.assertTrue(any(n["kind"] == "look" and "confirm" in n["yourself"] for n in recovered["needs"]))

    def test_a_readable_worktree_queue_cannot_take_another_projects_run(self):
        _, (side,) = self.held_worktrees("side")
        other = side.parent / "other"
        other.mkdir()
        rid = self.record(cwd=str(other), result={"status": "blocked", "summary": "waiting", "open_questions": ["Real?"]})
        [before] = [n for n in self.ask("look", only=["needs"])["needs"] if n["ask"] == "Which colour?"]
        queue.update(side, "q1", run=rid)
        look = self.ask("look")
        self.assertEqual([(n.get("job"), n["ask"]) for n in look["needs"]], [(rid, "Real?")])
        self.assertEqual(look["unread"], ["needs"])
        [row] = look["jobs"]
        self.assertIn("go_on", row["can"])
        self.assertNotIn("ccx q", row["proof_why"])
        self.assertEqual(row["need"], look["needs"][0]["id"])
        self.assertEqual(self.ask("look", caller=Caller("ai", "claude", side))["needs"], [])
        self.no("changed", "answer", {"need": before["id"], "option": "blue", "request_id": "old"})

    def test_a_queue_cannot_resume_another_checkouts_attempt_or_report_it_merged(self):
        main = self.work.resolve()
        _, (side,) = self.held_worktrees("side")
        copy = main / ".ccx" / "worktrees" / "one"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(main), label="q:q1", parent_run="q-1")
        queue.update(side, "q1", tries=[{"run": rid, "why": "stopped"}])
        self.assertIn("go_on", self.row(rid)["can"])
        queue.update(side, "q1", run=rid, worktree=str(copy), status="done", merged="abc")
        self.assertEqual(self.row(rid)["in_folder"], "no")
        queue.add(main, "mine", "work")
        queue.update(main, "q1", run=rid, worktree=str(copy), status="done", merged="abc")
        self.assertEqual(self.row(rid)["in_folder"], "yes")

    def test_only_the_owning_worktree_can_claim_a_shared_run_number(self):
        _, (left, right) = self.held_worktrees("left", "right")
        rid = self.record(cwd=str(right), label="q:q1", parent_run="q-1",
                          result={"status": "blocked", "summary": "waiting", "open_questions": ["Which colour?"]})
        for root in (left, right):
            queue.update(root, "q1", run=rid)
        look = self.ask("look")
        [need], [row] = look["needs"], look["jobs"]
        self.assertEqual(look["unread"], ["needs"])
        self.assertEqual(need["job"], rid)
        for text in (need["yourself"], row["proof_why"]):
            self.assertIn(runroot.in_folder(right), text)
        self.assertNotIn("go_on", row["can"])
        queue.update(right, "q1", run=None)
        self.assertIn("go_on", self.row(rid)["can"])

    def test_two_pieces_claiming_a_run_without_a_piece_label_are_ambiguous(self):
        from ccx import decisions

        _, (side,) = self.held_worktrees("side")
        rid = self.record(cwd=str(side), result={"status": "blocked", "summary": "waiting", "open_questions": ["Real?"]})
        decisions.hold(side, queue.add(side, "another", "work")["id"], "Another?", None)
        for i in ("q1", "q2"):
            queue.update(side, i, run=rid)
        look = self.ask("look")
        self.assertEqual(look["unread"], ["needs"])
        self.assertEqual([(n["job"], n["ask"]) for n in look["needs"]], [(rid, "Real?")])
        self.assertIn("go_on", look["jobs"][0]["can"])

    def test_a_run_in_a_private_copy_still_finds_its_linked_queue(self):
        _, (side,) = self.held_worktrees("side")
        projects.save(self.p, {"projects": []})
        copy = side.parent / ".ccx-worktrees" / side.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), label="q:q1", asked_in=str(side), parent_run="q-1",
                          result={"status": "blocked", "summary": "waiting", "open_questions": ["Which colour?"]})
        queue.update(side, "q1", run=rid, worktree=str(copy))
        look = self.ask("look")
        [need], [row] = look["needs"], look["jobs"]
        self.assertEqual((need["job"], need["project"]), (rid, viewdata.project_key(self.work.resolve())))
        self.assertIn(f"ccx q{runroot.in_folder(side)} decide q1.1", need["yourself"])
        self.assertNotIn("go_on", row["can"])
        self.assertNotIn("unread", look)

    def test_accept_rechecks_the_run_and_checkout_before_using_or_printing_a_command(self):
        from ccx import queuerules

        main = self.work.resolve()
        _, (side,) = self.held_worktrees("side")
        queue.add(main, "other piece", "work")
        for root in (main, side):
            copy = root.parent / ".ccx-worktrees" / root.name / "attempt"
            copy.mkdir(parents=True)
            rid = self.record(cwd=str(copy), asked_in=str(root), label="q:q1", parent_run="q-1")
            queue.update(root, "q1", run=rid, worktree=str(copy), status="done", questions=[])
        row = self.row(rid)

        def take(request):
            out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": request}, ME)
            self.assertEqual(out["error"]["code"], "cannot", out)
            return out["error"]

        context = main / ".ccx" / "context.md"
        with (mock.patch("ccx.accept.as_it_ended") as check, mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "--into-protected"}) as launch):
            context.write_text("main", encoding="utf-8")
            self.assertEqual(queuerules.root_of(SimpleNamespace(cwd=str(side))), main)
            self.assertNotIn("next", take("wrong"))
            launch.assert_not_called()
            context.unlink()
            check.side_effect = lambda *args: context.write_text("main", encoding="utf-8")
            self.assertNotIn("next", take("changed"))
            launch.assert_not_called()
            context.unlink()
            check.side_effect = None
            hint = take("right")["next"]
            self.assertEqual(launch.call_args.args[2:], ("q", "accept", rid, "--cwd", str(side)))
            self.assertIn(f"ccx q accept {rid}", hint)
            self.assertIn(str(side), hint)
            launch.reset_mock()
            check.side_effect = lambda *args: queue.update(side, "q1", run=None)
            self.assertNotIn("next", take("another"))
            launch.assert_not_called()
            # With the link already gone, this must not silently turn into a standalone copy-back.
            with mock.patch("ccx.filemoves.take", return_value=1) as copy_back:
                self.assertNotIn("next", take("lost"))
                copy_back.assert_not_called()
                launch.assert_not_called()

    def test_accepting_an_adopted_run_requires_the_same_queue_association(self):
        _, (side,) = self.held_worktrees("side")
        copy = side.parent / ".ccx-worktrees" / side.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(side), label="manual")
        queue.update(side, "q1", run=rid, adopted=True, worktree=str(copy), status="done", questions=[])
        before = self.row(rid)
        queue.update(side, "q1", run=None)
        with (mock.patch("ccx.filemoves.take", return_value=1) as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={"accepted": True}) as merge):
            out = self.api.call("accept", {"job": rid, "seen": before["rev"], "ok": True,
                                           "request_id": "old-association"}, ME)
            take.assert_not_called()
            merge.assert_not_called()
            self.assertEqual(out["error"]["code"], "changed", out)

    def test_accept_retries_the_queue_check_for_a_copy_given_from_a_subfolder(self):
        self.retry_adoption(in_subproject=False)

    def test_accept_retries_the_subprojects_own_check_in_its_queue_folder(self):
        self.retry_adoption(in_subproject=True)

    def retry_adoption(self, *, in_subproject):
        import sys

        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        root = pkg if in_subproject else main
        if in_subproject:
            (pkg / ".ccx").mkdir()
            (pkg / ".ccx" / "context.md").write_text("package", encoding="utf-8")
            (pkg / "README.md").write_text("package", encoding="utf-8")
            catalog = projects.scan([str(main), str(pkg)])
            projects.save(self.p, catalog)
            self.assertIn(pkg, {Path(e["path"]) for e in catalog["projects"]})
        subprocess.run(["git", "switch", "-qc", "work"], cwd=main, check=True, capture_output=True)
        check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.path.exists(\'bad.txt\'))"'
        rid = self.go("--cwd", str(pkg), "--worktree", "--check", check, "--review", "off", "add a file", FAKE_WRITE="a.py=x")
        self.assertEqual(Path(self.rec(rid)["asked_in"]), pkg)
        (root / "bad.txt").write_text("x", encoding="utf-8")
        for args in (["add", "bad.txt"], ["commit", "-qm", "break the joint check"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        self.assertTrue(self.j("q", "accept", rid, "--cwd", str(root), code=2)["rolled_back"])
        [piece] = queue.load(root)["items"].values()
        self.assertTrue(piece["adopted"] and piece["run"] == rid and not piece.get("merged"))
        row = self.row(rid)
        with mock.patch("ccx.filemoves.take", return_value=1) as take:
            out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": "again"}, ME)
            self.assertEqual(take.call_count, 0)
        self.assertEqual(out["error"]["code"], "cannot", out)
        self.assertFalse((main / "a.py").exists())
        (root / "bad.txt").unlink()
        subprocess.run(["git", "commit", "-qm", "restore the joint check", "--", "bad.txt"], cwd=root, check=True, capture_output=True)
        self.ask("accept", job=rid, seen=self.row(rid)["rev"], ok=True, request_id="fixed")
        self.assertTrue(queue.load(root)["items"][piece["id"]]["merged"])
        self.assertEqual((main / "a.py").read_text(), "x")

    def test_competing_and_unreadable_subproject_adoptions_block_both_paths(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(pkg), label="manual")
        for root in (main, pkg):
            queue.add(root, "adopted", "work")
            queue.update(root, "q1", run=rid, adopted=True, worktree=str(copy), status="done")
        for damage in ("both", "broken"):
            if damage == "broken":
                queue.update(main, "q1", run=None, worktree=None)
                with queue.journal(pkg, self.p).open("ab") as journal:
                    journal.write(b'{"ev":"update","id":"q1","status":\n')
            with (self.subTest(damage=damage), mock.patch("ccx.accept.as_it_ended"),
                  mock.patch("ccx.filemoves.take", return_value=1) as take,
                  mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "not accepted"}) as merge):
                row = self.row(rid)
                out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": damage}, ME)
                self.assertEqual((take.call_count, merge.call_count), (0, 0))
                self.assertEqual(out["error"]["code"], "cannot", out)
                self.assertNotIn("accept", row["can"])

    def test_a_second_queue_claim_during_accept_stops_the_subproject_merge(self):
        from ccx import decisions

        main = self.work.resolve()
        pkg = main / "pkg"
        (pkg / ".ccx").mkdir(parents=True)
        (pkg / ".ccx" / "context.md").write_text("package", encoding="utf-8")
        child = pkg / "child"
        child.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(child), label="manual")

        def adopt(root):
            queue.add(root, "adopted", "work")
            queue.update(root, "q1", run=rid, adopted=True, worktree=str(copy), status="done")

        adopt(pkg)
        other = queue.add(pkg, "not listed", "work")
        decisions.hold(pkg, other["id"], "Another job?", "a,b")
        self.assertEqual(self.ask("look", only=["needs"])["needs"], [])
        row = self.row(rid)
        self.assertEqual(row["project"], viewdata.project_key(main))
        self.no("not_found", "job", {"id": rid}, Caller("ai", "claude", pkg))
        with (mock.patch("ccx.accept.as_it_ended", side_effect=lambda *_: adopt(main)) as check,
              mock.patch("ccx.filemoves.take", return_value=1) as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "not accepted"}) as merge):
            self.no("cannot", "accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": "racing"})
            check.assert_called_once()
            self.assertEqual(check.call_args.args[1], pkg)
            take.assert_not_called()
            merge.assert_not_called()

    def test_another_listed_subproject_must_prove_the_same_checkout_to_accept(self):
        main = self.work.resolve()
        source, target, separate, late = (main / d for d in ("source", "receiving", "other", "late"))
        for root in (source, target, separate, late):
            root.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=separate, check=True)
        projects.save(self.p, {"projects": [{"path": str(root)} for root in (main, target, separate, late)]})
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(source), label="manual")

        def adopt(root):
            queue.add(root, "adopted", "work")
            queue.update(root, "q1", run=rid, adopted=True, worktree=str(copy), status="done")

        adopt(target)
        adopt(separate)
        with (mock.patch("ccx.accept.as_it_ended") as check, mock.patch("ccx.filemoves.take", return_value=1) as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "refused"}) as merge):
            out = self.api.call("accept", {"job": rid, "seen": self.row(rid)["rev"], "ok": True, "request_id": "listed"}, ME)
            self.assertEqual(take.call_count, 0)
            self.assertEqual(merge.call_args.args[2:], ("q", "accept", rid, "--cwd", str(target)))
            self.assertEqual(out["error"]["code"], "cannot", out)
            check.side_effect = lambda *_: adopt(late)
            self.no("cannot", "accept", {"job": rid, "seen": self.row(rid)["rev"], "ok": True, "request_id": "late"})
            self.assertEqual(check.call_count, 2)
            self.assertEqual(merge.call_count, 1)
            take.assert_not_called()

    def test_accept_passes_unquotable_paths_as_arguments_but_never_as_hints(self):
        _, roots = self.held_worktrees("docs & tests", "two  spaces")
        for root in roots:
            copy = root.parent / ".ccx-worktrees" / root.name / "attempt"
            copy.mkdir(parents=True)
            rid = self.record(cwd=str(copy), asked_in=str(root), label="q:q1", parent_run="q-1")
            queue.update(root, "q1", run=rid, worktree=str(copy), status="done", questions=[])
            row = self.row(rid)
            with (self.subTest(root=root.name), mock.patch("ccx.accept.as_it_ended"),
                  mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "--into-protected"}) as merge):
                out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": rid}, ME)
                self.assertEqual(merge.call_count, 1)
                self.assertEqual(merge.call_args.args[2:], ("q", "accept", rid, "--cwd", str(root)))
                self.assertEqual(out["error"]["code"], "cannot", out)
                self.assertNotIn("next", out["error"])

    def test_adopted_copies_share_one_bounded_git_lookup_only_during_a_read(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        for n in range(3):
            copy = main.parent / ".ccx-worktrees" / main.name / str(n)
            copy.mkdir(parents=True)
            rid = self.record(cwd=str(copy), asked_in=str(pkg), label="manual")
            i = queue.add(main, "adopted", "work")["id"]
            queue.update(main, i, run=rid, adopted=True, worktree=str(copy), status="done", merged="abc")
        processes = SimpleNamespace(run=mock.Mock(wraps=subprocess.run), DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired)
        with mock.patch("ccx.queueruns.subprocess", processes):
            for calls in (1, 2):
                self.assertEqual([j["in_folder"] for j in self.ask("look")["jobs"]], ["yes"] * 3)
                self.assertEqual(processes.run.call_count, calls)
                self.assertGreater(processes.run.call_args.kwargs.get("timeout", 0), 0)
            processes.run.side_effect = subprocess.TimeoutExpired("git", 20)
            timed_out = self.ask("look")
            self.assertEqual(processes.run.call_count, 3)
            self.assertIn("needs", timed_out["unread"])
            self.assertTrue(all("accept" not in j["can"] for j in timed_out["jobs"]))
            processes.run.side_effect = None
            self.assertEqual([j["in_folder"] for j in self.ask("look")["jobs"]], ["yes"] * 3)

    def test_a_subproject_keeps_its_live_attempt_on_a_failed_git_lookup(self):
        from ccx import queueruns

        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), label="q:q1", asked_in=str(pkg), parent_run="q-1")
        it = {"id": "q1", "live": rid, "updated": time.time()}
        for why in (PermissionError("busy"), subprocess.TimeoutExpired("git", 20), None):
            with self.subTest(why=why), mock.patch("ccx.queueruns.subprocess.run", side_effect=why,
                                                   return_value=subprocess.CompletedProcess([], 128, "", "failed")):
                unread = []
                self.assertEqual(queueruns.item_runs(self.p, pkg, it, unread), [])
                self.assertEqual(unread, [rid])
        unread = []
        [rec] = queueruns.item_runs(self.p, pkg, it, unread)
        self.assertEqual((rec["run_id"], unread), (rid, []))

    def test_a_subproject_can_retry_its_own_adoption_after_a_previous_merge_in_the_checkout(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        (pkg / ".ccx").mkdir()
        (pkg / ".ccx" / "context.md").write_text("package", encoding="utf-8")
        (pkg / "README.md").write_text("test", encoding="utf-8")
        projects.save(self.p, projects.scan([str(main), str(pkg)]))
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        first = self.record(cwd=str(copy), asked_in=str(main), label="manual")
        second = self.record(cwd=str(copy), asked_in=str(main), label="manual", resumed_from=first)
        for root, rid in ((main, first), (pkg, second)):
            i = queue.add(root, "adopted", "work")["id"]
            queue.update(root, i, run=rid, worktree=str(copy), adopted=True, status="done")
        for case in ("both open", "same run", "retry"):
            queue.update(main, "q1", merged=None if case == "both open" else "abc",
                         run=second if case == "same run" else first)
            with (self.subTest(case=case), mock.patch("ccx.filemoves.take") as take,
                  mock.patch("ccx.accept.as_it_ended") as check,
                  mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "check failed"}) as merge):
                row = self.row(first)
                self.no("cannot", "accept", {"job": first, "seen": row["rev"], "ok": True, "request_id": case.replace(" ", "-")})
                take.assert_not_called()
                if case == "retry":
                    self.assertIn("accept", row["can"])
                    self.assertEqual(merge.call_args.args[2:], ("q", "accept", second, "--cwd", str(pkg)))
                else:
                    check.assert_not_called()
                    merge.assert_not_called()

    def test_a_later_adoption_retries_only_after_the_earlier_round_was_merged(self):
        main = self.work.resolve()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        first = self.record(cwd=str(copy), asked_in=str(main), label="manual")
        second = self.record(cwd=str(copy), asked_in=str(main), label="manual", resumed_from=first)
        for rid in (first, second):
            i = queue.add(main, "adopted", "work")["id"]
            queue.update(main, i, run=rid, worktree=str(copy), adopted=True, status="done")
        for case in ("two open", "older still open", "same run", "retry"):
            queue.update(main, "q1", merged="abc" if case in ("same run", "retry") else None,
                         run=second if case == "same run" else first)
            queue.update(main, "q2", merged="def" if case == "older still open" else None)
            with (self.subTest(case=case), mock.patch("ccx.filemoves.take") as take,
                  mock.patch("ccx.accept.as_it_ended") as check,
                  mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "check failed"}) as merge):
                row = self.row(first)
                self.no("cannot", "accept", {"job": first, "seen": row["rev"], "ok": True, "request_id": case.replace(" ", "-")})
                take.assert_not_called()
                if case == "retry":
                    self.assertIn("accept", row["can"])
                    self.assertEqual(check.call_args.args[2]["id"], "q2")
                    self.assertEqual(merge.call_args.args[2:], ("q", "accept", second, "--cwd", str(main)))
                else:
                    check.assert_not_called()
                    merge.assert_not_called()

    def test_a_hand_labelled_copy_can_be_accepted_without_a_queue(self):
        rid = self.go("--worktree", "--label", "q:abc", "--review", "off", "add x", FAKE_WRITE="a.py=x")
        row = self.row(rid)
        self.assertIn("accept", row["can"])
        self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="standalone")
        self.assertEqual((self.work / "a.py").read_text(), "x")

    def test_a_hand_labelled_copy_stays_readable_after_a_retry(self):
        rid = self.go("--worktree", "--label", "q:q1", "--review", "off", "add x",
                      FAKE_STATUS="blocked_then_done", FAKE_WRITE="a.py=x")
        rec = self.rec(rid)
        self.assertEqual((rec["queue_dispatch_id"], rec["dispatch_id"]), (rid, rid + ".2"))
        self.assertEqual([a["dispatch_id"] for a in rec["attempts"]], [rid, rid + ".2"])
        row = self.row(rid)
        self.assertIn("accept", row["can"])
        self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="retry")
        self.assertEqual((self.work / "a.py").read_text(), "x")

    def test_only_a_matching_dispatch_can_continue_a_copy_in_a_subproject(self):
        from ccx import apistart

        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        common = dict(cwd=str(copy), asked_in=str(pkg), label="q:q1")
        first = self.record(**common, parent_run="q-1")
        middle = self.record(**common, resumed_from=first)
        last = self.record(**common, resumed_from=middle)
        local = apistart.in_folder(self.p, pkg, {}, 2.0)["line"]
        self.assertTrue(local._ours(last))
        original = self.rec(middle)
        for change in (dict(run_id="different"), dict(label="q:q2"), dict(cwd=str(copy.with_name("other"))),
                       dict(asked_in=str(main)), dict(continued=True), dict(resume_chain=0),
                       dict(resumed_from=last), dict(resumed_from="../missing"), dict(resumed_from="missing")):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / middle, {**original, **change})
                self.assertFalse(local._ours(last))
        (self.p.runs / middle / "run.json").write_text("{", encoding="utf-8")
        self.assertFalse(local._ours(last))
        self.no("unreadable", "job", {"id": last})
        self.assertEqual(next(row["can"] for row in self.ask("look")["jobs"] if row["id"] == last), [])

    def queue_copy(self, name):
        main = self.work.resolve()
        folder = main / name
        (folder / ".ccx").mkdir(parents=True)
        (folder / ".ccx" / "context.md").write_text("package", encoding="utf-8")
        copy = main.parent / ".ccx-worktrees" / main.name / name
        copy.mkdir(parents=True)
        self.assertEqual(queue.add(folder, "a piece", "work")["id"], "q1")
        fields = dict(cwd=str(copy), asked_in=str(folder), label="q:q1", task_id="q1", parent_run=f"q-{name}")
        rid = self.record(**fields)
        ledger.write_record(self.p.runs / rid, {**self.rec(rid), "dispatch_id": rid, "queue_dispatch_id": rid})
        return rid, fields

    def test_a_new_queue_runner_can_resume_only_the_same_piece_in_the_same_copy(self):
        from ccx import apistart

        first, a = self.queue_copy("a")
        other, b = self.queue_copy("b")
        local = apistart.in_folder(self.p, Path(a["asked_in"]), {}, 2.0)["line"]
        foreign = Caller("ai", "claude", Path(b["asked_in"]))
        resumed = self.record(**{**a, "parent_run": "q-new"}, resumed_from=first, resume_chain=1, review_round=0)
        good = {**self.rec(resumed), "dispatch_id": resumed, "queue_dispatch_id": resumed}
        ledger.write_record(self.p.runs / resumed, good)
        self.assertEqual(self.row(resumed)["id"], first)
        self.assertTrue(local._ours(resumed))
        for change in (dict(resumed_from=other), dict(resumed_from=None), dict(cwd=b["cwd"]),
                       dict(asked_in=b["asked_in"]), dict(queue_dispatch_id=first)):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / resumed, {**good, **change})
                self.no("not_found", "job", {"id": resumed}, foreign)
                self.no("unreadable", "job", {"id": resumed})
                self.assertFalse(local._ours(resumed))

    def test_the_selected_fix_is_checked_before_a_subproject_can_resume_it(self):
        from ccx import apistart

        first, a = self.queue_copy("a")
        other, b = self.queue_copy("b")
        for rid in (first, other):
            ledger.write_record(self.p.runs / rid, {**self.rec(rid), "session_id": "s", "kind": "review_issues"})
        fix = self.record(**a, review_round=1, resumed_from=first, review_of=first, resume_chain=1, queue_dispatch_id=first)
        good = {**self.rec(fix), "dispatch_id": fix}
        ledger.write_record(self.p.runs / fix, good)
        local = apistart.in_folder(self.p, Path(a["asked_in"]), {}, 2.0)["line"]
        foreign = apistart.in_folder(self.p, Path(b["asked_in"]), {}, 2.0)["line"]
        self.assertEqual(local._record(first)[0]["run_id"], fix)
        for room, parent, change in ((foreign, other, dict(review_of=other)), (local, first, dict(cwd=b["cwd"])),
                                     (local, first, dict(asked_in=b["asked_in"])), (local, first, dict(queue_dispatch_id=other)),
                                     (local, first, dict(task_id="q2")), (local, first, dict(dispatch_id=first))):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / fix, {**good, **change})
                with self.assertRaises(mcp_jobs.Rejected):
                    room._record(parent)
                self.no("unreadable", "job", {"id": fix})
                self.assertFalse(local._ours(fix))

    def test_a_queue_fix_must_belong_to_its_original_dispatch_and_copy(self):
        from ccx import apistart

        main = self.work.resolve()
        first, a = self.queue_copy("a")
        other, b = self.queue_copy("b")
        fix = self.record(**a, review_round=1, resumed_from=first, resume_chain=1, queue_dispatch_id=first)
        fixed = {**self.rec(fix), "dispatch_id": fix}
        ledger.write_record(self.p.runs / fix, fixed)
        last = self.record(**a, review_round=2, resumed_from=fix, resume_chain=2, queue_dispatch_id=first)
        ledger.write_record(self.p.runs / last, {**self.rec(last), "dispatch_id": last})
        local = apistart.in_folder(self.p, main / "a", {}, 2.0)["line"]
        self.assertTrue(local._ours(last))
        self.assertEqual(self.row(last)["id"], first)
        foreign = Caller("ai", "claude", main / "b")
        self.assertEqual(self.row(other, foreign)["id"], other)
        standalone = self.record(cwd=a["cwd"], asked_in=a["asked_in"])
        for change in (dict(resumed_from=other), dict(resumed_from=standalone), dict(queue_dispatch_id=other), dict(cwd=b["cwd"]),
                       dict(resume_chain=0), dict(queue_dispatch_id=None),
                       dict(asked_in=b["asked_in"]), dict(parent_run=b["parent_run"]), dict(resumed_from=None)):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / fix, {**fixed, **change})
                self.no("not_found", "job", {"id": fix}, foreign)
                self.no("unreadable", "job", {"id": last})
                self.assertFalse(local._ours(last))

    def test_a_subproject_checks_the_dispatch_of_each_attempt_and_handoff(self):
        from ccx import apistart

        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        common = dict(cwd=str(copy), asked_in=str(pkg), task_id="q1")
        first = self.record(**common, label="q:q1", parent_run="q-1")
        attempts = [{"dispatch_id": first + suffix} for suffix in ("", ".2", ".3")]
        start = {**self.rec(first), "attempts": attempts, "dispatch_id": first + ".3", "queue_dispatch_id": first}
        ledger.write_record(self.p.runs / first, start)
        middle = self.record(**common, label="next", resumed_from=first, went_on_from={"run": first, "agent": "codex"})
        last = self.record(**common, label="next", resumed_from=middle)
        local = apistart.in_folder(self.p, pkg, {}, 2.0)["line"]
        self.assertTrue(local._ours(first))
        self.assertTrue(local._ours(last))
        self.assertEqual(self.row(last)["id"], first)
        for change in (dict(dispatch_id="foreign.3"), dict(dispatch_id=first + ".2"), dict(dispatch_id=first + ".4"),
                       dict(queue_dispatch_id="another"), dict(attempts=[*attempts[:2], {"dispatch_id": "foreign.3"}])):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / first, {**start, **change})
                self.assertFalse(local._ours(last))
        ledger.write_record(self.p.runs / first, start)
        handoff = self.rec(middle)
        for change in (dict(went_on_from=None), dict(went_on_from={"run": last}), dict(asked_in=str(main)), dict(task_id="q2"),
                       dict(cwd=str(copy.with_name("other"))), dict(dispatch_id="foreign.2")):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / middle, {**handoff, **change})
                self.assertFalse(local._ours(last))
        ledger.write_record(self.p.runs / middle, handoff)
        ledger.write_record(self.p.runs / first, {**start, "state": "running", "attempts": attempts[:2], "current": {"n": 2}})
        self.assertTrue(local._ours(last))

    def test_a_hand_piece_number_does_not_grant_a_subproject_access_or_bypass_adoption(self):
        from ccx import apistart

        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        rid = self.go("--worktree", "--cwd", str(pkg), "--label", "q:q1", "--review", "off", "add x", FAKE_WRITE="a.py=x")
        self.assertFalse(apistart.in_folder(self.p, pkg, {}, 2.0)["line"]._ours(rid))
        self.assertEqual(self.row(rid)["project"], viewdata.project_key(main))
        i = queue.add(main, "adopted", "work")["id"]
        queue.update(main, i, run=rid, worktree=self.rec(rid)["cwd"], adopted=True, status="done")
        with (mock.patch("ccx.filemoves.take") as take, mock.patch("ccx.accept.as_it_ended"),
              mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "not merged"}) as merge):
            self.no("cannot", "accept", {"job": rid, "seen": self.row(rid)["rev"], "ok": True, "request_id": "adopted"})
            take.assert_not_called()
            self.assertEqual(merge.call_args.args[2:], ("q", "accept", rid, "--cwd", str(main)))

    def test_an_older_copy_without_a_runner_still_requires_its_queue(self):
        main = self.work.resolve()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), label="q:q1")
        i = queue.add(main, "older", "work")["id"]
        queue.update(main, i, run=rid, worktree=str(copy), status="done", merged="abc")
        self.assertEqual(self.row(rid)["in_folder"], "yes")
        queue.update(main, i, run=None, merged=None)
        self.assertNotIn("go_on", self.row(rid)["can"])
        with mock.patch("ccx.filemoves.take") as take, mock.patch("ccx.apidoes.Does._ccx") as merge:
            self.no("cannot", "accept", {"job": rid, "seen": self.row(rid)["rev"], "ok": True, "request_id": "lost"})
            take.assert_not_called()
            merge.assert_not_called()

    def test_an_unreadable_or_ambiguous_adoption_never_means_standalone(self):
        _, (side, other) = self.held_worktrees("side", "other")
        copy = side.parent / ".ccx-worktrees" / side.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(side), label="manual")
        queue.update(side, "q1", run=rid, adopted=True, worktree=str(copy), status="done", questions=[])
        queue.add(side, "duplicate", "work")
        queue.update(side, "q2", run=rid, adopted=True, worktree=str(copy), status="done")
        for damage in ("duplicate", "nested", "journal"):
            if damage == "nested":
                queue.update(side, "q2", run=None, worktree=None)
                nested = side / "nested"
                nested.mkdir()
                subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
                ledger.write_record(self.p.runs / rid, {**self.rec(rid), "asked_in": str(nested)})
            if damage == "journal":
                ledger.write_record(self.p.runs / rid, {**self.rec(rid), "asked_in": str(side)})
                with queue.journal(side, self.p).open("ab") as journal:
                    journal.write(b'{"ev":"update","id":"q1","status":\n')
            with (self.subTest(damage=damage), mock.patch("ccx.filemoves.take", return_value=1) as take,
                  mock.patch("ccx.apidoes.Does._ccx", return_value={"accepted": True}) as merge):
                row = self.row(rid)
                out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True, "request_id": damage}, ME)
                self.assertEqual(take.call_count, 0)
                merge.assert_not_called()
                self.assertEqual(out["error"]["code"], "cannot", out)
        # Only a damaged queue of this copy can make its ownership uncertain.
        free = copy.parent.parent / other.name / "free"
        free.mkdir(parents=True)
        run = self.record(cwd=str(free), asked_in=str(other), label="manual")
        with (mock.patch("ccx.filemoves.take", return_value=1) as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={})):
            self.ask("accept", job=run, seen=self.row(run)["rev"], ok=True, request_id="elsewhere")
            take.assert_called_once()

    def test_the_adoption_and_checkout_are_rechecked_before_moving_files(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), asked_in=str(pkg), label="manual")
        before = self.row(rid)

        def adopt(*args, **kwargs):
            queue.add(main, "adopted", "work")
            queue.update(main, "q1", run=rid, adopted=True, worktree=str(copy), status="done")

        def separate(*args):
            subprocess.run(["git", "init", "-q"], cwd=pkg, check=True)

        with (mock.patch("ccx.filemoves.take", return_value=1) as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={"accepted": True}) as merge):
            with mock.patch("ccx.stillthere.not_wanted_back", side_effect=adopt):
                self.no("cannot", "accept", {"job": rid, "seen": before["rev"], "ok": True, "request_id": "adopt"})
            known = self.row(rid)
            self.assertNotEqual(before["rev"], known["rev"])
            with mock.patch("ccx.accept.as_it_ended", side_effect=separate):
                self.no("cannot", "accept", {"job": rid, "seen": known["rev"], "ok": True, "request_id": "nested"})
            take.assert_not_called()
            merge.assert_not_called()
        unclear = self.row(rid)
        self.assertNotIn(unclear["rev"], (before["rev"], known["rev"]))
        self.assertNotIn("accept", unclear["can"])

    def test_a_numeric_run_id_may_already_name_a_different_piece(self):
        _, (side,) = self.held_worktrees("side")
        copy = side.parent / ".ccx-worktrees" / side.name / "attempt"
        copy.mkdir(parents=True)
        queue.add(side, "another piece", "work")
        (self.p.runs / "1").mkdir(parents=True)
        with mock.patch.object(ledger, "new_run_id", return_value="1"):
            rid = self.record(cwd=str(copy), asked_in=str(side), label="q:q2", parent_run="q-2")
        queue.update(side, "q2", run=rid, worktree=str(copy), status="done", questions=[])
        row = self.row(rid)
        with (mock.patch("ccx.accept.as_it_ended"),
              mock.patch("ccx.apidoes.Does._ccx", return_value={"accepted": False}) as merge):
            out = self.api.call("accept", {"job": rid, "seen": row["rev"], "ok": True,
                                           "request_id": "ambiguous-number"}, ME)
            merge.assert_not_called()
            self.assertEqual(out["error"]["code"], "cannot", out)
            self.assertNotIn("next", out["error"])

    def test_a_single_queue_piece_cannot_claim_a_standalone_job_by_number(self):
        _, (side,) = self.held_worktrees("side")
        rid = self.record(cwd=str(side), label="standalone",
                          result={"status": "blocked", "summary": "waiting", "open_questions": ["Real?"]})
        queue.update(side, "q1", run=rid)
        look = self.ask("look")
        self.assertEqual([(n["job"], n["ask"]) for n in look["needs"]], [(rid, "Real?")])
        self.assertEqual(look["unread"], ["needs"])
        self.assertIn("go_on", look["jobs"][0]["can"])
        copy = side.parent / ".ccx-worktrees" / side.name / "attempt"
        copy.mkdir(parents=True)
        manual = self.record(cwd=str(copy), label="standalone", asked_in=str(side))
        queue.update(side, "q1", run=manual, worktree=str(copy), status="done", merged="abc")
        self.assertEqual(self.row(manual)["in_folder"], "no")
        queue.update(side, "q1", adopted=True)
        self.assertEqual(self.row(manual)["in_folder"], "yes")

    def listed_subproject_copy(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        (pkg / ".ccx").mkdir(parents=True)
        (pkg / ".ccx" / "context.md").write_text("package", encoding="utf-8")
        (pkg / "README.md").write_text("package", encoding="utf-8")
        projects.save(self.p, projects.scan([str(main)]))
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        return main, pkg, copy

    def test_an_older_copy_matches_only_one_listed_subproject_before_an_answer(self):
        self.older_copy_answer(parent_run="q-1")

    def test_an_older_copy_without_parent_run_also_needs_one_matching_queue(self):
        self.older_copy_answer()

    def test_an_older_live_attempt_neither_belongs_to_the_checkout_nor_proves_its_queue(self):
        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), label="q:q1")
        for root in (main, pkg):
            queue.add(root, "same number", "work")
        for link in (dict(live=rid, tries=[]), dict(live=None, tries=[{"run": rid, "why": "stopped"}])):
            with self.subTest(link=link):
                # v0.8.2 wrote live first and only recorded run and worktree on completion.
                queue.update(pkg, "q1", status="doing", run=None, **link)
                for root in (main, pkg):
                    self.no("not_found", "job", {"id": rid}, Caller("ai", "claude", root))
                self.no("unreadable", "job", {"id": rid})
                self.assertEqual(self.ask("look")["jobs"][0]["can"], [])
        queue.update(pkg, "q1", status="done", run=rid, worktree=str(copy), tries=[])
        before = self.row(rid)
        self.assertEqual(before["project"], viewdata.project_key(pkg))
        with (mock.patch("ccx.accept.as_it_ended", side_effect=lambda *_: queue.update(main, "q1", status="doing", live=rid)),
              mock.patch("ccx.apidoes.Does._ccx", return_value={"accepted": True}) as merge):
            self.no("cannot", "accept", {"job": rid, "seen": before["rev"], "ok": True, "request_id": "conflict"})
            merge.assert_not_called()
        self.no("unreadable", "job", {"id": rid})

    def test_a_live_number_alone_cannot_hold_a_standalone_copy(self):
        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), asked_in=str(main), label="manual")
        queue.add(pkg, "other piece", "work")
        queue.update(pkg, "q1", status="doing", live=rid)
        with mock.patch("ccx.filemoves.take", return_value=1) as take:
            self.ask("accept", job=rid, seen=self.row(rid)["rev"], ok=True, request_id="manual")
            take.assert_called_once()

    def test_a_queue_resume_of_an_older_copy_needs_one_matching_run_and_copy(self):
        from ccx import decisions

        main, pkg, copy = self.listed_subproject_copy()
        first = self.record(cwd=str(copy), label="q:q1")
        rid = self.record(cwd=str(copy), label="q:q1", parent_run="q-new", task_id="q1", review_round=0,
                          resumed_from=first, resume_chain=1, result={"status": "blocked", "open_questions": ["Blue?"]})
        good = {**self.rec(rid), "dispatch_id": rid, "queue_dispatch_id": rid}
        ledger.write_record(self.p.runs / rid, good)
        self.no("not_found", "job", {"id": first}, Caller("ai", "claude", main))
        decisions.hold(pkg, queue.add(pkg, "piece", "work")["id"], "Blue?", "blue,red")
        queue.update(pkg, "q1", run=rid, worktree=str(copy), tries=[{"run": first, "why": "stopped"}])
        [need] = self.ask("look")["needs"]
        self.assertEqual((need["job"], need["project"]), (first, viewdata.project_key(pkg)))
        self.assertNotIn("go_on", self.row(rid)["can"])
        self.no("not_found", "job", {"id": first}, Caller("ai", "claude", main))
        for change in (dict(cwd=str(copy.with_name("wrong"))), dict(asked_in=str(pkg)), dict(task_id="q2"),
                       dict(label="q:q2", task_id="q2"), dict(queue_dispatch_id=first), dict(dispatch_id=first),
                       dict(review_of=first), dict(review_round=1, queue_dispatch_id=first),
                       dict(went_on_from={"run": first})):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / rid, {**good, **change})
                self.no("unreadable", "job", {"id": rid})
                self.assertEqual(self.ask("look")["needs"], [])
        # A message on the side has no job of its own. Neither id can stand for a queue resume.
        ledger.write_record(self.p.runs / rid, {**good, "resume_chain": 0})
        self.no("not_found", "job", {"id": rid})
        self.no("unreadable", "job", {"id": first})
        self.assertEqual(self.ask("look")["needs"], [])
        queue.update(pkg, "q1", tries=[])
        self.no("not_found", "job", {"id": first}, Caller("ai", "claude", main))
        ledger.write_record(self.p.runs / rid, good)
        queue.add(main, "same number", "work")
        queue.update(main, "q1", run=first, worktree=str(copy))
        self.no("unreadable", "job", {"id": first})
        self.no("changed", "answer", {"need": need["id"], "option": "blue", "request_id": "two"})
        queue.update(main, "q1", run=None)
        self.assertTrue(self.ask("answer", need=need["id"], option="blue", request_id="one")["done"]["did"])

    def older_copy_answer(self, **runner):
        from ccx import decisions

        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), label="q:q1", **runner,
                          result={"status": "blocked", "summary": "waiting", "open_questions": ["Which colour?"]})
        if not runner:  # A queue before parent_run was recorded already kept its dispatch.
            ledger.write_record(self.p.runs / rid, {**self.rec(rid), "task_id": "q1", "dispatch_id": rid, "queue_dispatch_id": rid})
        decisions.hold(pkg, queue.add(pkg, "pkg piece", "work")["id"], "Which colour?", "blue,red")
        queue.update(pkg, "q1", run=rid, worktree=str(copy))
        look = self.ask("look")
        [row] = look["jobs"]
        self.assertNotIn("go_on", row["can"])
        [need] = look["needs"]
        self.assertEqual((need["job"], need["project"], row["project"]), (rid, viewdata.project_key(pkg), viewdata.project_key(pkg)))
        self.assertIn(f"ccx q{runroot.in_folder(pkg)} decide q1.1", need["yourself"])
        self.assertNotIn("unread", look)
        self.assertEqual(self.ask("look", caller=Caller("ai", "claude", main))["jobs"], [])

        with mock.patch("ccx.queueruns._top", side_effect=PermissionError("busy")):
            uncertain = self.ask("look")
            self.assertEqual(uncertain["needs"], [])
            self.assertNotIn("go_on", uncertain["jobs"][0]["can"])
        with mock.patch("ccx.queueruns._top", return_value=str(pkg)):  # a separate nested checkout
            self.no("not_found", "job", {"id": rid}, Caller("ai", "claude", pkg))
            self.no("not_found", "job", {"id": rid}, Caller("ai", "claude", main))
            self.assertEqual(self.ask("look")["needs"], [])
        queue.update(pkg, "q1", worktree=str(copy.with_name("wrong")))
        self.no("changed", "answer", {"need": need["id"], "option": "red", "request_id": "old"})
        self.assertIsNotNone(queue.open_question(queue.load(pkg)["items"]["q1"]))
        queue.update(pkg, "q1", worktree=str(copy))
        queue.add(main, "same number", "work")
        queue.update(main, "q1", run=rid, worktree=str(copy))
        ambiguous = self.ask("look")
        self.assertIn("needs", ambiguous["unread"])
        self.assertNotIn("go_on", ambiguous["jobs"][0]["can"])
        self.assertEqual(ambiguous["needs"], [])
        self.no("unreadable", "go_on", {"job": rid, "seen": ambiguous["jobs"][0]["rev"], "request_id": "twice"})
        queue.update(main, "q1", run=None)
        self.assertTrue(self.ask("answer", need=need["id"], option="blue", request_id="pkg")["done"]["did"])
        self.assertIsNone(queue.open_question(queue.load(pkg)["items"]["q1"]))

    def test_continuing_an_older_copy_needs_its_current_queue_owner(self):
        from ccx import apistart, mcp_jobs

        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), label="q:q1")
        for root in (main, pkg):
            queue.add(root, "same number", "work")
        line = apistart.in_folder(self.p, pkg, {}, 2.0)["line"]
        self.assertFalse(line._ours(rid))       # a handwritten label
        queue.update(pkg, "q1", run=rid, worktree=str(copy), status="done")
        self.assertTrue(line._ours(rid))
        self.assertFalse(mcp_jobs.Jobs._ours(line, rid))
        queue.update(main, "q1", live=rid, status="doing")
        self.assertFalse(line._ours(rid))
        queue.update(main, "q1", live=None, status="todo")
        queue.update(pkg, "q1", status="doing", live=rid)
        self.assertFalse(line._ours(rid))       # only the queue can continue the piece
        queue.update(pkg, "q1", live=None, status="done", worktree=str(copy.with_name("other")))
        self.assertFalse(line._ours(rid))
        queue.update(pkg, "q1", worktree=str(copy))
        self.assertTrue(line._ours(rid))
        queue.update(pkg, "q1", run=None)
        queue.update(main, "q1", run=rid, worktree=str(copy), status="done")
        self.assertFalse(line._ours(rid))

    def test_an_older_handoff_must_descend_from_the_queues_current_run(self):
        from ccx import apistart

        main, pkg, copy = self.listed_subproject_copy()
        first = self.record(cwd=str(copy), label="q:q1", task_id="q1")
        common = dict(cwd=str(copy), label="next", task_id="q1")
        handoff = self.record(**common, resumed_from=first, went_on_from={"run": first})
        last = self.record(**common, resumed_from=handoff)
        line = apistart.in_folder(self.p, pkg, {}, 2.0)["line"]
        for root in (main, pkg):
            queue.add(root, "same number", "work")
        queue.update(pkg, "q1", run=first, worktree=str(copy), status="done")
        self.assertTrue(line._ours(last))
        self.assertFalse(mcp_jobs.Jobs._ours(line, last))
        good = self.rec(handoff)
        for change in (dict(resumed_from="missing"), dict(resumed_from=last), dict(resume_chain=0),
                       dict(went_on_from=None), dict(went_on_from={"run": last}), dict(task_id="q2"),
                       dict(cwd=str(copy.with_name("other"))), dict(dispatch_id=first)):
            with self.subTest(change=change):
                ledger.write_record(self.p.runs / handoff, {**good, **change})
                self.assertFalse(line._ours(last))
        ledger.write_record(self.p.runs / handoff, good)
        queue.update(main, "q1", status="doing", live=last)
        self.assertFalse(line._ours(last))
        queue.update(main, "q1", status="todo", live=None)
        queue.update(pkg, "q1", status="doing", live=first)
        self.assertFalse(line._ours(last))
        self.assertNotIn("go_on", self.row(last)["can"])
        queue.update(pkg, "q1", status="todo", live=None)
        self.assertFalse(line._ours(last))
        held = self.row(last)
        self.assertNotIn("go_on", held["can"])
        self.assertNotIn("ccx q", held.get("proof_why", ""))
        manual = dict(cwd=str(pkg), label="manual", task_id="q1")
        ordinary = self.record(**manual, resumed_from=self.record(**manual))
        self.assertIn("go_on", self.row(ordinary)["can"])
        queue.update(pkg, "q1", status="done")
        self.assertTrue(line._ours(last))
        self.assertIn("go_on", self.row(last)["can"])  # q1 in the other queue is still todo
        queue.update(pkg, "q1", status="done", live=None, worktree=str(copy.with_name("other")))
        self.assertFalse(line._ours(last))
        sibling = self.record(cwd=str(copy), label="q:q1", task_id="q1", resumed_from=first)
        queue.update(pkg, "q1", run=sibling, worktree=str(copy))
        self.assertTrue(line._ours(sibling))
        self.assertFalse(line._ours(last))

    def test_a_held_terminal_question_stays_visible_but_cannot_start_another_run(self):
        from ccx import decisions

        _, pkg, copy = self.listed_subproject_copy()
        first = self.record(cwd=str(copy), label="q:q1", task_id="q1")
        common = dict(cwd=str(copy), label="next", task_id="q1")
        handoff = self.record(**common, resumed_from=first, went_on_from={"run": first})
        last = self.record(**common, resumed_from=handoff,
                           result={"status": "blocked", "open_questions": ["Which zone?"]})
        queue.add(pkg, "zones", "work")
        queue.update(pkg, "q1", run=first, worktree=str(copy), status="doing", live=first)
        look = self.ask("look")
        [row] = look["jobs"]
        self.assertEqual([n["ask"] for n in look["needs"]], ["Which zone?"])
        [question] = look["needs"]
        self.assertEqual((row["lane"], row["need"], question["job"]), ("needs_you", question["id"], first))
        self.assertNotIn("in_words", question)
        self.assertEqual(question["options"], [])
        self.assertNotIn("ccx resume", question.get("yourself", ""))
        self.assertNotIn("ccx q", question.get("yourself", ""))
        self.assertTrue({"answer", "go_on"}.isdisjoint(row["can"]))
        self.no("cannot", "answer", {"need": question["id"], "say": "East", "request_id": "held-answer"})
        self.no("cannot", "go_on", {"job": last, "seen": row["rev"], "request_id": "held-start"})

        queue.update(pkg, "q1", status="todo", live=None)
        decisions.hold(pkg, "q1", "Which zone?", "East,West")
        [pending] = self.ask("look")["needs"]
        self.assertIn("decide q1.1", pending["yourself"])
        self.assertEqual(pending["ask"], "Which zone?")
        rec = self.rec(last)
        rec["result"]["open_questions"].append("Which city?")
        ledger.write_record(self.p.runs / last, rec)
        both = self.ask("look")["needs"]
        self.assertCountEqual([n["ask"] for n in both], ["Which zone?", "Which city?"])
        self.assertNotIn("in_words", next(n for n in both if n["ask"] == "Which city?"))

        queue.update(pkg, "q1", status="done")
        released = self.ask("look")
        [question] = released["needs"]
        self.assertTrue(question["in_words"])
        self.assertTrue({"answer", "go_on"}.issubset(released["jobs"][0]["can"]))
        self.assertIn(f"ccx resume {last}", question["yourself"])

    def test_accept_checks_the_folder_that_identified_an_older_copy(self):
        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), label="q:q1", parent_run="q-1")
        for root in (main, pkg):
            queue.add(root, "same number", "work")
        queue.update(pkg, "q1", run=rid, worktree=str(copy), status="done")
        before = self.row(rid)
        with (mock.patch("ccx.accept.as_it_ended"), mock.patch("ccx.filemoves.take") as take,
              mock.patch("ccx.apidoes.Does._ccx", return_value={"error": "not merged"}) as merge):
            self.no("cannot", "accept", {"job": rid, "seen": before["rev"], "ok": True, "request_id": "in-pkg"})
            self.assertEqual(merge.call_args.args[2:], ("q", "accept", rid, "--cwd", str(pkg)))
            merge.reset_mock()
            queue.update(pkg, "q1", run=None)
            queue.update(main, "q1", run=rid, worktree=str(copy), status="done")
            self.no("changed", "accept", {"job": rid, "seen": before["rev"], "ok": True, "request_id": "moved"})
            merge.assert_not_called()
            take.assert_not_called()

    def test_a_subproject_queue_can_own_a_run_in_a_copy_of_the_whole_repository(self):
        from ccx import decisions

        main, pkg, copy = self.listed_subproject_copy()
        rid = self.record(cwd=str(copy), label="q:q1", asked_in=str(pkg), parent_run="q-1",
                          result={"status": "blocked", "summary": "waiting", "open_questions": ["Which colour?"]})
        decisions.hold(pkg, queue.add(pkg, "pkg piece", "work")["id"], "Which colour?", "blue,red")
        queue.update(pkg, "q1", run=rid, worktree=str(copy))
        look = self.ask("look")
        [need], [row] = look["needs"], look["jobs"]
        self.assertEqual((need["project"], row["project"], need["job"]), (viewdata.project_key(pkg), viewdata.project_key(pkg), rid))
        self.assertIn(f"ccx q{runroot.in_folder(pkg)} decide q1.1", need["yourself"])
        self.assertNotIn("unread", look)
        queue.add(main, "wrong queue", "work")
        queue.update(main, "q1", run=rid, worktree=str(copy))
        self.assertIn(runroot.in_folder(pkg), self.row(rid)["proof_why"])
        self.assertEqual(self.ask("look", caller=Caller("ai", "claude", main))["needs"], [])

    def test_refresh_checks_the_git_owner_again_after_failure_and_after_a_new_repository(self):
        main = self.work.resolve()
        pkg = main / "pkg"
        pkg.mkdir()
        copy = main.parent / ".ccx-worktrees" / main.name / "attempt"
        copy.mkdir(parents=True)
        rid = self.record(cwd=str(copy), label="q:q1", asked_in=str(pkg), parent_run="q-1")
        queue.add(pkg, "pkg piece", "work")
        queue.update(pkg, "q1", run=rid, worktree=str(copy), status="done", merged="abc")
        with mock.patch("ccx.queueruns.subprocess") as processes:
            processes.run.return_value = subprocess.CompletedProcess([], 128, "", "temporary failure")
            self.assertEqual(self.ask("look", caller=Caller("ai", "claude", main))["jobs"], [])
        row = self.row(rid)
        self.assertEqual((row["project"], row["in_folder"]), (viewdata.project_key(pkg), "yes"))
        subprocess.run(["git", "init", "-q"], cwd=pkg, check=True)
        for root in (main, pkg):
            self.assertEqual(self.ask("look", caller=Caller("ai", "claude", root))["jobs"], [])
        [unknown] = self.ask("look")["jobs"]
        self.assertEqual((unknown["id"], unknown["state"], unknown["can"]), (rid, "unreadable", []))

    def test_a_bad_parent_in_a_list_with_a_yes_only_hides_its_piece(self):
        from ccx import decisions, nod

        _, (side, other) = self.held_worktrees("side", "other")
        decisions.hold(side, queue.add(side, "good", "work")["id"], "Another?", None)
        nod.give(side)
        queue.update(side, "q1", part=True, parent=[])
        look = self.ask("look")
        self.assertEqual(look["unread"], ["needs"])
        self.assertCountEqual([n["ask"] for n in look["needs"]], ["Which colour?", "Another?"])
        [answer] = [n for n in look["needs"] if n["ask"] == "Another?"]
        self.assertTrue(self.ask("answer", need=answer["id"], say="yes", request_id="good")["done"]["did"])

    def test_one_bad_catalog_entry_leaves_verified_queue_questions_visible(self):
        cat, (side,) = self.held_worktrees("side")
        cat["projects"].append({})
        projects.save(self.p, cat)
        look = self.ask("look", only=["projects", "needs"])
        [need] = look["needs"]
        self.assertIn("projects", look["unread"])
        self.assertIn(f"ccx q{runroot.in_folder(side)} decide q1.1", need["yourself"])
        self.assertEqual([p["id"] for p in look["projects"]], [need["project"]])

    def test_a_damaged_piece_does_not_release_its_attempt_or_hold_a_standalone_job(self):
        _, (side,) = self.held_worktrees("side")
        result = {"status": "blocked", "summary": "waiting", "open_questions": ["Which colour?"]}
        rid = self.record(cwd=str(side), label="q:q1", parent_run="q-1", result=result)
        other = self.record(cwd=str(side), label="manual", result=result)
        for link in ("run", "live", "tries"):
            with self.subTest(link=link):
                queue.update(side, "q1", run=rid if link == "run" else None, live=rid if link == "live" else None,
                             tries=[{"run": rid, "why": "stopped"}] if link == "tries" else [], questions=[None])
                look = self.ask("look")
                rows = {j["id"]: j for j in look["jobs"]}
                self.assertIn("needs", look["unread"])
                self.assertNotIn("go_on", rows[rid]["can"])
                self.assertIn("go_on", rows[other]["can"])
                self.assertEqual([n["job"] for n in look["needs"]], [other])

    def test_a_bad_attempt_only_hides_its_piece(self):
        from ccx import decisions

        _, (side, other) = self.held_worktrees("side", "other")
        decisions.hold(side, queue.add(side, "good", "work")["id"], "Another?", None)
        for tries in ([None], [{"run": [], "why": "oops"}], 1):
            with self.subTest(tries=tries):
                queue.update(side, "q1", tries=tries)
                look = self.ask("look")
                self.assertEqual(look.get("unread"), ["needs"])
                self.assertCountEqual([n["ask"] for n in look["needs"]], ["Which colour?", "Another?"])
                self.assertIn(runroot.in_folder(other), next(n["yourself"] for n in look["needs"] if n["ask"] == "Which colour?"))

    def test_matching_main_and_linked_titles_still_show_the_queue(self):
        from ccx import decisions

        main = self.work.resolve()
        _, (side, namesake) = self.held_worktrees("topic", f"elsewhere/{main.name}")
        decisions.hold(main, queue.add(main, side.name, "work")["id"], "Which colour?", "blue,red")
        for title in (side.name, main.name):
            for root in (main, side, namesake):
                queue.update(root, "q1", title=title)
            needs = self.ask("look", only=["needs"])["needs"]
            self.assertEqual(len({n["why"] for n in needs}), 3)
            for root in (main, side, namesake):
                [need] = [n for n in needs if runroot.in_folder(root) in n["yourself"]]
                self.assertIn(root.name, need["why"])
                self.assertIn(title, need["why"])
                if root != side:
                    self.assertIn(root.parent.name, need["why"])

    def test_identical_worktree_questions_name_the_folder_without_secrets(self):
        secret = "sk-" + "a1b2" * 8
        _, roots = self.held_worktrees("left/topic", "right/topic", secret)
        for root in roots:
            queue.update(root, "q1", title="same title")
        needs = self.ask("look", only=["needs"])["needs"]
        self.assertEqual(len({n["why"] for n in needs}), 3)
        for name in ("left", "right"):
            [n] = [n for n in needs if name in n["why"]]
            self.assertIn("topic", n["why"])
            self.assertIn("same title", n["why"])
            self.assertIn(name, n["yourself"])
        self.assertNotIn(secret, str(needs))

    def test_identical_cap_reminders_name_their_queues_without_a_safe_command(self):
        main = self.work.resolve()
        secret = "sk-" + "a1b2" * 8
        _, roots = self.held_worktrees("left/topic", "right/topic", secret)
        (main / ".ccx").mkdir(exist_ok=True)
        (main / ".ccx" / "context.md").write_text("main", encoding="utf-8")
        for root in roots:
            queue.update(root, "q1", title="same title", status="blocked", questions=[], why=queue.STOPPED,
                         cap_hit={"said": "used up", "usd": 1.25})
        needs = self.ask("look", only=["needs"])["needs"]
        self.assertEqual([n["kind"] for n in needs], ["cap"] * 3)
        self.assertNotIn("ccx q", str(needs))
        self.assertNotIn(secret, str(needs))
        visible = [n["why"] + " " + n["yourself"] for n in needs]
        self.assertEqual(len(set(visible)), 3)
        for name in ("left", "right"):
            [text] = [s for s in visible if name in s]
            self.assertIn("topic", text)
            self.assertIn("same title", text)

    def test_a_failed_git_lookup_does_not_turn_a_worktree_into_a_plain_folder(self):
        from ccx import project

        _, (side,) = self.held_worktrees("side")
        piece = queue.add(side, "spent", "work")
        queue.update(side, piece["id"], status="blocked", why=queue.STOPPED, cap_hit={"said": "used up", "usd": 1.25})
        before = self.ask("look", only=["needs"])
        self.assertEqual(len(before["needs"]), 2)
        self.assertTrue(all("--cwd" in n["yourself"] for n in before["needs"]))
        with mock.patch.object(project, "_rev_parse", return_value=subprocess.CompletedProcess([], 128, "", "git failed")):
            now = self.ask("look", only=["needs"])
            self.assertEqual({n["kind"] for n in now["needs"]}, {"question", "cap"})
            self.assertNotIn("--cwd", str(now["needs"]))
            self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])

    def test_an_answer_rechecks_the_folder_after_writing(self):
        from ccx import decisions

        main = self.work.resolve()
        _, (side,) = self.held_worktrees("side")
        [need] = self.ask("look", only=["needs"])["needs"]
        self.assertIn("decide q1.1", need["yourself"])

        def change(*args, decide=decisions.decide):
            answered = decide(*args)
            (main / ".ccx").mkdir(exist_ok=True)
            (main / ".ccx" / "context.md").write_text("main", encoding="utf-8")
            return answered

        with mock.patch.object(decisions, "decide", change), mock.patch("ccx.commands.list_on.news") as start:
            done = self.ask("answer", need=need["id"], option="blue", request_id="ok")["done"]
        start.assert_not_called()
        self.assertNotIn("--cwd", done["say"])
        self.assertEqual(queue.load(side)["items"]["q1"]["questions"][0]["answer"], "blue")

    def test_worktree_questions_require_the_callers_own_project(self):
        self.held_worktrees("side")
        other = self.work.parent / "other"
        other.mkdir()
        with mock.patch.object(viewdata, "project_key", return_value="p0000000001"):
            mine = self.ask("look", only=["needs"], caller=Caller("ai", "claude", self.work))
            self.assertEqual([n["ask"] for n in mine["needs"]], ["Which colour?"])
            elsewhere = self.ask("look", only=["needs"], caller=Caller("ai", "claude", other))
            self.assertEqual(elsewhere["needs"], [])
            self.assertEqual(elsewhere["unread"], ["needs"])
            self.record(cwd=str(other))
            ambiguous = self.ask("look", only=["needs"])
            self.assertEqual(ambiguous["needs"], [])
            self.assertEqual(ambiguous["unread"], ["needs"])

    def test_linked_question_commands_must_select_the_actual_queue(self):
        from ccx import decisions, queuerules

        main = self.work.resolve()
        _, (left, right, special) = self.held_worktrees("left", "right", "docs & tests")
        decisions.hold(main, queue.add(main, main.name, "work")["id"], "Which colour?", "blue,red")
        before = self.ask("look")
        (main / ".ccx" / "context.md").write_text("main", encoding="utf-8")
        self.assertEqual(queuerules.root_of(SimpleNamespace(cwd=str(left))), main)
        self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        (right / ".ccx" / "context.md").write_text("right", encoding="utf-8")
        (special / ".ccx" / "context.md").write_text("special", encoding="utf-8")
        for root, lang, said in ((left, "en", "original queue"), (special, "zh", "原队列")):
            by = {n["why"]: n for n in self.ask("look", lang=lang)["needs"]}
            for safe in (main, right):
                self.assertIn(f"ccx q{runroot.in_folder(safe)} decide q1.1", by[safe.name]["yourself"])
            need = by[root.name]
            self.assertNotIn("yourself", need)
            answer = self.ask("answer", need=need["id"], option="red", request_id=lang, lang=lang)
            self.assertNotIn("ccx q", answer["done"]["say"])
            self.assertIn(said, answer["done"]["say"])
            self.assertEqual(queue.load(root)["items"]["q1"]["questions"][0]["answer"], "red")
            self.assertIn("q1", decisions.held(queue.load(main)))

    def test_two_pages_opened_in_two_projects_do_not_wake_each_other(self):
        """Where a page was opened and what was named in it are its own; what is new for everybody still is."""
        beside = [Path(self.tmp.name) / n for n in ("one", "two", "three")]
        for d in beside:
            d.mkdir()
            (d / "AGENTS.md").write_text("x", encoding="utf-8")
        apis = [Api(self.p, here=beside[0]), Api(self.p, here=beside[1]), Api(self.p)]
        apis[2].shared.found["p-x"] = (beside[2], True)
        upto = [self.ask("look", api=a)["upto"] for a in apis]
        self.assertEqual([[x["name"] for x in self.ask("look", api=a)["projects"] if x["name"] in ("one", "two", "three")] for a in apis], [["one"], ["two"], ["three"]])
        for _ in range(2):
            for n, a in enumerate(apis):
                got = self.ask("changes", {"since": upto[n]}, api=a)
                self.assertEqual((got["again"], got["upto"]), ([], upto[n]))
        projects.save(self.p, {"projects": [{"name": "one", "path": str(beside[0]), "aliases": [], "last_active": time.time()}]})
        self.assertEqual([self.ask("changes", {"since": u}, api=a)["again"] for u, a in zip(upto, apis)], [["projects"]] * 3)

    def test_what_was_seen_by_one_is_still_news_to_the_other(self):
        """Two programs with the page open, or two threads of one: whoever notes a change first, both are told of it."""
        rids = [self.record() for _ in range(3)]
        apis = [self.api, Api(self.p)]
        upto = [self.ask("look", api=a)["upto"] for a in apis]
        told, wrong = [{}, {}], []

        def follow(n, api, since):
            try:
                until = time.monotonic() + 60
                while len(told[n]) < 3 and time.monotonic() < until:
                    got = self.ask("changes", {"since": since, "wait": 1}, api=api)
                    since = got["upto"]
                    told[n] |= {j["id"]: 1 for j in got["jobs"] if j.get("taken")}
            except Exception as exc:  # noqa: BLE001 — shown below, in the test's own thread
                wrong.append(exc)
        both = [threading.Thread(target=follow, args=(n, api, upto[n])) for n, api in enumerate(apis)]
        for t in both:
            t.start()
        for rid in rids:
            ledger.write_record(self.p.runs / rid, {**self.rec(rid), "verdict": {"ok": True, "note": "", "ts": time.time()}})
            time.sleep(0.3)
        for t in both:
            t.join()
        self.assertEqual((wrong, [set(x) for x in told]), ([], [set(rids)] * 2))

    def test_calls_at_once(self):
        """One of them waits for news: the others neither wait for it nor read its half-made answer."""
        rids = {self.record() for _ in range(4)}
        rids.add(self.record(max_usd={"cap": 1, "spent": 1.2, "stopped_before": "attempt"}, ok=False))
        upto, wrong, n = self.ask("look")["upto"], [], []
        said = [self.ask("look", lang=x)["needs"][0]["ask"] for x in ("en", "zh")]
        self.assertNotEqual(*said)

        def ask(k):
            try:
                for _ in range(5):
                    got = self.ask("look", lang=("en", "zh")[k % 2])
                    n.append({j["id"] for j in got["jobs"]} == rids and "unread" not in got and said[k % 2] in json.dumps(got, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001
                wrong.append(exc)
        waits = threading.Thread(target=lambda: self.ask("changes", {"since": upto, "wait": 8}))
        waits.start()
        began = time.monotonic()
        many = [threading.Thread(target=ask, args=(k,)) for k in range(6)]
        for t in many:
            t.start()
        for t in many:
            t.join()
        took = time.monotonic() - began
        self.assertEqual((wrong, n), ([], [True] * 30))
        self.assertLess(took, 8)
        self.assertTrue(waits.is_alive())
        waits.join()
        self.assertLessEqual(len(self.api.free), 4)

    def test_what_cannot_be_read_hides_only_itself(self):
        rid = self.record()
        whole = self.ask("look")
        self.assertNotIn("unread", whole)
        for file, text, part in ((self.p.state / "tiers.toml", "[tiers\n", "agents"), (self.p.state / "api.db", "no database", "jobs"),
                                 (self.p.ledger, '[1]\n"x"\n{"ts": 5, "ae_by_agent": [1], "ae_unknown": "x"}\n{"ts": %f, "ae_by_agent": 3}\n' % time.time(), "spend")):
            with self.subTest(file=file.name):
                file.parent.mkdir(parents=True, exist_ok=True)
                before = file.read_bytes() if file.exists() else None
                file.write_text(text, encoding="utf-8")
                got = self.ask("look", api=Api(self.p))
                self.assertEqual(([j["id"] for j in got["jobs"]], part in got["unread"]), ([rid], True))
                self.assertNotIn("unread", self.ask("look", api=Api(self.p), only=["projects"]))
                file.unlink() if before is None else file.write_bytes(before)
        self.assertEqual(self.ask("look", api=Api(self.p))["jobs"], whole["jobs"])

    def test_what_is_half_there_is_said_to_be_unread(self):
        self.record()
        upto = self.ask("look")["upto"]
        now, store, journal = time.time(), projects.store(self.p), queue.journal(self.work.resolve())
        for file, text, part in (
                (self.p.ledger, '{"ts": %f, "run_id": "x", "ae_by_agent": {"codex": 5\n' % now, "spend"),
                (self.p.ledger, '{"ts": %f, "ae_by_agent": {"codex": "five"}}\n' % now, "spend"),
                (self.p.ledger, '{"ts": %f, "ae_by_agent": {"codex": NaN}}\n' % now, "spend"),
                (journal, '{"broken": \n', "needs"), (journal, None, "needs"),
                (self.p.ledger, '{"ae_by_agent": {"codex": 5}}\n', "spend"), (self.p.ledger, '{"ts": %f, "ae_by_agent": {"codex": -5}}\n' % now, "spend"),
                (self.p.ledger, '{"ts": %f, "run_id": "x"}\n' % now, "spend"), (self.p.ledger, '{"ts": %f, "ae_by_agent": []}\n' % now, "spend"),
                (self.p.ledger, '{"ts": %f, "ae_by_agent": {}, "ae_unknown": -1}\n' % now, "spend"),
                (self.p.ledger, '{"ts": %f, "ae_by_agent": {"codex": 1e308, "claude": 1e308}}\n' % now, "spend"),
                *((store, x, "projects") for x in ('{"projects": [', "[]", '{"projects": 5}', '{"projects": [5]}'))):
            with self.subTest(file=file.name, text=text):
                file.parent.mkdir(parents=True, exist_ok=True)
                before = file.read_bytes() if file.exists() else None
                file.unlink(missing_ok=True)
                file.mkdir() if text is None else file.write_text(text, encoding="utf-8")
                it = Api(self.p)
                self.assertIn(part, self.ask("changes", since=upto, api=self.api)["again"])        # who only asks for news hears of it
                for _ in range(2):                         # a second look does not take it for read
                    got = self.ask("look", api=it)
                    self.assertEqual((got.get("unread"), len(got["jobs"])), ([part], 1))
                    if text and text.endswith("}}\n"):
                        self.assertNotEqual(got["spend"]["spent"].get("usd"), 0)
                self.assertEqual(len(self.ask("look", api=it, project=viewdata.project_key(self.work))["jobs"]), 1)
                file.rmdir() if text is None else file.unlink()
                if before is not None:
                    file.write_bytes(before)
                upto = self.ask("look")["upto"]

    def test_an_amount_that_is_no_number_is_not_nothing(self):
        rid = self.record(attempts=[{"agent": "codex", "rung": "codex:gpt-x:low", "ae_usd": "x"}])
        self.assertEqual(self.row(rid)["spent"], {"unpriced": 1})

    def test_a_record_that_breaks_is_not_shown_as_it_was(self):
        good, bad = self.record(), self.record()
        upto = self.ask("look")["upto"]
        (self.p.runs / bad / "run.json").write_text('{"state": "runn', encoding="utf-8")
        got = self.ask("look")
        self.assertEqual({j["id"]: j["state"] for j in got["jobs"]}, {good: "said_done", bad: "unreadable"})
        for caller, more in ((Caller("ai", "claude", self.work), {}), (ME, {"project": viewdata.project_key(self.work)})):
            mine = self.ask("look", caller=caller, **more)
            self.assertEqual(([j["id"] for j in mine["jobs"]], mine["unread"]), ([good], ["jobs"]))     # whose it is nobody can tell
            news = self.ask("changes", caller=caller, since=upto, **more)
            self.assertEqual((news["jobs"], "jobs" in news["again"]), ([], True))

    def test_settings_that_make_no_sense(self):
        self.record()
        file = self.p.state / "tiers.toml"
        file.parent.mkdir(parents=True, exist_ok=True)
        for text in ("review = 3\n", "agents = 3\n", "[quota]\navoid_above = 'x'\n", "[providers]\nx = 1\n"):
            with self.subTest(text=text):
                file.write_text(text, encoding="utf-8")
                self.assertEqual(len(self.ask("look", api=Api(self.p))["jobs"]), 1)

    def test_many_who_wait_look_once(self):
        self.record()
        upto, looks = self.ask("look")["upto"], []
        real = apiread.Reads._now

        def now(*args, **more):
            looks.append(1)
            return real(*args, **more)
        with mock.patch.object(apiread.Reads, "_now", now):
            waits = [threading.Thread(target=lambda: self.ask("changes", {"since": upto, "wait": 6})) for _ in range(5)]
            for t in waits:
                t.start()
            for t in waits:
                t.join()
            self.assertLessEqual(len(looks), 5 + 5)        # one look each, then one for all of them every 1.5 s; else 20 and more
            looks.clear()
            self.ask("changes", since=upto, wait=5)
            self.assertGreaterEqual(len(looks), 3)         # who waits alone looks each time: its own look is not another's

    def test_news_that_somebody_else_saw_first(self):
        """The one who waits passes over its own look then, not the news."""
        self.record()
        upto, got = self.ask("look")["upto"], []
        slowly = mock.patch.object(apiread, "POLL", 3)
        slowly.start()
        self.addCleanup(slowly.stop)
        waits = threading.Thread(target=lambda: got.append((self.ask("changes", {"since": upto, "wait": 20}), time.monotonic())))
        waits.start()
        time.sleep(0.7)
        rid, began = self.record(), time.monotonic()
        self.ask("look")                                   # notes it
        waits.join()
        self.assertEqual([j["id"] for j in got[0][0]["jobs"]], [rid])
        self.assertLess(got[0][1] - began, 4.5)            # at the next look, not the one after it

    def test_two_at_once_read_with_two_of_them(self):
        """What one has read half is never in the answer of the other."""
        self.record()
        real, at, inside = apiread.Reads._now, [], threading.Barrier(2, timeout=20)

        def now(reads, *args, **more):
            at.append(reads)
            inside.wait()                                  # both are in the middle of it
            return real(reads, *args, **more)
        with mock.patch.object(apiread.Reads, "_now", now):
            both = [threading.Thread(target=self.ask, args=("look",)) for _ in range(2)]
            for t in both:
                t.start()
            for t in both:
                t.join()
        self.assertEqual(len({id(x) for x in at}), 2)

    def test_a_quota_that_moved_is_one_piece_of_news(self):
        self.record()
        real, used = available.survey, [0.5]

        def survey(*a, **k):
            r = json.loads(json.dumps(real(*a, **k), default=str))
            r["agents"][0]["quota"] = [{"window": "5h", "used": used[0], "resets_at": 1900000000, "at": 1798000000, "old": False}]
            return r
        shared = apiread.Shared()
        two = [(apiread.Reads(self.p, shared=shared), x) for x in ("en", "zh")]
        with mock.patch.object(available, "survey", survey):
            upto = [r._now(x)["upto"] for r, x in two]
            used[0], shared.agents["at"] = 0.6, -1e9
            told = []
            for _ in range(4):
                for n, (r, x) in enumerate(two):
                    got = r._now(x, since=upto[n])
                    upto[n] = got["upto"]
                    told.append(any(k == "agents" for _, k, _ in got["news"]))
        self.assertEqual(told, [True, True] + [False] * 6)

    def test_what_is_left_is_told(self):
        now = time.time()
        r = {"agent": "antigravity", "installed": {"ok": True, "version": None}, "login": {"state": "yes", "source": "last_run"}, "usable": "yes", "why": "",
             "models": {"list": ["gemini-pro"]}, "quota": [{"window": "5h", "group": "gemini", "used": .25, "at": now, "resets_at": now + 3600},
                                                           {"window": "5h", "group": "3p", "used": 1.02, "at": now, "resets_at": now + 3600, "old": True}]}
        with mock.patch.object(available, "survey", return_value={"agents": [r]}):
            a, = apiread.Reads(self.p, shared=apiread.Shared())._now("en")["agents"]
        self.assertEqual((a["left_pct"], [(q["left_pct"], q["old"]) for q in a["quota"]]), (75, [(75, False), (0, False)]))

    def test_two_languages_read_the_same_quota(self):
        """One that has just been read is not older news for whoever asks in another language."""
        self.record()
        real, used, shared = available.survey, [0.5], apiread.Shared()

        def survey(*a, **k):
            r = json.loads(json.dumps(real(*a, **k), default=str))
            r["agents"][0]["quota"] = [{"window": "5h", "used": used[0], "resets_at": 1900000000, "at": 1798000000, "old": False}]
            used[0] += 0.01                                # every reading is another
            return r
        first, second = apiread.Reads(self.p, shared=shared), apiread.Reads(self.p, shared=shared)
        with mock.patch.object(available, "survey", survey):
            upto = first._now("en")["upto"]
            second._now("en")
            self.assertEqual(first._now("en", since=upto)["news"], [])

    def test_without_its_own_file_it_still_shows_and_stops(self):
        rid = self.record()
        file = self.p.state / "api.db"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("no database", encoding="utf-8")
        self.api = Api(self.p)
        got = self.ask("look")
        self.assertEqual(([j["id"] for j in got["jobs"]], got["unread"]), ([rid], ["jobs"]))
        self.assertEqual(self.ask("stop", {"all": True, "request_id": "1"})["failed"], [])
        self.assertIn("state/api.db", self.no("unreadable", "start", {"plan": "x", "request_id": "2"}))

    def test_a_file_it_cannot_use_is_not_held_open(self):
        """Windows lets nobody move or delete a file that is open."""
        seen, opened, real = self.api.free[0].reads.seen, [], sqlite3.connect
        seen.file.parent.mkdir(parents=True, exist_ok=True)
        seen.file.write_text("no database", encoding="utf-8")

        def connect(*a, **k):
            opened.append(real(*a, **k))
            return opened[-1]
        with mock.patch.object(apiread.sqlite3, "connect", connect), self.assertRaises(sqlite3.DatabaseError):
            seen._db()
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            opened[0].execute("SELECT 1")

    def test_a_file_in_use_is_not_called_damaged(self):
        self.record()
        self.ask("look")
        with closing(sqlite3.connect(self.p.state / "api.db", isolation_level=None)) as db, mock.patch.object(apiread.Seen, "hurry", contextlib.nullcontext):
            db.execute("BEGIN EXCLUSIVE")
            for desk in self.api.free:
                desk.reads.seen.patience = 0.2
            self.assertIn("same request again", self.no("unsure", "start", {"plan": "x", "request_id": "2"}))
        with mock.patch.object(self.api.free[0].reads, "_now", side_effect=sqlite3.DatabaseError("file is not a database")):       # another file of ccx's
            self.assertNotIn("api.db", self.no("unreadable", "look", {}))

    def test_an_ai_in_a_folder_of_its_project(self):
        rid = self.record()
        (self.work / "a" / "b").mkdir(parents=True)
        self.assertEqual([j["id"] for j in self.ask("look", caller=Caller("ai", "claude", self.work / "a" / "b"))["jobs"]], [rid])

    def test_an_ai_may_stop_what_it_asked_for(self):
        live = {"state": "running", "ok": False, "result": None, "ccx_pid": os.getpid()}
        claude = Caller("ai", "claude", self.work)
        mine = self.record(**live)
        persons = self.record(**live, caller="user", asked_by="user")
        first = self.record()
        took_over = self.record(resumed_from=first, resume_chain=1, caller="user", asked_by="user", **live)      # the person went on with it
        self.assertEqual([self.row(x, claude)["can"] for x in (mine, persons, took_over)], [["stop"], [], []])

    # ---- what is new ----

    def test_news_of_others_is_passed_over(self):
        """Much that changed elsewhere, then one thing here: an AI hears of it with one question."""
        other = self.work.parent / "other"
        (other / ".git").mkdir(parents=True)
        mine, ai = self.record(), Caller("ai", "claude", self.work)
        upto = self.ask("look", caller=ai)["upto"]
        for _ in range(5):
            self.record(cwd=str(other))
            self.ask("look")
        ledger.write_record(self.p.runs / mine, {**self.rec(mine), "verdict": {"ok": True, "note": "", "ts": time.time()}})
        self.ask("look")
        with mock.patch.object(apiread, "NEWS", 1):
            seen = []
            for _ in range(20):
                got = self.ask("changes", {"since": upto}, ai)
                upto = got["upto"]
                seen += [j["id"] for j in got["jobs"]]
                if got["jobs"] or not got["more"]:
                    break
        self.assertEqual(seen, [mine])

    def test_nothing_new_is_nothing(self):
        self.record()
        upto = self.ask("look")["upto"]
        self.assertEqual(self.ask("changes", {"since": upto}), {"jobs": [], "again": [], "upto": upto, "more": False})
        zh = self.ask("look", lang="zh")
        self.assertEqual(zh["upto"], upto)                             # another language is no news
        self.assertNotEqual(zh["jobs"][0]["proof_why"], self.ask("look", lang="en")["jobs"][0]["proof_why"])
        self.assertEqual(self.ask("changes", {"since": upto}, api=Api(self.p))["jobs"], [])          # nor is another program that asks

    def test_an_upto_from_elsewhere_asks_for_everything_again(self):
        self.record()
        upto = self.ask("look")["upto"]
        store, _, n = upto.partition(".")
        for since in ("x.0", "", "nonsense", f"{store}.{int(n) + 1}", f"{store}.-1"):
            got = self.ask("changes", {"since": since})
            self.assertEqual((got["again"], got["upto"]), (list(apiread.PARTS), upto), since)

    def test_waiting_ends_with_the_news(self):
        rid = self.record(state="running", ok=False, result=None, ccx_pid=os.getpid())
        upto = self.ask("look")["upto"]
        began = time.monotonic()
        self.assertEqual(self.ask("changes", {"since": upto, "wait": 0.2})["jobs"], [])
        done = {**self.rec(rid), "state": "finished", "ok": True, "result": {"status": "done", "summary": "x"}}
        later = threading.Timer(0.5, ledger.write_record, (self.p.runs / rid, done))
        later.start()
        got = self.ask("changes", {"since": upto, "wait": 30})
        later.join()
        self.assertEqual([j["state"] for j in got["jobs"]], ["said_done"])
        self.assertLess(time.monotonic() - began, 20)

    def test_much_news_comes_in_parts_and_none_is_lost(self):
        upto = self.ask("look")["upto"]
        ids = {self.record() for _ in range(5)}
        seen = set()
        with mock.patch.object(apiread, "NEWS", 2):
            for _ in range(9):
                got = self.ask("changes", {"since": upto})
                seen |= {j["id"] for j in got["jobs"]}
                upto = got["upto"]
                if not got["more"]:
                    break
        self.assertEqual(seen, ids)

    def test_dismissing_the_first_round_of_a_private_copy_keeps_its_resume_visible(self):
        first = self.go("--worktree", "--review", "off", "add x", FAKE_WRITE="a.py=x")
        again = self.ccx("resume", first, "add y", env={"FAKE_WRITE": "b.py=y"})
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        last = json.loads(again.stdout)["run_id"]
        self.assertEqual(self.row(last)["id"], first)
        gone = self.ccx("verify", first, "--dismiss")
        self.assertEqual(gone.returncode, 0, gone.stdout + gone.stderr)
        self.assertTrue(self.rec(first)["dismissed"])
        self.no("not_found", "job", {"id": first})
        self.assertEqual(self.row(last)["id"], last)
        self.assertIn("go_on", self.row(last)["can"])
        self.assertEqual([row["id"] for row in self.ask("look")["jobs"]], [last])

    def test_a_job_that_is_gone_makes_the_list_new(self):
        rid = self.record()
        upto = self.ask("look")["upto"]
        ledger.write_record(self.p.runs / rid, {**self.rec(rid), "dismissed": True})
        got = self.ask("changes", {"since": upto})
        self.assertEqual((got["jobs"], "jobs" in got["again"]), ([], True))

    def test_the_list_in_pages(self):
        ids = [self.record(ts=time.time() - n) for n in range(5)]
        first = self.ask("look", limit=2, only=["jobs"])
        self.assertEqual(set(first), {"upto", "jobs", "counts", "more"})
        second = self.ask("look", limit=2, before=first["more"])
        third = self.ask("look", limit=2, before=second["more"])
        self.assertEqual([j["id"] for x in (first, second, third) for j in x["jobs"]], ids)
        self.assertNotIn("more", third)
        self.assertEqual(self.ask("look", lane="doing")["jobs"], [])
        self.no("changed", "look", {"before": "gone"})

    def test_a_long_text_in_parts(self):
        said = "ä" * 25000
        rid = self.record(result={"status": "done", "summary": said})
        first = self.ask("text", {"id": rid, "what": "answer"})
        rest = self.ask("text", {"id": rid, "what": "answer", "from": first["next"]})
        self.assertEqual((first["text"] + rest["text"], "next" in rest), (said, False))

    # ---- what is turned down ----

    def test_what_is_not_in_the_interface_is_turned_down(self):
        ai = Caller("ai", "claude", self.work)
        for args in ({"x": 1}, {"limit": 0}, {"limit": 201}, {"limit": 1.5}, {"only": ["all"]}, {"lang": "fr"}, [], None):
            self.no("bad_request", "look", args)
        for name, args in (("nope", {}), (None, {}), ("job", {}), ("job", {"id": "a", "request_id": "b"}), ("changes", {}),
                           ("changes", {"since": "x", "wait": 51}), ("text", {"id": "a", "what": "secret"}), ("text", {"id": "a", "what": "diff", "from": "12"})):
            self.no("bad_request", name, args)
        self.no("not_found", "job", {"id": "../../etc"})
        self.no("not_allowed", "undo", {"job": "a", "seen": "r", "request_id": "r"}, ai)

    def test_what_goes_wrong_inside_is_still_an_answer(self):
        with mock.patch.dict(self.api.free[0].calls, {"look": mock.Mock(side_effect=RuntimeError("C:/secret/path"))}):
            self.assertNotIn("secret", self.no("unreadable", "look", {}))


def test_every_sentence_is_there_in_both_languages():
    import re

    from ccx.lang import table
    here = Path(apijobs.__file__).parent
    used = {m for f in ("api.py", "apidoes.py", "apijobs.py", "apiread.py", "apistart.py") for m in re.findall(r'say\("api_(\w+[a-z])"', (here / f).read_text(encoding="utf-8"))}
    used |= set(re.findall(r'self\.say\("(\w+[a-z])"', (here / "apijobs.py").read_text(encoding="utf-8")))
    does = (here / "apidoes.py").read_text(encoding="utf-8")
    # every word of a line that says something, whichever branch it takes; `known` are those that are no key
    said = {k for row in does.splitlines() if re.search(r"_say\(|_done\(|_began\(|key, words =|key = ", row) for k in re.findall(r'"([a-z]+_[a-z_]+|undone|started)"', row)}
    used |= said - {"bad_request", "not_found", "not_allowed", "request_id"} | {"request_id"}
    assert {"moved_on", "taken_in", "taken_before", "brought_back", "undo_rules"} <= used
    for lang in ("zh", "en"):
        assert [k for k in used if "api_" + k not in table()[lang]] == []


if __name__ == "__main__":
    pytest.main([__file__])
