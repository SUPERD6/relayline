"""#1101: a head run that did not get it done itself (failed / blocked / ok false / acceptance check failed), then
accepted by the lead with `--ok 1` and no follow-up, still counts in `first_right` (the old number does not change),
but not in the new stricter `first_right_strict`; `first_right_dropped` says how many pieces that took away.
Hand-written records only, no CLI of an agent is run."""
import ast
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, learn, ways  # noqa: E402
from ccx.check_baseline import BASELINE_FAILED  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


def _run(p, rid, status="done", to="codex", **extra):      # extra `kind` is the run's own end kind, not the work kind
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    rec = {"run_id": rid, "to": to, "mode": "write", "state": "finished", "route": {"kind": "code", "p": 0.9},
           "ts": time.time(), "attempts": [], "result": {"status": status}, **extra}
    (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")


def _verify(p, rid, ok=True):
    ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": ok, "ts": time.time()})


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.p = Paths(Path(self._t.name))
        self.p.runs.mkdir(parents=True, exist_ok=True)

    def piece(self, rid):
        return next(x for x in ways.pieces(self.p) if x["run_id"] == rid)

    def cell(self):
        return ways.track(self.p)["code"]["codex"]


class TestOpeningFailed(Base):
    def test_an_image_refusal_does_not_count_as_an_agent_mistake(self):
        refusal = {"kind": "image_refused", "ok": False, "result": {"status": "failed"}}
        self.assertFalse(ways.opening_failed(refusal))
        later = {"ok": True}
        self.assertFalse(ways.attempt_failed({"attempts": [refusal, later]}))
        failure = {"kind": "error", "ok": False}
        self.assertTrue(ways.attempt_failed({"attempts": [refusal, failure, later]}))

    def test_failed_run_accepted_by_the_lead_drops_out_of_the_strict_number_only(self):
        _run(self.p, "f1", "failed", ok=False, kind="error")
        _verify(self.p, "f1")
        x = self.piece("f1")
        self.assertEqual((x["first_right"], x["rework"], x["opening_failed"]), (True, False, True))   # old: as before
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 0.0, 1))
        self.assertEqual(c["tiers"]["?"]["first_right_dropped"], 1)

    def test_each_way_of_not_getting_it_done_counts(self):
        _run(self.p, "s1", "failed")
        _run(self.p, "s2", "blocked")
        _run(self.p, "s3", "done", ok=False, kind="error")
        _run(self.p, "s4", "done", ok=True, kind="check_failed")       # the acceptance check did not pass
        for rid in ("s1", "s2", "s3", "s4"):
            _verify(self.p, rid)
            self.assertTrue(self.piece(rid)["opening_failed"], rid)
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 0.0, 4))

    def test_not_the_agents_doing_does_not_count(self):
        kinds = sorted(ways.NOT_THE_AGENTS)
        self.assertIn("quota", kinds)
        for i, k in enumerate(kinds):
            _run(self.p, f"n{i}", "failed", ok=False, kind=k)
            _verify(self.p, f"n{i}")
            self.assertFalse(self.piece(f"n{i}")["opening_failed"], k)
        for k in ("quota", "auth", "env", "timeout", "user_stopped", "check_broken", BASELINE_FAILED):
            self.assertIn(k, ways.NOT_THE_AGENTS)                  # login, quota, environment, timeout, stopped, check
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 1.0, 0))

    def test_a_follow_up_already_takes_it_out_of_the_old_number(self):
        _run(self.p, "u1", "failed", ok=False, kind="error")
        _run(self.p, "u2", "done", resumed_from="u1")
        _verify(self.p, "u1")
        x = self.piece("u1")
        self.assertEqual((x["first_right"], x["opening_failed"]), (False, True))
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (0.0, 0.0, 0))

    def test_old_record_without_ok_or_result_is_not_marked(self):
        d = self.p.runs / "old1"
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({"run_id": "old1", "to": "codex", "mode": "write", "state": "done",
                                                "route": {"kind": "code"}, "ts": time.time(), "attempts": []}),
                                    encoding="utf-8")
        _verify(self.p, "old1")
        self.assertFalse(self.piece("old1")["opening_failed"])
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 1.0, 0))

    def test_empty_cell_has_no_rate_and_zero_dropped(self):
        _run(self.p, "e1", "failed", ok=False, kind="error")            # never judged: no judged piece in the cell
        c = self.cell()
        self.assertEqual((c["judged"], c["first_right"], c["first_right_strict"], c["first_right_dropped"]),
                         (0, None, None, 0))

    def test_nothing_failed_so_both_rates_are_equal(self):
        for i in range(3):
            _run(self.p, f"g{i}", "done", ok=True)
            _verify(self.p, f"g{i}")
        _run(self.p, "g9", "done", ok=True)
        _verify(self.p, "g9", ok=False)
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (0.75, 0.75, 0))

    def test_a_worked_example(self):
        _run(self.p, "x1", "done", ok=True)                                # right, nothing wrong
        _run(self.p, "x2", "failed", ok=False, kind="error")               # failed, lead fixed it, no follow-up
        _run(self.p, "x3", "blocked", ok=False, kind="error")              # the same
        _run(self.p, "x4", "done", ok=True)                                # judged wrong
        for rid in ("x1", "x2", "x3"):
            _verify(self.p, rid)
        _verify(self.p, "x4", ok=False)
        c = self.cell()
        self.assertEqual((c["judged"], c["first_right"], c["rework"]), (4, 0.75, 0.25))
        self.assertEqual((c["first_right_strict"], c["first_right_dropped"]), (0.25, 2))


class TestSetsMatchTheRest(unittest.TestCase):
    """The judgement is `ways.NOT_THE_AGENTS`; it must stay the set ccx/delegate.py leaves out of learning."""

    def test_covers_learn_not_ability(self):
        self.assertTrue(set(learn.NOT_ABILITY) <= set(ways.NOT_THE_AGENTS), set(learn.NOT_ABILITY) - set(ways.NOT_THE_AGENTS))

    def test_covers_what_delegate_does_not_learn_from(self):
        src = (Path(__file__).resolve().parent.parent / "ccx" / "delegate.py").read_text(encoding="utf-8")
        found = []
        for node in ast.walk(ast.parse(src)):
            if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.NotIn)
                    and isinstance(node.comparators[0], ast.Tuple)):
                continue
            items = [e.value if isinstance(e, ast.Constant) else (BASELINE_FAILED if getattr(e, "id", "") == "BASELINE_FAILED"
                                                                  else None) for e in node.comparators[0].elts]
            if "user_stopped" in items and "over_budget" in items and "quota" in items:
                found.append(items)
            if "check_broken" in items and BASELINE_FAILED in items:      # the record-kind list (exit_ok has none)
                found.append(items)
        self.assertEqual(len(found), 2, "the two `not in (...)` lists in delegate.py moved; update ways.NOT_THE_AGENTS")
        for items in found:
            self.assertNotIn(None, items)
            self.assertTrue(set(items) <= set(ways.NOT_THE_AGENTS), set(items) - set(ways.NOT_THE_AGENTS))


class TestWayStatsCli(Env):
    def test_old_keys_are_all_there_with_the_same_values(self):
        p = Paths(self.hub)
        p.runs.mkdir(parents=True, exist_ok=True)
        _run(p, "k1", "done", ok=True)
        _run(p, "k2", "failed", ok=False, kind="error")
        _run(p, "k3", "blocked", ok=False, kind="error")
        _run(p, "k4", "done", ok=True)
        for rid in ("k1", "k2", "k3"):
            _verify(p, rid)
        _verify(p, "k4", ok=False)
        r = self.ccx("way", "--stats")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(set(out), {"by_kind", "min_judged", "evals", "note"})
        c = out["by_kind"]["code"]["codex"]
        old = {"pieces": 4, "judged": 4, "first_right": 0.75, "rework": 0.25, "enough": False}
        self.assertEqual({k: c[k] for k in old}, old)
        self.assertEqual(set(c), set(old) | {"tiers", "first_right_strict", "first_right_dropped"})
        t = c["tiers"]["?"]
        self.assertEqual({k: t[k] for k in old}, old)
        self.assertEqual((c["first_right_strict"], c["first_right_dropped"]), (0.25, 2))


if __name__ == "__main__":
    unittest.main()
