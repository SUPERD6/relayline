"""#1777: `repair` keeps a run's known cost when its model's price cannot be read any more."""
import copy
import json
from unittest import mock

from ccx import learn, ledger_repair
from ccx.config import Paths
from test_ccx import Env

SOL, LUNA = "gpt-6.1-sol", "gpt-6-luna"


def attempt(model, total, cost, session="s"):
    return {"agent": "codex", "session_id": session, "model": model, "rung": f"codex:{model}", "seconds": 1,
            "usage": {"input_tokens": total}, "ae_usd": cost}


class TestRepairPriceGone(Env):
    def repaired(self, *runs, apply=True):
        """r1, r2, ...: each the attempts of one run, with their session's running total so far."""
        self.p = p = Paths(self.hub)
        p.state.mkdir(parents=True, exist_ok=True)
        rows = []
        for n, attempts in enumerate(runs, 1):
            folder = p.runs / f"r{n}"
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps({"run_id": f"r{n}", "ts": n, "to": "codex", "attempts": attempts}),
                                             encoding="utf-8")
            rows.append(json.dumps({"run_id": f"r{n}", "to": "codex", "ae_usd": sum(a["ae_usd"] or 0 for a in attempts)}) + "\n")
        p.ledger.write_text("".join(rows), encoding="utf-8", newline="")
        return ledger_repair.repair(p, apply=apply)

    def now(self, n):
        return [(a["usage"]["input_tokens"], a["ae_usd"])
                for a in json.loads((self.p.runs / f"r{n}" / "run.json").read_text(encoding="utf-8"))["attempts"]]

    def costs(self):
        return [json.loads(x).get("ae_usd") for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]

    def test_a_known_cost_stays_and_the_next_run_pays_for_its_own_part_only(self):
        for n, (model, row) in enumerate((("no-price", None), (LUNA, {"input": 1.0, "output": 1.0}),        # gone; no number
                                          (LUNA, {"input": float("nan"), "cached": 1.0, "output": 1.0}))):
            with self.subTest(model, row=row):
                self.hub = self.hub.with_name(f"hub{n}")
                table = copy.deepcopy(learn._priors(Paths(self.hub), learn.module(Paths(self.hub), "routing")))
                table["prices"][LUNA] = row
                with mock.patch.object(learn, "_priors", lambda p, tr: table):
                    out = self.repaired([attempt(SOL, 10**6, 0.5)], [attempt(model, 2 * 10**6, 0.7)], [attempt(SOL, 3 * 10**6, 0.9)])
                    own = learn.price_usd(self.p, "codex", SOL, {"input_tokens": 10**6})
                self.assertEqual(([r["run_id"] for r in out["runs"]], out["skipped_runs"]), (["r3"], 1))
                self.assertEqual((self.now(2), self.now(3)), ([(2 * 10**6, 0.7)], [(10**6, own)]))
                self.assertEqual(self.costs(), [0.5, 0.7, own])

    def test_nothing_is_changed_for_half_a_run_and_it_is_said(self):
        for apply in (False, True):
            with self.subTest(apply=apply):
                self.hub = self.hub.with_name(f"hub-{apply}")
                out = self.repaired([attempt(SOL, 100, 0.5)], [attempt(SOL, 200, 0.6), attempt("no-price", 300, 0.7)], apply=apply)
                self.assertEqual((out["runs"], out["skipped_runs"]), ([], 1))
                self.assertEqual(self.now(2), [(200, 0.6), (300, 0.7)])
                if apply:
                    self.assertIn("runs that can be counted again", out["note"])

    def test_one_that_never_had_a_cost_is_counted_again_as_before(self):
        out = self.repaired([attempt(SOL, 100, 0.5)], [attempt("no-price", 200, None)])
        self.assertEqual(([r["run_id"] for r in out["runs"]], "skipped_runs" in out), (["r2"], False))
        self.assertEqual(self.now(2), [(100, None)])
