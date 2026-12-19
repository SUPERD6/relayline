"""#1399: a quota record that is valid JSON but the wrong shape is skipped and counted; the good records around it
are still used, and "could not read the file" is told apart from "no readings yet". Fake data only.

What `pressure` adds (additive, every key it had stays): `sources` -> agent -> {"state": "ok" | "empty" |
"unreadable", "bad_lines": int}."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import quota
from ccx.config import Paths


def good(ts, used, reset):
    return json.dumps({"ts": ts, "agent": "claude", "window": "five_hour", "used": used, "resets_at": reset,
                       "window_minutes": 300})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1399-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.now = time.time()
        self.reset = self.now + 3 * 3600

    def write(self, lines):
        (self.p.state / "quota.jsonl").write_text("".join(x + "\n" for x in lines), encoding="utf-8")


class TestClaudeRecords(Base):
    BAD = {
        "a JSON array": "[]",
        "a string time": json.dumps({"ts": "yesterday", "agent": "claude", "window": "five_hour", "used": 0.3,
                                     "resets_at": 1900000000.0}),
        "a string reset time": json.dumps({"ts": time.time() - 600, "agent": "claude", "window": "five_hour",
                                           "used": 0.3, "resets_at": "soon"}),
    }

    def test_good_bad_good_keeps_both_good_records(self):
        for what, bad in self.BAD.items():
            with self.subTest(bad=what):
                self.write([good(self.now - 1800, 0.2, self.reset), bad, good(self.now - 60, 0.4, self.reset)])
                rows = quota.claude_readings(self.p)                       # must not raise
                self.assertEqual(sorted(r["used"] for r in rows), [0.2, 0.4])
                pc = quota.pace(rows, now=self.now)                        # must not raise
                self.assertAlmostEqual(pc["five_hour"]["used"], 0.4)

    def test_pressure_counts_the_bad_lines_and_still_reads_the_window(self):
        self.write([good(self.now - 1800, 0.2, self.reset), *self.BAD.values(), good(self.now - 60, 0.4, self.reset)])
        out = quota.pressure(self.p, write_cache=False)
        self.assertIn("five_hour", out["pace"]["claude"])
        self.assertEqual(out["sources"]["claude"], {"state": "ok", "bad_lines": 3})

    def test_no_file_is_empty_and_an_unreadable_file_is_not(self):
        out = quota.pressure(self.p, write_cache=False)
        self.assertEqual(out["sources"]["claude"], {"state": "empty", "bad_lines": 0})
        (self.p.state / "quota.jsonl").mkdir()          # reading it raises OSError on every platform
        out = quota.pressure(self.p, write_cache=False)
        self.assertEqual(out["sources"]["claude"]["state"], "unreadable")
        self.assertNotIn("claude", out["quota"])


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def tc(t, rate_limits):
    return json.dumps({"timestamp": iso(t), "type": "event_msg", "payload": {"type": "token_count",
                                                                             "rate_limits": rate_limits}})


class TestCodexLines(Base):
    def test_good_bad_good_in_a_session_file_keeps_both_good_readings(self):
        home = self.root / "codex"
        day = home / "sessions" / "2026" / "12" / "19"
        day.mkdir(parents=True)
        win = lambda used: {"primary": {"used_percent": used, "window_minutes": 10080, "resets_at": self.reset}}
        bads = {
            "payload is a list": json.dumps({"timestamp": iso(self.now - 900), "type": "event_msg",
                                             "payload": ["rate_limits"]}),
            "rate_limits is a list": tc(self.now - 900, ["primary"]),
            "a window is a string": tc(self.now - 900, {"primary": "full"}),
            "used_percent is a string": tc(self.now - 900, {"primary": {"used_percent": "50%"}}),
        }
        for what, bad in bads.items():
            with self.subTest(bad=what):
                f = day / "rollout-1399.jsonl"
                f.write_text("\n".join([tc(self.now - 1800, win(20)), bad, tc(self.now - 60, win(40))]) + "\n",
                             encoding="utf-8")
                rows = quota.codex_readings(p=None, home=home, now=self.now)     # must not raise
                self.assertEqual(sorted(round(r["used"], 2) for r in rows), [0.2, 0.4])


if __name__ == "__main__":
    unittest.main()
