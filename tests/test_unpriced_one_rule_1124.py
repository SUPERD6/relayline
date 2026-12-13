"""#1124: one rule for "this attempt's cost is unknown": it used tokens (some usage number above 0) but has no price
(`ae_usd` None), `learn.used_tokens_unpriced`. `ccx way` (`missing_cost_n`), the queue's mark and the `--max-usd`
receipt all use it, so an attempt that never started or reported no usage is "unknown" in none of them. Fakes only."""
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
# (name, usage, unknown?) for an attempt whose ae_usd is None; usage None = no `usage` key at all
CASES = [("no usage key", None, False), ("empty usage", {}, False), ("all zero", {"input_tokens": 0}, False),
         ("tokens used", TOKENS, True), ("None value", {"input_tokens": None}, False),
         ("text value", {"input_tokens": "abc"}, False), ("NaN value", {"input_tokens": float("nan")}, False)]


def _att(usage, ae_usd=None):
    a = {"ae_usd": ae_usd}
    if usage is not None:
        a["usage"] = usage
    return a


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
    def test_the_three_places_agree_on_every_shape(self):
        for name, usage, unknown in CASES:
            with self.subTest(name):
                atts = [_att(usage)]
                out = _way(atts)
                self.assertEqual(out["steps"][0].get("missing_cost_n", 0), int(unknown))
                self.assertEqual(out.get("missing_cost_n", 0), int(unknown))
                self.assertEqual(_queue(atts), unknown)
                self.assertEqual(_receipt(atts), unknown)

    def test_an_attempt_that_never_started_is_not_unknown_in_ccx_way(self):
        out = _way([_att({}), _att({"input_tokens": 0, "output_tokens": 0}), _att(None)])
        self.assertNotIn("missing_cost_n", out["steps"][0])
        self.assertNotIn("missing_cost_n", out)
        self.assertEqual(out["usd"], 0)

    def test_an_attempt_that_used_tokens_without_a_price_still_is(self):
        out = _way([_att(TOKENS), _att({}), _att(TOKENS, ae_usd=0.1)])
        self.assertEqual((out["steps"][0]["usd"], out["steps"][0]["missing_cost_n"]), (0.1, 1))
        self.assertEqual((out["usd"], out["missing_cost_n"]), (0.1, 1))

    def test_a_known_price_is_never_unknown(self):
        for usage in (None, {}, TOKENS):
            for price in (0.0, 0.2):
                with self.subTest(usage=usage, price=price):
                    atts = [_att(usage, ae_usd=price)]
                    self.assertNotIn("missing_cost_n", _way(atts)["steps"][0])
                    self.assertFalse(_queue(atts))
                    self.assertFalse(_receipt(atts))

    def test_the_ledger_side_of_ccx_way_follows_the_same_rule(self):
        """`cost_chain.missing_cost_n` (a review beside the step) counts from the run record, or from the ledger row
        when the record is gone; an unstarted review is not unknown, one that used tokens is."""
        for usage, want in (({}, 0), (TOKENS, 1)):
            for with_record in (True, False):
                with self.subTest(usage=usage, record=with_record), tempfile.TemporaryDirectory(prefix="c1124-") as t:
                    p = Paths(Path(t) / "hub")

                    def runner(**kw):
                        rec = {"run_id": "r2", "label": "review:r1", "to": "claude",
                               "attempts": [{**_att(usage), "agent": "claude", "seconds": 1}]}
                        if with_record:
                            (p.runs / "r2").mkdir(parents=True)
                            (p.runs / "r2" / "run.json").write_text(json.dumps(rec), encoding="utf-8")
                        ledger.append(p, rec)
                        return {"run_id": "r1", "to": "codex", "ok": True, "result": {"status": "done"},
                                "attempts": [_att({}, ae_usd=0.1)]}

                    out = ways.run(p, "task", {"way": "solo", "roles": {"builder": "codex"}}, cwd=Path(t),
                                   runner=runner)
                    self.assertEqual(out["cost_chain"].get("missing_cost_n", 0), want)


class TestDamagedRecords(unittest.TestCase):
    """A record read off disk may be damaged: none of the three places stops on it; a `usage` that cannot be read on
    an attempt with no price counts as unknown, an item that is not an attempt is left out."""

    def test_cost_unknown_does_not_raise(self):
        self.assertFalse(learn.cost_unknown("x"))
        self.assertFalse(learn.cost_unknown(None))
        self.assertTrue(learn.cost_unknown({"ae_usd": None, "usage": "x"}))
        self.assertTrue(learn.cost_unknown({"ae_usd": None, "usage": ["a"]}))
        self.assertFalse(learn.cost_unknown({"ae_usd": 0.1, "usage": "x"}))
        self.assertFalse(learn.cost_unknown({"ae_usd": None, "usage": None}))

    def test_used_tokens_unpriced_itself_is_unchanged(self):
        self.assertTrue(learn.used_tokens_unpriced({"ae_usd": None, "usage": {"a": float("inf")}}))
        self.assertFalse(learn.used_tokens_unpriced({"ae_usd": None, "usage": {"a": True, "b": -1}}))
        with self.assertRaises(AttributeError):
            learn.used_tokens_unpriced({"ae_usd": None, "usage": "x"})

    def test_the_three_places_survive_a_usage_that_is_not_an_object(self):
        atts = [_att("x"), _att(["a"])]
        self.assertEqual(_way(atts)["steps"][0]["missing_cost_n"], 2)
        self.assertTrue(_queue(atts))
        self.assertEqual(delegate.unpriced_cap({"max_usd_cap": 1.0, "attempts": atts})["unknown_attempts"], 2)
        # an item that is not an attempt is left out by `ccx way` and the queue (the receipt's `_spent` is not changed)
        self.assertEqual(_way([*atts, "junk"])["steps"][0]["missing_cost_n"], 2)
        self.assertTrue(_queue([*atts, "junk"]))


if __name__ == "__main__":
    unittest.main()
