"""#848: a run `ccx stop` ended is STOPPED, not FAILED, and its hint says what the acceptance check had come to.
Display only: ok / kind / state stay exactly as they were. Fake data, no CLI."""
import copy

import pytest

from ccx import leadview
from ccx.delegate import compact, human_summary

CHECK_OK = {"cmd": "pytest -q", "passed": True, "exit": 0}


def stopped(check=None, review=None, status="done"):
    rec = {"run_id": "20261202-000000-848a", "to": "codex", "tier": "T1", "ok": False, "kind": "user_stopped",
           "state": "stopped", "stop_requested": True, "cwd": "", "error": "stopped by `ccx stop`",
           "attempts": [{"model": "gpt-x", "effort": "low", "ae_usd": 0.0025}],
           "result": {"status": status, "summary": "did it"}}
    if check is not None:
        rec["check"] = check
    if review is not None:
        rec["review"] = review
    return rec


def test_stopped_after_a_passed_check_is_stopped_not_failed():
    rec = stopped(CHECK_OK)
    assert leadview.record_headline(rec) == "STOPPED"
    assert leadview.receipt_headline({"ok": False, "kind": "user_stopped", "status": "done"}) == "STOPPED"


def test_a_failed_or_broken_check_still_shows_as_such():
    assert leadview.record_headline(stopped({"cmd": "x", "passed": False, "exit": 1})) == "CHECK_FAILED"
    assert leadview.record_headline(stopped({"cmd": "x", "passed": False, "exit": 5, "broken": "no tests"})) \
        == "CHECK_BROKEN"


def test_stopped_without_any_check_and_with_a_review():
    assert leadview.record_headline(stopped()) == "STOPPED"
    assert leadview.record_headline(stopped(CHECK_OK, review={"verdict": "issues"})) == "STOPPED"


@pytest.mark.parametrize("kind", ["quota", "timeout", "interrupted", "review_issues"])
def test_other_kinds_keep_their_headline(kind):
    rec = stopped(CHECK_OK)
    rec["kind"] = kind
    assert leadview.record_headline(rec) == "FAILED"


def test_display_only_ok_kind_state_are_untouched():
    rec = stopped(CHECK_OK, review={"verdict": "pass"})
    before = copy.deepcopy(rec)
    res = compact(rec)
    leadview.record_headline(rec)
    human_summary(rec, res)
    assert rec == before                                   # the record is not changed by any display
    assert (res["ok"], res["kind"]) == (False, "user_stopped")
    assert res["status"] == "done"                         # what the sub-agent said stays as it was


def test_hint_after_a_passed_check_says_look_first_and_does_not_send_to_resume():
    res = compact(stopped(CHECK_OK))
    assert "had passed" in res["hint"]
    assert "nothing more was started" in res["hint"]
    assert "look at the result first" in res["hint"]
    assert "ccx resume" not in res["hint"]
    assert "continue later" not in res["hint"]


@pytest.mark.parametrize(("check", "expect"), [
    ({"cmd": "x", "passed": True, "exit": 0, "covers_unknown": True}, "what it covers is unknown"),
    ({"cmd": "x", "passed": True, "exit": 0, "weak": True, "note": "no assert"}, "weak"),
    ({"cmd": "x", "passed": True, "exit": 0, "unchanged_tree": True}, "unchanged"),
    ({"cmd": "x", "passed": True, "exit": 0, "covers": {"self_authored": True}}, "only tests the sub-agent wrote"),
    ({"cmd": "x", "passed": True, "exit": 0, "basis_changed": True}, "its basis changed"),
])
def test_a_weak_pass_is_not_called_plain_passed(check, expect):
    hint = compact(stopped(check))["hint"]
    assert expect in hint and "had passed" not in hint
    assert "look at the result first" in hint and "ccx resume" not in hint
    assert expect in human_summary(stopped(check), compact(stopped(check)))[0]


def test_a_check_with_no_verdict_is_not_failed_exit_none():
    for chk in ({"cmd": "x", "passed": None, "exit": None}, {"cmd": "x", "passed": None, "exit": 0}):
        hint = compact(stopped(chk))["hint"]
        assert "no result" in hint and "None" not in hint and "failed" not in hint
        assert "ccx resume" in hint


def test_hint_after_a_failed_check_and_with_no_check_still_points_to_resume():
    failed = compact(stopped({"cmd": "x", "passed": False, "exit": 3}))["hint"]
    assert "check failed (exit 3)" in failed and "ccx resume 20261202-000000-848a" in failed
    none = compact(stopped())["hint"]
    assert "no acceptance check had run" in none and "ccx resume 20261202-000000-848a" in none
    assert "the review said issues" in compact(stopped(CHECK_OK, review={"verdict": "issues"}))["hint"]


def test_other_stop_kinds_keep_their_hint():
    rec = stopped(CHECK_OK)
    rec["kind"] = "timeout"
    assert compact(rec)["hint"] == "stopped by timeout; continue later with `ccx resume 20261202-000000-848a`"


def test_human_summary_says_stopped_not_not_done():
    lines = human_summary(stopped(CHECK_OK), compact(stopped(CHECK_OK)))
    assert lines[0].startswith("Result: stopped by ccx stop (acceptance check: passed)")
    assert "not done" not in lines[0]
    assert "look at the result first" in lines[2]
    none = human_summary(stopped(), compact(stopped()))
    assert "acceptance check: not run" in none[0]
