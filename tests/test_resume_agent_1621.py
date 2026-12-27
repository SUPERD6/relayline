"""A queue piece that goes on in its own earlier session keeps that session's agent and model, whatever routing says
now, and only a piece that went on in the lane's session is `warm` (#1621)."""
import json

from ccx import queue as wq
from test_queue_pipeline import QEnv


class TestResumeAgent(QEnv):
    def interrupted(self, n=1):
        """n pieces that ran on Claude, now to go on in their sessions, while routing would give them to Codex."""
        ids = [self.q("add", f"rework part {i} of the scheduler", "--mode", "read", "--minutes", "240")["id"]
               for i in range(n)]
        first = {r["id"]: r["run"] for r in self.q("run", "--from", "claude", "--max", "1")["results"]}
        for i in ids:
            self.assertEqual(self.rec(first[i])["to"], "claude")
            wq.update(self.work, i, status="todo", resume=True, minutes=2, kind="read")
        return ids, first

    def check(self, res, first):
        old, rec = self.rec(first[res["id"]]), self.rec(res["run"])
        self.assertEqual(rec["resumed_from"], old["run_id"])
        self.assertEqual(rec["session_id"], old["session_id"])
        self.assertEqual([(a["agent"], a["model"], a["effort"]) for a in rec["attempts"]],
                         [(a["agent"], a["model"], a["effort"]) for a in old["attempts"]])

    def test_the_model_stays_with_the_session(self):
        ids, first = self.interrupted()
        fresh = self.q("add", "read one file", "--mode", "read", "--minutes", "2", "--kind", "read")["id"]
        res = {r["id"]: r for r in self.q("run", "--from", "claude", "--max", "1")["results"]}
        self.assertEqual(self.rec(res[fresh]["run"])["to"], "codex")      # what routing says of such a piece now
        self.check(res[ids[0]], first)

    def test_warm_is_the_lanes_session_only(self):
        ids, first = self.interrupted(2)
        res = self.q("run", "--from", "claude", "--max", "1", "--lanes", "1")["results"]
        self.assertEqual([r["id"] for r in res], ids)
        for r in res:
            self.check(r, first)
            self.assertFalse(r["warm"])
            self.assertNotIn("continued_from", r)

    def test_a_piece_that_never_ran_is_not_warm(self):
        for i in range(2):
            self.q("add", f"look at part {i}", "--mode", "read", "--minutes", "2", "--kind", "read")
        wq.set_budget(self.work, 0.000001)                                # below one fake call's cost
        res = self.q("run", "--from", "claude", "--max", "1", "--lanes", "1", code=2)["results"]
        self.assertIn("run", res[0])
        self.assertEqual((res[1]["skipped"], res[1]["warm"]), ("budget reached", False))
        self.assertNotIn("continued_from", res[1])

    def test_the_same_agents_other_model_too(self):
        ids, first = self.interrupted()
        wq.update(self.work, ids[0], kind=None, minutes=5, to="claude")          # routing: Claude, a smaller model
        other = self.q("add", "rework part 0 of the scheduler", "--mode", "read", "--minutes", "5", "--to", "claude", "--again")["id"]
        res = {r["id"]: r for r in self.q("run", "--from", "codex", "--max", "1")["results"]}
        self.assertNotEqual(self.rec(res[other]["run"])["attempts"][0]["model"], self.rec(first[ids[0]])["attempts"][0]["model"])
        self.check(res[ids[0]], first)

    def test_a_run_that_moved_off_a_provider_stays_where_it_went(self):
        ids, first = self.interrupted()
        f = self.hub / "ccx" / "runs" / first[ids[0]] / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "provider": "deepseek"}), encoding="utf-8")      # as an escalation leaves it
        res = self.q("run", "--from", "claude", "--max", "1")["results"]
        self.check(res[0], first)
        self.assertIsNone(self.rec(res[0]["run"])["provider"])

    def test_a_stale_receipt_in_the_lanes_session_is_warm(self):
        from ccx import lanes
        lim = {"max_blocks": 5, "max_tokens": 10 ** 9}
        rec = {"run_id": "r1", "ok": True, "result": {"status": "done"}, "session_id": "s", "attempts": []}
        out = lanes.walk([1, 2, 3], lambda it, warm: (({}, rec) if it == 1 else ({"status": "ignored"}, None)), lim)
        self.assertEqual([r["warm"] for r in out], [False, True, False])
