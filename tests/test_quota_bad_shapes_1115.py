"""#1115: a window whose `utilization` is not a finite number is "no reading" (skipped, the other windows are still
kept), in the probe and in the backfill; one line of invalid JSON in a run's output no longer drops the readings of
the other lines. Fake data and a fake CLI only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import Env

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import quota, quotaprobe
from ccx.config import Paths

# JSON text of values that are not a usable utilization
BAD_UTIL = ['"abc"', "[0.5]", '{"a": 1}', "true", "false", "null", "Infinity", "-Infinity", "NaN",
            "1" + "0" * 400]       # an integer too big for a float: float() raises OverflowError


def event(five, seven=0.5):
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": "@@", "resetsAt": 1900000000},
        "seven_day": {"utilization": seven, "resetsAt": 1900100000}}}}).replace('"@@"', five)


FAKE = ("import os, sys\n"
        "sys.stdin.read()\n"
        "for ln in os.environ['FAKE_1115_LINES'].split('\\n'):\n"
        "    print(ln)\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1115-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)

    def saved(self):
        f = self.p.state / "quota.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


class TestProbe(Base):
    def probe(self, lines):
        fake = self.root / "fake_claude_1115.py"
        fake.write_text(FAKE, encoding="utf-8", newline="")
        env = {"CCX_CLAUDE_BIN": str(fake), "FAKE_1115_LINES": "\n".join(lines)}
        with mock.patch.dict(os.environ, env):
            return quotaprobe._probe_agent(self.p, "claude")

    def test_bad_utilization_window_is_skipped_others_kept(self):
        for bad in BAD_UTIL:
            with self.subTest(utilization=bad):
                before = len(self.saved())
                row = self.probe([event(bad)])
                self.assertEqual(row["readings"], 1, row)
                new = self.saved()[before:]
                self.assertEqual([(r["window"], r["used"]) for r in new], [("seven_day", 0.5)])

    def test_normal_output_unchanged(self):
        row = self.probe([event("0.25")])
        self.assertEqual(row["readings"], 2, row)
        self.assertEqual({r["window"]: r["used"] for r in self.saved()}, {"five_hour": 0.25, "seven_day": 0.5})

    def test_invalid_json_line_does_not_stop_the_probe(self):
        row = self.probe(["{not json", event("0.25"), "also bad"])
        self.assertEqual(row["readings"], 2, row)


class TestSaveClaude(Base):
    def test_bad_utilization_is_skipped(self):
        for bad in BAD_UTIL:
            with self.subTest(utilization=bad):
                self.assertEqual(quota.save_claude(self.p, [json.loads(event(bad))]), 1)


class TestBackfill(Base):
    def run_log(self, name, text):
        d = self.p.runs / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "events.1.log").write_text(text, encoding="utf-8", newline="")

    def test_bad_utilization_is_skipped_others_kept(self):
        for i, bad in enumerate(BAD_UTIL):
            self.run_log(f"r{i:02d}", event(bad) + "\n")
        self.assertEqual(quota.backfill(self.p), len(BAD_UTIL))     # one good window per log
        self.assertEqual({r["window"] for r in self.saved()}, {"seven_day"})

    def test_normal_log_unchanged(self):
        self.run_log("ok", event("0.25") + "\n")
        self.assertEqual(quota.backfill(self.p), 2)


class TestInvalidJsonLine(Base):
    """The attempt's output is parsed by `quota.rate_limit_events` before `save_claude` (called from delegate)."""

    def test_bad_line_skipped_good_lines_saved(self):
        so = "\n".join(['{"rate_limit_event": broken', event("0.25"), "[1]", '"rate_limit_event"', event("0.75", 0.1)])
        n = quota.save_claude(self.p, quota.rate_limit_events(so))
        self.assertEqual(n, 4)
        self.assertEqual([r["used"] for r in self.saved()], [0.25, 0.5, 0.75, 0.1])

    def test_no_events(self):
        self.assertEqual(quota.rate_limit_events("hello\n{}\n"), [])

    def test_very_deeply_nested_line_does_not_stop_the_others(self):
        # json.loads raises RecursionError on this on some Pythons and parses it on others: either is fine,
        # but the other lines' readings are kept and nothing is raised. This tests `rate_limit_events` alone,
        # not the adapter's own parsing of the output (#1148)
        deep = '{"type": "rate_limit_event", "x": ' + "[" * 100000 + "]" * 100000 + "}"
        so = "\n".join([deep, event("0.25")])
        n = quota.save_claude(self.p, quota.rate_limit_events(so))
        self.assertEqual(n, 2)
        self.assertEqual([r["used"] for r in self.saved()][-2:], [0.25, 0.5])


class TestThroughDelegate(Env):
    """A whole `ccx run` with a fake claude whose output has an invalid line mentioning the event (#1115)."""

    def test_run_completes_and_good_reading_is_saved(self):
        lines = '{"type": "rate_limit_event", broken\n' + event("0.25")
        r = self.ccx("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low",
                     "--no-fallback", "x", env={"FAKE_RAW_LINES_CLAUDE": lines})
        self.assertEqual(json.loads(r.stdout)["status"], "done", r.stdout)
        f = self.hub / "ccx" / "quota.jsonl"
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({x["window"]: x["used"] for x in rows}, {"five_hour": 0.25, "seven_day": 0.5})


if __name__ == "__main__":
    unittest.main()
