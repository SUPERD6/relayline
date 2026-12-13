"""#1124: one rule for "this attempt's cost is unknown" (`learn.cost_unknown`): no price (`ae_usd` None) and either
usage above 0, or the attempt ran (`started_at`, or `recovered`) and was not refused on the spot (kind quota or
auth). `ccx way` (`missing_cost_n`), the queue's mark and the `--max-usd` receipt all use it. Fakes only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import delegate, ledger, learn, ways  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import Paths  # noqa: E402

TOKENS = {"input_tokens": 5, "output_tokens": 0}
ZEROS = {"input_tokens": 0, "output_tokens": 0}
STARTED = {"started_at": "2026-12-12T00:00:00.000+00:00"}
EVENT = {**STARTED, "first_event_at": "2026-12-12T00:00:00.500+00:00"}

# What the CLI runners really write (read off `runners.execute` and `delegate.run` with the fake CLIs): name, the
# attempt's fields besides `ae_usd` (None), and whether its cost is unknown.
TABLE = [
    ("timeout", {"kind": "timeout", "usage": ZEROS, **EVENT}, True),
    ("crash after output, no usage", {"kind": "error", "usage": {}, **EVENT}, True),
    ("started, died silently", {"kind": "error", "usage": ZEROS, **STARTED}, True),
    ("ran, said ok, reported no usage", {"kind": "ok", "usage": {}, **EVENT}, True),
    ("capacity stop", {"kind": "capacity", "usage": ZEROS, **EVENT}, True),
    ("recovered after ccx died", {"kind": "killed", "usage": {}, "recovered": True}, True),
    ("recovered, usage None", {"kind": "interrupted", "usage": None, "recovered": True}, True),
    ("quota on the spot", {"kind": "quota", "usage": ZEROS, **EVENT}, False),
    ("auth on the spot", {"kind": "auth", "usage": {}, **EVENT}, False),
    ("model refused (a keyword match: not trusted)", {"kind": "model", "usage": ZEROS, **EVENT}, True),
    ("ran, no kind, no usage", {"usage": {}, **STARTED}, True),
    ("ran, no kind, usage missing", dict(STARTED), True),
    ("ran, usage value None", {"usage": {"input_tokens": None}, **STARTED}, True),
    ("ran, usage value text", {"usage": {"input_tokens": "abc"}, **STARTED}, True),
    ("ran, usage value NaN", {"usage": {"input_tokens": float("nan")}, **STARTED}, True),
    ("launch failed", {"kind": "error", "usage": {}}, False),
    ("`ccx stop` before launch", {"kind": "user_stopped", "usage": {}}, False),
    ("nothing at all", {}, False),
    ("tokens used, no price", {"kind": "error", "usage": TOKENS, **STARTED}, True),
    ("tokens used, refused kind", {"kind": "quota", "usage": TOKENS, **EVENT}, True),
    ("tokens used, never started", {"usage": TOKENS}, True),
    ("usage value None, not started", {"usage": {"input_tokens": None}}, False),
    ("usage value text, not started", {"usage": {"input_tokens": "abc"}}, False),
    ("usage value NaN, not started", {"usage": {"input_tokens": float("nan")}}, False),
]
# a `usage` that is present but not an object cannot be read: unknown (it may have used tokens)
BAD_USAGE = [("empty text", ""), ("zero", 0), ("empty list", []), ("text", "x"), ("number", 5), ("list", ["a"])]


def _att(extra=None, ae_usd=None):
    return {"ae_usd": ae_usd, **(extra or {})}


def _way(attempts):
    """One solo way whose only run has these attempts: the step it lists."""
    with tempfile.TemporaryDirectory(prefix="ccx-1124-") as t:
        p = Paths(Path(t) / "hub")

        def runner(**kw):
            return {"run_id": "r1", "to": "codex", "cwd": t, "ok": True, "result": {"status": "done", "summary": "x"},
                    "attempts": attempts}

        return ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=Path(t), runner=runner)


def _queue(attempts):
    with tempfile.TemporaryDirectory(prefix="ccx-1124-") as t:
        return workqueue._cost_unknown(Paths(Path(t) / "hub"), {"run_id": "r1", "attempts": attempts})


def _receipt(attempts):
    return delegate.unpriced_cap({"max_usd_cap": 1.0, "attempts": attempts}) is not None


class TestOneRule(unittest.TestCase):
    def test_the_three_places_agree_on_every_row_of_the_table(self):
        for name, extra, unknown in TABLE:
            with self.subTest(name):
                atts = [_att(extra)]
                out = _way(atts)
                self.assertEqual(out["steps"][0].get("missing_cost_n", 0), int(unknown))
                self.assertEqual(out.get("missing_cost_n", 0), int(unknown))
                self.assertEqual(_queue(atts), unknown)
                self.assertEqual(_receipt(atts), unknown)
                self.assertEqual(learn.cost_unknown(atts[0]), unknown)

    def test_a_usage_that_is_not_an_object_is_unknown_in_all_three(self):
        for name, usage in BAD_USAGE:
            with self.subTest(name):
                atts = [_att({"usage": usage})]
                self.assertEqual(_way(atts)["steps"][0].get("missing_cost_n"), 1)
                self.assertTrue(_queue(atts))
                self.assertTrue(_receipt(atts))
                self.assertFalse(learn.cost_unknown(_att({"usage": usage}, ae_usd=0.1)))

    def test_a_known_price_is_never_unknown(self):
        for name, extra, _ in TABLE:
            for price in (0.0, 0.2):
                with self.subTest(name, price=price):
                    atts = [_att(extra, ae_usd=price)]
                    self.assertNotIn("missing_cost_n", _way(atts)["steps"][0])
                    self.assertFalse(_queue(atts))
                    self.assertFalse(_receipt(atts))

    def test_an_attempt_that_never_started_is_not_unknown_in_ccx_way(self):
        out = _way([_att({"usage": {}}), _att({"usage": ZEROS}), _att()])
        self.assertNotIn("missing_cost_n", out["steps"][0])
        self.assertNotIn("missing_cost_n", out)
        self.assertEqual(out["usd"], 0)

    def test_quota_fallback_then_a_priced_attempt_says_nothing_about_unknown(self):
        out = _way([_att({"kind": "quota", "usage": ZEROS, **EVENT}), _att({"kind": "ok", "usage": TOKENS, **EVENT},
                                                                           ae_usd=0.1)])
        self.assertNotIn("missing_cost_n", out["steps"][0])
        self.assertEqual(out["usd"], 0.1)

    def test_an_attempt_that_ran_and_has_no_price_is_counted_beside_a_priced_one(self):
        out = _way([_att({"kind": "timeout", "usage": {}, **EVENT}), _att({"usage": {}}, ae_usd=0.1), _att()])
        self.assertEqual((out["steps"][0]["usd"], out["steps"][0]["missing_cost_n"]), (0.1, 1))
        self.assertEqual((out["usd"], out["missing_cost_n"]), (0.1, 1))


class TestChain(unittest.TestCase):
    """`cost_chain` (the whole task: a review beside the step) counts from the run record, or from the ledger row when
    the record is gone; and its amount and count never disagree."""

    def _way_with_review(self, review_extra, with_record, step_priced=True, step_extra=None):
        with tempfile.TemporaryDirectory(prefix="c1124-") as t:
            p = Paths(Path(t) / "hub")

            def put(run_id, extra, ae, **rec_extra):
                rec = {"run_id": run_id, "to": "codex", "ok": True, "result": {"status": "done"},
                       "attempts": [{"agent": "codex", "seconds": 1, "ae_usd": ae, **extra}], **rec_extra}
                if with_record:
                    (p.runs / run_id).mkdir(parents=True)
                    (p.runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
                ledger.append(p, rec)
                return rec

            def runner(**kw):
                put("r2", review_extra, None, label="review:r1")
                return put("r1", step_extra or {"usage": TOKENS, **STARTED}, 0.1 if step_priced else None)

            return ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=Path(t), runner=runner)

    def test_the_record_decides_when_there_is_one(self):
        for name, extra, unknown in TABLE:
            if any(not isinstance(v, int) for v in (extra.get("usage") or {}).values()):
                continue                    # the ledger itself cannot add up a usage like that (not this issue)
            with self.subTest(name):
                out = self._way_with_review(extra, with_record=True)
                self.assertEqual(out["cost_chain"].get("missing_cost_n", 0), int(unknown))

    def test_the_ledger_row_is_all_there_is_without_a_record(self):
        """The row has no `kind` per attempt: one with no price at all counts, as it did before (conservative)."""
        for extra in ({"usage": {}}, {"kind": "quota", "usage": ZEROS, **EVENT}, {"usage": TOKENS}):
            with self.subTest(extra=extra):
                out = self._way_with_review(extra, with_record=False)
                self.assertEqual(out["cost_chain"]["missing_cost_n"], 1)

    def test_no_price_anywhere_means_unknown_total_and_a_count_of_at_least_one(self):
        """The invariant: `cost_chain.ae_usd` None means `missing_cost_n` >= 1, even when no attempt reads as unknown
        (a review refused on the spot beside a step that never started, whose run records are there: the count
        from the attempts is 0 and `_whole` fills it in by ledger rows)."""
        for with_record in (True, False):
            with self.subTest(record=with_record):
                out = self._way_with_review({"kind": "quota", "usage": ZEROS, **EVENT}, with_record,
                                            step_priced=False, step_extra={"usage": {}})
                self.assertIsNone(out["cost_chain"]["ae_usd"])
                self.assertEqual(out["cost_chain"]["missing_cost_n"], 2)       # both rows of the chain

    def test_a_priced_chain_adds_no_count_for_a_refused_review(self):
        out = self._way_with_review({"kind": "quota", "usage": ZEROS, **EVENT}, with_record=True)
        self.assertEqual(out["cost_chain"]["ae_usd"], 0.1)
        self.assertNotIn("missing_cost_n", out["cost_chain"])


class TestQueueLedgerRows(unittest.TestCase):
    """The queue also looks at the ledger rows of a piece's chain: a row has no `started_at`; its `startup_seconds`
    key (written when some attempt started) and its usage stand for it."""

    def _rec_with_review_row(self, attempt_extra, usage, kind="ok"):
        t = tempfile.TemporaryDirectory(prefix="c1124-")
        self.addCleanup(t.cleanup)
        p = Paths(Path(t.name) / "hub")
        rec = {"run_id": "r2", "label": "review:r1", "to": "claude", "ok": True, "kind": kind,
               "result": {"status": "done"},
               "attempts": [{"agent": "claude", "seconds": 1, "ae_usd": None, "usage": usage, **attempt_extra}]}
        ledger.append(p, rec)
        return workqueue._cost_unknown(p, {"run_id": "r1", "attempts": [], "review": {"run_id": "r2"}})

    def test_rows(self):
        started = {**EVENT, "startup_seconds": 0.5}
        self.assertTrue(self._rec_with_review_row(started, {}, kind="error"))      # ran, no usage, not refused
        self.assertTrue(self._rec_with_review_row({}, TOKENS))                     # used tokens
        self.assertFalse(self._rec_with_review_row({}, {}))                        # never started
        self.assertFalse(self._rec_with_review_row(started, ZEROS, kind="quota"))  # refused on the spot


class TestDamagedRecords(unittest.TestCase):
    def test_cost_unknown_does_not_raise(self):
        self.assertFalse(learn.cost_unknown("x"))
        self.assertFalse(learn.cost_unknown(None))
        self.assertTrue(learn.cost_unknown({"ae_usd": None, "usage": "x"}))
        self.assertFalse(learn.cost_unknown({"ae_usd": 0.1, "usage": "x"}))
        self.assertFalse(learn.cost_unknown({"ae_usd": None, "usage": None}))

    def test_used_tokens_unpriced_itself_is_unchanged(self):
        self.assertTrue(learn.used_tokens_unpriced({"ae_usd": None, "usage": {"a": float("inf")}}))
        self.assertFalse(learn.used_tokens_unpriced({"ae_usd": None, "usage": {"a": True, "b": -1}}))
        self.assertFalse(learn.used_tokens_unpriced({"ae_usd": None, **STARTED, "kind": "timeout"}))
        with self.assertRaises(AttributeError):
            learn.used_tokens_unpriced({"ae_usd": None, "usage": "x"})

    def test_an_item_that_is_not_an_attempt_is_left_out(self):
        atts = [_att({"usage": "x"}), "junk"]
        self.assertEqual(_way(atts)["steps"][0]["missing_cost_n"], 1)
        self.assertTrue(_queue(atts))


if __name__ == "__main__":
    unittest.main()
