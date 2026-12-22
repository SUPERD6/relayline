"""Every vendor's own "out of allowance" sentence is a quota stop (so ccx can hand the job to another vendor), a limit
that is not the account's is not, and the reset time is read when the sentence gives one.

Where the wordings come from: Codex's are the string literals of openai/codex codex-rs/protocol/src/error.rs (read
2026-12-22); Claude Code's "5-hour limit" is tests/data/real_signals; the others are those listed by
Enderfga/claw-orchestrator src/usage-limit.ts @ c4e04dd (MIT). Fake CLIs and plain strings only."""
from datetime import datetime, timedelta, timezone

import pytest

from ccx import quota
from ccx.agents.antigravity import parse_antigravity
from ccx.quota_signals import parse_reset_time
from ccx.runners import Invocation, classify, execute

UTC = timezone.utc
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC).timestamp()

OUT_OF_QUOTA = [
    "You've hit your limit · resets 3pm (America/New_York)",
    "You've hit your 5-hour limit · resets 1am (America/New_York)",
    "You've hit your weekly limit · resets Dec 26 at 5pm (America/New_York)",
    "You've hit your Opus limit · resets 3pm",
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
    "Insufficient Balance",
]
NOT_THE_ACCOUNT = [
    "OSError: [Errno 122] Disk quota exceeded: '/home/x/out.log'",
    "OSError: [Errno 69] Disc quota exceeded",
    "Tool call limit reached",
    "OS file watch limit reached",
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
                                  "resets in 5 to 7 days", "resets 3pm (America/New_York)", "resets in 10ms",
                                  "try again at 13:05 PM", "try again at 3:75 PM"])
def test_a_span_or_time_it_cannot_read_whole_is_not_guessed(text):
    assert parse_reset_time(text, UTC, NOW) is None


def test_codex_time_alone_is_today_in_the_given_zone():
    text = "You’ve hit your usage limit. Try again at 3:05 PM."
    assert parse_reset_time(text, UTC, NOW) == int(datetime(2026, 12, 22, 15, 5, tzinfo=UTC).timestamp())
    west = timezone(timedelta(hours=-11))               # 23:00 on the 21st there
    text = "You’ve hit your usage limit. Try again at 11:30 PM."
    assert parse_reset_time(text, west, NOW) == int(datetime(2026, 12, 21, 23, 30, tzinfo=west).timestamp())


def test_the_stop_text_keeps_a_time_alone():
    text = OUT_OF_QUOTA[5].replace("or try", "visit " + "x" * 200 + " or try")
    assert "try again at 3:05 PM" in quota.stop_evidence("codex", "", "", text)["text"]


def test_an_agent_whose_adapter_reads_no_time_still_gets_one(tmp_path):
    """Antigravity's adapter only copies the message: the shared run loop reads the span out of it."""
    import sys
    import time
    fake = tmp_path / "agy.py"
    fake.write_text("import json\nprint(json.dumps({'conversation_id': 'c1', 'status': 'ERROR', 'error': "
                    f"{OUT_OF_QUOTA[11]!r}}}))\nraise SystemExit(1)\n", encoding="utf-8", newline="")
    before = time.time()
    oc, so, _ = execute("antigravity", Invocation(argv=[sys.executable, str(fake)], cwd=tmp_path, stdin=""), 60, None)
    assert (oc.ok, oc.kind) == (False, "quota"), so
    assert parse_antigravity(so, "", 1).retry_after is None
    assert 0 <= oc.retry_after - int(before) - (111 * 3600 + 111) <= 60
