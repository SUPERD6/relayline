"""#2314: a joint check that ran no test, or where nothing shows that one ran, accepts no piece by itself. A person's
verdict or an independent review still does, and a check whose tests are seen to run needs nothing more."""

import json
import sys
import unittest
from pathlib import Path

from ccx import plan_check, queue as wq
from ccx.config import Paths
from ccx.testsran import NOTE_FAILED
from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv

PY = f'"{sys.executable}" -B -m '
DISCOVER = PY + "unittest discover -s . -p "
GOOD = """\
import unittest
from pathlib import Path

class Contents(unittest.TestCase):
    def test_merged(self):
        self.assertEqual(Path("shared.txt").read_text().strip(), "updated")
"""
SKIPPED = GOOD + """
def setUpModule():
    raise unittest.SkipTest("not here")
"""
BAD = GOOD.replace('"updated"', '"something else"')
SILENT = "pass\n"
EMPTY, SHOWN, FAILS = DISCOVER + "skipped_mod.py", DISCOVER + "good_mod.py", DISCOVER + "bad_mod.py"
HIDES = f'{FAILS} || "{sys.executable}" -c "pass"'          # as `|| true`, where there is no `true`
UNKNOWN = f'"{sys.executable}" -B test_silent.py'          # named like tests, and says nothing


class Env(RejectEnv):
    def setUp(self):
        super().setUp()
        for name, text in {"skipped_mod.py": SKIPPED, "good_mod.py": GOOD, "bad_mod.py": BAD, "test_silent.py": SILENT}.items():
            (self.work / name).write_text(text, encoding="utf-8")
        self.repo()

    def head(self):
        return git(self.work, "rev-parse", "HEAD")

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def typed(self, i, cmd):
        """The piece has a check of its own, as `ccx q add --check` notes it."""
        wq.update(self.work, i, check=cmd, check_from=plan_check.FLAG)
        plan_check.mark_typed(Paths(self.hub), self.work, i, cmd)

    def can_start(self, gate=False):
        return [x["id"] for x in wq.ready(wq.judged(Paths(self.hub), wq.load(self.work)), gate)]


class TestJointCheckWithNoAnswer(Env):
    def setUp(self):
        super().setUp()
        self.one = self.piece("first", {"shared.txt": "updated\n"}, check=None, status="unverified")
        self.dep = wq.add(self.work, "next", "read shared.txt", deps=[self.one])["id"]
        self.run_id = self.item(self.one)["run"]
        self.before = self.head()

    def held(self, which, cmd, key):
        out = self.accept(which, "--check", cmd, code=2)
        self.assertEqual(out["accepted"], [])
        row, = out["rolled_back"]
        self.assertEqual((row["id"], row["check"]["exit"]), (self.one, 0))
        self.assertTrue(row["check"][key])
        self.assertIn(row["check"][key], row["why"])
        self.assertIn(f"`ccx verify {self.run_id} --ok 1`", row["why"])
        self.assertIn("this merge was rolled back", row["why"])
        self.assertEqual((self.head(), git(self.work, "status", "--porcelain")), (self.before, ""))
        self.assertEqual((self.work / "shared.txt").read_text(), "base\n")
        it = self.item(self.one)                                    # the work is kept, and still waits for somebody
        self.assertEqual((it["status"], it.get("verdict"), it.get("merged")), ("unverified", None, None))
        self.assertEqual((Path(it["worktree"]) / "shared.txt").read_text(), "updated\n")
        self.assertNotIn("verdict", self.rec(self.run_id))
        self.assertEqual(self.can_start(), [])
        event = self.ledger_rows("q_accept")[-1]
        self.assertEqual((event["result"], event["check"][key]), ("rolled_back", row["check"][key]))

    def test_no_test_ran(self):
        self.held(self.one, EMPTY, "none_ran")

    def test_nothing_shows_that_one_ran(self):
        self.held(self.one, UNKNOWN, "unconfirmed")

    def test_then_a_verdict_lets_it_in(self):
        self.held(self.one, UNKNOWN, "unconfirmed")
        self.verdict(self.run_id, True)
        out = self.accept(self.one, "--check", UNKNOWN)
        self.assertEqual([r["id"] for r in out["accepted"]], [self.one])
        self.assertTrue(out["accepted"][0]["check"]["unconfirmed"])
        self.assertEqual((self.work / "shared.txt").read_text(), "updated\n")
        self.assertEqual(self.can_start(), [self.dep])

    def test_the_verdict_never_says_that_such_a_check_passed(self):
        self.verdict(self.run_id, True)
        self.accept(self.one, "--check", EMPTY)
        self.assertNotIn("check passed", json.dumps(self.rec(self.run_id)["verdict"]))

    def test_a_check_whose_tests_are_seen_needs_nothing_more(self):
        out = self.accept(self.one, "--check", SHOWN)
        self.assertEqual([r["id"] for r in out["accepted"]], [self.one])
        self.assertFalse({"none_ran", "unconfirmed"} & set(out["accepted"][0]["check"]))
        self.assertTrue(self.rec(self.run_id)["verdict"]["ok"])
        self.assertEqual(self.can_start(), [self.dep])

    def test_a_failed_check_is_told_as_before(self):
        row, = self.accept(self.one, "--check", FAILS, code=2)["rolled_back"]
        self.assertIn("the joint check failed on the merged tree", row["why"])
        self.assertEqual(self.head(), self.before)

    def test_a_command_that_is_no_test_still_counts_by_its_exit_code(self):
        cmd, _ = self.joint()
        self.assertEqual([r["id"] for r in self.accept(self.one, "--check", cmd)["accepted"]], [self.one])

    def test_a_branch_that_was_merged_by_hand_stays_and_is_not_accepted(self):
        git(self.work, "merge", "--no-ff", "-qm", "by hand", self.item(self.one)["branch"])
        at = self.head()
        row, = self.accept(self.one, "--check", EMPTY, code=2)["rolled_back"]
        self.assertIn("nothing was taken back", row["why"])
        self.assertEqual(self.head(), at)
        self.assertNotIn("verdict", self.rec(self.run_id))
        self.assertEqual(self.can_start(), [])

    def test_what_waits_on_it_is_not_landed_either(self):
        two = self.piece("on top", {"b.txt": "b\n"}, deps=[self.one])
        out = self.accept(self.one, two, "--check", EMPTY, code=2)
        self.assertEqual((out["accepted"], [r["id"] for r in out["skipped"]]), ([], [two]))


class TestAllReady(Env):
    def test_a_piece_with_its_own_passed_check_is_not_landed_on_an_empty_joint_check(self):
        one = self.piece("first", {"shared.txt": "updated\n"})
        before = self.head()
        for cmd in (EMPTY, UNKNOWN):
            out = self.accept("--all-ready", "--check", cmd, code=2)
            self.assertEqual((out["accepted"], [r["id"] for r in out["rolled_back"]]), ([], [one]))
            self.assertEqual(self.head(), before)
            self.assertNotIn("verdict", self.rec(self.item(one)["run"]))
        self.assertEqual([r["id"] for r in self.accept("--all-ready", "--check", SHOWN)["accepted"]], [one])

    def test_an_independent_review_that_passed_lands_it(self):
        one = self.piece("first", {"shared.txt": "updated\n"}, check=None, record={
            "review": {"verdict": "pass", "by": "claude", "issues": []}})
        out = self.accept("--all-ready", "--check", UNKNOWN)
        self.assertEqual([r["id"] for r in out["accepted"]], [one])

    def test_a_review_from_before_does_not_answer_for_a_test_that_fails_after_the_merge(self):
        one = self.piece("first", {"shared.txt": "updated\n"}, check=None, record={
            "review": {"verdict": "pass", "by": "claude", "issues": []}})
        before = self.head()
        row, = self.accept("--all-ready", "--check", HIDES, code=2)["rolled_back"]
        self.assertEqual((row["check"]["exit"], self.head()), (0, before))
        self.assertIn("its report says that a test failed (FAILED (failures=1))", row["why"])
        self.verdict(self.item(one)["run"], True)
        self.assertEqual([r["id"] for r in self.accept("--all-ready", "--check", HIDES)["accepted"]], [one])

    def test_its_own_check_that_shows_nothing_lands_nothing(self):
        """No --check given: the piece's own one runs on the merged tree."""
        one = self.piece("first", {"shared.txt": "updated\n"})
        self.typed(one, UNKNOWN)
        before = self.head()
        for which in (one, "--all-ready"):
            row, = self.accept(which, code=2)["rolled_back"]
            self.assertIn("does not count", row["why"])
            self.assertEqual(self.head(), before)


class TestNamingAnUnverifiedPiece(Env):
    """`ccx q accept <id>` is itself the word of somebody who looked: one step, whatever the piece's own check shows."""

    def setUp(self):
        super().setUp()
        self.one = self.piece("first", {"shared.txt": "updated\n"}, check=None, status="unverified")

    def test_its_own_check_that_shows_nothing_does_not_stand_in_the_way(self):
        for cmd in (EMPTY, UNKNOWN):
            with self.subTest(cmd):
                one = self.piece(f"named {cmd == EMPTY}", {f"{cmd == EMPTY}.txt": "x\n"}, check=None, status="unverified")
                self.typed(one, cmd)
                row, = self.accept(one)["accepted"]
                self.assertTrue(row["check"].get("none_ran") or row["check"].get("unconfirmed"))
                said = self.rec(self.item(one)["run"])["verdict"]
                self.assertTrue(said["ok"])
                self.assertIn("does not count", json.dumps(said))

    def test_a_failure_that_nobody_saw_before_the_merge_does(self):
        self.typed(self.one, HIDES)
        before = self.head()
        self.assertIn("a test failed", self.accept(self.one, code=2)["rolled_back"][0]["why"])
        self.assertEqual(self.head(), before)

    def test_one_that_its_run_reported_too_does_not(self):
        two = self.piece("seen", {"two.txt": "x\n"}, check=None, status="unverified", record={
            "check": {"cmd": HIDES, "exit": 0, "passed": True, "unconfirmed": "x", "weak": "x", "note": NOTE_FAILED}})
        self.typed(two, HIDES)
        self.assertEqual([r["id"] for r in self.accept(two)["accepted"]], [two])

    def test_one_that_fails_does(self):
        self.typed(self.one, FAILS)
        before = self.head()
        self.assertIn("failed", self.accept(self.one, code=2)["rolled_back"][0]["why"])
        self.assertEqual(self.head(), before)

    def test_all_ready_names_nothing(self):
        self.typed(self.one, UNKNOWN)
        before = self.head()
        out = self.accept("--all-ready")
        self.assertEqual((out["accepted"], [x["id"] for x in out["left_unverified"]], self.head()), ([], [self.one], before))


class TestInTheProjectFolder(Env):
    def test_a_check_with_no_answer_leaves_it_unverified(self):
        one = self.piece("local", {}, check=None, status="unverified")
        wq.update(self.work, one, worktree=None, branch=None)
        for cmd in (EMPTY, UNKNOWN):
            row, = self.accept(one, "--check", cmd, code=2)["failed"]
            self.assertIn("does not count", row["why"])
            self.assertNotIn("then `ccx q accept", row["why"])                       # nothing to merge: the verdict is all it takes
            self.assertEqual(self.item(one)["status"], "unverified")
            self.assertNotIn("verdict", self.rec(self.item(one)["run"]))
        self.assertEqual([r["id"] for r in self.accept(one)["accepted"]], [one])        # said by hand, as before


class TestRejectedThenDoneAgain(Env):
    """The newer run of a rejected piece speaks for it only with a check that counts."""

    def test_a_check_with_no_answer_does_not_release_what_waits(self):
        one = self.piece("first", {})
        wq.update(self.work, one, worktree=None, branch=None)               # in the project folder: nothing to merge
        dep = wq.add(self.work, "next", "read shared.txt", deps=[one])["id"]
        run_id = self.item(one)["run"]
        self.assertEqual(self.can_start(), [dep])
        self.verdict(run_id, False)
        self.assertEqual(self.can_start(), [])
        for n, key in enumerate(("none_ran", "unconfirmed")):
            chk = {"cmd": "pytest", "passed": True, "exit": 0, key: "nothing shows a test", "weak": "nothing shows a test"}
            redo = self.redo(run_id, f"20990101-00000{n}-redo", later=1.0 + n, check=chk)
            self.assertEqual(self.can_start(), [], key)
            self.assertIn(redo, self.items()[one]["rejected"])
        self.redo(run_id, "20990101-000003-redo", later=3.0, check={"cmd": "pytest", "passed": True, "exit": 0})
        self.assertEqual(self.can_start(), [dep])                           # one that counts does

    def test_a_verdict_on_the_newer_run_does(self):
        one = self.piece("first", {})
        wq.update(self.work, one, worktree=None, branch=None)
        dep = wq.add(self.work, "next", "read shared.txt", deps=[one])["id"]
        run_id = self.item(one)["run"]
        self.verdict(run_id, False)
        redo = self.redo(run_id, "20990101-000000-redo",
                         check={"cmd": "pytest", "passed": True, "exit": 0, "unconfirmed": "nothing shows a test"})
        self.assertEqual(self.can_start(), [])
        self.verdict(redo, True)
        self.assertEqual(self.can_start(), [dep])


if __name__ == "__main__":
    unittest.main()
