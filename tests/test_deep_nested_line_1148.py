"""#1148: one very deeply nested JSON line in a CLI's output (json.loads raises RecursionError, which is not a
ValueError) no longer stops the line-by-line readers: the line is skipped like any invalid line and the other lines
are read as usual. On some Pythons json.loads parses such a line instead of raising: the tests hold either way
(the readings of the other lines are kept, nothing is raised). Fake data and a fake CLI only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import Env

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import quota, quotaprobe
from ccx.agents.claude import parse_claude
from ccx.config import Paths

# a line that starts like an event; the depth is far above the recursion limit (1000), and the line stays under
# the 32767-character limit of one environment variable on Windows (the fakes get their lines that way)
DEEP = '{"type": "rate_limit_event", "x": ' + "[" * 10000 + "]" * 10000 + "}"


def event(five="0.25", seven=0.5):
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": five, "resetsAt": 1900000000},
        "seven_day": {"utilization": seven, "resetsAt": 1900100000}}}})


FAKE = ("import os, sys\n"
        "sys.stdin.read()\n"
        "for ln in os.environ['FAKE_1148_LINES'].split('\\n'):\n"
        "    print(ln)\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1148-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)

    def saved(self):
        f = self.p.state / "quota.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


class TestParseClaude(unittest.TestCase):
    RESULT = json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1148",
                         "result": '{"status": "done"}', "usage": {"input_tokens": 3, "output_tokens": 4}})

    def test_deep_line_between_normal_lines_is_skipped(self):
        so = "\n".join([json.dumps({"type": "system", "session_id": "s-1148"}), DEEP, self.RESULT])
        out = parse_claude(so, "", 0)
        self.assertTrue(out.ok, out)
        self.assertEqual(out.session_id, "s-1148")
        self.assertEqual(out.result, {"status": "done"})

    def test_deep_single_line_is_not_an_event(self):
        # no other line: the whole-output fallback must not raise either
        out = parse_claude(DEEP, "", 0)
        self.assertFalse(out.ok)


class TestBackfill(Base):
    def test_deep_line_does_not_stop_the_log(self):
        d = self.p.runs / "r1"
        d.mkdir(parents=True)
        (d / "events.1.log").write_text("\n".join([DEEP, event()]) + "\n", encoding="utf-8", newline="")
        self.assertGreaterEqual(quota.backfill(self.p), 2)
        self.assertEqual({r["window"]: r["used"] for r in self.saved()}, {"five_hour": 0.25, "seven_day": 0.5})


class TestProbe(Base):
    def test_deep_line_does_not_stop_the_probe(self):
        fake = self.root / "fake_claude_1148.py"
        fake.write_text(FAKE, encoding="utf-8", newline="")
        env = {"CCX_CLAUDE_BIN": str(fake), "FAKE_1148_LINES": "\n".join([DEEP, event()])}
        with mock.patch.dict(os.environ, env):
            row = quotaprobe._probe_agent(self.p, "claude")
        self.assertEqual(row["readings"], 2, row)
        self.assertEqual({r["window"]: r["used"] for r in self.saved()}, {"five_hour": 0.25, "seven_day": 0.5})


class TestThroughDelegate(Env):
    """A whole `ccx run` with a fake claude that prints a deeply nested line next to a normal event."""

    def test_run_completes_and_good_reading_is_saved(self):
        lines = DEEP + "\n" + event()
        r = self.ccx("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low",
                     "--no-fallback", "x", env={"FAKE_RAW_LINES_CLAUDE": lines})
        self.assertEqual(json.loads(r.stdout)["status"], "done", r.stdout)
        f = self.hub / "ccx" / "quota.jsonl"
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({x["window"]: x["used"] for x in rows}, {"five_hour": 0.25, "seven_day": 0.5})


if __name__ == "__main__":
    unittest.main()
