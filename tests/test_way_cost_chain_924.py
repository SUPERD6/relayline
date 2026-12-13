"""#924: `ccx way` also says what the whole task cost. `usd` keeps its meaning (the steps' own attempts); `cost_chain`
(the name and shape a review fix round's record uses) is added when ccx started runs that are not a step: a review,
the round before a review fix. Fakes only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, ways  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ways import WayEnv  # noqa: E402

# the keys of each way's result before #924: nothing may be renamed, dropped or added where there is nothing to add
SOLO_KEYS = {"way", "roles", "id", "why", "steps", "result", "run_id", "state", "usd"}
PLAN_BUILD_KEYS = SOLO_KEYS | {"plan", "acceptance"}
TWO_KEYS = SOLO_KEYS | {"pick", "versions", "next"}


class CostEnv(WayEnv):
    def review_mode(self, mode):
        cfg = Paths(self.hub).user_tiers
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(f'[review]\nmode = "{mode}"\n', encoding="utf-8")

    def records(self):
        return {d.name: json.loads((d / "run.json").read_text(encoding="utf-8"))
                for d in (self.hub / "ccx" / "runs").iterdir()}

    def spent(self):
        """Every run the hub holds, added up from the run records: the independent number (a fresh hub per test)."""
        return sum(a.get("ae_usd") or 0 for r in self.records().values() for a in r.get("attempts") or [])

    def saved(self, out):
        return json.loads((self.hub / "ccx" / "ways" / f"{out['id']}.json").read_text(encoding="utf-8"))

    def way(self, *args, review="pass"):
        return self.j("way", "--with", "codex,claude,gemini", *args, "change x to 2 in a.py",
                      env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": review})


class TestSolo(CostEnv):
    def check(self, out, runs, reviews):
        rec = self.records()[out["run_id"]]
        steps = round(sum(a.get("ae_usd") or 0 for a in rec["attempts"]), 6)
        self.assertEqual((out["usd"], out["steps"][0]["usd"]), (steps, steps))      # what it was: the returned run
        self.assertEqual(set(out), SOLO_KEYS | {"cost_chain"})
        chain = out["cost_chain"]
        self.assertEqual((len(chain["runs"]), chain["reviews"]), (runs, reviews))
        self.assertEqual(len(self.records()), runs + reviews)                       # nothing left out
        self.assertAlmostEqual(chain["ae_usd"], self.spent(), places=6)
        self.assertGreater(chain["ae_usd"], out["usd"])
        self.assertNotIn("missing_cost_n", chain)
        self.assertEqual(self.saved(out)["cost_chain"], chain)

    def test_a_review_and_a_fix_round_are_in_the_total(self):
        self.review_mode("on")
        out = self.way(review="issues,pass")
        self.check(out, runs=2, reviews=2)
        self.assertEqual(out["cost_chain"]["ae_usd"], self.records()[out["run_id"]]["cost_chain"]["ae_usd"])

    def test_a_review_alone_is_in_the_total(self):
        self.review_mode("on")
        self.check(self.way(), runs=1, reviews=1)

    def test_no_review_leaves_the_output_as_it_was(self):
        self.review_mode("off")
        out = self.way()
        self.assertEqual(set(out), SOLO_KEYS)
        self.assertEqual(len(self.records()), 1)
        self.assertAlmostEqual(out["usd"], self.spent(), places=6)


class TestWaysWhoseStepsAreEverything(CostEnv):
    """plan_build and two_versions turn review off inside their runs and list every run as a step, so `usd` already is
    the whole task: nothing is added. The review config is on, to see that it starts nothing beside the steps."""

    def check(self, out, keys, steps):
        self.assertEqual([s["step"] for s in out["steps"]], steps)
        self.assertEqual(sorted(s["run_id"] for s in out["steps"]), sorted(self.records()))
        self.assertAlmostEqual(out["usd"], self.spent(), places=6)
        self.assertEqual(set(out), keys)

    def test_plan_build_with_a_fix_round(self):
        self.review_mode("on")
        out = self.way("--risk", "visible", review="issues,pass")
        self.check(out, PLAN_BUILD_KEYS, ["plan", "build", "accept", "fix", "accept"])

    def test_two_versions(self):
        self.review_mode("on")
        out = self.way("--risk", "critical", "--yes")
        self.check(out, TWO_KEYS, ["build A", "build B", "pick"])


def _go(review_cost, build_costs=(0.1,)):
    """A solo way whose run had a review and a fix round, written by hand: r1 (first round), r2 (review of r1),
    r3 (the fix round, returned). `review_cost` None = the review's model has no price."""
    with tempfile.TemporaryDirectory(prefix="ccx-924-") as t:
        tmp = Path(t)
        p = Paths(tmp / "hub")

        def put(run_id, costs, **extra):
            rec = {"run_id": run_id, "to": "codex", "ok": True, "result": {"status": "done", "summary": "built"},
                   "attempts": [{"agent": "codex", "ae_usd": c, "seconds": 1, "usage": {"input_tokens": 5}}
                                for c in costs], **extra}
            (p.runs / run_id).mkdir(parents=True)
            (p.runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            ledger.append(p, rec)
            return rec

        def runner(**kw):
            put("r1", build_costs)
            put("r2", (review_cost,), label="review:r1")
            fix = put("r3", (0.01,), review_of="r1")
            fix["cost_chain"] = ledger.chain_cost(p, ["r1", "r3"])
            return fix

        put("other", (5.0,), label="review:someone-else")          # another task's run is not counted
        return ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=tmp, runner=runner)


class TestUnknownCost(unittest.TestCase):
    def test_an_unpriced_review_is_counted_as_unknown_not_as_zero(self):
        out = _go(None)
        self.assertEqual(out["usd"], 0.01)
        self.assertNotIn("missing_cost_n", out)                    # the step's own attempts all have a price
        self.assertEqual((out["cost_chain"]["ae_usd"], out["cost_chain"]["missing_cost_n"]), (0.11, 1))

    def test_an_unpriced_attempt_beside_a_priced_one_is_counted_too(self):
        out = _go(0.02, build_costs=(0.1, None))                   # the ledger row of r1 alone reads 0.1
        self.assertEqual((out["cost_chain"]["ae_usd"], out["cost_chain"]["missing_cost_n"]), (0.13, 1))

    def test_nothing_priced_is_null_not_zero(self):
        with tempfile.TemporaryDirectory(prefix="ccx-924-") as t:
            p = Paths(Path(t) / "hub")

            def runner(**kw):
                for rid, label in (("r1", ""), ("r2", "review:r1")):
                    ledger.append(p, {"run_id": rid, "label": label, "attempts":
                                      [{"agent": "codex", "ae_usd": None, "seconds": 1, "usage": {},
                                        "started_at": "2026-12-12T00:00:00.000+00:00"}]})   # #1124: ran, no usage
                return {"run_id": "r1", "to": "codex", "ok": True, "result": {"status": "done"},
                        "attempts": [{"ae_usd": None, "usage": {}, "started_at": "2026-12-12T00:00:00.000+00:00"}]}

            out = ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=Path(t), runner=runner)
        self.assertEqual((out["cost_chain"]["ae_usd"], out["cost_chain"]["missing_cost_n"]), (None, 2))

    def test_a_total_that_cannot_be_worked_out_says_so_and_the_way_still_ends(self):
        def boom(*a, **k):
            raise OSError("no")

        real, ledger.chain_cost = ledger.chain_cost, boom
        try:
            with tempfile.TemporaryDirectory(prefix="ccx-924-") as t:
                p = Paths(Path(t) / "hub")

                def runner(**kw):
                    ledger.append(p, {"run_id": "r2", "label": "review:r1", "attempts": []})
                    return {"run_id": "r1", "to": "codex", "ok": True, "result": {"status": "done"}, "attempts": []}

                out = ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=Path(t), runner=runner)
        finally:
            ledger.chain_cost = real
        self.assertEqual(out["state"], "done")
        self.assertIn("OSError", out["cost_chain_error"])
        self.assertNotIn("cost_chain", out)


class TestWords(unittest.TestCase):
    """The plain line a person at a terminal reads after the JSON."""

    def test_lines(self):
        from ccx.commands.ways import cost_lines

        self.assertEqual(cost_lines({"usd": 0.01}), [])
        line, = cost_lines({"usd": 0.01, "cost_chain": {"ae_usd": 0.11}})
        self.assertIn("$0.11", line)
        self.assertIn("$0.01", line)
        line, = cost_lines({"usd": 0.01, "cost_chain": {"ae_usd": 0.11, "missing_cost_n": 1}})
        self.assertIn("at least $0.11", line)
        self.assertIn("1 attempt(s) with no known cost", line)
        line, = cost_lines({"usd": 0, "cost_chain": {"ae_usd": None, "missing_cost_n": 2}})
        self.assertIn("Whole task: unknown (2 attempt(s) with no known cost)", line)

    def test_the_steps_figure_is_not_shown_as_exact_when_some_of_it_is_unknown(self):
        from ccx.commands.ways import cost_lines

        line, = cost_lines({"usd": 0, "missing_cost_n": 1, "cost_chain": {"ae_usd": None, "missing_cost_n": 2}})
        self.assertIn("`usd` (unknown)", line)
        self.assertNotIn("$", line)
        line, = cost_lines({"usd": 0.01, "missing_cost_n": 1, "cost_chain": {"ae_usd": 0.11, "missing_cost_n": 1}})
        self.assertIn("`usd` (at least $0.010000)", line)


if __name__ == "__main__":
    unittest.main()
