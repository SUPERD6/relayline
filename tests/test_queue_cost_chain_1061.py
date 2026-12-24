"""#1061: the queue's cost for a piece is what its whole chain cost (first run, its review, the fix round, its
re-review), so a budget stop sees it before the next piece starts. Fakes only, fixed usage."""
import json
import subprocess
import time

from ccx import ledger
from ccx import queue as wq
from ccx.commands.workqueue import _cost, _cost_unknown
from ccx.config import Paths
from test_queue_pipeline import QEnv


class ChainEnv(QEnv):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def env_for(self, review_seq):
        return {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": review_seq}

    def pair(self):
        a = self.q("add", "a", "--brief", "change x to 2 in a.py", "--minutes", "5", "--mode", "write", "--to", "codex")
        b = self.q("add", "b", "--brief", "look at b", "--minutes", "5", "--to", "codex", "--dep", a["id"])
        return a["id"], b["id"]

    def undo_work(self):
        """a.py back to what is committed: a second run of the piece has something to change again (not no_changes)"""
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8", newline="")

    def agent_runs(self):
        return [c for c in self.calls() if c["agent"] == "codex" and "exec" in c["argv"]]

    def chain_total(self, run_id):
        """What the ledger says the run and everything it started cost: the independent number to compare with."""
        rec = self.rec(run_id)
        ids = (rec.get("cost_chain") or {}).get("runs") or [run_id]
        labels = {f"review:{i}" for i in ids}
        rows = ledger.rows(Paths(self.hub))
        return sum(r.get("ae_usd") or 0 for r in rows
                   if not r.get("type") and (r.get("run_id") in ids or r.get("label") in labels))


class TestChainCost(ChainEnv):
    def probe(self, a):
        """Run piece a alone, with no cap, to learn what it costs: (what the queue used to record, the whole chain).
        Then put it back as it was, so the real run below starts from the same place."""
        out = self.q("run", env=self.env_for("issues,pass,issues,pass,issues,pass"))
        rec = self.rec(out["results"][0]["run"])
        self.assertIn("cost_chain", rec, "the fix round did not happen: the scenario is not the one in the issue")
        old, whole = _cost(rec), self.chain_total(rec["run_id"])
        self.assertGreater(whole, old)
        self.undo_work()
        with open(wq.journal(self.work), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"ev": "update", "id": a, "status": "todo", "cost_usd": 0, "run": None,
                                "ts": time.time()}) + "\n")
        return old, whole

    def test_a_fix_round_is_counted_whole_and_the_next_piece_waits(self):
        a = self.q("add", "a", "--brief", "change x to 2 in a.py", "--minutes", "5", "--mode", "write", "--to",
                   "codex")["id"]
        old, whole = self.probe(a)
        cap = (old + whole) / 2           # above what the queue used to record, below what the chain cost
        b = self.q("add", "b", "--brief", "look at b", "--minutes", "5", "--to", "codex", "--dep", a)["id"]
        before = len(self.agent_runs())
        self.q("budget", f"{cap:.6f}")
        r = self.ccx("q", "run", "--max", "1", env=self.env_for("issues,pass,issues,pass,issues,pass"))
        out = json.loads(r.stdout)
        row = out["results"][0]
        rec = self.rec(row["run"])
        self.assertIn("cost_chain", rec, "the fix round did not happen: the scenario is not the one in the issue")
        total = self.chain_total(row["run"])
        self.assertGreater(total, cap)
        self.assertLess(_cost(rec), cap)                  # the sum the queue used to take
        self.assertGreater(total, sum(x["ae_usd"] or 0 for x in rec["attempts"]))     # more than the last round
        cost = self.items()[a]["cost_usd"]
        self.assertAlmostEqual(cost, total, places=6)
        self.assertAlmostEqual(cost, rec["cost_chain"]["ae_usd"], places=6)
        self.assertEqual(out.get("stopped"), "budget reached")
        self.assertEqual(len(self.agent_runs()) - before, 2)    # the first run and its fix round; b never started
        self.assertEqual(self.items()[b]["status"], "todo")

    def test_an_earlier_total_is_kept_and_the_chain_added_once(self):
        # a piece that ran before (its cost_usd is above 0) and is run again by `q run`: the new chain is added to the
        # earlier total, and the earlier runs (same label) are not counted again inside it
        a, b = self.pair()
        seq = "pass,issues,pass"          # the reviewer's answers in turn: the earlier run's review, then the fix round's
        self.q("run", "--max", "1", env=self.env_for(seq))           # the earlier run: no fix round
        first = self.items()[a]["cost_usd"]
        self.assertGreater(first, 0)
        self.undo_work()
        with open(wq.journal(self.work), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"ev": "update", "id": a, "status": "todo", "run": None,
                                "ts": time.time()}) + "\n")           # not done: `q run` takes it up again
        out = self.q("run", "--max", "1", env=self.env_for(seq))
        row = [x for x in out["results"] if x["id"] == a][0]
        rec = self.rec(row["run"])
        self.assertIn("cost_chain", rec, "the fix round did not happen")
        self.assertEqual(len(rec["cost_chain"]["runs"]), 2)           # this round's runs only
        self.assertAlmostEqual(self.items()[a]["cost_usd"], first + self.chain_total(row["run"]), places=6)

    def test_a_piece_without_a_fix_round_costs_what_it_did(self):
        a, b = self.pair()
        out = self.q("run", "--max", "1", env=self.env_for("pass"))
        rec = self.rec(out["results"][0]["run"])
        self.assertNotIn("cost_chain", rec)
        self.assertEqual(self.items()[a]["cost_usd"],
                         round(_cost(rec), 6))             # the same sum as before the change


class TestChainResume(ChainEnv):
    def test_resume_counts_a_chain_once(self):
        a, b = self.pair()
        self.q("run", "--max", "1", env=self.env_for("issues,pass"))
        rid = self.items()[a]["run"]
        total = self.chain_total(rid)
        chain = self.rec(rid)["cost_chain"]["runs"]
        self.assertEqual(len(chain), 2)
        for r in chain:                                   # both runs carry the piece's label: item_runs finds both
            self.assertEqual(self.rec(r)["label"], f"q:{a}")
        # `q run` was killed before it wrote the piece back: the queue says doing since before the runs, with
        # the cost it had then (the event's time is written by hand: wq.update stamps "now")
        with open(wq.journal(self.work), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"ev": "update", "id": a, "status": "doing", "cost_usd": 0,
                                "ts": time.time() - 3600}) + "\n")
        out = self.q("resume", "--max", "1")
        self.assertEqual(out["results"][0]["restored"], "finished")
        self.assertAlmostEqual(self.items()[a]["cost_usd"], total, places=6)         # once, not twice
        self.assertEqual(len(self.agent_runs()), 3)       # a was not run again; b, which waited on it, ran


class TestUnknownPart(ChainEnv):
    def rows(self, *rows):
        p = Paths(self.hub)
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(p.ledger, "a", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        return p

    def test_tokens_without_a_price_mark_the_cost_unknown(self):
        p = self.rows({"run_id": "r1", "ae_usd": 0.01, "usage": {"input": 5}},
                      {"run_id": "r2", "label": "review:r1", "ae_usd": None, "usage": {"input": 5}},
                      {"run_id": "r3", "label": "review:other", "ae_usd": None, "usage": {"input": 5}})
        chain = {"run_id": "r1", "cost_chain": {"runs": ["r1"], "ae_usd": 0.01}, "attempts": []}
        self.assertTrue(_cost_unknown(p, chain))
        chain["cost_chain"]["runs"] = ["r4"]              # a chain whose rows are all priced (r3 is another run's)
        self.assertFalse(_cost_unknown(p, chain))

    def test_a_fix_round_whose_chain_was_not_worked_out_is_unknown(self):
        p = self.rows({"run_id": "r1", "ae_usd": 0.01, "usage": {"input": 5}})
        fix = {"run_id": "r2", "review_of": "r1", "attempts": [{"ae_usd": 0.01, "usage": {"input": 5}}]}
        self.assertTrue(_cost_unknown(p, fix))                         # a fix round without its chain
        self.assertTrue(_cost_unknown(p, {**fix, "cost_chain_error": "OSError()"}))   # the chain failed
        self.assertFalse(_cost_unknown(p, {**fix, "cost_chain": {"runs": ["r1", "r2"], "ae_usd": 0.02}}))

    def test_no_tokens_is_not_unknown(self):
        p = self.rows({"run_id": "r1", "ae_usd": None, "usage": {}})
        rec = {"run_id": "r1", "attempts": [{"ae_usd": None, "usage": {}}], "review": {"run_id": "x", "usd": 0}}
        self.assertFalse(_cost_unknown(p, rec))
        self.assertTrue(_cost_unknown(p, {"attempts": [{"ae_usd": None, "usage": {"input": 3}}]}))

    def test_q_ls_and_the_run_row_show_it(self):
        a, b = self.pair()
        wq.update(self.work, a, status="done", cost_usd=0.5, cost_unknown=True)
        line = next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(a + " "))
        self.assertIn("$0.500 (some cost unknown)", line)
        self.assertTrue(self.items()[a]["cost_unknown"])
        plain = next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(b + " "))
        self.assertNotIn("unknown", plain)
