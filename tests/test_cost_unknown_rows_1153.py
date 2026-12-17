"""#1153: "this attempt's cost is unknown" where only a ledger row is at hand, and where an attempt is not an object.

What each test pins, checked against main before the change (see the PR text):
- a row whose own `ae_usd` is a known part (one attempt priced, another used tokens and has no price) is not "all
  known": the row says how many attempts are unknown (`ae_unknown`, #1214), `ccx way` and the queue read it;
- with the run record on disk the attempts decide, in `ccx way` and in the queue alike (a timeout and then a quota
  stop on the last attempt: the row's `kind` is the run's last one, so the row alone cannot see the timeout);
- without the record `ccx way` says so (`cost_from_rows_only`) instead of presenting a count it could not check;
- the queue's `_cost` and `_cost_unknown` do not raise on an `attempts` that is damaged (#1140's rule).
Fakes only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import delegate, ledger, ways  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import Paths  # noqa: E402

TOKENS = {"input_tokens": 5, "output_tokens": 0}
STARTED = {"started_at": "2026-12-12T00:00:00.000+00:00"}


def _att(ae_usd=None, **extra):
    return {"agent": "codex", "seconds": 1, "ae_usd": ae_usd, "usage": TOKENS, **STARTED, **extra}


class Hub(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="c1153-")
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.p = Paths(self.dir / "hub")

    def put(self, run_id, attempts, record=True, **extra):
        rec = {"run_id": run_id, "to": "codex", "ok": True, "result": {"status": "done"}, "attempts": attempts, **extra}
        if record:
            (self.p.runs / run_id).mkdir(parents=True, exist_ok=True)
            (self.p.runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        ledger.append(self.p, rec)
        return next(r for r in ledger.rows(self.p) if r.get("run_id") == run_id)


# one priced attempt, one that used tokens and has no price: the row's ae_usd is the known part only
PART_PRICED = [_att(0.1), _att(None)]
# a timeout (ran, no usage), then a quota stop: the row's `kind` is the last one, the timeout cost something unknown
TIMEOUT_THEN_QUOTA = [_att(None, kind="timeout", usage={}), _att(None, kind="quota", usage={})]


class TestWayRows(Hub):
    def test_a_part_priced_row_without_a_record_counts_its_unknown_attempt(self):
        row = self.put("b1", PART_PRICED, record=False)
        self.assertEqual(row["ae_unknown"], 1)
        self.assertEqual(ways._unpriced_attempts(self.p, row), (1, True))

    def test_an_all_unpriced_row_counts_the_attempts_the_row_says_are_unknown(self):
        row = self.put("a1", [_att(None)] * 3, record=False)
        self.assertEqual(ways._unpriced_attempts(self.p, row), (3, True))

    def test_a_row_with_no_unknown_attempt_and_a_price_counts_none(self):
        row = self.put("k1", [_att(0.1, usage={})], record=False)
        self.assertEqual(ways._unpriced_attempts(self.p, row), (0, True))

    def test_the_record_decides_when_there_is_one(self):
        row = self.put("c1", TIMEOUT_THEN_QUOTA, kind="quota")
        self.assertEqual(ways._unpriced_attempts(self.p, row), (1, False))

    def test_a_hand_written_row_has_a_floor_of_one_not_a_made_up_count(self):
        self.assertEqual(ways._unpriced_attempts(self.p, {"run_id": "gone", "ae_usd": None}), (1, True))
        self.assertEqual(ways._unpriced_attempts(self.p, {"run_id": "gone", "ae_usd": None, "attempts": 4}), (4, True))
        self.assertEqual(ways._unpriced_attempts(self.p, {"run_id": "gone", "ae_usd": 0.1, "attempts": 4}), (0, True))
        self.assertEqual(ways._unpriced_attempts(self.p, {"run_id": "gone", "ae_usd": None, "ae_unknown": "x"}), (1, True))

    def test_a_row_price_that_is_no_number_is_no_price(self):
        for bad in (float("nan"), float("inf")):
            self.assertEqual(ways._unpriced_attempts(self.p, {"run_id": "gone", "ae_usd": bad, "attempts": 2}), (2, True))

    def _way_with_review(self, review_attempts, with_record):
        t = str(self.dir)

        def runner(**kw):
            self.put("r2", review_attempts, record=with_record, label="review:r1")
            self.put("r1", [_att(0.1)], record=with_record)
            return {"run_id": "r1", "to": "codex", "cwd": t, "ok": True, "result": {"status": "done"},
                    "attempts": [_att(0.1)]}

        return ways.run(self.p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=self.dir, runner=runner)

    def test_the_chain_counts_a_part_priced_review_and_says_the_rows_decided(self):
        chain = self._way_with_review(PART_PRICED, with_record=False)["cost_chain"]
        self.assertEqual((chain["missing_cost_n"], chain["cost_from_rows_only"]), (1, 2))      # both runs: the step and its review

    def test_with_the_records_the_count_is_exact_and_nothing_is_said_about_rows(self):
        chain = self._way_with_review(PART_PRICED, with_record=True)["cost_chain"]
        self.assertEqual(chain["missing_cost_n"], 1)
        self.assertNotIn("cost_from_rows_only", chain)

    def test_a_priced_chain_without_unknown_attempts_adds_nothing(self):
        chain = self._way_with_review([_att(0.1)], with_record=True)["cost_chain"]
        self.assertNotIn("missing_cost_n", chain)
        self.assertNotIn("cost_from_rows_only", chain)


class TestQueueRows(Hub):
    def piece(self, run_id):
        return {"run_id": "r0", "attempts": [], "review": {"run_id": run_id}}

    def test_a_part_priced_review_row_without_a_record_is_unknown(self):
        self.put("b1", PART_PRICED, record=False, label="review:r0")
        self.assertTrue(workqueue._cost_unknown(self.p, self.piece("b1")))

    def test_a_row_with_every_attempt_priced_is_known(self):
        self.put("k1", [_att(0.1), _att(0.2)], record=False, label="review:r0")
        self.assertFalse(workqueue._cost_unknown(self.p, self.piece("k1")))

    def test_the_record_decides_when_there_is_one(self):
        """`ccx way` counts the timeout of this run (above); the queue now agrees with it."""
        self.put("c1", TIMEOUT_THEN_QUOTA, kind="quota", label="review:r0")
        self.assertTrue(workqueue._cost_unknown(self.p, self.piece("c1")))

    def test_the_record_can_also_say_known_where_the_row_said_unknown(self):
        """The run's last attempt never started and the first was refused on the spot: the row (`kind` error, started)
        reads as unknown, the attempts as they are do not: the queue now says what `ccx way` says."""
        atts = [_att(None, kind="quota", usage={}), {"agent": "codex", "seconds": 0, "ae_usd": None, "usage": {},
                                                     "kind": "error"}]
        row = self.put("n1", atts, kind="error", label="review:r0")
        self.assertTrue(workqueue._unpriced({**row, "ae_usd": None, "kind": "error", "startup_seconds": 1}))   # the row alone
        self.assertFalse(workqueue._row_unpriced(self.p, row))                                                 # the record
        self.assertFalse(workqueue._cost_unknown(self.p, self.piece("n1")))

    def test_a_record_with_nothing_readable_leaves_the_row_to_say(self):
        row = self.put("s1", PART_PRICED, label="review:r0")
        for shape in ("[]", "{}", '{"attempts": "x"}'):
            with self.subTest(shape=shape):
                (self.p.runs / "s1" / "run.json").write_text(shape, encoding="utf-8")
                self.assertTrue(workqueue._cost_unknown(self.p, self.piece("s1")))

    def test_a_bad_ae_unknown_or_price_in_a_row_is_not_taken(self):
        for extra in ({"ae_unknown": "x"}, {"ae_unknown": -1}, {"ae_unknown": True}, {"ae_unknown": 1.0}):
            with self.subTest(extra=extra):
                self.assertFalse(workqueue._row_unpriced(self.p, {"run_id": "gone", "ae_usd": 0.1, **extra}))
        self.assertTrue(workqueue._row_unpriced(self.p, {"run_id": "gone", "ae_usd": 0.1, "ae_unknown": 2}))

    def test_a_record_with_every_attempt_refused_on_the_spot_is_known(self):
        self.put("q1", [_att(None, kind="quota", usage={})], kind="quota", label="review:r0")
        self.assertFalse(workqueue._cost_unknown(self.p, self.piece("q1")))

    def test_the_row_stands_in_for_a_record_that_cannot_be_read(self):
        self.put("b1", PART_PRICED, record=True, label="review:r0")
        (self.p.runs / "b1" / "run.json").write_text("{not json", encoding="utf-8")
        self.assertTrue(workqueue._cost_unknown(self.p, self.piece("b1")))


BAD_ATTEMPTS = [["x", {"ae_usd": 0.2}], "abc", 5, {"a": 1}, None]


class TestBadAttempts(Hub):
    def test_spent_skips_what_is_not_an_attempt(self):
        """Holds on main already (#1140 moved it to `ledger.attempts_of`): a regression guard, not a fix."""
        self.assertEqual(delegate._spent({"attempts": ["x", {"ae_usd": 0.2}]}), 0.2)
        for bad in BAD_ATTEMPTS[1:]:
            with self.subTest(bad=bad):
                self.assertEqual(delegate._spent({"attempts": bad}), 0)
                self.assertIsNone(delegate.unpriced_cap({"max_usd_cap": 1.0, "attempts": bad}))

    def test_the_queue_cost_skips_what_is_not_an_attempt(self):
        self.assertEqual(workqueue._cost({"attempts": ["x", {"ae_usd": 0.2}]}), 0.2)
        for bad in BAD_ATTEMPTS[1:]:
            with self.subTest(bad=bad):
                self.assertEqual(workqueue._cost({"attempts": bad}), 0)

    def test_the_queue_unknown_mark_skips_what_is_not_an_attempt(self):
        self.assertTrue(workqueue._cost_unknown(self.p, {"attempts": ["x", _att(None)]}))
        for bad in BAD_ATTEMPTS[1:]:
            with self.subTest(bad=bad):
                self.assertFalse(workqueue._cost_unknown(self.p, {"attempts": bad}))


if __name__ == "__main__":
    unittest.main()
