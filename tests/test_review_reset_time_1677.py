"""#1677: Claude Code names when its usage window ends in every answer (`rate_limit_event`, status "allowed"), not only
when it refuses. ccx kept that time as "retry after", and read it as proof that the review had failed: a finished
Claude review was recorded as `unknown:unknown:unknown` and not independent. A real refusal must still count."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import review  # noqa: E402
from ccx.agents.claude import parse_claude  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "real_signals"
RESET = 1797962400
LATER = RESET + 400000


def window(status, resets=RESET, kind="five_hour"):
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "resetsAt": resets, "rateLimitType": kind, "overageStatus": "rejected",
        "isUsingOverage": False}})


def answer(ok=True, text='{"status": "done"}', **more):
    return json.dumps({"type": "result", "subtype": "success" if ok else "error", "is_error": not ok, "session_id": "s",
                       "result": text, "usage": {"input_tokens": 1, "output_tokens": 1}, **more})


@pytest.mark.parametrize("status", ["allowed", "allowed_warning"])
def test_an_answer_keeps_no_time_to_retry_after(status):
    out = parse_claude("\n".join((window(status), answer())), "", 0)
    assert (out.ok, out.kind, out.retry_after) == (True, "ok", None)


@pytest.mark.parametrize("rows,rc", [
    ((window("allowed"),), 1),                                               # ended from outside, before any answer
    ((window("allowed"), answer(ok=False, text="something else broke")), 1),
])
def test_nor_does_a_failure_that_is_not_the_limit(rows, rc):
    out = parse_claude("\n".join(rows), "", rc)
    assert (out.ok, out.retry_after) == (False, None)
    assert out.kind != "quota"


def test_an_attempt_that_was_refused_and_then_answered_is_an_answer():
    out = parse_claude("\n".join((window("rejected"), window("allowed", LATER), answer())), "", 0)
    assert (out.ok, out.kind, out.retry_after) == (True, "ok", None)


@pytest.mark.parametrize("rows", [
    (window("rejected"), answer(ok=False, text="limit")),
    (window("rejected"), window("allowed", LATER, "seven_day"), answer(ok=False, text="limit")),    # its own time, not
    (window("allowed", LATER, "seven_day"), window("rejected"), answer(ok=False, text="limit")),    # the other window's
    (window("allowed"), answer(ok=False, text="Claude usage limit reached.")),       # only the text says it
])
def test_the_real_limit_keeps_its_time(rows):
    out = parse_claude("\n".join(rows), "", 1)
    assert (out.ok, out.kind, out.retry_after) == (False, "quota", RESET)


def test_a_refusal_without_a_time_does_not_borrow_another_window_s():
    end = answer(ok=False, text="limit")
    for named, want in ((window("allowed", LATER, "seven_day"), None), (window("allowed_warning"), RESET)):
        out = parse_claude("\n".join((named, window("rejected", None), end)), "", 1)
        assert (out.kind, out.retry_after) == ("quota", want)
    out = parse_claude("\n".join((window("allowed", LATER, "seven_day"), window("rejected", None, ""), end)), "", 1)
    assert (out.kind, out.retry_after) == ("quota", None)


def test_the_captured_refusal_keeps_its_time():
    text = "\n".join(x for x in (DATA / "claude_rate_limit_20261031.jsonl").read_text(encoding="utf-8").splitlines()
                     if not x.startswith("#"))
    out = parse_claude(text, "", 0)
    assert (out.ok, out.kind, out.retry_after) == (False, "quota", 1793509200)


ATTEMPT = {"agent": "claude", "vendor": "anthropic", "model": "sonnet", "effort": "medium", "ok": True, "kind": "ok"}
WROTE = (review.Writer("antigravity", "google"),)


@pytest.mark.parametrize("wrote_tests", [True, False])
def test_a_finished_review_names_its_reviewer_whatever_time_is_on_it(wrote_tests):
    result = {"ok": True, "agent": "claude", "attempts": [{**ATTEMPT, "retry_after": RESET}]}
    assert review.reviewer_receipt("claude:sonnet:medium", result) == {"by": "claude:sonnet:medium"}
    assert review.review_overlap(WROTE, result, wrote_tests=wrote_tests) == (False, False)
    assert review.writer_vendor("claude", WROTE, {}, result, wrote_tests=wrote_tests) is False
    same = (review.Writer("claude", "anthropic"),)
    assert review.review_overlap(same, result, wrote_tests=wrote_tests) == (True, False)


@pytest.mark.parametrize("last", [
    {"ok": False, "kind": "quota"}, {"ok": True, "kind": "quota"}, {"ok": None}, {"ok": True, "kind": None},
    {"error": "usage limit reached"},
])
def test_a_review_that_met_the_limit_names_nobody(last):
    result = {"ok": True, "agent": "claude", "attempts": [{**ATTEMPT, "retry_after": RESET, **last}]}
    assert review.reviewer_receipt("claude:sonnet:medium", result)["by"] == "unknown:unknown:unknown"
    assert review.review_overlap(WROTE, result, wrote_tests=False) == (False, True)


class TestWholeRun(AdapterEnv):
    def setUp(self):
        super().setUp()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)

    n = 0

    def reviewed(self, *args, **env):
        self.n += 1                       # a new file for each run
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--no-worktree",
                     *args, "write half.py", env={**self.env, "FAKE_WRITE": f"half{self.n}.py=x = 1", **env})
        out = json.loads(r.stdout)
        return out, self.rec(out["run_id"]).get("review") or self.fail(r.stdout + r.stderr)

    def test_claude_s_review_of_codex_s_work_is_named_and_independent(self):
        for args in (("--review", "on"), ("--reviewer", "claude:sonnet:medium")):
            out, rv = self.reviewed(*args, FAKE_REVIEW="pass", FAKE_RAW_LINES_CLAUDE=window("allowed"))
            self.assertEqual(rv["verdict"], "pass", rv)
            self.assertRegex(rv["by"], "claude:sonnet:medium" if "--reviewer" in args else "^claude:")
            self.assertIsNot(rv.get("independent"), False)
            self.assertEqual(out["assessment"]["review"], "passed")

    def test_a_reviewer_out_of_quota_has_not_reviewed(self):
        for state in ("real_quota", "quota"):
            _, rv = self.reviewed("--reviewer", "claude:sonnet:medium", FAKE_STATUS_CLAUDE=state)
            self.assertEqual(rv["verdict"], "not-run", rv)

    def test_a_run_stopped_for_another_reason_does_not_say_wait_for_the_limit(self):
        self.ccx("config", "set", "defaults.timeout_sec", "2")
        for state, kind in (("hang", "timeout"), ("quota", "quota")):
            r = self.ccx("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low",
                         "--no-fallback", "--no-escalate", "x", env={
                             **self.env, "FAKE_STATUS_CLAUDE": state, "FAKE_HANG_S": "20",
                             "FAKE_RAW_LINES_CLAUDE": window("allowed")})
            out = json.loads(r.stdout)
            self.assertEqual(out["kind"], kind, out)
            self.assertEqual(out.get("retry_after"), {"timeout": None, "quota": 1798000000}[kind])
