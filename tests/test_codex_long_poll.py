"""[subagent] codex_long_poll (experimental, default off): one line in a Codex sub-agent's first message on how long
one empty write_stdin poll may wait. Off, the first message is what it was (tests/test_subagent_switches.py holds the
golden); on, only that line is added, once per session, and the wait stays under run.stall_minutes."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

from ccx.agents import codex as cx  # noqa: E402

CASES = {name: (to, mode, par) for name, to, mode, par in B.CASES}
GOLDEN = __import__("json").loads((Path(__file__).resolve().parent / "data" / "b3_golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["codex-write", "codex-read"])
def test_on_adds_only_the_waiting_line(name):
    to, mode, par = CASES[name]
    got = B.capture(to, mode, par, subagent={"codex_long_poll": True})
    g = GOLDEN[name]
    line = cx.long_poll_note(290_000)
    assert "yield_time_ms: 290000" in line and '"yield_time_ms": 300000' in line and line in got["prompt"]
    assert got["prompt"].replace(line, "", 1) == g["prompt"]          # nothing else in the message moved
    assert got["argv"] == g["argv"] and got["env"] == g["env"]
    assert got["record"]["ledger"] == [["codex_long_poll"]]


@pytest.mark.parametrize("name", ["claude-write", "claude-read"])
def test_claude_is_left_alone(name):
    to, mode, par = CASES[name]
    got = B.capture(to, mode, par, subagent={"codex_long_poll": True})
    assert {k: got[k] for k in ("argv", "prompt", "env")} == GOLDEN[name]


def test_the_wait_stays_under_the_stall_watchdog():
    assert cx.long_poll_ms(0) == 290_000                          # off: the cell then gets 300 s
    assert cx.long_poll_ms(10 * 60) == 290_000
    assert cx.long_poll_ms(5 * 60) == 150_000                     # half of it: the watchdog counts from the last event
    assert cx.long_poll_ms(30) == 15_000
    assert cx.long_poll_ms(12) == 10_000                          # never below 10 s


def test_stall_minutes_reach_the_message():
    to, mode, par = CASES["codex-write"]
    got = B.capture(to, mode, par, subagent={"codex_long_poll": True}, tiers_extra="[run]\nstall_minutes = 5\n")
    assert cx.long_poll_note(150_000) in got["prompt"] and "yield_time_ms: 150000" in got["prompt"]


def test_once_per_session(tmp_path):
    kw = dict(model="m", effort="low", perm=[], cwd=tmp_path, run_dir=tmp_path, poll_ms=120_000)
    fresh = cx.codex_invocation(prompt="do x", **kw)
    again = cx.codex_invocation(prompt="more", resume_id="sid", **kw)
    assert cx.long_poll_note(120_000) in fresh.stdin
    assert "[ccx note: waiting]" not in again.stdin and again.stdin == cx.EXEC_NOTE + "more"
    off = cx.codex_invocation(prompt="do x", model="m", effort="low", perm=[], cwd=tmp_path, run_dir=tmp_path)
    assert "[ccx note: waiting]" not in off.stdin
