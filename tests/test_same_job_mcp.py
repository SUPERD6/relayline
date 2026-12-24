"""ccx_run's `after`: the next part of a job stays the same job, with one cap over all of it (ccx/handover.py,
ccx/jobcost.py). Over real stdio, with fake CLIs behind ccx."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from ccx.config import Paths  # noqa: E402
from test_mcp_jobs import JobsEnv  # noqa: E402


class TestThroughTheTools(JobsEnv):
    """The same through ccx_run's `after`."""

    def go(self, c, **ask):
        got = c.call("run", **ask)
        self.assertEqual(got["state"], "running", got)
        return self.done(c, got["id"])

    def test_another_agent_and_the_whole_of_it_is_reviewed(self):
        c = self.client("write")
        one = self.go(c, task="add half.py", to="claude", reviewer="codex")
        self.env["FAKE_WRITE"] = "other.py=y = 1"
        c = self.client("write")
        two = self.go(c, task="now other.py", after=one["id"], to="codex", reviewer="claude")
        rec = self.rec(two["id"])
        self.assertEqual((rec["task_id"], rec["resumed_from"], rec["prior_writers"]), (one["id"], one["id"], ["claude"]))
        self.assertEqual(two["files"], ["half.py", "other.py"])
        self.assertIsNone(two.get("before_it"))
        review = [x["prompt"] for x in self.calls() if "[ccx review" in x["prompt"]][-1]
        for x in ("add half.py", "now other.py", "+x = 1", "+y = 1"):
            self.assertIn(x, review)
        self.assertAlmostEqual(two["usd_whole_job"], one["usd"] + two["usd"], places=3)
        self.assertGreater(two["usd_whole_job"], two["usd"])
        self.assertIsNone(one.get("usd_whole_job"))

    def test_what_its_review_does_not_have_is_said(self):
        c = self.client("write")
        one = self.go(c, task="add half.py", to="claude", reviewer="codex")
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "the person's own"], cwd=self.repo, check=True)
        two = self.go(c, task="go on", after=one["id"], to="codex")
        self.assertIn("NOT in this review: half.py", two["before_it"])
        self.assertIn(one["id"], two["before_it"])

    def test_the_cap_is_that_of_the_job(self):
        c = self.client("write", "--max-usd", "0.004")
        one = self.go(c, task="add half.py", to="claude")
        self.assertGreater(one["usd"], 0.004)
        n = len(self.calls())
        for ask in ({}, {"to": "codex"}, {"to": "codex", "plan_only": True}):
            out = c.call("run", True, task="go on", after=one["id"], **ask)
            self.assertIn("this job has used $", out["error"])
            self.assertIn("Only the person can raise it", out["error"])
            self.assertNotIn("To go on, give more", out["error"])
        self.assertEqual(len(self.calls()), n)
        self.assertNotEqual(self.go(c, task="add half.py again", to="codex")["id"], one["id"])       # another job has its own

    def test_a_lower_cap_the_person_gave_holds_here_too(self):
        r = self.ccx("run", "--to", "claude", "--mode", "write", "--cwd", str(self.repo), "--review", "off", "--max-usd", "0.5",
                     "add half.py", env={"FAKE_WRITE": ""})
        rid = json.loads(r.stdout)["run_id"]
        c = self.client("write")
        two = self.go(c, task="go on", after=rid, to="codex")
        self.assertEqual(two["usd_cap"], 0.5)
        self.assertEqual(self.go(c, task="go on", after=two["id"])["usd_cap"], 0.5)

    def test_a_resume_in_the_terminal_leaves_the_cap_of_the_connection_as_it_was(self):
        """What such a resume only inherited is no cap of the person's own; the last one they named is."""
        one = self.go(self.client("write", "--max-usd", "0.02"), task="add half.py", to="claude")["id"]
        two = json.loads(self.ccx("resume", one, "go on").stdout)["run_id"]
        self.assertEqual((self.rec(two)["max_usd_cap"], self.rec(two).get("caps_named")), (0.02, None))
        c = self.client("write", "--max-usd", "0.001")
        self.assertIn("--max-usd of this connection", c.call("run", True, task="go on", after=two)["error"])
        self.assertEqual(self.go(self.client("write"), task="go on", after=two)["usd_cap"], 2.0)
        named = json.loads(self.ccx("resume", two, "--max-usd", "0.03", "go on").stdout)["run_id"]
        self.assertEqual(self.go(self.client("write"), task="go on", after=named)["usd_cap"], 0.03)
        free = json.loads(self.ccx("resume", named, "--max-usd", "0", "go on").stdout)["run_id"]
        self.assertEqual(self.go(self.client("write"), task="go on", after=free)["usd_cap"], 2.0)

    def test_every_way_to_go_on_after_a_break_ties_the_records_the_same_way(self):
        """One agent stops half-way and the work goes on: by ccx_run's `after`, by `ccx run --after`, by `ccx resume`."""
        seen = {}
        for way in ("tool", "command", "resume"):
            r = self.ccx("run", "--to", "claude", "--mode", "write", "--new", "--cwd", str(self.repo), "--review", "off", "--max-usd", "2",
                         "add half.py", env={"FAKE_WRITE": f"{self.repo / 'half.py'}=x = 1"})
            one = json.loads(r.stdout)["run_id"]
            f = Paths(self.hub).runs / one / "run.json"
            f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "state": "interrupted", "kind": "interrupted", "ok": False}),
                         encoding="utf-8")
            if way == "tool":
                two = self.go(self.client("write"), task="finish it", after=one, to="codex")["id"]
            else:
                argv = ["run", "--after", one, "--to", "codex"] if way == "command" else ["resume", one]
                two = json.loads(self.ccx(*argv, "finish it", env={"FAKE_WRITE": ""}).stdout)["run_id"]
            rec, cost = self.rec(two), self.rec(one)["attempts"][0]["ae_usd"]
            snap = json.loads((Paths(self.hub).runs / two / "undo.json").read_text(encoding="utf-8"))
            self.assertGreater(cost, 0)
            self.assertAlmostEqual(rec["cap_chain"]["usd"], cost, msg=way)
            seen[way] = {"chain_from": snap["chain_from"] == one, "resumed_from": rec["resumed_from"] == one,
                         "task_id": rec["task_id"] == one, "cap": rec["max_usd_cap"], "chain": rec["resume_chain"]}
            (self.repo / "half.py").unlink()
        self.assertEqual(list(seen.values()), [{"chain_from": True, "resumed_from": True, "task_id": True, "cap": 2.0, "chain": 1}] * 3, seen)


del JobsEnv
if __name__ == "__main__":
    unittest.main()
