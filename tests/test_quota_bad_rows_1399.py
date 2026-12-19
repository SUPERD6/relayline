"""#1399: a quota record that is valid JSON but the wrong shape is skipped and counted; the good records around it
are still used, and "could not read the file" is told apart from "no readings yet". Fake data only.

What `pressure` adds (additive, every key it had stays): `sources` -> agent -> {"state": "ok" | "partial" | "empty" |
"unreadable", "bad_lines": int}. "partial": there are readings, and some file or folder could not be read."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import quota
from ccx.config import Paths

REPO = Path(__file__).resolve().parent.parent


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

    def test_pace_itself_skips_a_bad_row(self):
        """The web panel gives pace() rows that claude_readings never saw."""
        rows = [json.loads(good(self.now - 60, 0.4, self.reset)), json.loads(self.BAD["a string reset time"])]
        self.assertAlmostEqual(quota.pace(rows, now=self.now)["five_hour"]["used"], 0.4)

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

    def sessions(self):
        """Two session files with a good reading each, the newer one locked; the home `pressure` reads."""
        home = self.root / "codex"
        day = home / "sessions" / "2026" / "12" / "19"
        day.mkdir(parents=True)
        for name, ago, used in (("free", 1800, 20), ("locked", 60, 40)):
            (day / f"rollout-{name}.jsonl").write_text(tc(self.now - ago, {"primary": {
                "used_percent": used, "window_minutes": 10080, "resets_at": self.reset}}) + "\n", encoding="utf-8")
        return home

    def locked(self, *names):
        real = quota._tail_readings

        def read(f, *a, **k):
            if any(n in Path(f).name for n in names):
                raise PermissionError(13, "in use", str(f))
            return real(f, *a, **k)
        return mock.patch.object(quota, "_tail_readings", read)

    def pressure(self, home):
        with mock.patch.dict("os.environ", {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)}):
            return quota.pressure(self.p, write_cache=False)

    def test_one_locked_session_file_does_not_lose_the_others(self):
        home = self.sessions()
        with self.locked("locked"):
            rows = quota.codex_readings(p=None, home=home, now=self.now)
            self.assertEqual([round(r["used"], 2) for r in rows], [0.2])
            out = self.pressure(home)
        self.assertIn("codex", out["quota"])
        self.assertEqual(out["sources"]["codex"], {"state": "partial", "bad_lines": 0})

    def test_every_session_file_locked_is_unreadable(self):
        home = self.sessions()
        with self.locked("free", "locked"):
            out = self.pressure(home)
        self.assertNotIn("codex", out["quota"])
        self.assertEqual(out["sources"]["codex"]["state"], "unreadable")

    def test_a_locked_file_is_read_again_once_it_is_free(self):
        home = self.sessions()
        with mock.patch.dict("os.environ", {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)}):
            with self.locked("locked"):
                self.assertEqual(quota.pressure(self.p)["sources"]["codex"]["state"], "partial")
            self.assertEqual(quota.pressure(self.p)["sources"]["codex"]["state"], "ok")     # not kept in the cache
            self.assertEqual(len(quota.codex_readings(p=self.p, home=home, now=self.now)), 2)

    def test_bad_lines_are_counted_the_same_with_and_without_the_cache(self):
        home = self.sessions()
        f = next(home.rglob("rollout-free.jsonl"))
        f.write_text(f.read_text(encoding="utf-8") + tc(self.now - 900, ["primary"]) + "\n", encoding="utf-8")
        with mock.patch.dict("os.environ", {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)}):
            first = quota.pressure(self.p)
            self.assertTrue((self.p.state / "codex-quota-cache.json").exists())
            second = quota.pressure(self.p)
        self.assertEqual(first["sources"]["codex"], {"state": "ok", "bad_lines": 1})
        self.assertEqual(second["sources"], first["sources"])
        self.assertEqual(second["pace"].keys(), first["pace"].keys())


class TestShown(Base):
    def test_ccx_quota_and_the_doctor_line_say_it_could_not_be_read(self):
        (self.p.state / "quota.jsonl").mkdir()
        env = dict(os.environ, CCX_HUB=str(self.p.hub), PYTHONUTF8="1")
        r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "quota"], capture_output=True, text=True,
                           encoding="utf-8", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["sources"]["claude"]["state"], "unreadable")
        with mock.patch("ccx.runners.find_bin", lambda *a, **k: "x"):
            self.assertIn("could not be read", quota.summary(self.p))


if __name__ == "__main__":
    unittest.main()
