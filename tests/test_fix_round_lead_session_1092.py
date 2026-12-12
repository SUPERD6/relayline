"""#1092: the review fix round and `ccx resume` keep the lead conversation (`lead_session`) in their record and ledger
row, so the by-lead views (tokenflow's leads(), `session_runs`) count them. Fake CLIs only; the fix round is driven in
this process with a review stub, as test_fix_round_inherits_1068.py does.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger  # noqa: E402
from ccx.commands.memory import session_runs  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.tokenflow import Flow  # noqa: E402
from test_fix_round_inherits_1068 import Base  # noqa: E402

LEAD_A, LEAD_B = "lead-aaaa-1092", "lead-bbbb-1092"


class TestFixRoundLeadSession(Base):
    def test_fix_round_keeps_the_lead_session_in_record_and_ledger(self):
        rec, *_ = self.drive(self.request(caller="claude", lead_session=LEAD_A))
        self.assertEqual(rec["lead_session"], LEAD_A)
        rows = [r for r in ledger.rows(Paths(self.hub)) if not r.get("type")]
        self.assertEqual(len(rows), 2, rows)                       # the first round and its fix round
        self.assertEqual([r["lead_session"] for r in rows], [LEAD_A, LEAD_A])

    def test_by_lead_views_count_the_fix_round_once(self):
        self.drive(self.request(caller="claude", lead_session=LEAD_A))
        p = Paths(self.hub)
        rows = [r for r in ledger.rows(p) if not r.get("type")]
        groups = Flow.leads(rows)
        self.assertEqual([(g["session"], g["runs"]) for g in groups], [(LEAD_A, 2)])      # both rounds, no third
        want = round(sum(float(r.get("ae_usd") or 0.0) for r in rows), 4)                # each round's own row, once
        self.assertEqual(groups[0]["usd"], want)
        self.assertEqual(session_runs(p, LEAD_A).count("\n") + 1, 2)

    def test_a_run_without_a_fix_round_is_unchanged(self):
        from unittest import mock
        import os
        from ccx import delegate
        env = {"FAKE_LOG": str(self.log)}
        with mock.patch.dict(os.environ, env):
            rec = delegate.run(self.request(caller="claude", lead_session=LEAD_A, review="off"), Paths(self.hub))
        self.assertEqual(rec["lead_session"], LEAD_A)
        rows = [r for r in ledger.rows(Paths(self.hub)) if not r.get("type")]
        self.assertEqual([r["lead_session"] for r in rows], [LEAD_A])
        self.assertEqual([(g["session"], g["runs"]) for g in Flow.leads(rows)], [(LEAD_A, 1)])


class TestResumeLeadSession(Base):
    FIRST = ("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read",
             "--review", "off", "--no-escalate", "first")

    def rec(self, run_id):
        return ledger.load_run(Paths(self.hub), run_id)

    def start(self):
        r = self.ccx(*self.FIRST, env={"CLAUDE_CODE_SESSION_ID": LEAD_A})
        out = json.loads(r.stdout)
        self.assertTrue(out.get("ok"), r.stdout + r.stderr)
        self.assertEqual(self.rec(out["run_id"])["lead_session"], LEAD_A)
        return out["run_id"]

    def test_resume_from_another_lead_records_the_current_one(self):
        rid = self.start()
        r = self.ccx("resume", rid, "go on", "--from", "claude", env={"CLAUDE_CODE_SESSION_ID": LEAD_B})
        new = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.rec(new)["lead_session"], LEAD_B)
        rows = [x for x in ledger.rows(Paths(self.hub)) if x.get("run_id") == new]
        self.assertEqual([x["lead_session"] for x in rows], [LEAD_B])

    def test_resume_with_no_lead_around_keeps_the_earlier_one(self):
        rid = self.start()
        r = self.ccx("resume", rid, "go on", "--from", "claude")
        new = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.rec(new)["lead_session"], LEAD_A)
        rows = [x for x in ledger.rows(Paths(self.hub)) if not x.get("type")]
        self.assertEqual(Flow.leads(rows)[0]["runs"], 2)


class TestContinueDepthKept(Base):
    """Review feedback on #1104: now that a fix round / resume carries the lead conversation, find_continuable can pick
    its row; its continue_depth must be the run's it follows up (not 0), or the 5-tasks-per-session cap resets."""

    def chain(self, n):
        """A run at continue_depth n (n tasks continued in one session), lead LEAD_A; -> its run id."""
        import os
        from unittest import mock
        from ccx import delegate
        rid = None
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            for _ in range(n + 1):
                req = self.request(caller="claude", lead_session=LEAD_A, review="off")
                if rid:
                    req.resume_run, req.continued = rid, True
                rid = delegate.run(req, Paths(self.hub))["run_id"]
        self.assertEqual(ledger.load_run(Paths(self.hub), rid)["continue_depth"], n)
        return rid

    def find(self):
        from ccx.commands.common import find_continuable
        return find_continuable(Paths(self.hub), LEAD_A, self.work, "codex")

    def fix_round(self, rid=None):
        """The first round (continued from rid, when given) is reviewed, found wanting, and fixed: -> the fix record."""
        req = self.request(caller="claude", lead_session=LEAD_A)
        if rid:
            req.resume_run, req.continued = rid, True
        return self.drive(req)[0]

    def test_fix_round_keeps_the_depth_of_the_run_it_fixes(self):
        fix = self.fix_round(self.chain(2))         # the reviewed first round is at depth 3
        self.assertEqual(fix["continue_depth"], 3)
        row = [r for r in ledger.rows(Paths(self.hub)) if r.get("run_id") == fix["run_id"]][0]
        self.assertEqual(row["continue_depth"], 3)

    def test_resume_keeps_the_depth_of_the_run_it_follows_up(self):
        rid = self.chain(3)
        r = self.ccx("resume", rid, "go on", "--from", "claude", env={"CLAUDE_CODE_SESSION_ID": LEAD_A})
        new = json.loads(r.stdout)["run_id"]
        self.assertEqual(ledger.load_run(Paths(self.hub), new)["continue_depth"], 3)

    def test_the_cap_is_not_reset_by_a_fix_round(self):
        self.fix_round(self.chain(3))               # depth 4: the next task would be the 5th in this session
        self.assertIsNone(self.find())              # so a new session, as without the fix round

    def test_a_fix_round_at_depth_zero_leaves_the_session_open(self):
        fix = self.fix_round()
        self.assertEqual((fix["continue_depth"], self.find()), (0, fix["run_id"]))

    def test_a_continued_run_still_adds_one(self):
        rid = self.chain(2)                         # chain() asserts the depth of its last run (2)
        self.assertEqual(self.find(), rid)          # depth 2: the next task may still join the session

    def side_answer(self, rid):
        """A board message answered in the sub-session of rid (board.resume_answer's request): -> its record."""
        import os
        from unittest import mock
        from ccx import delegate
        req = delegate.Request(to="codex", brief="a board message", resume_run=rid, caller="claude", escalate=False,
                               cwd=self.work, side_message=True)
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            return delegate.run(req, Paths(self.hub))

    def test_a_board_side_answer_does_not_reset_the_cap(self):
        rid = self.chain(4)                         # the next task would be the 6th: a new session
        before = self.find()
        rec = self.side_answer(rid)
        row = [r for r in ledger.rows(Paths(self.hub)) if r.get("run_id") == rec["run_id"]][0]
        self.assertEqual((rec["lead_session"], row["lead_session"]), (None, None))     # as before this PR
        self.assertEqual((before, self.find()), (None, None))

    def test_a_board_side_answer_leaves_the_session_pick_as_it_was(self):
        rid = self.chain(0)
        rec = self.side_answer(rid)
        self.assertIsNone(rec["lead_session"])
        self.assertEqual(self.find(), rid)          # the first round's row, not the side answer's


if __name__ == "__main__":
    unittest.main()
