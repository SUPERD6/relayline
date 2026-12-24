"""#1151: a record or ledger line with an `inf`, `NaN` or too-large-integer number is read as unreadable where #1119 and
#1145 had left it to raise or to be written out: the report leaves a row with such a `ts` out, `spent_today` leaves
out the row (`ts`) or the amount, `repair` skips a run whose `seconds` or `ae_usd` is such a number, and the token
sums count `inf` / `NaN` as 0. The other records give what they give with no bad one."""
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest import mock

from ccx import ledger, ledger_repair, report
from ccx.config import Paths
from test_ccx import Env
from test_ledger_repair_nonfinite_1119 import INF, NAN, _attempt, _dump, _record

HUGE = 10 ** 400        # an integer no float can hold: `float(HUGE)` and `math.isfinite(HUGE)` raise OverflowError


def _strict(text):
    """json.loads that refuses Infinity / -Infinity / NaN, which are not valid JSON."""
    def refuse(name):
        raise AssertionError(f"{name} written out")
    return [json.loads(line, parse_constant=refuse) for line in text.splitlines() if line.strip()]


def _row(run_id, **over):
    row = {"run_id": run_id, "to": "codex", "ts": time.time(), "rungs": ["codex:gpt-5"], "sessions": [],
           "ae_usd": 1.5, "ae_by_agent": {"codex": 1.5}, "cost_usd": None, "seconds": 1.0, "status": "done",
           "ok": True, "attempts": 1,
           "usage": {"input": 10, "cache_write": 0, "cached": 0, "output": 5},
           "usage4": {"input_tokens": 10, "cache_write_tokens": 0, "cached_input_tokens": 0, "output_tokens": 5}}
    row.update(over)
    return row


class Base(Env):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"CCX_CONFIG": str(Path(self.tmp.name) / "user-config.toml")})
        patch.start()
        self.addCleanup(patch.stop)
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)

    def write_ledger(self, rows):
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")


class TestReport(Base):
    def summary(self):
        s = report.summarize(self.p, report.collect(self.p, days=30, include_lead=False))
        s.pop("generated", None)
        return s

    def test_rows_with_an_undatable_ts_are_left_out(self):
        good = [_row("g1"), _row("g2", ae_usd=0.5, ae_by_agent={"codex": 0.5})]
        self.write_ledger(good)
        control = self.summary()
        self.assertEqual(control["totals"]["runs"], 2)
        for ts in (INF, 1e300, HUGE, "yesterday"):
            with self.subTest(ts=str(ts)[:12]):
                self.write_ledger(good + [_row("bad", ts=ts)])
                self.assertEqual(self.summary(), {**control, "ledger_rows_left_out": 1})      # and said to be (#1895)

    def test_nan_and_missing_ts_are_still_left_out(self):
        good = [_row("g1")]
        self.write_ledger(good)
        control = self.summary()
        self.write_ledger(good + [_row("n", ts=NAN), _row("m", ts=None), _row("z", ts=-INF)])
        self.assertEqual(self.summary(), {**control, "ledger_rows_left_out": 3})


class TestSpentToday(Base):
    def test_bad_ts_or_amount_is_not_counted(self):
        good = [_row("g1", ae_by_agent={"codex": 1.5}), _row("g2", ae_by_agent={"codex": 0.25}),
                _row("old", ts=1.0, ae_by_agent={"codex": 9.0})]
        self.write_ledger(good)
        control = ledger.spent_today(self.p, "codex")
        self.assertEqual(control, 1.75)
        bad = [_row("b-ts-inf", ts=INF, ae_by_agent={"codex": 7.0}),
               _row("b-ts-huge", ts=HUGE, ae_by_agent={"codex": 7.0}),
               _row("b-ae-inf", ae_by_agent={"codex": INF}),
               _row("b-ae-nan", ae_by_agent={"codex": NAN}),
               _row("b-ae-huge", ae_by_agent={"codex": HUGE})]
        for row in bad:
            with self.subTest(bad=row["run_id"]):
                self.write_ledger(good + [row])
                self.assertEqual(ledger.spent_today(self.p, "codex"), control)
        self.write_ledger(good + bad)
        self.assertEqual(ledger.spent_today(self.p, "codex"), control)

    def test_the_cap_still_trips_on_the_good_rows(self):
        """A bad amount neither switches the daily cap off (NaN: `NaN >= cap` is False) nor keeps it on."""
        self.write_ledger([_row("g", ae_by_agent={"codex": 3.0}), _row("b", ae_by_agent={"codex": NAN})])
        self.assertTrue(ledger.spent_today(self.p, "codex") >= 2.0)
        self.write_ledger([_row("g", ae_by_agent={"codex": 1.0}), _row("b", ae_by_agent={"codex": INF})])
        self.assertFalse(ledger.spent_today(self.p, "codex") >= 2.0)


class TestTokenSums(Base):
    TS = 1_800_000_000.0          # one fixed time: two records made apart must not differ in `ts` (CI clocks are fine)

    def record(self, out):
        return {"run_id": "x", "to": "codex", "ts": self.TS,
                "attempts": [{"agent": "codex", "rung": "codex:gpt-5", "seconds": 1.0,
                              "usage": {"input_tokens": 10, "output_tokens": out}}]}

    def test_inf_and_nan_count_as_zero(self):
        for bad in (NAN, INF, -INF):
            with self.subTest(bad=bad):
                a, zero = self.record(bad), self.record(0)
                self.assertEqual(ledger._token_total(a["attempts"][0]["usage"]),
                                 ledger._token_total(zero["attempts"][0]["usage"]))
                self.assertEqual(ledger.sum_usage(a["attempts"]), ledger.sum_usage(zero["attempts"]))
                self.assertEqual(ledger._slim(a, {}), ledger._slim(zero, {}))

    def test_append_writes_a_valid_row(self):
        for bad in (NAN, INF):
            with self.subTest(bad=bad):
                self.p.ledger.unlink(missing_ok=True)
                ledger.append(self.p, self.record(bad))
                rows = _strict(self.p.ledger.read_text(encoding="utf-8"))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["usage"]["output"], 0)

    def test_a_ledger_line_with_nan_usage_is_still_read(self):
        """`rows` took the quota of every run row from its usage: one NaN raised, and no row could be read."""
        self.write_ledger([_row("g"), _row("b", usage={"input": NAN}, usage4={"input_tokens": NAN})])
        got = ledger.rows(self.p)
        self.assertEqual([r["run_id"] for r in got], ["g", "b"])
        self.assertEqual(got[1]["quota_units"], 0)


class TestRepair(Base):
    def setUp(self):
        super().setUp()
        for ts in (1, 3):             # same session; the bad run sits between them, r3 reports a running total
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            (folder / "run.json").write_bytes(_dump(_record(folder.name, ts)))
        self.write_ledger([{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                           {"run_id": "r3", "to": "codex", "usage": {"input": 400}}])

    def add_bad(self, rec):
        folder = self.p.runs / "bad"
        folder.mkdir(parents=True)
        f = folder / "run.json"
        f.write_bytes(_dump(rec))
        with self.p.ledger.open("a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"run_id": "bad", "to": "codex", "usage": {"input": 200}}) + "\n")
        return f

    def check(self, rec):
        """Preview and --apply give what they give with no bad run at all; the bad run's file and row are untouched,
        and nothing written to the ledger holds an Infinity or a NaN."""
        good = ledger_repair.repair(self.p, apply=False)
        self.assertEqual([r["run_id"] for r in good["runs"]], ["r3"])
        control = Path(tempfile.mkdtemp(prefix="ccx-1151-"))
        self.addCleanup(shutil.rmtree, control, True)
        control_hub = control / "hub"
        shutil.copytree(self.hub, control_hub)
        control_p = Paths(control_hub)
        ledger_repair.repair(control_p, apply=True)
        control_lines = control_p.ledger.read_text(encoding="utf-8").splitlines()
        f = self.add_bad(rec)
        bad_bytes = f.read_bytes()
        bad_row = self.p.ledger.read_text(encoding="utf-8").splitlines()[-1]
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual(out["ae_before"], good["ae_before"])
                self.assertEqual(out["ae_after"], good["ae_after"])
                self.assertEqual(out.get("skipped_runs"), 1)
                self.assertEqual(f.read_bytes(), bad_bytes)
        text = self.p.ledger.read_text(encoding="utf-8")
        _strict(text)
        lines = text.splitlines()
        self.assertEqual(lines[-1], bad_row)
        self.assertEqual(lines[:-1], control_lines)

    def test_seconds_infinite(self):
        self.check(_record("bad", 2, [_attempt(2, seconds=INF)]))

    def test_seconds_nan(self):
        self.check(_record("bad", 2, [_attempt(2, seconds=NAN)]))

    def test_ae_usd_integer_too_large_beside_a_float(self):
        """`before` added the huge integer to the next attempt's float outside every try: the command exited."""
        self.check(_record("bad", 2, [_attempt(2, ae_usd=0.5), _attempt(2, ae_usd=HUGE, session_id="o")]))

    def test_ae_usd_integer_too_large_alone(self):
        self.check(_record("bad", 2, [_attempt(2, ae_usd=HUGE)]))

    def test_ts_integer_too_large(self):
        self.check(_record("bad", HUGE, [_attempt(2)]))

    def test_token_integer_too_large(self):
        """#1158: a count no float can hold was only looked for among the floats: the run set the session's running
        total, out of reach of the next run, and was skipped only when its row could not be made."""
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": HUGE})]))

    def test_codex_total_integer_too_large(self):
        self.check(_record("bad", 2, [_attempt(2, codex_total={"input": HUGE, "cached": 0, "output": 0})]))

    def test_ordinary_numbers_are_not_skipped(self):
        self.add_bad(_record("bad", 2, [_attempt(2, seconds=2.5, ae_usd=3, model="gpt-6-luna")]))
        out = ledger_repair.repair(self.p, apply=False)
        self.assertNotIn("skipped_runs", out)
