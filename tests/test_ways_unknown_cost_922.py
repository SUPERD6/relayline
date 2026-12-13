"""#922: `ccx way` must not read an unknown cost as $0. `usd` stays the sum of the known costs; `missing_cost_n`
(the name `ccx ability` uses) says how many attempts have none, so `usd` is then only a floor. Fake runner only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ways  # noqa: E402
from ccx.config import Paths  # noqa: E402

PLAN_BUILD = {"way": "plan_build", "roles": {"planner": "claude", "builder": "codex"}}
STEP_KEYS = {"step", "run_id", "agent", "ok", "status", "usd"}


def _go(plan=(0.05,), build=(0.1,), accept=(0.02,), plan_status="done"):
    """One plan_build way; each argument is the `ae_usd` of that step's attempts."""
    with tempfile.TemporaryDirectory(prefix="ccx-922-") as t:
        tmp = Path(t)
        p = Paths(tmp / "hub")
        n = [0]

        def runner(**kw):
            n[0] += 1
            label = kw.get("label") or ""
            if label.endswith(":plan"):
                costs, res = plan, {"status": plan_status, "summary": "plan", "open_questions": ["[step] a"]}
            elif label.startswith("review:"):
                costs, res = accept, {"status": "done", "summary": "REVIEW: pass", "open_questions": []}
            else:
                costs, res = build, {"status": "done", "summary": "built"}
            return {"run_id": f"r{n[0]}", "to": kw["to"], "cwd": str(tmp), "ok": True, "result": res,
                    # #1124: an attempt that ran (`started_at`) with no usage and no price is unknown, not $0
                    "attempts": [{"ae_usd": c, "usage": {}, "started_at": "2026-12-12T00:00:00.000+00:00"}
                                 for c in costs]}

        out = ways.run(p, "task", PLAN_BUILD, cwd=tmp, runner=runner)
        saved = json.loads((p.state / "ways" / f"{out['id']}.json").read_text(encoding="utf-8"))
    return out, saved


class TestUnknownCost(unittest.TestCase):
    def test_a_step_with_no_cost_is_marked_and_the_total_is_a_floor(self):
        out, saved = _go(build=(None,))
        plan, build, accept = out["steps"]
        self.assertEqual((build["usd"], build.get("missing_cost_n")), (0, 1))
        self.assertEqual((out["usd"], out.get("missing_cost_n")), (0.07, 1))
        self.assertNotIn("missing_cost_n", plan)
        self.assertNotIn("missing_cost_n", accept)
        self.assertEqual((saved["usd"], saved.get("missing_cost_n")), (0.07, 1))

    def test_known_attempts_still_count_and_the_total_adds_up_the_missing_ones(self):
        out, _ = _go(build=(0.1, None, None), accept=(None,))
        _, build, accept = out["steps"]
        self.assertEqual((build["usd"], build.get("missing_cost_n")), (0.1, 2))
        self.assertEqual((accept["usd"], accept.get("missing_cost_n")), (0, 1))
        self.assertEqual((out["usd"], out.get("missing_cost_n")), (0.15, 3))

    def test_a_way_that_stops_after_the_plan_says_so_too(self):
        out, _ = _go(plan=(None,), plan_status="blocked")
        self.assertEqual((out["state"], out["usd"], out.get("missing_cost_n")), ("failed", 0, 1))

    def test_all_costs_known_leaves_the_output_as_it_was(self):
        out, saved = _go(build=(0.1, 0.0))              # a known $0 is not an unknown cost
        self.assertEqual(set(out), {"way", "roles", "id", "why", "steps", "plan", "acceptance", "result", "run_id",
                                    "state", "usd"})
        self.assertEqual([set(s) for s in out["steps"]], [STEP_KEYS] * 3)
        self.assertEqual([s["usd"] for s in out["steps"]], [0.05, 0.1, 0.02])
        self.assertEqual(out["usd"], 0.17)
        self.assertNotIn("missing_cost_n", json.dumps(saved))


if __name__ == "__main__":
    unittest.main()
