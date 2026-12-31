"""A writer that starts alone while others of its list have finished in copies of their own and nobody accepted them yet: it gets
a copy too, so one `ccx q accept --all-ready` lands them all (fakes and git only)."""
import json
import shutil

from ccx import queue as wq
from ccx.commands import workqueue
from test_queue_accept import AcceptEnv, git


class TestTheOneThatIsLeft(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.env["FAKE_WRITE"] = "shared.txt=c"                          # a file git tracks: a new one stops no `accept`
        self.new = wq.add(self.work, "new", "new")["id"]
        wq.update(self.work, self.new, status="failed")                   # only named by left(): no run takes it
        self.first = [self.piece("a", {"a.txt": "a"}), self.piece("b", {"b.txt": "b"})]

    def add(self, *args):
        return self.q("add", "c", "--brief", "write shared.txt", "--to", "codex", "--mode", "write", "--check", "git grep c -- shared.txt", *args)["id"]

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
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "c")

    def test_nothing_is_left_to_land(self):
        for i in self.first:
            wq.update(self.work, i, merged="0" * 40, verdict=True)
        self.assertNotIn("worktree", self.alone())

    def test_what_was_turned_down_does_not_count(self):
        wq.update(self.work, self.first[0], rejected=True)
        wq.update(self.work, self.first[1], verdict=False)
        self.assertNotIn("worktree", self.alone())

    def test_a_split_piece_whose_parts_are_accepted_and_a_copy_that_is_gone_do_not_count(self):
        wq.add(self.work, "part", "part", parent=self.first[0])
        shutil.rmtree(self.item(self.first[1])["worktree"])
        self.assertEqual(self.left(), 0)

    def test_one_that_did_not_get_done_yet_counts(self):
        for status in "unverified", "blocked", "todo", "doing":
            with self.subTest(status):
                wq.update(self.work, self.first[0], status=status)
                self.assertEqual(self.left(), 2)
        wq.update(self.work, self.first[0], status="failed")
        self.assertEqual(self.left(), 1)

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def left(self):
        return workqueue._to_land(wq.load(self.work), [{"id": self.new}])

    def test_one_that_another_waits_for_stays_in_the_folder_so_that_one_goes_on_in_the_same_run(self):
        i = self.add()
        after = self.q("add", "d", "--brief", "look at it", "--to", "codex", "--mode", "read", "--dep", i)["id"]
        got = self.run_it()
        self.assertNotIn("worktree", got[i])
        self.assertIn(after, got, json.dumps(got))

    def goes_on_after(self, *args, first, both):
        i = self.add()
        after = self.q("add", "d", "--brief", "look at it", "--to", "codex", "--mode", "read", *(i if x == "it" else x for x in args))["id"]
        wq.update(self.work, i, **first)
        for x in i, after:
            wq.update(self.work, x, **both)
        got = self.run_it()
        self.assertNotIn("worktree", got[i])
        self.assertIn(after, got, json.dumps(got))

    def test_so_does_one_that_failed_once_and_is_tried_again(self):
        self.goes_on_after("--dep", "it", first={"failures": 1}, both={})

    def test_so_does_one_that_shares_a_file_with_the_next(self):
        self.goes_on_after(first={}, both={"files": ["shared.txt"]})

    def test_with_gate_the_next_piece_waits_for_a_yes_anyway_so_it_gets_a_copy(self):
        i = self.add()
        self.q("add", "d", "--brief", "look at it", "--to", "codex", "--mode", "read", "--dep", i)
        self.assertTrue(self.run_it("--gate")[i].get("worktree"))

    def test_one_whose_next_piece_waits_for_the_others_as_well_gets_a_copy(self):
        i = self.add()
        self.q("add", "all", "--brief", "put it together", "--to", "codex", "--mode", "write", "--dep", i, "--dep", self.first[0])
        self.assertTrue(self.run_it()[i].get("worktree"))
        self.assertEqual({x["id"] for x in self.q("accept", "--all-ready")["accepted"]}, {*self.first, i})

    def test_a_part_of_a_piece_that_another_waits_for_stays_there_too(self):
        whole = wq.add(self.work, "whole", "whole")["id"]
        wq.update(self.work, whole, status="split")
        part, other = (wq.add(self.work, x, x, parent=whole)["id"] for x in ("part", "other"))

        def left():
            return workqueue._to_land(wq.load(self.work), [wq.load(self.work)["items"][part]])
        self.assertEqual(left(), 2)
        after = wq.add(self.work, "after", "after", deps=[whole])["id"]
        self.assertEqual(left(), 0)                                      # once `other` is done as well
        wq.update(self.work, other, status="doing")
        self.assertEqual(left(), 0)
        wq.update(self.work, after, status="done")
        self.assertEqual(left(), 2)
