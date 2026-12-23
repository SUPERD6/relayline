"""#1290: two ccx projects in one repository, each with its queue, both merging into the branch checked out there. An
accept in one, after an accept in the other was killed between its merge and its records (#1229), stops as it would in
the other one, and says where to go; it used to delete the record, and nobody heard of that unchecked merge again.
Real processes (only the one this test started is killed), git in temp folders."""
import contextlib
import json
import os
from pathlib import Path
from unittest import mock

from test_accept_unfinished_1229 import PASS, KilledEnv
from test_queue_accept import git

from ccx import grant_actions
from ccx import queue as wq
from ccx.config import Paths


class TwoQueues(KilledEnv):
    def setUp(self):
        super().setUp()
        self.one, self.other = self.work, self.work / "other"

    @contextlib.contextmanager
    def in_other(self):
        self.work = self.other
        try:
            yield
        finally:
            self.work = self.one

    def killed_in_one(self):
        """-> (the piece whose accept was killed in the first project, a ready piece of the second project)"""
        q1, _, self.prev = self.killed()
        (self.other / ".ccx").mkdir(parents=True)
        (self.other / ".ccx" / "context.md").write_text("# other\n", encoding="utf-8")
        with self.in_other():
            mine = self.piece("elsewhere", {"c.txt": "c\n"}, check=None, day="20261030",
                              record={"check": {"cmd": "x", "passed": True}})
        self.assertEqual(mine, q1)                        # both queues count from q1: the id alone does not tell
        return q1, mine

    def records(self):
        return sorted(Paths(self.hub).state.glob("land-*.open.json"))


class TestAnAcceptInTheOtherProject(TwoQueues):
    def test_it_stops_and_the_record_stays(self):
        q1, mine = self.killed_in_one()
        head, records = git(self.one, "rev-parse", "HEAD"), self.records()
        self.assertEqual(len(records), 1)
        with self.in_other():
            dry = self.next_accept(mine, "--check", PASS, "--dry-run", code=2)
            out = self.next_accept(mine, "--check", PASS, code=2)
        for got in (dry, out):
            left = got["unfinished"]
            self.assertEqual((left["id"], left["prev"], left["head"]), (q1, self.prev, head), got)
            self.assertEqual(Path(left["queue"]).resolve(), self.one.resolve())
            self.assertIn(left["queue"], left["why"])
            self.assertIn(f"`ccx q accept {q1}` in {left['queue']}", left["next"])
            self.assertEqual([x["id"] for x in got["refused"]], [mine])
            self.assertNotIn("unfinished_cleared", got)
        self.assertEqual(out["accepted"], [])
        self.assertEqual(self.records(), records)
        self.assertEqual(git(self.one, "rev-parse", "HEAD"), head)
        self.assertFalse(wq.load(self.other)["items"][mine].get("merged"))

    def test_what_a_person_is_shown_before_a_grant_is_not_the_other_one_s_check(self):
        _, mine = self.killed_in_one()
        p, records = Paths(self.hub), self.records()
        op = {"kind": "merge", "project": str(self.other), "payload": {"ids": [mine], "check": None}}
        with mock.patch.dict(os.environ, self.env):
            seen = grant_actions._prepare(p, op)["pieces"][mine]
        self.assertNotIn("check", seen)
        self.assertNotIn("cut-off", str(seen.get("check_says")))
        self.assertEqual(self.records(), records)

    def test_settled_in_its_own_project_the_other_one_goes_on(self):
        q1, mine = self.killed_in_one()
        out = self.next_accept(q1, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertEqual(self.records(), [])
        with self.in_other():
            out = self.next_accept(mine, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [mine], out)

    def test_a_record_the_other_queue_has_settled_is_dropped_with_a_note(self):
        q1, mine = self.killed_in_one()
        git(self.one, "reset", "-q", "--hard", self.prev)
        with self.in_other():
            out = self.next_accept(mine, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [mine], out)
        self.assertIn(q1, out["unfinished_cleared"])
        self.assertEqual(self.records(), [])


class TestAsBefore(TwoQueues):
    def test_its_own_accept_says_nothing_about_a_folder(self):
        q1, q2, _ = self.killed()
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertNotIn("queue", out["unfinished"])
        self.assertNotIn("whose queue has it", out["unfinished"]["next"])
        self.assertNotIn("in the queue of", out["unfinished"]["why"])

    def test_a_record_without_a_folder_goes_by_the_queue_asked_from(self):
        _, mine = self.killed_in_one()
        rec = self.records()[0]
        about = json.loads(rec.read_text(encoding="utf-8"))
        about.pop("root")
        rec.write_text(json.dumps({**about, "id": "q9"}), encoding="utf-8")
        with self.in_other():
            out = self.next_accept(mine, "--check", PASS, code=0)
        self.assertIn("q9 is not in the queue any more", out["unfinished_cleared"])
