"""Several pieces taken at once: each check runs again on the final code when something landed after it (fakes and git only)."""
import json
import sys
from pathlib import Path

from ccx import queue as wq
from test_queue_accept import AcceptEnv, git


class TestTogether(AcceptEnv):
    def checks(self, **code):
        """One check per name: a script outside the project that notes its name and then runs `code` in the merged tree."""
        self.log = self.work.parent / "ran.log"
        out = {}
        for name, body in code.items():
            f = self.work.parent / f"{name}.py"
            f.write_text(f"import os, sys\nopen({str(self.log)!r}, 'a').write({name!r} + '\\n')\n"
                         f"print('1 passed')\n{body}\n", encoding="utf-8")
            out[name] = f'"{sys.executable}" "{f}"'
        return out

    def ran(self):
        return self.log.read_text(encoding="utf-8").split()

    def typed(self, title, files, check, **kw):
        """A piece whose own check is `check`, typed with `ccx q add --check`."""
        i = self.piece(title, files, check=check, **kw)
        from ccx import plan_check
        from ccx.config import Paths
        if isinstance(check, str):
            plan_check.mark_typed(Paths(self.hub), self.work, i, check)
            wq.update(self.work, i, check=check, check_from=plan_check.FLAG)
        else:
            wq.update(self.work, i, check=check, check_from=plan_check.PLAN)
        return i

    def pair(self, **more):
        """q1 wants shared.txt as it was; q2 changes it, and its own check does not look."""
        self.repo()
        c = self.checks(first="sys.exit(open('shared.txt').read() != 'base\\n')", second="", **more)
        return self.typed("one", {"a.txt": "a\n"}, c["first"]), self.typed("two", {"shared.txt": "other\n"}, c["second"]), c

    def test_a_later_piece_that_breaks_an_earlier_one_is_told(self):
        q1, q2, c = self.pair()
        out = self.accept("--all-ready", code=2)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1, q2])
        row, = out["broken_together"]
        self.assertEqual((row["ids"], row["landed_after"], row["check"]["cmd"], row["check"]["exit"]), ([q1], [q2], c["first"], 1))
        self.assertIn(f"{q1} passed when it landed and does not pass on the final code, with {q2} in", row["why"])
        self.assertEqual(self.ran(), ["first", "second", "first"])
        # nothing is taken back by itself, and what is said to take it back does
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "other\n")
        self.assertTrue(all(wq.load(self.work)["items"][i].get("merged") for i in (q1, q2)))
        run = wq.load(self.work)["items"][q2]["run"]
        self.assertIn(f"`ccx undo {run} --apply`", out["next"])
        r = self.ccx("undo", run, "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "base\n")
        self.assertTrue((self.work / "a.txt").exists())
        ev, = self.ledger_rows("q_accept_together")
        self.assertEqual((ev["result"], ev["ids"], ev["landed_after"]), ("broken_together", [q1], [q2]))

    def test_what_came_later_is_named_the_last_one_first_and_only_what_came(self):
        q1, q2, c = self.pair(third="")
        q3, q4 = self.typed("three", {"c.txt": "c\n"}, c["third"]), self.typed("four", {"d.txt": "d\n"}, c["third"])
        items = wq.load(self.work)["items"]
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", items[q4]["branch"])
        out = self.accept(q1, q2, q3, q4, code=2)
        row, = out["broken_together"]
        self.assertEqual((row["ids"], row["landed_after"], len(out["accepted"])), ([q1], [q2, q3], 4))
        at = [out["next"].find(items[q]["run"]) for q in (q3, q2)]
        self.assertTrue(0 < at[0] < at[1], out["next"])
        self.assertNotIn(items[q4]["run"], out["next"])

    def test_all_right_together(self):
        self.repo()
        c = self.checks(first="", second="")
        q1, q2 = self.typed("one", {"a.txt": "a\n"}, c["first"]), self.typed("two", {"b.txt": "b\n"}, c["second"])
        out = self.accept(q1, q2)
        self.assertEqual((self.ran(), out["checked_together"]), (["first", "second", "first"], [q1]))
        self.assertNotIn("broken_together", out)

    def test_the_same_command_runs_no_more_than_it_has_to(self):
        self.repo()
        c = self.checks(same="", other="")
        ids = [self.typed(n, {f"{n}.txt": "x\n"}, c[k]) for n, k in (("a", "same"), ("b", "same"), ("c", "other"))]
        out = self.accept("--all-ready")
        self.assertEqual((self.ran(), out["checked_together"]), (["same", "same", "other", "same"], ids[:2]))
        more = [self.typed(n, {f"{n}.txt": "x\n"}, c["same"]) for n in "de"]          # the last one's is that one: it saw them all
        self.log.unlink()
        self.assertNotIn("checked_together", self.accept(*more))
        self.assertEqual(self.ran(), ["same", "same"])
        alone = self.typed("f", {"f.txt": "x\n"}, c["same"])
        self.log.unlink()
        self.assertNotIn("checked_together", self.accept(alone))
        self.assertEqual(self.ran(), ["same"])

    def test_with_check_given_for_all_there_is_nothing_more_to_run(self):
        self.pair(given="")
        out = self.accept("--all-ready", "--check", self.checks(given="")["given"])
        self.assertEqual((self.ran(), len(out["accepted"])), (["given", "given"], 2))
        self.assertFalse({"checked_together", "broken_together"} & set(out))

    def test_a_piece_without_a_check_after_it(self):
        self.repo()
        c = self.checks(first="sys.exit(os.path.exists('b.txt'))")
        q1, q2 = self.typed("one", {"a.txt": "a\n"}, c["first"]), self.piece("two", {"b.txt": "b\n"})
        out = self.accept(q1, q2, code=2)
        self.assertEqual([(x["ids"], x["landed_after"]) for x in out["broken_together"]], [([q1], [q2])])

    def test_what_did_not_stay_in_changes_nothing(self):
        self.repo()
        c = self.checks(first="", second="sys.exit(1)")
        q1, q2 = self.typed("one", {"a.txt": "a\n"}, c["first"]), self.typed("two", {"b.txt": "b\n"}, c["second"])
        out = self.accept(q1, q2, code=2)
        self.assertEqual(([x["id"] for x in out["accepted"]], self.ran()), ([q1], ["first", "second"]))
        self.assertFalse({"checked_together", "broken_together", "not_checked_together"} & set(out))

    def test_stopped_before_it_could_run_again(self):
        q1, q2, c = self.pair()
        dirt = self.checks(dirt="open('.gitignore', 'a').write('x\\n')")["dirt"]
        from ccx import plan_check
        from ccx.config import Paths
        plan_check.mark_typed(Paths(self.hub), self.work, q2, dirt)
        wq.update(self.work, q2, check=dirt)
        out = self.accept("--all-ready", code=2)
        self.assertEqual(self.ran(), ["first", "dirt"])
        row, = out["not_checked_together"]
        self.assertEqual((row["ids"], row["landed_after"]), ([q1], [q2]))
        self.assertIn("left changes in tracked files", row["why"])
        self.assertIn("first settle what the `why` in `not_checked_together` says", out["next"])
        self.assertNotIn("broken_together", out)

    def test_the_project_moves_or_gets_edits_meanwhile(self):
        for what, key in (("import subprocess; n > 1 and subprocess.run(['git', 'checkout', '-qb', 'else'], check=True)", "not_checked_together"),
                          ("n > 1 and open('shared.txt', 'a').write('more')", "dirty_after")):
            with self.subTest(key):
                self.setUp()
                self.repo()
                c = self.checks(first="n = open(%r).read().count('first')\n%s" % (str(self.work.parent / "ran.log"), what), second="")
                q1, q2 = self.typed("one", {"a.txt": "a\n"}, c["first"]), self.typed("two", {"b.txt": "b\n"}, c["second"])
                out = self.accept(q1, q2, code=2)
                self.assertEqual(self.ran(), ["first", "second", "first"])
                self.assertIn(key, out)
                self.assertNotIn("broken_together", out)

    def test_what_a_piece_may_change_is_judged_only_at_its_own_merge(self):
        self.repo()
        c = self.checks(listed="sys.exit(os.path.exists('bad'))", second="")
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        from ccx.config import Paths
        Paths(self.hub).user_tiers.write_text(f"[check]\nplan_commands = {json.dumps([c['listed']])}\n", encoding="utf-8")
        q1 = self.typed("one", {"a.txt": "a\n"}, {"changed_only": ["a.txt"], "run": c["listed"]})
        q2 = self.typed("two", {"b.txt": "b\n"}, {"changed_only": ["b.txt"]})
        q3 = self.typed("three", {"c.txt": "c\n"}, c["second"])
        out = self.accept(q1, q2, q3)
        self.assertEqual((self.ran(), out["checked_together"]), (["listed", "second", "listed"], [q1]))

    def skipping(self):
        """A command that runs the tests in t/, and a piece's test that is skipped once b.txt is there."""
        self.repo()
        t = f'"{sys.executable}" -m unittest discover -s t'
        (self.work / "t").mkdir()
        (self.work / "t" / "keep.txt").write_text("", encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "t")
        return t, {"t/test_a.py": "import unittest, os\n\n\nclass A(unittest.TestCase):\n    @unittest.skipIf(os.path.exists('b.txt'), 'b')\n"
                   "    def test_a(self):\n        pass\n"}

    def test_tests_that_ran_before_and_do_not_any_more(self):
        t, one = self.skipping()
        c = self.checks(second="")
        q1 = self.typed("one", one, t)
        q2 = self.typed("two", {"b.txt": "b\n"}, c["second"])
        out = self.accept(q1, q2, code=2)
        self.assertIn("does not count", out["broken_together"][0]["why"])

    def test_the_same_command_that_a_later_piece_keeps_from_testing(self):
        """It lands, as somebody said that it is right; the tests of the one before it do not run any more."""
        t, one = self.skipping()
        q1, q2 = self.typed("one", one, t), self.typed("two", {"b.txt": "b\n"}, t)
        run = wq.load(self.work)["items"][q2]["run"]
        self.assertEqual(self.ccx("verify", run, "--ok", "1").returncode, 0)
        out = self.accept(q1, q2, code=2)
        self.assertEqual([(x["ids"], x["landed_after"]) for x in out["broken_together"]], [([q1], [q2])])

    def test_a_check_that_cannot_start_leaves_the_answer_whole(self):
        from unittest import mock
        from ccx import accept
        from ccx.config import Paths
        self.repo()
        was = git(self.work, "rev-parse", "HEAD")
        git(self.work, "commit", "-q", "--allow-empty", "-m", "later")
        tip = git(self.work, "rev-parse", "HEAD")
        landed = [{"id": i, "run": i, "of": i, "was": a, "tip": b, "check": {"passed": True}, "step": {"check": c}}
                  for i, a, b, c in (("q1", "0", was, "one"), ("q2", was, tip, "two"))]
        for error in (OSError(), ValueError("settings")):
            with mock.patch.object(accept, "run_check", side_effect=error):
                out = accept._still_right(Paths(self.hub), {}, self.work, landed, "work", "refs/heads/work", tip, None, 9)
            self.assertEqual([x["ids"] for x in out["not_checked_together"]], [["q1"]])
            self.assertIn(str(error) or "OSError", out["not_checked_together"][0]["why"])


del AcceptEnv
