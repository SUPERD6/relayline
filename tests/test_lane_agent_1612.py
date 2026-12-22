"""`ccx q run --lanes`: pieces without --to share a lane, yet routing may give them to different agents (#1612)."""
from test_queue_pipeline import QEnv


class TestLaneAgent(QEnv):
    QUICK = ("--minutes", "2", "--kind", "read")      # the fakes' routing: codex
    BIG = ("--minutes", "240")                        # claude, with a Claude model

    def lane(self, *pieces):
        for i, flags in enumerate(pieces):
            self.q("add", f"look at part {i}", "--mode", "read", *flags)
        res = self.q("run", "--from", "claude", "--max", "1", "--lanes", "1")["results"]
        recs = [self.rec(r["run"]) for r in res]
        for r in recs:
            for a in r["attempts"]:                   # never one vendor's model with the other's program
                self.assertEqual(a["model"].startswith("gpt"), a["agent"] == "codex", a)
        return res, recs

    def test_another_agent_starts_its_own_session(self):
        res, recs = self.lane(self.QUICK, self.BIG)
        self.assertEqual([r["to"] for r in recs], ["codex", "claude"])
        self.assertEqual([r["warm"] for r in res], [False, False])
        self.assertNotIn("continued_from", res[1])
        self.assertFalse(recs[1].get("continued"))
        self.assertNotEqual(recs[0]["session_id"], recs[1]["session_id"])

    def test_the_lane_goes_on_from_the_new_session(self):
        self.ccx("config", "set", "lanes.max_blocks", "2")          # the new session counts its own pieces
        res, recs = self.lane(self.QUICK, self.BIG, self.BIG)
        self.assertEqual([r["to"] for r in recs], ["codex", "claude", "claude"])
        self.assertEqual([r["warm"] for r in res], [False, False, True])
        self.assertEqual(res[2]["continued_from"], res[1]["run"])
        self.assertEqual(recs[2]["session_id"], recs[1]["session_id"])

    def test_the_same_agent_still_shares_one(self):
        res, recs = self.lane(self.QUICK, self.QUICK)
        self.assertEqual([r["to"] for r in recs], ["codex", "codex"])
        self.assertEqual([r["warm"] for r in res], [False, True])
        self.assertEqual(recs[1]["session_id"], recs[0]["session_id"])
