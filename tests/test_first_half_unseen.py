"""A piece of a list that was stopped and went on: whether it needs a review, and what the review sees, is the whole piece; where
that cannot be, what nobody looked at is named and waits for the person. Fake CLIs only."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from _own_procs import end_own
from ccx import assessment, autonomy, cli, delegate, grant_actions, ledger, queue as wq, ui_grants, workspace
from test_ccx import ROOT
from test_grants_actions_1358 import Verifier
from test_late_review import ONE, Late
from test_stop import wait_for

BIG = "".join(f"z{i} = {i}\n" for i in range(80))


class TestFirstHalf(Late):
    def it(self, i="q1"):
        return wq.load(self.repo)["items"][i]

    def q(self, *args):
        return self.ccx("q", "--cwd", str(self.repo), *args)

    def line(self):
        return next(x for x in self.q("ls").stdout.splitlines() if x.startswith("q1 "))

    def seen(self):
        return [x["prompt"] for x in self.reviews() if "write one.py" in x["prompt"]]

    def all_ready(self):
        return [x["id"] for x in json.loads(self.q("accept", "--all-ready").stdout)["accepted"]]

    def stopped(self, first, rest={"files": {"one.py": ONE}}, mode="auto"):
        """q1 wrote `first` in a copy of its own when `ccx stop` ended it. -> (that run, the copy)"""
        (self.hub / "ccx" / "tiers.toml").write_text(f'[review]\nmode = "{mode}"\nweak = false\n', encoding="utf-8")
        self.env.update(FAKE_HANG_S="60", FAKE_FILES_CHANGED="zero.py;one.py;two.py;three.py")      # what it names is what it changed
        self.steps("codex", {"files": {"zero.py": first}, "status": "hang"}, rest)
        self.steps("claude", {"files": {"two.py": "two = 2\n"}})
        self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "write one.py", "--minutes", "5", "--mode", "write", "--to", "codex",
               "--check", "python -c 1")
        self.j("q", "--cwd", str(self.repo), "add", "two", "--brief", "write two.py", "--minutes", "5", "--mode", "write", "--to", "claude",
               "--check", "python -c 1")
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "--cwd", str(self.repo), "run", "--max", "2"], env=self.env, cwd=self.repo,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def begun():
            rec = ledger.look_record(self.p.runs / str(self.it().get("live")) / "run.json")[0] or {}
            return rec.get("session_id") and rec.get("pid") and (Path(rec["cwd"]) / "zero.py").exists() and rec
        rec = None
        try:
            rec = wait_for(begun, 40)
            self.assertTrue(rec, "it never got to work")
            self.assertEqual(self.ccx("stop", rec["run_id"]).returncode, 0)
            run.wait(60)
        finally:
            if run.poll() is None:
                run.kill()
            if rec:
                end_own(rec["pid"], rec.get("pid_start"))
            run.wait(60)
        self.assertEqual((self.it()["status"], self.it()["why"], self.it("q2")["status"]), ("blocked", "stopped", "done"))
        where = Path(self.it()["worktree"])
        self.assertTrue(workspace.worktree_repo(where))
        return rec["run_id"], where

    def goes_on(self, first, where):
        out = self.q("run", "--retry", "q1")
        rec = self.rec(self.it()["run"])
        self.assertEqual((rec["resumed_from"], Path(rec["cwd"])), (first, where), out.stdout + out.stderr)
        return rec

    def test_a_big_half_and_a_small_rest_are_reviewed_together(self):
        first, where = self.stopped(BIG)
        self.assertIn("zero.py", self.git("-C", str(where), "status", "--porcelain"))      # not committed: it may go on there
        self.assertIn(f"its work is in the worktree {where}", self.line())
        rec = self.goes_on(first, where)
        (seen,) = self.seen()
        self.assertTrue("+z79 = 79" in seen and "+def one" in seen)
        self.assertEqual((assessment.review_status(rec), self.it()["status"]), ("passed", "done"))
        self.assertEqual(self.git("-C", str(where), "status", "--porcelain"), "")
        self.assertIn("q1", self.all_ready())
        self.assertTrue((self.repo / "zero.py").exists())

    def test_two_small_halves_need_nobody(self):
        rec = self.goes_on(*self.stopped("zero = 0\n"))
        self.assertEqual((rec.get("review"), self.seen(), self.it()["status"]), (None, [], "done"))
        self.assertIn("q1", self.all_ready())

    def test_finished_by_hand_or_begun_anew_nothing_of_it_is_lost(self):
        for way in ("by hand", "given up", "given up by a button", "anew"):
            with self.subTest(way=way):
                self.tearDown()
                self.setUp()
                _, where = self.stopped("zero = 0\n")
                if way == "by hand":
                    (where / "one.py").write_text(ONE, encoding="utf-8")
                    self.q("done", "q1", "--ok", "1")
                    got = self.q("accept", "q1").stdout
                    self.assertTrue((self.repo / "zero.py").exists() and (self.repo / "one.py").exists(), got)
                else:
                    if way == "given up":
                        self.q("done", "q1", "--ok", "0")
                    elif way == "given up by a button":
                        argv = ["q", "done", "q1", "--ok", "0", "--cwd", str(self.repo)]
                        guard = grant_actions.guard(self.p)
                        guard.approve(gid := guard.draft(**ui_grants.op_for(self.p, ["ccx", *argv], cli.parse), strength="verified")["id"], Verifier())
                        self.j(*argv, "--grant", gid)
                        self.assertIs(self.it()["verdict"], False)
                    else:
                        wq.update(self.repo, "q1", resume=False)             # as when its conversation cannot go on
                        self.q("run", "--retry", "q1")
                        self.assertNotEqual(Path(self.it()["worktree"]), where)
                    self.assertEqual(self.git("-C", str(where), "status", "--porcelain"), "")
                    self.assertIn("zero.py", self.git("-C", str(where), "show", "--stat", "HEAD"))

    def test_a_rest_too_small_for_a_review_does_not_hide_the_half_before_it(self):
        """Somebody was at the copy in between, so the second run counts from its own start."""
        first, where = self.stopped(BIG)
        (where / "note.txt").write_text("somebody looked\n", encoding="utf-8")
        rec = self.goes_on(first, where)
        self.assertEqual((rec.get("review"), self.seen(), rec["files_before"]["files"]), (None, [], ["zero.py"]))
        self.assertEqual(self.it()["status"], "unverified")
        self.assertIn(f"nobody reviewed what run {first} changed before: zero.py; no review was due for what came after that", self.line())
        self.assertNotIn("q1", self.all_ready())
        self.assertFalse((self.repo / "zero.py").exists())
        got = json.loads(self.q("accept", "q1").stdout)["accepted"]                   # the person's word takes it
        self.assertIn("nobody reviewed what run", got[0]["not_reviewed"])
        self.assertTrue((self.repo / "zero.py").exists())

    def test_with_reviews_switched_off_nothing_waits_for_one(self):
        first, where = self.stopped(BIG, mode="off")
        (where / "note.txt").write_text("somebody looked\n", encoding="utf-8")
        rec = self.goes_on(first, where)
        self.assertEqual((rec["files_before"]["files"], self.it()["status"]), (["zero.py"], "done"))
        self.assertIn("q1", self.all_ready())

    def test_a_small_piece_that_was_done_needs_no_second_look_when_it_goes_on(self):
        """ccx committed it, as it was done; that it needed no review was settled then."""
        for big, left in ((False, None), (True, ["zero.py"])):
            with self.subTest(big=big):
                self.tearDown()
                self.setUp()
                first, where = self.stopped("zero = 0\n")
                one = self.goes_on(first, where)
                if big:                                      # its review was due and nobody gave one
                    ledger.write_record(self.p.runs / one["run_id"], {**one, "review": {"verdict": "not-run", "error": "x", "reason": "80 changed code lines"}})
                self.steps("codex", {"files": {"three.py": "three = 3\n"}})
                out = self.ccx("resume", one["run_id"], "a little more")
                last = self.rec(json.loads(out.stdout)["run_id"])
                self.assertIn("zero.py", last["files_before"]["files"], last.get("files_before_error"))
                unseen = assessment.unseen_before(last)
                self.assertEqual(unseen and [f for f in unseen["files"] if f == "zero.py"], left, last["files_before"])

    def test_a_piece_that_stands_as_done_is_looked_at_again_before_all_are_taken(self):
        """An older ccx called it done; or its work went on by hand after that, a big part of it stopped."""
        for by_hand in (False, True):
            with self.subTest(by_hand=by_hand):
                self.tearDown()
                self.setUp()
                first, where = self.stopped("zero = 0\n" if by_hand else BIG)
                if not by_hand:
                    (where / "note.txt").write_text("somebody looked\n", encoding="utf-8")
                one = self.goes_on(first, where)
                if by_hand:
                    self.assertEqual(self.it()["status"], "done")
                    self.steps("codex", {"files": {"big.py": BIG}}, {"files": {"three.py": "three = 3\n"}})
                    half = json.loads(self.ccx("resume", one["run_id"], "go on").stdout)["run_id"]
                    cut = {k: v for k, v in self.rec(half).items() if k != "review"}              # as one that `ccx stop` ended
                    ledger.write_record(self.p.runs / half, {**cut, "ok": False, "kind": "user_stopped", "state": "stopped", "stop_requested": True})
                    (where / "note.txt").write_text("somebody looked\n", encoding="utf-8")
                    last = json.loads(self.ccx("resume", half, "the rest").stdout)["run_id"]
                    self.assertEqual(self.rec(last)["files_before"]["undecided"]["files"], ["big.py"])
                else:
                    wq.update(self.repo, "q1", status="done")
                got = json.loads(self.q("accept", "--all-ready").stdout)
                self.assertNotIn("q1", [x["id"] for x in got["accepted"]])
                self.assertIn("nobody reviewed what run", next(x["why"] for x in got["left_unverified"] if x["id"] == "q1"))
                self.assertFalse((self.repo / "zero.py").exists())
                self.assertIn("q1", [x["id"] for x in json.loads(self.q("accept", "q1").stdout)["accepted"]])

    def test_what_was_added_by_hand_and_still_waits_for_its_review(self):
        one = self.goes_on(*self.stopped("zero = 0\n"))
        self.steps("codex", {"files": {"big.py": BIG}})
        last = json.loads(self.ccx("resume", one["run_id"], "go on").stdout)["run_id"]
        ledger.write_record(self.p.runs / last, {**self.rec(last), "review": {"verdict": "not-run", "error": "nobody could", "reason": "80 changed code lines", "owed": True}})
        self.assertEqual(self.it()["status"], "done")
        got = json.loads(self.q("accept", "--all-ready").stdout)
        why = next(x["why"] for x in got["left_unverified"] if x["id"] == "q1")
        self.assertIn(f"not reviewed: nobody could; read its changes, then `ccx verify {last} --ok 1`, then `ccx q accept q1`", why)
        self.assertNotIn("q1", [x["id"] for x in got["accepted"] + got.get("refused", [])])
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nmode = "off"\n', encoding="utf-8")       # then nobody waits for one
        self.assertIn("q1", self.all_ready())

    def test_what_stands_in_its_way_is_said_first(self):
        """Judged wrong, and its repair failed: reading it is not what it waits for."""
        first, where = self.stopped("zero = 0\n")
        one = self.goes_on(first, where)
        self.ccx("verify", one["run_id"], "--ok", "0")
        self.steps("codex", {"files": {"three.py": "three = 3\n"}})
        last = json.loads(self.ccx("resume", one["run_id"], "mend it").stdout)["run_id"]
        ledger.write_record(self.p.runs / last, {**self.rec(last), "ok": False, "kind": "check_failed", "check": {"cmd": "pytest -q", "passed": False, "exit": 1}})
        self.assertTrue(assessment.unseen_before(self.rec(last)))
        out = self.q("accept", "--all-ready")
        got = json.loads(out.stdout)
        self.assertEqual((out.returncode, [x["id"] for x in got["refused"]], got.get("left_unverified")), (2, ["q1"], None), got)
        self.assertNotIn("nobody reviewed", got["refused"][0]["why"])

    def test_a_half_that_ended_with_an_error_was_never_weighed(self):
        good = {"run_id": "r", "mode": "write", "state": "finished", "ok": True, "result": {"status": "done"}, "check": {"cmd": "pytest -q", "passed": True, "exit": 0}}
        self.assertTrue(delegate._needs_none(good))
        for more in ({"ok": False, "kind": "env"}, {"state": "stopped"}, {"result": {"status": "partial"}}, {"check": None}, {"review_mode": "on"}, {"review_off": True},
                     {"review_mode": "off"}, {"review": {"verdict": "not-run", "error": "x"}}, {"check": {"cmd": "pytest -q", "passed": False, "exit": 1}},
                     {"check": {**good["check"], "script_changed": {"files": ["check.py"], "before": "fails", "why": "x"}}}):
            with self.subTest(more=more):
                self.assertFalse(delegate._needs_none({**good, **more}))


class TestUnseenBefore(unittest.TestCase):
    def test_by_what_the_last_review_was(self):
        before = {"run": "r1", "files": ["a.py", "b.py"]}
        good, part = {"verdict": "pass", "independent": True}, {"run": "r2", "files": ["b.py"]}
        for review, more, left in (
                (good, {}, before), ({**good, "status": "not all seen"}, {}, before), ({**good, "independent": False}, {}, before),
                ({**good, "mutual": True}, {}, before), (None, {}, before), ({"verdict": "skipped"}, {}, before),
                (good, {"unseen": {}}, None), (good, {"unseen": part, "undecided": {}}, None), ({**good, "status": "not all seen"}, {"undecided": part}, part),
                (None, {"undecided": {}}, None), (None, {"unseen": part, "undecided": {}}, None), (None, {"unseen": part}, part),
                ({"verdict": "skipped"}, {"undecided": part}, part)):
            with self.subTest(review=review, more=more), mock.patch.object(assessment, "worktree_repo", return_value=Path("p")):
                rec = {"mode": "write", "cwd": "x", "files_before": {**before, **more}, **({"review": review} if review else {})}
                want = {**before, **more} if left is before else left
                self.assertEqual(assessment.unseen_before(rec), want)
                if want:                                     # nor is it merged by itself
                    self.assertIn("independent", " ".join(autonomy.assessed(assessment.assess(rec), set())))
                self.assertEqual(assessment.unseen_before({**rec, "files_before": {}, "files_before_error": "x"}), {"run": None, "files": []})
        off = {"mode": "write", "cwd": "x", "files_before": before}
        with mock.patch.object(assessment, "worktree_repo", return_value=Path("p")):
            self.assertIsNone(assessment.unseen_before({**off, "review_off": True}))
            self.assertIsNone(assessment.unseen_before({**off, "review_mode": "off"}))
            self.assertEqual(assessment.unseen_before({**off, "review_mode": "off", "review": good}), before)      # asked for later


if __name__ == "__main__":
    unittest.main()
