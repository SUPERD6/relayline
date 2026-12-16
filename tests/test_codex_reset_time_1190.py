"""#1190: Codex's usage-limit text names the reset time ("try again at Dec 19th, 2026 12:30 AM"); it becomes
quota_stop.resets_at (epoch seconds, like Claude's resetsAt), and quota_stop.text keeps that sentence.
Fake CLIs only; the time zone is passed in, so nothing depends on the machine's own."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from test_ccx import Env

from ccx import quota
from ccx.agents.codex import parse_codex
from ccx.quota_signals import parse_reset_time

UTC = timezone.utc
EST = timezone(timedelta(hours=-5))
LONG = ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
        "https://chatgpt.com/codex/settings/usage to purchase more credits or try again at {when}.")


def epoch(tz, *args):
    return int(datetime(*args, tzinfo=tz).timestamp())


class TestParseResetTime(unittest.TestCase):
    def test_issue_sentence_with_ordinal_day(self):
        text = LONG.format(when="Dec 19th, 2026 12:30 AM")
        self.assertEqual(parse_reset_time(text, UTC), epoch(UTC, 2026, 12, 19, 0, 30))
        self.assertEqual(parse_reset_time(text, EST), epoch(EST, 2026, 12, 19, 0, 30))

    def test_every_ordinal_suffix_and_none(self):
        for day, suffix in ((1, "st"), (2, "nd"), (3, "rd"), (4, "th"), (22, "nd"), (23, "rd"), (11, "th"), (7, "")):
            with self.subTest(day=day):
                self.assertEqual(parse_reset_time(f"try again at Mar {day}{suffix}, 2027 9:05 PM", UTC),
                                 epoch(UTC, 2027, 3, day, 21, 5))

    def test_month_abbreviation_and_full_name(self):
        want = epoch(UTC, 2026, 9, 5, 13, 0)
        for month in ("Sep", "Sept", "September", "sept.", "SEPTEMBER"):
            with self.subTest(month=month):
                self.assertEqual(parse_reset_time(f"try again at {month} 5th, 2026 1:00 PM", UTC), want)
        self.assertEqual(parse_reset_time("try again at May 1st, 2026 11:59 PM", UTC), epoch(UTC, 2026, 5, 1, 23, 59))

    def test_noon_and_midnight(self):
        self.assertEqual(parse_reset_time("try again at Jan 2nd, 2027 12:00 PM", UTC), epoch(UTC, 2027, 1, 2, 12, 0))
        self.assertEqual(parse_reset_time("try again at Jan 2nd, 2027 12:00 AM", UTC), epoch(UTC, 2027, 1, 2, 0, 0))

    def test_default_zone_is_this_machines(self):
        self.assertEqual(parse_reset_time("try again at Dec 19th, 2026 12:30 AM"),
                         int(datetime(2026, 12, 19, 0, 30).astimezone().timestamp()))

    def test_no_time_is_not_guessed(self):
        self.assertIsNone(parse_reset_time("You’ve hit your usage limit. Try again at Dec 19th, 2026.", UTC))
        self.assertIsNone(parse_reset_time("try again at Dec 19th, 2026", UTC))

    def test_unknown_formats_stay_empty(self):
        for text in ("", "usage limit reached, try again at 18:00", "try again at 6:00 PM",
                     "try again in 3 hours", "try again at 2026-12-19 00:30",
                     "try again at Foo 19th, 2026 12:30 AM", "try again at Dec 32nd, 2026 12:30 AM",
                     "try again at Feb 30th, 2026 12:30 AM", "try again at Dec 19th, 2026 13:30 PM",
                     "try again at Dec 19th, 2026 0:30 AM", "try again at Dec 19th, 2026 12:75 AM",
                     "the docs say Dec 19th, 2026 12:30 AM"):
            with self.subTest(text=text):
                self.assertIsNone(parse_reset_time(text, UTC))


class TestCodexAdapter(unittest.TestCase):
    def events(self, text):
        return "\n".join(json.dumps(e) for e in ({"type": "error", "message": text},
                                                  {"type": "turn.failed", "error": {"message": text}}))

    def test_quota_error_fills_retry_after(self):
        out = parse_codex(self.events(LONG.format(when="Dec 19th, 2026 12:30 AM")), "", 1, None)
        self.assertEqual(out.kind, "quota")
        self.assertEqual(out.retry_after, int(datetime(2026, 12, 19, 0, 30).astimezone().timestamp()))

    def test_quota_error_without_time_or_in_other_format_stays_none(self):
        for when in ("Dec 19th, 2026", "18:00", "soon"):
            with self.subTest(when=when):
                out = parse_codex(self.events(LONG.format(when=when)), "", 1, None)
                self.assertEqual(out.kind, "quota")
                self.assertIsNone(out.retry_after)

    def test_other_errors_do_not_read_a_time(self):
        out = parse_codex(self.events("network error, try again at Dec 19th, 2026 12:30 AM"), "", 1, None)
        self.assertNotEqual(out.kind, "quota")
        self.assertIsNone(out.retry_after)


class TestStopText(unittest.TestCase):
    def test_text_keeps_the_reset_sentence(self):
        text = LONG.format(when="Dec 19th, 2026 12:30 AM")
        ev = quota.stop_evidence("codex", json.dumps({"type": "error", "message": text}), "", None)
        self.assertEqual(ev["by"], "hint")
        self.assertIn("try again at Dec 19th, 2026 12:30 AM", ev["text"])

    def test_short_text_unchanged(self):
        ev = quota.stop_evidence("codex", "", "", "usage limit reached")
        self.assertEqual(ev["text"], "usage limit reached")


class TestRunRecord(Env):
    def test_quota_stop_in_the_run_result_has_resets_at(self):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                     "--no-fallback", "x", env={"FAKE_STATUS": "quota_real"})
        stop = json.loads(r.stdout)["quota_stop"]
        self.assertEqual(stop["resets_at"], int(datetime(2026, 12, 2, 8, 9).astimezone().timestamp()))
        self.assertIn("try again at Dec 2nd, 2026 8:09 AM", stop["text"])


if __name__ == "__main__":
    unittest.main()
