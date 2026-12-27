"""#1109: the quota probe and the rate-limit readers called `.get` on JSON that is valid but not an object
(`[]`, `3`, `null`, a string) and raised AttributeError. A line or a `rate_limit_info` / `unifiedWindows` field of
the wrong shape now counts as "no information" and is skipped. Fake data and a fake CLI only."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ccx import quota, quotaprobe
from ccx.agents.claude import parse_claude
from ccx.config import Paths

NON_OBJECT = ["[]", "3", "null", '"x"', "true", "[1, 2]"]
BAD_INFO = ['"x"', "[1, 2]", "3", '["rejected"]']
GOOD_EVENT = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
    "status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.25, "resetsAt": 1900000000}}}})
FAKE = ("import os, sys\n"
        "sys.stdin.read()\n"
        "for ln in os.environ['FAKE_1109_LINES'].split('\\n'):\n"
        "    print(ln)\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1109-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)


class TestProbeEntry(Base):
    """The real `_probe_agent` entry, with a fake claude CLI that prints the given lines."""

    def probe(self, lines):
        fake = self.root / "fake_claude_1109.py"
        fake.write_text(FAKE, encoding="utf-8", newline="")
        env = {"CCX_CLAUDE_BIN": str(fake), "FAKE_1109_LINES": "\n".join(lines)}
        with mock.patch.dict(os.environ, env):
            return quotaprobe._probe_agent(self.p, "claude")

    def test_non_object_lines_are_skipped_and_good_reading_kept(self):
        for bad in NON_OBJECT:
            with self.subTest(line=bad):
                row = self.probe([bad, GOOD_EVENT, bad])
                self.assertEqual(row["readings"], 1, row)
                self.assertNotIn("AttributeError", json.dumps(row))

    def test_rate_limit_info_of_wrong_shape_gives_no_reading(self):
        for bad in BAD_INFO:
            with self.subTest(info=bad):
                row = self.probe(['{"type": "rate_limit_event", "rate_limit_info": %s}' % bad])
                self.assertEqual(row["readings"], 0, row)
                self.assertNotIn("AttributeError", json.dumps(row))

    def test_unified_windows_of_wrong_shape_gives_no_reading(self):
        for bad in ('"x"', "[1]", "3"):
            with self.subTest(windows=bad):
                row = self.probe(['{"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": %s}}' % bad])
                self.assertEqual(row["readings"], 0, row)


    def test_an_answer_in_another_form_is_named(self):
        with mock.patch.object(quotaprobe, "parse_claude", side_effect=AttributeError("made up")):
            row = self.probe([GOOD_EVENT])
        self.assertEqual((row["readings"], row["ae_usd"]), (1, None))
        self.assertIn("newer than this ccx knows", row["error"])


class TestSaveClaude(Base):
    def test_non_dict_events_are_skipped(self):
        events = [[], 3, None, "x", json.loads(GOOD_EVENT)]
        self.assertEqual(quota.save_claude(self.p, events), 1)


class TestBackfill(Base):
    """`ccx quota --backfill` reads past run logs; one with a wrongly shaped field must not stop it."""

    def run_log(self, name, info_json):
        d = self.p.runs / name
        d.mkdir(parents=True, exist_ok=True)
        line = '{"type": "rate_limit_event", "rate_limit_info": %s}' % info_json
        (d / "events.1.log").write_text(line + "\n", encoding="utf-8", newline="")

    def test_wrong_shape_is_skipped_and_good_log_still_read(self):
        self.run_log("a-bad", "UNUSED")
        for i, bad in enumerate(BAD_INFO + ['{"unifiedWindows": "x"}', '{"unifiedWindows": [1]}']):
            self.run_log(f"b-bad{i}", bad)
        self.run_log("z-good", json.dumps({"unifiedWindows": {"five_hour": {"utilization": 0.5, "resetsAt": 1}}}))
        (self.p.runs / "a-bad" / "events.1.log").unlink()
        self.assertEqual(quota.backfill(self.p), 1)


class TestStopEvidence(unittest.TestCase):
    REJECTED = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 5}})

    def test_non_object_line_mentioning_the_event_is_skipped(self):
        for bad in ('"rate_limit_event"', '["rate_limit_event"]'):
            with self.subTest(line=bad):
                ev = quota.stop_evidence("claude", bad + "\n" + self.REJECTED, "", None)
                self.assertEqual(ev["by"], "rate_limit_event")
                self.assertNotEqual(quota.stop_evidence("claude", bad, "", None)["by"], "rate_limit_event")

    def test_rate_limit_info_of_wrong_shape_is_skipped(self):
        for bad in BAD_INFO:
            with self.subTest(info=bad):
                line = '{"type": "rate_limit_event", "rate_limit_info": %s}' % bad
                ev = quota.stop_evidence("claude", line + "\n" + self.REJECTED, "", None)
                self.assertEqual(ev["by"], "rate_limit_event")
                self.assertNotEqual(quota.stop_evidence("claude", line, "", None)["by"], "rate_limit_event")


class TestParseClaudeInfo(unittest.TestCase):
    def test_rate_limit_info_of_wrong_shape_does_not_raise(self):
        for bad in BAD_INFO:
            with self.subTest(info=bad):
                line = '{"type": "rate_limit_event", "session_id": "S", "rate_limit_info": %s}' % bad
                out = parse_claude(line, "", 0)
                self.assertNotEqual(out.kind, "quota")

    def test_normal_rejected_event_still_a_quota_stop(self):
        line = '{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 7}}'
        out = parse_claude(line, "", 0)
        self.assertEqual(out.kind, "quota")
        self.assertEqual(out.retry_after, 7)


if __name__ == "__main__":
    unittest.main()
