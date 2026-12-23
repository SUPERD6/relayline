"""Every vendor's own "out of allowance" sentence is a quota stop (so ccx can hand the job to another vendor), a limit
that is not the account's is not, and the reset time is read when the sentence gives one.

Where the wordings come from: Codex's are the string literals of openai/codex codex-rs/protocol/src/error.rs (read
2026-12-22); Gemini's is in google-gemini/gemini-cli googleQuotaErrors.test.ts (same day); Claude Code's "5-hour limit"
is tests/data/real_signals; DeepSeek's is its API page's "402 - Insufficient Balance", how dsh prints it is Unknown; the
others are those listed by Enderfga/claw-orchestrator src/usage-limit.ts @ c4e04dd (MIT). Fake CLIs and plain strings
only."""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_adapters import AdapterEnv

from ccx import needsyou, quota, ui
from ccx.agents.antigravity import parse_antigravity
from ccx.quota_signals import parse_reset_time
from ccx.cliparts import Invocation, classify
from ccx.runners import execute

UTC = timezone.utc
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC).timestamp()

OUT_OF_QUOTA = [
    "You've hit your limit · resets 3pm (America/New_York)",
    "You've hit your 5-hour limit · resets 1am (America/New_York)",
    "You've hit your weekly limit · resets Dec 26 at 5pm (America/New_York)",
    "You've hit your Opus limit · resets 3pm",
    "You've hit your monthly limit",
    "You've hit your spend limit",
    "Your credit balance is too low to access the Anthropic API.",
    "You’ve hit your usage limit. Upgrade to Plus to continue using Codex (https://chatgpt.com/explore/plus), or try "
    "again at 3:05 PM.",
    "Quota exceeded. Check your plan and billing details.",
    "Your workspace is out of credits. Add credits to continue.",
    "You hit your spend cap set in your workspace. Increase your spend cap to continue.",
    "You hit your spend cap set by the owner of your workspace. Ask an owner to increase your spend cap to continue.",
    "You have exhausted your quota on this model.",
    "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 111h1m51s.",
    "Your organization's prepaid balance is insufficient. Please add funds.",
    "You have exhausted your capacity on this model. Your quota will reset after 2h3m4s.",
    "API error 402: Insufficient Balance",
    "Daily token limit reached",                        # made up: the account's, unlike the output-token limit below
    "You've hit your daily token limit",
]
SAME_DAY = next(t for t in OUT_OF_QUOTA if "3:05 PM" in t)
SPAN = next(t for t in OUT_OF_QUOTA if "111h1m51s" in t)
NOT_THE_ACCOUNT = [
    "OSError: [Errno 122] Disk quota exceeded: '/home/x/out.log'",
    "OSError: [Errno 69] Disc quota exceeded",
    "Tool call limit reached",
    "OS file watch limit reached",
    "Context limit reached",
    "Step limit reached",
    "You've hit your context limit",
    "You've hit your context window limit",
    "You've hit your tool call limit",
    "You've hit your tool use limit",
    "You've hit your output token limit",
    "ERROR codex_core::tools::router: error=payment test failed: Insufficient balance in wallet 7",
    "prompt is too long: 210000 tokens > 200000 maximum",
    "error_max_turns",
]


@pytest.mark.parametrize("text", OUT_OF_QUOTA)
def test_an_account_out_of_allowance_is_quota_and_says_which_words(text):
    assert classify(text) == "quota"
    assert quota.stop_evidence("codex", "", "", text)["by"] == "hint"


@pytest.mark.parametrize("text", NOT_THE_ACCOUNT)
def test_another_limit_is_not_quota(text):
    assert classify(text) == "error"


def test_a_real_quota_stop_next_to_a_full_disk_still_counts():
    assert classify("Disk quota exceeded; HTTP 429") == "quota"
    both = "Disk quota exceeded; You've hit your weekly limit"
    assert classify(both) == "quota"
    assert quota.stop_evidence("codex", "", "", both)["hint"] == "hit your weekly limit"      # not the disk's words


@pytest.mark.parametrize("text, seconds", [
    ("Resets in 111h1m51s.", 111 * 3600 + 111),
    ("Your quota will reset after 2h3m4s.", 2 * 3600 + 184),
    ("resets in 45s", 45),
    ("Resets in 4d2h", 4 * 86400 + 7200),
    ("resets in 1h 30m", 5400),
])
def test_a_span_counts_from_now(text, seconds):
    assert parse_reset_time(text, UTC, NOW) == int(NOW) + seconds


@pytest.mark.parametrize("text", ["resets in 2.5h", "resets in 3 hours", "resets in 1h 30 minutes", "resets in",
                                  "resets in 1h, 30m", "resets in 1h and 30 minutes", "resets in 2h-3h",
                                  "resets in 5 to 7 days", "resets 3pm (America/New_York)", "resets in 10ms",
                                  "try again at 13:05 PM", "try again at 3:75 PM"])
def test_a_span_or_time_it_cannot_read_whole_is_not_guessed(text):
    assert parse_reset_time(text, UTC, NOW) is None


def test_codex_time_alone_is_today_in_the_given_zone():
    text = "You’ve hit your usage limit. Try again at 3:05 PM."
    assert parse_reset_time(text, UTC, NOW) == int(datetime(2026, 12, 22, 15, 5, tzinfo=UTC).timestamp())
    west = timezone(timedelta(hours=-11))               # 23:00 on the 21st there
    text = "You’ve hit your usage limit. Try again at 11:30 PM."
    here = datetime.fromtimestamp(NOW)                  # no zone given: this machine's, what a real run uses
    assert parse_reset_time(text, None, NOW) == int(here.replace(hour=23, minute=30, second=0).astimezone().timestamp())
    assert parse_reset_time(text, west, NOW) == int(datetime(2026, 12, 21, 23, 30, tzinfo=west).timestamp())


def test_the_stop_text_keeps_a_time_alone():
    text = SAME_DAY.replace("or try", "visit " + "x" * 200 + " or try")
    assert "try again at 3:05 PM" in quota.stop_evidence("codex", "", "", text)["text"]


def test_an_agent_whose_adapter_reads_no_time_still_gets_one(tmp_path):
    """Antigravity's adapter only copies the message: the shared run loop reads the span out of it."""
    fake = tmp_path / "agy.py"
    fake.write_text("import json\nprint(json.dumps({'conversation_id': 'c1', 'status': 'ERROR', 'error': "
                    f"{SPAN!r}}}))\nraise SystemExit(1)\n", encoding="utf-8", newline="")
    before = time.time()
    oc, so, _ = execute("antigravity", Invocation(argv=[sys.executable, str(fake)], cwd=tmp_path, stdin=""), 60, None)
    assert (oc.ok, oc.kind) == (False, "quota"), so
    assert parse_antigravity(so, "", 1).retry_after is None
    assert 0 <= oc.retry_after - int(before) - (111 * 3600 + 111) <= 60


def test_a_later_error_does_not_lend_its_time_to_the_quota_stop(tmp_path):
    """The adapter reads the time from quota errors only; the shared fallback must not undo that."""
    fake = tmp_path / "codex.py"
    fake.write_text("".join(f"print({json.dumps(json.dumps({'type': 'error', 'message': m}))})\n" for m in (
        "usage limit reached", "network error, try again at Dec 25th, 2026 3:00 AM")) + "raise SystemExit(1)\n",
        encoding="utf-8", newline="")
    oc, *_ = execute("codex", Invocation(argv=[sys.executable, str(fake)], cwd=tmp_path, stdin=""), 60, None)
    assert (oc.kind, oc.retry_after) == ("quota", None)


class TestRun(AdapterEnv):
    ARGS = ("run", "--from", "user", "--to", "codex", "--tier", "T2", "--review", "off", "--context", "off", "x")

    def attempts(self, message, code):
        self.out = self.j(*self.ARGS, env={"FAKE_ERROR_EVENT": message, "FAKE_EXIT": "1"}, code=code)
        return [(a["agent"], a["kind"]) for a in self.rec(self.out["run_id"])["attempts"]]

    def test_a_spend_cap_hands_the_job_to_another_vendor(self):
        got = self.attempts("You hit your spend cap set in your workspace. Increase your spend cap to continue.", 0)
        self.assertEqual(got[0], ("codex", "quota"))
        self.assertEqual([a for a, _ in got], ["codex", "claude"])

    def test_a_full_disk_stops_for_the_person_and_is_not_tried_again(self):
        for message in ("OSError: [Errno 122] Disk quota exceeded: '/x/out.log'",
                        "OSError: [Errno 28] No space left on device",
                        "There is not enough space on the disk. (os error 112)"):
            with self.subTest(message=message):
                self.assertEqual(self.attempts(message, 2), [("codex", "env")])
                self.assertIn("free space", self.out["hint"])
                self.assertNotIn("sandbox", self.out["hint"])          # not Codex's Windows advice
                self.assertIn("disk quota, is full", self.out["needs_lead"])
                card = needsyou._act(self.rec(self.out["run_id"]), None, time.time(), None)
                self.assertEqual(card["why"][0], "w_env_disk")
                strings = json.loads((Path(ui.__file__).parent / "ui_static" / "strings.json").read_text("utf-8"))
                self.assertTrue(all("{err}" in strings[lang]["w_env_disk"] for lang in ("zh", "en")))
