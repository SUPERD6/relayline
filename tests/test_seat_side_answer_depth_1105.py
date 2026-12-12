"""#1105: a board message answered in a seat's sub-session (side_message) is not a new task, so it must not zero the
seat's task count: find_seat after the side answer picks what it picked before. Fake CLIs only; runs are real
`delegate.run` chains, as in test_fix_round_lead_session_1092.py.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import delegate, ledger  # noqa: E402
from ccx.commands import common  # noqa: E402
from ccx.commands.common import find_seat  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_fix_round_inherits_1068 import Base  # noqa: E402

SEAT = "reviewer"
SEAT_MAX_DEPTH = 4         # the real cap is 30; a short one keeps the chains of real fake-CLI runs short


class TestSeatSideAnswerDepth(Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(common, "SEAT_MAX_DEPTH", SEAT_MAX_DEPTH)
        patch.start()
        self.addCleanup(patch.stop)

    def chain(self, n):
        """A seat run at continue_depth n (n tasks continued in its session) -> its run id."""
        rid = None
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            for _ in range(n + 1):
                req = self.request(caller="claude", review="off", label=f"seat:{SEAT}")
                if rid:
                    req.resume_run, req.continued = rid, True
                rid = delegate.run(req, Paths(self.hub))["run_id"]
        self.assertEqual(ledger.load_run(Paths(self.hub), rid)["continue_depth"], n)
        return rid

    def find(self):
        return find_seat(Paths(self.hub), SEAT, self.work, "codex")

    def side_answer(self, rid):
        """A board message answered in the sub-session of rid (board.resume_answer's request) -> its record."""
        req = delegate.Request(to="codex", brief="a board message", resume_run=rid, caller="claude", escalate=False,
                               cwd=self.work, side_message=True)
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            return delegate.run(req, Paths(self.hub))

    def test_side_answer_at_the_cap_does_not_reopen_the_seat(self):
        rid = self.chain(SEAT_MAX_DEPTH - 1)            # the next task would be the SEAT_MAX_DEPTH+1-th: a new session
        self.assertIsNone(self.find())
        rec = self.side_answer(rid)
        self.assertEqual(rec["label"], f"seat:{SEAT}")  # it is the seat's row that the side answer adds
        self.assertIsNone(self.find())

    def test_side_answer_below_the_cap_leaves_the_pick_as_it_was(self):
        rid = self.chain(2)
        self.assertEqual(self.find(), rid)
        rec = self.side_answer(rid)
        self.assertEqual(rec["continue_depth"], 2)
        # the newest row of the seat is now the side answer's, still at depth 2: the session stays open
        self.assertEqual(self.find(), rec["run_id"])
        self.assertEqual(ledger.load_run(Paths(self.hub), rec["run_id"])["continue_depth"], 2)

    def test_side_answer_to_a_depth_zero_run_stays_at_zero(self):
        rec = self.side_answer(self.chain(0))
        self.assertEqual(rec["continue_depth"], 0)

    def test_side_answer_is_not_a_resume_chain_link(self):
        rec = self.side_answer(self.chain(2))
        self.assertEqual(rec["resume_chain"], 0)

    def test_a_seat_task_after_a_side_answer_is_depth_n_plus_one(self):
        rid = self.chain(2)
        side = self.side_answer(rid)["run_id"]
        req = self.request(caller="claude", review="off", label=f"seat:{SEAT}")
        req.resume_run, req.continued = side, True
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            nxt = delegate.run(req, Paths(self.hub))
        self.assertEqual(nxt["continue_depth"], 3)

    def test_side_answers_in_a_row_keep_the_depth(self):
        rid = self.chain(SEAT_MAX_DEPTH - 1)
        rid = self.side_answer(rid)["run_id"]
        self.side_answer(rid)
        self.assertIsNone(self.find())

    def test_without_a_side_answer_nothing_changes(self):
        rid = self.chain(0)
        self.assertEqual(self.find(), rid)
        rid = self.chain(SEAT_MAX_DEPTH - 1)
        self.assertIsNone(self.find())

    def test_a_fresh_run_is_still_depth_zero(self):
        rid = self.chain(0)
        self.side_answer(rid)
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            fresh = delegate.run(self.request(caller="claude", review="off", label=f"seat:{SEAT}"), Paths(self.hub))
        self.assertEqual(fresh["continue_depth"], 0)


if __name__ == "__main__":
    unittest.main()
