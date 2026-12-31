"""A writer that starts alone while others of its list have finished in copies of their own and nobody accepted them yet: it gets
a copy too, so one `ccx q accept --all-ready` lands them all (fakes and git only)."""
import json

from ccx import queue as wq
from test_queue_accept import AcceptEnv, git


class TestTheOneThatIsLeft(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.env["FAKE_WRITE"] = "c.txt=c"
        self.first = [self.piece("a", {"a.txt": "a"}), self.piece("b", {"b.txt": "b"})]

    def add(self, *args):
        return self.q("add", "c", "--brief", "write c.txt", "--to", "codex", "--mode", "write", "--check", "git grep --untracked c -- c.txt", *args)["id"]

    def run_it(self, *args):
        out = self.q("run", "--from", "claude", *args)
        return {r["id"]: r for r in out["results"]}

    def alone(self):
        i = self.add()
        return self.run_it()[i]

    def test_all_land_at_once(self):
        for args in ((), ("--lanes", "1")):
            with self.subTest(args):
                last = self.add()
                self.assertTrue(self.run_it(*args)[last].get("worktree"))
                self.assertEqual(git(self.work, "status", "--porcelain"), "")
        done = self.q("accept", "--all-ready")
        self.assertEqual([x["id"] for x in done["accepted"]][:2], self.first, done)
        self.assertTrue(all((self.work / f"{x}.txt").exists() for x in "abc"))

    def test_nothing_is_left_to_land(self):
        for i in self.first:
            wq.update(self.work, i, merged="0" * 40, verdict=True)
        self.assertNotIn("worktree", self.alone())

    def test_what_was_turned_down_does_not_count(self):
        wq.update(self.work, self.first[0], rejected=True)
        wq.update(self.work, self.first[1], verdict=False)
        self.assertNotIn("worktree", self.alone())

    def test_one_that_another_waits_for_lands_with_them_and_the_other_goes_on_then(self):
        i = self.add()
        after = self.q("add", "d", "--brief", "look at it", "--to", "codex", "--mode", "read", "--dep", i)["id"]
        got = self.run_it()
        self.assertTrue(got[i].get("worktree"))
        self.assertNotIn(after, got, json.dumps(got))
        self.assertEqual({x["id"] for x in self.q("accept", "--all-ready")["accepted"]}, {*self.first, i})
        self.assertIn(after, self.run_it())
