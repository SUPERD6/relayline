"""#1172: the difficulty `b` of a ledger row that is not a finite number (`inf`, `NaN`, an integer no float can hold, a
string, a bool, a list) is read as "not known": the row is left out of the difficulty comparison, the rest of it is
counted as for a row with no `b`, and the report is made. A normal `b` gives what it gave before."""
import json
import time

from ccx import report
from test_bad_numbers_1151 import Base, HUGE, _row, _strict
from test_ledger_repair_nonfinite_1119 import INF, NAN

BAD = {"inf": INF, "-inf": -INF, "nan": NAN, "huge": HUGE, "-huge": -HUGE, "string": "3", "bool": True, "list": [3],
       # finite, but the token figure worked out from them (1000 * b) is not
       "1e308": 1e308, "int 1e308": 10 ** 308}


def _delegated(run_id, **over):
    return _row(run_id, caller="claude", **over)


def _selfrun(run_id, ae, **over):
    return {"type": "selfrun", "run_id": run_id, "ts": time.time(), "ae_usd": ae, **over}


class TestBadDifficulty(Base):
    def summary(self, rows):
        self.write_ledger(rows)
        s = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
        s.pop("generated", None)
        return s

    def rows(self, delegated=None, selfrun=None):
        """Good rows of both kinds, plus one delegated run and one self-run carrying the given `b` fields."""
        return [_delegated("g1", b=3), _selfrun("s1", 0.5, b=3),
                _delegated("x", **(delegated or {})), _selfrun("y", 0.25, **(selfrun or {}))]

    def test_a_delegated_row_is_read_as_one_without_b(self):
        control = self.summary(self.rows())
        self.assertIsNotNone(next(r for r in control["runs"] if r["run_id"] == "x")["saving"])
        for kind, bad in BAD.items():
            with self.subTest(b=kind):
                got = self.summary(self.rows(delegated={"b": bad}))
                json.dumps(got, allow_nan=False)
                self.assertEqual(got, control)

    def test_a_row_with_a_guessed_b_is_read_as_one_without_b(self):       # routing.guess_difficulty: no measure
        self.assertEqual(self.summary(self.rows(delegated={"b": 3, "b_from": "keywords"})), self.summary(self.rows()))
        self.assertNotEqual(self.summary(self.rows(delegated={"b": 3})), self.summary(self.rows()))

    def test_a_selfrun_row_is_read_as_one_without_b(self):
        control = self.summary(self.rows())
        for kind, bad in BAD.items():
            with self.subTest(b=kind):
                got = self.summary(self.rows(selfrun={"b": bad}))
                json.dumps(got, allow_nan=False)
                self.assertEqual(got, control)

    def test_the_written_report_has_no_infinity_or_nan(self):
        for kind, bad in BAD.items():
            with self.subTest(b=kind):
                self.write_ledger(self.rows(delegated={"b": bad}, selfrun={"b": bad}))
                got = report.write(self.p, days=30, include_lead=False)
                with open(got["summary"], encoding="utf-8") as f:
                    _strict(json.dumps(json.load(f)))       # one line, as `_strict` reads line by line
                with open(got["report"], encoding="utf-8") as f:
                    html = f.read()
                for word in ("Infinity", "NaN"):
                    self.assertNotIn(word, html)

    def test_a_normal_b_is_counted_as_before(self):
        rows = [_delegated("d1", b=3), _delegated("d2", b=3.4), _delegated("d3", b=2.5), _delegated("d4", b=0),
                _delegated("d5"), _delegated("d6", b=4), _selfrun("s1", 0.5, b=3), _selfrun("s2", 0.25, b=2)]
        s = self.summary(rows)
        runs = {r["run_id"]: r for r in s["runs"]}
        self.assertEqual([runs[f"d{i}"]["b"] for i in range(1, 7)], [3, 3.4, 2.5, 0, None, 4])
        self.assertEqual(s["ab"], [
            {"b": 2, "self_n": 1, "delegated_n": 1, "self_mean": 0.25, "delegated_mean": 1.5},      # round(2.5) == 2
            {"b": 3, "self_n": 1, "delegated_n": 2, "self_mean": 0.5, "delegated_mean": 1.5}])
        self.assertEqual(runs["d5"]["saving"], runs["d6"]["saving"])        # no `b`: the overhead of b = 4
        self.assertGreater(runs["d4"]["saving"], runs["d1"]["saving"])      # a harder task costs more to brief
        self.assertGreater(runs["d1"]["saving"], runs["d6"]["saving"])
