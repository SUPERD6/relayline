"""#1394: a warm queue lane must check the shared budget between pieces."""
from ccx import queue as wq
from test_queue_pipeline import QEnv


class TestQueueReuseBudget(QEnv):
    def setUp(self):
        super().setUp()
        self.first, self.second = [
            wq.add(self.work, name, f"inspect {name}", to="codex", mode="read", minutes=5)["id"]
            for name in ("alpha", "beta")
        ]

    def calls_for(self, name):
        return sum(f"inspect {name}" in c["prompt"] for c in self.calls())

    def test_budget_reached_leaves_second_piece_todo(self):
        wq.set_budget(self.work, 0.000001)  # positive, below one fake call's cost
        out = self.q("run", "--lanes", "1", code=2)
        self.assertEqual(self.calls_for("alpha"), 1)
        self.assertEqual(self.calls_for("beta"), 0)
        items = self.items()
        self.assertEqual(items[self.first]["status"], "done")
        self.assertGreaterEqual(items[self.first]["cost_usd"], out["budget_usd"])
        self.assertEqual(items[self.second]["status"], "todo")
        self.assertEqual(out["stopped"], "budget reached")
        self.assertEqual(out["results"][1]["skipped"], "budget reached")

    def test_sufficient_budget_runs_both_in_one_session(self):
        wq.set_budget(self.work, 10)
        out = self.q("run", "--lanes", "1")
        self.assertEqual((self.calls_for("alpha"), self.calls_for("beta")), (1, 1))
        first, second = out["results"]
        self.assertEqual((first["status"], second["status"]), ("done", "done"))
        self.assertEqual(second["continued_from"], first["run"])
        self.assertEqual(self.rec(first["run"])["session_id"], self.rec(second["run"])["session_id"])
