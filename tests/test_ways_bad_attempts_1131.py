"""#1131: a run record whose `attempts` is the wrong shape (not a list, or a list with items that are not objects)
must not make `ways.pieces()` (and so `ccx way --stats`) raise. The bad record stays in the table with what can be
read from it (no readable attempt: tier "?", attempts 0); the normal records beside it come out key for key as
before. Hand-written records only, no CLI of an agent is run."""
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ways  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_first_right_strict_1101 import Base, _run, _verify  # noqa: E402

TS = time.time()
GOOD = [{"agent": "codex", "rung": "codex:gpt-a:low", "ok": False, "kind": "error"},
        {"agent": "codex", "rung": "codex:gpt-b:high", "ok": True, "kind": "ok"}]
BAD = {
    "none_item": [None, dict(GOOD[1])],
    "number_item": [7, dict(GOOD[1])],
    "only_junk": [None, 3, "x"],
    "string": "abc",
    "number": 5,
    "true": True,
    "dict": {"rung": "codex:gpt-z:low"},
}


def _normal(p):
    for rid in ("g1", "g2"):
        _run(p, rid, "done", ok=True, ts=TS, attempts=[dict(a) for a in GOOD])
        _verify(p, rid)


def _bad(p):
    for name, atts in BAD.items():
        _run(p, "b_" + name, "done", ok=True, ts=TS, attempts=atts)
        _verify(p, "b_" + name)


def _rows(p, only):
    return {x["run_id"]: x for x in ways.pieces(p) if x["run_id"] in only}


class TestBadAttempts(Base):
    def test_every_bad_shape_beside_normal_records_does_not_raise_and_leaves_them_as_before(self):
        _normal(self.p)
        before = _rows(self.p, {"g1", "g2"})
        _bad(self.p)
        rows = {x["run_id"]: x for x in ways.pieces(self.p)}      # must not raise
        self.assertEqual({k: rows[k] for k in ("g1", "g2")}, before)
        self.assertEqual(before["g1"]["tier"], "gpt-b:high")
        self.assertEqual((before["g1"]["attempts"], before["g1"]["attempt_failed"]), (2, True))
        for name in BAD:
            self.assertIn("b_" + name, rows, name)

    def test_the_bad_record_keeps_its_row_with_what_can_be_read(self):
        _bad(self.p)
        rows = _rows(self.p, {"b_" + n for n in BAD})
        for name in ("none_item", "number_item"):          # the readable attempt still counts
            self.assertEqual((rows["b_" + name]["tier"], rows["b_" + name]["attempts"]), ("gpt-b:high", 1), name)
        for name in ("only_junk", "string", "number", "true", "dict"):
            self.assertEqual((rows["b_" + name]["tier"], rows["b_" + name]["attempts"]), ("?", 0), name)
        for x in rows.values():
            self.assertTrue(x["judged"])
            self.assertEqual(x["agent"], "codex")

    def test_the_last_attempt_is_the_last_readable_one_for_attempt_failed_too(self):
        bad = {"agent": "codex", "rung": "codex:gpt-a:low", "ok": False, "kind": "error"}
        ok = {"agent": "codex", "rung": "codex:gpt-b:high", "ok": True, "kind": "ok"}
        _run(self.p, "l1", "done", ok=True, ts=TS, attempts=[dict(bad), None])
        _run(self.p, "l2", "done", ok=True, ts=TS, attempts=[dict(bad), None, dict(ok)])
        for rid in ("l1", "l2"):
            _verify(self.p, rid)
        rows = _rows(self.p, {"l1", "l2"})
        self.assertFalse(rows["l1"]["attempt_failed"])      # the failed one is the last readable attempt
        self.assertTrue(rows["l2"]["attempt_failed"])

    def test_track_still_counts_them(self):
        _normal(self.p)
        _bad(self.p)
        c = ways.track(self.p)["code"]["codex"]
        self.assertEqual(c["pieces"], 2 + len(BAD))


class TestWayStatsCliBadAttempts(Env):
    def test_way_stats_returns_zero(self):
        p = Paths(self.hub)
        p.runs.mkdir(parents=True, exist_ok=True)
        _normal(p)
        _bad(p)
        r = self.ccx("way", "--stats")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = json.loads(r.stdout)["by_kind"]["code"]["codex"]
        self.assertEqual(c["pieces"], 2 + len(BAD))


if __name__ == "__main__":
    unittest.main()
