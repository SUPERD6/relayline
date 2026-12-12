"""#1069 (read side): a run whose sub-agent reported status=partial did not get it right in one go, even when the
lead later accepted the work with `--ok 1`. `ways.pieces` / `ccx way --stats`, the `ccx report` calibration and
`ccx propose --stats` (`held_up`) say so, for old records too (the status is read from run.json). `ccx ability`
already counts such a run as cost only; a test locks that. Hand-written records only, no CLI is run."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ability, accuracy, ledger, proposals, ways  # noqa: E402
from ccx.config import Paths  # noqa: E402


def _run(p, rid, status, to="codex", **extra):
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    rec = {"run_id": rid, "to": to, "mode": "write", "state": "finished", "route": {"kind": "code", "p": 0.9},
           "ts": time.time(), "attempts": [], "result": {"status": status}, **extra}
    (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")


def _verify(p, rid, ok=True):
    ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": ok, "ts": time.time()})   # no new field: old shape


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.p = Paths(Path(self._t.name))
        self.p.runs.mkdir(parents=True, exist_ok=True)

    def piece(self, rid):
        return next(x for x in ways.pieces(self.p) if x["run_id"] == rid)


class TestWays(Base):
    def test_partial_run_accepted_by_the_lead_is_not_right_first_time(self):
        _run(self.p, "p1", "partial")
        _verify(self.p, "p1")
        x = self.piece("p1")
        self.assertEqual((x["judged"], x["ok"], x["first_right"], x["rework"]), (True, True, False, True))
        self.assertTrue(x["partial"])
        c = ways.track(self.p)["code"]["codex"]
        self.assertEqual((c["judged"], c["first_right"], c["rework"]), (1, 0.0, 1.0))
        self.assertEqual(c["tiers"]["?"]["first_right"], 0.0)

    def test_done_run_accepted_is_still_right_first_time(self):
        _run(self.p, "d1", "done")
        _verify(self.p, "d1")
        x = self.piece("d1")
        self.assertEqual((x["ok"], x["first_right"], x["rework"]), (True, True, False))
        self.assertNotIn("partial", x)
        self.assertEqual(ways.track(self.p)["code"]["codex"]["first_right"], 1.0)

    def test_old_record_with_only_run_json_status_counts_the_same(self):
        _run(self.p, "o1", "partial")
        _run(self.p, "o2", "done")
        _run(self.p, "o3", "partial")
        for rid in ("o1", "o2", "o3"):
            _verify(self.p, rid)
        c = ways.track(self.p)["code"]["codex"]
        self.assertEqual((c["judged"], c["first_right"]), (3, round(1 / 3, 3)))

    def test_partial_that_the_lead_rejected_stays_rejected(self):
        _run(self.p, "r1", "partial")
        _verify(self.p, "r1", ok=False)
        x = self.piece("r1")
        self.assertEqual((x["ok"], x["first_right"], x["rework"]), (False, False, True))

    def test_a_low_first_right_moves_the_way_to_plan_build(self):
        # `ccx way` reads the same rate: four accepted partial runs make a builder look unreliable (< 50%)
        for i in range(ways.MIN_JUDGED):
            _run(self.p, f"w{i}", "partial")
            _verify(self.p, f"w{i}")
        track = ways.track(self.p)
        self.assertEqual(track["code"]["codex"]["first_right"], 0.0)
        c = ways.choose("low", "code", track, ["codex"])             # one candidate: the builder is codex
        self.assertEqual((c["way"], c["roles"]["builder"]), ("solo", "codex"))   # no other vendor: stays solo
        c = ways.choose("low", "code", track, ["codex", "claude"], None)
        # claude has no record (score 0.5) and now beats codex (0.14): it builds, as for any weak record
        self.assertEqual(c["roles"]["builder"], "claude")
        for i in range(ways.MIN_JUDGED):
            _run(self.p, f"v{i}", "partial", to="claude")
            _verify(self.p, f"v{i}")
        c = ways.choose("low", "code", ways.track(self.p), ["codex", "claude"])
        self.assertEqual(c["way"], "plan_build")                       # both weak: a planner from the other vendor


class TestCalibration(Base):
    def test_partial_counts_as_not_right_in_calibration(self):
        _run(self.p, "c1", "partial")
        _verify(self.p, "c1")
        now = time.time()
        cal = accuracy.calibration(ways.pieces(self.p), now)["this"]
        self.assertEqual(cal["n"], 1)
        self.assertEqual(cal["bins"][0]["actual"], 0.0)

    def test_done_still_counts_as_right(self):
        _run(self.p, "c2", "done")
        _verify(self.p, "c2")
        cal = accuracy.calibration(ways.pieces(self.p), time.time())["this"]
        self.assertEqual(cal["bins"][0]["actual"], 1.0)

    def test_the_error_rate_follows_the_final_result_not_the_first_run(self):
        _run(self.p, "e1", "partial")
        _verify(self.p, "e1")
        tiers = accuracy.tiers(ways.pieces(self.p), time.time())
        self.assertEqual((tiers[0]["this"]["wrong"], tiers[0]["this"]["rework"]), (0.0, 1.0))   # not an error, a redo


class TestAbilityUnchanged(Base):
    def add(self, rid, status):
        ledger.append_event(self.p, {"run_id": rid, "to": "codex", "kind": "ok", "ok": True, "mode": "write",
                                    "brief": "Implement a parser", "rungs": ["codex:gpt-6-luna:low"],
                                    "ae_usd": 0.2, "cost_usd": None, "seconds": 10, "ts": 100})
        _run(self.p, rid, status)
        _verify(self.p, rid)

    def test_partial_with_ok_gives_no_success_and_no_counted_run(self):
        self.add("a1", "partial")
        cells = ability.refresh(self.p)["cells"]
        self.assertEqual(cells, [])                    # cost only: no cell, so no success rate either

    def test_the_same_run_with_status_done_does_make_a_cell(self):
        self.add("a2", "done")                         # control: only the status differs from the test above
        cells = ability.refresh(self.p)["cells"]
        self.assertEqual(len(cells), 1)
        self.assertEqual((cells[0]["n"], cells[0]["ok"]), (1, 1))


class TestProposalHeldUp(Base):
    def test_held_up_leaves_out_a_partial_run(self):
        now = time.time()
        ledger.append_event(self.p, {"type": "proposal", "proposal": "pr1", "ts": now})
        ledger.append_event(self.p, {"type": "proposal", "proposal": "pr2", "ts": now})
        for rid, prop, status in (("h1", "pr1", "partial"), ("h2", "pr2", "done")):
            ledger.append_event(self.p, {"run_id": rid, "to": "codex", "proposal": prop, "status": status, "ts": now})
            _verify(self.p, rid)
        out = proposals.stats(self.p, 7.0, now + 1)["proposals"]
        self.assertEqual((out["judged"], out["held_up"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
