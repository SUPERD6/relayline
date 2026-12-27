"""#1158: the places #1151 left. A number that is `inf`, `NaN` or an integer too large for a float, in a run being
written to the ledger or in a ledger row being read, is not written out, not shown, and does not raise; the field is
read as "not known" (a count as 0, an amount as absent) and every other row, and every other field of the same row,
gives what it gives with no bad number. Each case is checked against a control: the same rows with the bad value
replaced by that "not known". An unknown duration adds zero to the total and is counted separately (#1482)."""
import json
import math
import time

from ccx import ledger, report
from test_bad_numbers_1151 import Base, HUGE, _row, _strict
from test_ledger_repair_nonfinite_1119 import INF, NAN

BAD = {"inf": INF, "nan": NAN, "huge": HUGE}
GONE = object()          # the key is not in the row at all


def _no_bad_words(test, value):
    """The result can be written as strict JSON: no Infinity, no NaN."""
    try:
        json.dumps(value, allow_nan=False)
    except ValueError as e:     # noqa: BLE001
        test.fail(f"a non-finite number is in the result: {e}")


def _attempt(**over):
    a = {"agent": "codex", "rung": "codex:gpt-5", "seconds": 1.5, "ae_usd": 0.25, "cost_usd": 0.5,
         "usage": {"input_tokens": 10, "output_tokens": 5}}
    a.update(over)
    return a


def _record(*attempts):
    return {"run_id": "x", "to": "codex", "ts": 1_800_000_000.0, "attempts": list(attempts) or [_attempt()]}


# (what is broken, how the attempt is made with the bad value, the same attempt with that value "not known")
ATTEMPT_CASES = [
    ("seconds", lambda v: _attempt(seconds=v), _attempt(seconds=0)),
    ("ae_usd", lambda v: _attempt(ae_usd=v), _attempt(ae_usd=None)),
    ("cost_usd", lambda v: _attempt(cost_usd=v), _attempt(cost_usd=None)),
    ("quota_units", lambda v: _attempt(quota_units=v), _attempt()),     # the stored figure: worked out from the usage
    ("usage", lambda v: _attempt(usage={"input_tokens": 10, "output_tokens": v}),
     _attempt(usage={"input_tokens": 10, "output_tokens": 0})),
]


class TestAppend(Base):
    def written(self, record):
        self.p.ledger.unlink(missing_ok=True)
        ledger.append(self.p, record)
        return _strict(self.p.ledger.read_text(encoding="utf-8"))      # raises when Infinity / NaN was written

    def expected_row(self, field, *controls):
        rows = self.written(_record(*controls))
        if field == "seconds":
            # The zero-duration control preserves the expected total and every other field.
            self.assertNotIn("seconds_unknown", rows[0])
            rows[0]["seconds_unknown"] = 1
        return rows

    def test_unknown_durations_are_counted_separately_from_a_measured_zero(self):
        zero = _attempt(seconds=0)
        expected, = self.written(_record(_attempt(), zero, zero, zero))
        self.assertEqual(expected["seconds"], 1.5)
        self.assertNotIn("seconds_unknown", expected)
        got, = self.written(_record(_attempt(), zero, _attempt(seconds=None), _attempt(seconds=NAN)))
        self.assertEqual(got, {**expected, "seconds_unknown": 2})

    def test_a_bad_number_in_one_attempt_is_not_written(self):
        for name, make, neutral in ATTEMPT_CASES:
            for kind, bad in BAD.items():
                with self.subTest(field=name, bad=kind):
                    got = self.written(_record(_attempt(), make(bad)))
                    self.assertEqual(got, self.expected_row(name, _attempt(), neutral))

    def test_a_bad_number_in_the_only_attempt(self):
        for name, make, neutral in ATTEMPT_CASES:
            for kind, bad in BAD.items():
                with self.subTest(field=name, bad=kind):
                    self.assertEqual(self.written(_record(make(bad))), self.expected_row(name, neutral))

    def test_what_the_slim_row_has_no_rule_for_is_still_not_written_as_infinity(self):
        """`check_baseline_seconds` is copied as it is: a row with an `inf` / `NaN` there is written with a null (an
        integer of 400 digits is valid JSON and is written as it is)."""
        for kind, bad in (("inf", INF), ("nan", NAN)):
            with self.subTest(bad=kind):
                rec = _record()
                rec["check_baseline_seconds"] = bad
                row = self.written(rec)[0]
                self.assertIsNone(row["check_baseline_seconds"])
                self.assertEqual({k: v for k, v in row.items() if k != "check_baseline_seconds"},
                                 {k: v for k, v in self.written(_record())[0].items()})

    def test_append_once_writes_a_valid_row_too(self):
        rec = _record(_attempt(seconds=INF, ae_usd=NAN))
        self.p.ledger.unlink(missing_ok=True)
        self.assertTrue(ledger.append_once(self.p, rec))
        row = _strict(self.p.ledger.read_text(encoding="utf-8"))[0]
        self.assertEqual(row["seconds"], 0)
        self.assertIsNone(row["ae_usd"])

    def test_quota_units_of_a_huge_token_count_does_not_raise(self):
        got = ledger.quota_units({}, "codex", "gpt-5", {"input_tokens": 10, "output_tokens": HUGE})
        self.assertEqual(got, ledger.quota_units({}, "codex", "gpt-5", {"input_tokens": 10, "output_tokens": 0}))

    def test_ordinary_numbers_are_written_as_before(self):
        row = self.written(_record(_attempt(seconds=2.25, ae_usd=3, cost_usd=0.125)))[0]
        self.assertEqual((row["seconds"], row["ae_usd"], row["cost_usd"]), (2.2, 3, 0.125))
        self.assertEqual(row["usage"]["output"], 5)


# a ledger row (as read back) with one bad value, and the row with that value "not known"
ROW_CASES = [
    ("seconds", lambda v: {"seconds": v}, {"seconds": 0}),
    ("ae_usd", lambda v: {"ae_usd": v}, {"ae_usd": None}),
    ("cost_usd", lambda v: {"cost_usd": v}, {"cost_usd": None}),
    ("quota_units", lambda v: {"quota_units": v}, {"quota_units": GONE}),
    ("usage", lambda v: {"usage": {"input": 10, "cache_write": 0, "cached": 0, "output": v}},
     {"usage": {"input": 10, "cache_write": 0, "cached": 0, "output": 0}}),
    ("usage4", lambda v: {"usage4": {"input_tokens": 10, "cache_write_tokens": 0, "cached_input_tokens": 0,
                                     "output_tokens": v}},
     {"usage4": {"input_tokens": 10, "cache_write_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}}),
]


class TestReaders(Base):
    GOOD = [("g1", {}), ("g2", {"ae_usd": 0.5, "ae_by_agent": {"codex": 0.5}, "seconds": 3.0})]

    def make(self, over):
        rows = [_row(rid, start_tier="t", **o) for rid, o in self.GOOD]
        bad = _row("bad", start_tier="t")
        for k, v in over.items():
            if v is GONE:
                bad.pop(k, None)
            else:
                bad[k] = v
        return rows + [bad]

    def results(self, fn):
        out = {}
        for name, make, neutral in ROW_CASES:
            for kind, bad in BAD.items():
                self.write_ledger(self.make(make(bad)))
                got = fn()
                _no_bad_words(self, got)
                self.write_ledger(self.make(neutral))
                out[(name, kind)] = (got, fn())
        return out

    def check(self, fn):
        for (name, kind), (got, control) in self.results(fn).items():
            with self.subTest(field=name, bad=kind):
                self.assertEqual(got, control)

    def test_stats(self):
        self.check(lambda: ledger.stats(self.p))

    def test_chain_cost(self):
        self.check(lambda: ledger.chain_cost(self.p, ["g1", "bad"]))

    def test_rows_quota(self):
        self.check(lambda: [r["quota_units"] for r in ledger.rows(self.p)])

    def test_report(self):
        def summary():
            s = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
            s.pop("generated", None)
            return s
        self.check(summary)

    def test_report_html_shows_no_infinity(self):
        self.write_ledger(self.make({"ae_usd": INF, "quota_units": NAN, "usage4": {"output_tokens": INF}}))
        data = report.collect(self.p, days=30, include_lead=False)
        text = report.render_html(report.summarize(self.p, data))
        self.assertIn("<html", text.lower())
        for word in ("Infinity", "NaN"):
            self.assertNotIn(word, text)

    def test_each_agent_of_a_two_agent_run(self):
        both = {"ae_by_agent": {"codex": 0.5, "claude": INF}, "quota_by_agent": {"codex": 4, "claude": NAN}}
        neutral = {"ae_by_agent": {"codex": 0.5, "claude": 0.0}, "quota_by_agent": {"codex": 4, "claude": 0}}

        def summary():
            s = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
            s.pop("generated", None)
            return s
        self.write_ledger(self.make(both))
        got = summary()
        _no_bad_words(self, got)
        self.write_ledger(self.make(neutral))
        self.assertEqual(got, summary())

    def test_per_agent_fields_that_are_not_objects_are_as_if_absent(self):
        """A damaged row with a list or a string where `ae_by_agent` / `quota_by_agent` should be an object: the row is
        read as one without them, and the report is made."""
        def summary():
            s = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
            s.pop("generated", None)
            return s
        self.write_ledger(self.make({}))
        control = summary()
        for bad in (["codex"], ["codex", "claude"], "codex", 3, [], ""):
            with self.subTest(bad=bad):
                self.write_ledger(self.make({"ae_by_agent": bad, "quota_by_agent": bad}))
                self.assertEqual(summary(), control)

    def test_a_selfrun_with_a_bad_amount(self):
        def selfrun(ae):
            return {"type": "selfrun", "run_id": "s", "ts": time.time(), "b": 3, "ae_usd": ae,
                    "by_request": True, "messages": 1, "lead_session": "own"}
        # an amount that is no number is unknown, not $0 (#1564): counted apart, and the mean is the known one's
        known = {**selfrun(0.5), "run_id": "known"}
        for kind, bad in BAD.items():
            with self.subTest(bad=kind):
                self.write_ledger(self.make({}) + [known, selfrun(bad)])
                got = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
                _no_bad_words(self, got["ab"])
                self.write_ledger(self.make({}) + [known, selfrun(None)])
                want = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
                self.assertEqual(got["ab"], want["ab"])
                self.assertEqual([(a["self_n"], a["self_unknown"], a["self_mean"]) for a in got["ab"]], [(1, 1, 0.5)])

    def test_ordinary_rows_are_unchanged(self):
        self.write_ledger(self.make({}))
        stats = ledger.stats(self.p)
        self.assertEqual(stats[0]["runs"], 3)
        self.assertEqual(stats[0]["ae_usd"], 3.5)
        self.assertEqual(stats[0]["avg_seconds"], round((1.0 + 3.0 + 1.0) / 3, 1))
        self.assertTrue(math.isfinite(ledger.chain_cost(self.p, ["g1"])["quota_units"]))
