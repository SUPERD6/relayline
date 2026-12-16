"""#1190: Codex's usage-limit text names the reset time ("try again at Dec 19th, 2026 12:30 AM"); it becomes
quota_stop.resets_at (epoch seconds, like Claude's resetsAt), and quota_stop.text keeps that sentence.
Fake CLIs only; the time zone is passed in, so nothing depends on the machine's own."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from test_adapters import AdapterEnv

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

    def test_a_far_away_unrelated_sentence_does_not_stretch_the_text(self):
        far = "x" * 3000 + " please try again at Dec 19th, 2026 12:30 AM " + "y" * 3000
        ev = quota.stop_evidence("codex", far, "", "429 Too Many Requests")
        joined = " ".join(("429 Too Many Requests", far[-4000:]))
        self.assertEqual(ev["text"], " ".join(joined[:160].split()))      # what the 160-character window gave before
        self.assertLessEqual(len(ev["text"]), 320)
        self.assertNotIn("try again", ev["text"])

    def test_the_sentence_is_kept_only_within_a_fixed_distance(self):
        near = "429 " + "z" * 400 + " try again at Dec 19th, 2026 12:30 AM"
        self.assertIn("12:30 AM", quota.stop_evidence("codex", "", "", near)["text"])
        past = "429 " + "z" * 700 + " try again at Dec 19th, 2026 12:30 AM"
        self.assertNotIn("12:30 AM", quota.stop_evidence("codex", "", "", past)["text"])

    def test_upper_case_wording_is_found_too(self):
        text = LONG.format(when="DEC 19TH, 2026 12:30 AM").upper()
        self.assertIn("12:30 AM", quota.stop_evidence("codex", "", "", text)["text"])


class TestMixedErrors(unittest.TestCase):
    def test_only_quota_errors_give_the_time_newest_first(self):
        events = "\n".join(json.dumps({"type": "error", "message": m}) for m in (
            LONG.format(when="Dec 19th, 2026 12:30 AM"),
            LONG.format(when="Dec 20th, 2026 1:00 AM"),
            "network error, try again at Dec 25th, 2026 3:00 AM"))
        out = parse_codex(events, "", 1, None)
        self.assertEqual(out.kind, "quota")
        self.assertEqual(out.retry_after, int(datetime(2026, 12, 20, 1, 0).astimezone().timestamp()))


class TestRunRecord(AdapterEnv):
    ARGS = ("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read",
            "--new", "--context", "off", "--no-ab", "--review", "off")
    WANT = int(datetime(2026, 12, 2, 8, 9).astimezone().timestamp())

    def test_quota_stop_in_the_run_result_has_resets_at(self):
        out = self.j(*self.ARGS, "--no-fallback", "x", env={"FAKE_STATUS": "quota_real"}, code=2)
        stop = out["quota_stop"]
        self.assertEqual(stop["resets_at"], self.WANT)
        self.assertIn("try again at Dec 2nd, 2026 8:09 AM", stop["text"])
        self.assertEqual(self.rec(out["run_id"])["attempts"][-1]["retry_after"], self.WANT)

    def test_ccx_show_and_the_overview_carry_the_reset_time(self):
        out = self.j(*self.ARGS, "--no-fallback", "x", env={"FAKE_STATUS": "quota_real"}, code=2)
        shown = json.loads(self.ccx("show", out["run_id"]).stdout)
        self.assertEqual(shown["quota_stop"]["resets_at"], self.WANT)
        from ccx import ui
        act = ui._act(self.rec(out["run_id"]), None, 0, None)
        self.assertEqual((act["what"], act["why"][1]["at"]), ("a_quota", self.WANT))

    def test_quota_fallback_hint_uses_the_time_in_the_error(self):
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "--context",
                     "off", "--no-ab", "--review", "off", "x", env={"FAKE_STATUS_CODEX": "quota_real"})
        fb = out["quota_fallback"]
        self.assertEqual((fb["from"], fb["resets_at"]), ("codex", self.WANT))
        self.assertIn("2026-12-02 08:09", fb["message"])


if __name__ == "__main__":
    unittest.main()


