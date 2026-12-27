"""The durable work queue: order by dependencies, parallel rounds, layered splits, budget, resume."""
import json

from test_adapters import AdapterEnv
from test_queue_pipeline import checked_output


class TestQueue(AdapterEnv):
    def q(self, *args, env=None, code=0):
        return self.j("q", *args, env=env, code=code)

    def test_dependencies_decide_the_order(self):
        check = checked_output(self.env)
        a = self.q("add", "write the parser", "--brief", "write parse() in p.py", "--minutes", "5", "--check", check)
        b = self.q("add", "test the parser", "--brief", "add tests for parse()", "--dep", a["id"], "--minutes", "5",
                   "--check", check)
        ls = self.q("ls", "--long")
        self.assertEqual(ls["ready"], [a["id"]])                          # b waits for a
        out = self.q("run")
        self.assertEqual([r["id"] for r in out["results"]], [a["id"], b["id"]])
        self.assertEqual(out["open"], [])
        items = {i["id"]: i for i in self.q("ls", "--long")["items"]}
        self.assertEqual({items[a["id"]]["status"], items[b["id"]]["status"]}, {"done"})
        self.assertTrue(items[a["id"]]["run"])                            # each item keeps its ccx run

    def test_a_piece_too_big_is_split_and_the_parent_waits(self):
        check = checked_output(self.env)
        # #1339 + #1341: the parts take the parent's check (not their own), and a write part with no check would wait
        # as unverified; the parent carries one so this test stays about splitting
        big = self.q("add", "rewrite the importer", "--brief", "BIG job: rewrite the importer", "--minutes", "30",
                     "--to", "claude", "--check", check)
        parts = json.dumps([{"title": "read side", "brief": "port the reader", "check": check},
                            {"title": "write side", "brief": "port the writer", "deps": [0], "check": check}])
        out = self.q("run", env={"FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        first = out["results"][0]
        self.assertEqual(first["id"], big["id"])
        self.assertEqual(len(first["split_into"]), 2)
        items = {i["id"]: i for i in self.q("ls", "--long")["items"]}
        kids = [items[k] for k in first["split_into"]]
        self.assertTrue(all(k["parent"] == big["id"] and k["depth"] == 1 for k in kids))
        self.assertEqual(kids[1]["deps"], [kids[0]["id"]])               # the parts keep their order
        self.assertEqual(items[big["id"]]["status"], "done")             # closed once both parts were done
        self.assertTrue(any("SPLIT:" in c["prompt"] for c in self.calls()))   # the sub-agent was told how to split

    def test_the_budget_of_a_piece_is_an_amount(self):
        for raw in ("nan", "inf", "-1"):
            r = self.ccx("q", "add", "t", f"--budget={raw}")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("--budget has to be an amount", r.stdout + r.stderr)
        self.assertNotIn("q1", self.ccx("q", "ls").stdout)

    def test_budget_stops_the_run(self):
        self.q("add", "x", "--brief", "do x", "--minutes", "5")
        self.q("budget", "0")
        out = self.q("run", code=2)
        self.assertEqual(out["stopped"], "budget reached")

    def test_resume_puts_interrupted_items_back(self):
        a = self.q("add", "x", "--brief", "do x", "--minutes", "5", "--check", checked_output(self.env))
        self.q("run", env={"FAKE_STATUS": "blocked"})                     # not finished
        from ccx import queue as wq
        wq.update(self.work, a["id"], status="doing")                    # as if the machine had stopped mid-run
        out = self.q("resume")
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertEqual(out["restored"][a["id"]], "resumed")            # its own session was picked up again

    def test_resume_does_not_redo_a_piece_that_had_finished(self):
        # its run finished, but `q run` was killed before the queue heard (the item still says doing)
        a = self.q("add", "x", "--brief", "do x", "--minutes", "5")
        from ccx import queue as wq
        wq.update(self.work, a["id"], status="doing")
        r = self.ccx("run", "--from", "claude", "--to", "claude", "--label", f"q:{a['id']}", "--new", "--no-ab",
                     "--force", "--check", checked_output(self.env), "do x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        n = len(self.calls())
        out = self.q("resume")
        self.assertEqual(out["restored"][a["id"]], "finished")
        self.assertEqual(len(self.calls()), n)                           # nothing run again
        item = self.q("ls", "--long")["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertGreater(item["cost_usd"], 0)

    def test_failed_check_fails_the_item(self):
        self.q("add", "x", "--brief", "do x", "--minutes", "5", "--check", "python -c \"import sys; sys.exit(1)\"")
        out = self.q("run")
        self.assertEqual(out["results"][0]["status"], "failed")
