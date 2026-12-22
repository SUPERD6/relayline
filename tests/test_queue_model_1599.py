"""A queue piece may name its model (`ccx q add --model M [--effort E]`, `model`, `effort` in a plan): it runs on exactly
that one, and stops when it cannot (#1599, #941). Fake CLIs only."""
import json
import unittest

from test_ccx import read_fake_calls
from test_queue_pipeline import QEnv

SOL = "gpt-6.1-sol"
RUN = ("run", "--from", "claude", "--max", "1")


class TestQueueModel(QEnv):
    def run_q(self, env=None):
        r = self.ccx("q", *RUN, env=env)
        return json.loads(r.stdout)

    def used(self):
        """agent, model and effort of every attempt of every run"""
        out = []
        for f in sorted((self.hub / "ccx" / "runs").glob("*/run.json")):
            rec = json.loads(f.read_text(encoding="utf-8"))
            out += [(a["agent"], a["model"], a["effort"]) for a in rec["attempts"]]
        return out

    def test_a_typed_one_runs_on_exactly_that(self):
        it = self.q("add", "look at a", "--mode", "read", "--minutes", "5", "--model", SOL, "--effort", "high")
        self.assertEqual((it["model"], it["effort"]), (SOL, "high"))
        self.run_q()
        self.assertEqual(self.used(), [("codex", SOL, "high")])
        self.assertIn(SOL, json.dumps(read_fake_calls(self.log)))
        self.assertEqual(self.items()["q1"]["status"], "done")

    def test_a_plan_keeps_it_and_does_not_warn(self):
        out = self.plan({"tasks": [
            {"id": "a", "brief": "look at a", "mode": "read", "to": "claude", "model": "opus"},
            {"id": "b", "brief": "look at b", "mode": "read", "model": SOL, "effort": "xhigh", "deps": ["a"]}]})
        self.assertNotIn("warnings", out)
        self.run_q()
        used = self.used()
        self.assertEqual({u[:2] for u in used}, {("claude", "opus"), ("codex", SOL)})
        self.assertIn(("codex", SOL, "xhigh"), used)

    def test_a_model_the_account_lacks_stops_the_piece(self):
        self.q("add", "look at a", "--mode", "read", "--minutes", "5", "--model", SOL)
        self.run_q(env={"FAKE_UNSUPPORTED": SOL})
        self.assertEqual({u[1] for u in self.used()}, {SOL})
        it = self.items()["q1"]
        self.assertEqual((it["status"], it["failures"]), ("todo", 1))        # as any failed try: the next `q run` may repeat it
        self.assertIn(f"codex:{SOL} is not available", it["summary"])
        self.assertIn("add it again with another model", it["summary"])

    def test_no_other_vendor_takes_over_when_the_quota_is_used_up(self):
        self.q("add", "look at a", "--mode", "read", "--minutes", "5", "--model", SOL)
        self.run_q(env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual({u[0] for u in self.used()}, {"codex"})
        self.q("add", "look at b", "--mode", "read", "--minutes", "5", "--to", "codex")
        self.q("done", "q1", "--ok", "0")
        self.run_q(env={"FAKE_STATUS_CODEX": "quota"})
        self.assertIn("claude", {u[0] for u in self.used()})             # without a model it goes on elsewhere, as before

    def test_the_parts_of_a_piece_keep_it(self):
        from ccx import queue
        it = self.q("add", "a big one", "--model", SOL, "--effort", "high")
        for i in queue.add_split(self.work, it, [{"title": t, "brief": t, "deps": []} for t in ("one", "two")]):
            self.assertEqual((self.items()[i]["model"], self.items()[i]["effort"]), (SOL, "high"))

    def test_an_effort_alone_is_refused(self):
        r = self.ccx("q", "add", "look at a", "--effort", "high")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--effort goes with --model", r.stdout + r.stderr)
        self.assertEqual(self.items(), {})

    def test_without_a_model_nothing_changes(self):
        it = self.q("add", "look at a", "--mode", "read", "--minutes", "5", "--to", "codex")
        self.assertFalse({"model", "effort"} & set(it))
        self.run_q()
        run = next((self.hub / "ccx" / "runs").glob("*/run.json"))
        self.assertFalse(json.loads(run.read_text(encoding="utf-8")).get("pinned"))


if __name__ == "__main__":
    unittest.main()
