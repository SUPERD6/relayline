"""#1134: execution, self-reports and checked results must not share a success flag."""
import json
import time
from pathlib import Path

import pytest

from ccx import archive, ledger
from ccx.assessment import KEPT_OUT, NO_REVIEWER, assess, positive_self_report
from ccx.config import Paths
from ccx.verdicts import soft_verdicts
from test_ways import WayEnv


def _candidate(p, rid, report, **overrides):
    rec = {"run_id": rid, "cwd": str(p.hub), "to": "claude", "ok": True, "state": "finished",
           "kind": "ok", "attempts": [], "ts": time.time() - 86400,
           "result": {"status": "done", "verification": report}, **overrides}
    d = p.runs / rid
    d.mkdir(parents=True)
    ledger.write_record(d, rec)
    ledger.append(p, rec)
    return rec


@pytest.mark.parametrize("report", ["pytest failed: 2 tests failed", "pytest passed but lint failed",
                                    "通过了 2 个，失败 1 个", "检查未通过", "not-run", "   ", "unknown",
                                    "pending", None, False, {"passed": True},
                                    "0 failed, 8 passed", "8 passed, 1 error in 0.3s",
                                    "tests not run", "8 passed but lint not run", "didn't run the tests",
                                    # second review: none of these may read as a pass (allow-list, not deny-list)
                                    "8/10 passed", "3 of 5 passed", "only 2 passed", "8 passed; 2 timed out",
                                    "8 passed, 1 crashed", "8 passed, cannot run e2e", "8 passed，其余没有跑",
                                    "8 passed，有 2 个超时", "8 passed, 1 failed", "1 error",
                                    "8 passed in 0.1s\nlint not run", "ran pytest; 2 failed: 8 passed",
                                    # third review: the "Ran <command>:" prefix may only name pytest and its arguments
                                    "Ran pytest: 2 failed: 8 passed", "Ran pytest and lint (lint failed): 8 passed",
                                    "ran pytest 2 failed: 8 passed", "Ran e2e (timed out) then unit: 8 passed",
                                    "Ran pytest -k failing tests/x.py: 8 passed",
                                    # fourth review: dotted words, a trailing slash and free options say nothing
                                    "Ran pytest a.b.c failed.: 8 passed", "Ran pytest e2e.timeout: 8 passed",
                                    "Ran pytest tests/ failed/: 8 passed", "Ran pytest --2-failed: 8 passed",
                                    "Ran pytest --lint=failed: 8 passed", "Ran pytest -k=failing: 8 passed",
                                    "Ran pytest -m slow: 8 passed", "Ran pytest --tb=failed: 8 passed",
                                    "Ran pytest -p no:cacheprovider: 8 passed", "Ran pytest  -q tests/x.py: 8 passed",
                                    # fifth review: the part before "::" is a path too; no all-digit part
                                    "Ran pytest a::failed: 8 passed", "Ran pytest 8/10: 8 passed",
                                    "Ran pytest 2/10: 8 passed", "Ran pytest tests/2/10.py: 8 passed",
                                    # conservative by design (comment in ccx/assessment.py)
                                    "Ran pytest C:\\work\\tests\\test_a.py: 8 passed", "Ran pytest .: 8 passed",
                                    "Ran pytest --maxfail 1 tests/: 8 passed"])
def test_self_report_does_not_clear_pending_work(tmp_path, report):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", report)
    assert soft_verdicts(p) == []
    assert not ledger.load_run(p, "one").get("verdict")
    assert not archive.is_final(rec)


@pytest.mark.parametrize("report", ["pytest -q passed", "8 passed", "pytest 通过", "passed",
                                    "8 passed in 0.12s", "Ran pytest -q tests/x.py: 12 passed in 0.4s",
                                    "5 passed, 2 skipped", "8 passed, 1 warning in 1.02s",
                                    "==== 5 passed in 1.2s ====", "7 passed, 1 xfailed, 2 deselected",
                                    "Ran pytest tests/test_a.py::test_x: 1 passed",
                                    "Ran python -m pytest -q tests/x.py::test_a: 3 passed",
                                    "Ran pytest --maxfail=1 -x tests/: 4 passed", "ok", "tests passed",
                                    "Ran pytest --tb=short -vv --no-header --disable-warnings tests: 2 passed",
                                    "Ran pytest pkg\\tests\\test_a.py::test_b[1-2]: 1 passed",
                                    "8 passed in 0.1s\n\n3 passed in 0.2s"])
def test_positive_self_report_is_still_not_an_independent_check(tmp_path, report):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", report)
    assert positive_self_report(report)
    assert archive.is_final(rec)  # preserve the session retention rule for explicit self-checks
    assert soft_verdicts(p) == []
    assert assess(rec)["check"] == "missing"
    assert assess(rec)["decision"] == "pending"


@pytest.mark.parametrize("changes", [
    {"check": {"passed": "false"}}, {"check": {"passed": True, "broken": True}},
    {"check": {"passed": True, "exit": 2}}, {"check": {"passed": True, "exit": "0"}},
    {"check": {"passed": True, "status": "check_failed"}}, {"kind": "quota"},
    {"check": {"passed": True, "status": "not-run"}},
    {"kind": "user_stopped"}, {"run_id": "different"}, {"result": "invalid"},
    {"check": {"passed": True, "weak": True}}, {"check": {"passed": True, "stopped": True}},
    {"check": {"passed": True, "covers": {"self_authored": True}}},
    {"review": {"verdict": "pass", "status": "partial"}},
    {"review": {"verdict": "pass", "downgraded": True}}, {"review": {"verdict": "not-run"}},
    {"review": {"verdict": "unclear"}}, {"review": {"verdict": "issues"}}, {"stop_requested": True},
    {"review_skip": {"stopped": "not run"}}, {"state": "running"}, {"ok": False},
    {"result": {"status": "partial"}},
])
def test_incomplete_evidence_in_run_beats_older_ledger_row(tmp_path, changes):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "passed", check={"passed": True, "cmd": "test"})
    ledger.write_record(p.runs / "one", {**rec, **changes})
    assert soft_verdicts(p) == []
    assert not ledger.load_run(p, "one").get("verdict")


@pytest.mark.parametrize("verdict,unmet", [("pass", ["too many files"]), ("skipped", [])])
def test_skip_policy_diagnostics_do_not_cancel_a_complete_review(tmp_path, verdict, unmet):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "not-run", check={"cmd": "test", "passed": True},
                     review={"verdict": verdict}, review_skip={"unmet": unmet})
    assert assess(rec)["review"] == ("passed" if verdict == "pass" else "skipped")
    assert [v["run_id"] for v in soft_verdicts(p)] == ["one"]


def test_unknown_coverage_is_not_a_failed_or_weak_command(tmp_path):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "not-run", check={"cmd": "npm test", "passed": True,
                                               "covers": {"unknown": "not pytest or unittest"}})
    assert assess(rec)["check"] == "passed"
    assert [v["run_id"] for v in soft_verdicts(p)] == ["one"]
    assert ledger.load_run(p, "one")["verdict"]["soft"]


def test_manual_decision_kept_separate_from_execution_check_and_revision(tmp_path):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "passed", check={"passed": False}, checked_tree="before",
                     verdict={"ok": True}, result={"status": "partial"})
    assert assess(rec, current_tree="after") == {
        "version": 1, "execution": "finished", "delivery": "partial", "check": "failed",
        "review": "missing", "decision": "accepted", "revision": "changed"}
    assert assess(rec)["revision"] == "unknown"
    assert assess(rec, current_tree="before")["revision"] == "same"
    assert assess({**rec, "verdict": {"ok": True, "soft": True}})["decision"] == "provisional"
    assert soft_verdicts(p) == []
    assert ledger.load_run(p, "one") == rec


@pytest.mark.parametrize("changes,expected", [
    ({}, "missing"),
    ({"check": {"cmd": "t", "passed": True, "exit": 0}}, "passed"),
    ({"check": {"cmd": "t", "passed": True, "exit": 0}, "kind": "ok_self_checked"}, "self_checked"),
    ({"check": {"cmd": "t", "passed": True, "covers": {"basis_changed": True}}}, "weak"),
    ({"check": {"cmd": "t", "passed": True, "unchanged_tree": True}}, "weak"),
    ({"check": {"cmd": "t", "passed": False, "exit": 1}}, "failed"),
    ({"check": {"cmd": "t", "passed": True}, "kind": "check_failed"}, "failed"),
    ({"check": {"cmd": "t", "passed": None, "broken": "exit 5"}}, "broken"),
    ({"check": {"cmd": "t", "passed": None, "stopped": True}}, "unknown"),
    ({"check": "garbage"}, "unknown"),
])
def test_check_status_table(changes, expected):
    from ccx.assessment import check_status
    assert check_status({"run_id": "one", **changes}) == expected


@pytest.mark.parametrize("changes,expected", [
    ({}, "missing"),
    ({"review": {"verdict": "pass"}}, "passed"),
    ({"review": {"verdict": "issues"}}, "issues"),
    ({"kind": "review_failed"}, "issues"),
    ({"review": {"verdict": "skipped"}}, "skipped"),
    ({"review": {"verdict": "not-run", "error": "boom"}}, "not-run"),
    ({"review_skip": {"stopped": "not run"}}, "not-run"),
    ({"review": {"verdict": "pass", "downgraded": True}}, "unknown"),
    ({"review": {"verdict": "unclear"}}, "unknown"),
    ({"review": []}, "unknown"),
])
def test_review_status_table(changes, expected):
    from ccx.assessment import review_status
    assert review_status({"run_id": "one", **changes}) == expected


def test_self_checked_pass_with_task_review_still_gets_a_probable_verdict(tmp_path):
    """Kept as before (P0-8): a pass on the sub-agent's own tests counts once a review held it against the task."""
    p = Paths(tmp_path)
    _candidate(p, "one", "not-run", kind="ok_self_checked",
               check={"cmd": "pytest -q", "passed": True, "exit": 0, "covers": {"self_authored": True}},
               review={"verdict": "pass", "self_checked": True})
    assert [v["run_id"] for v in soft_verdicts(p)] == ["one"]
    q = Paths(tmp_path / "other")
    _candidate(q, "two", "not-run", kind="ok_self_checked",
               check={"cmd": "pytest -q", "passed": True, "exit": 0, "covers": {"self_authored": True}})
    assert soft_verdicts(q) == []      # no review that held it against the task: the person decides


NO_REVIEWER_REVIEWS = [
    {"verdict": "not-run", "reason": "weak", "error": NO_REVIEWER},                      # review.py
    {"verdict": "not-run", "reason": "weak", "error": f"{KEPT_OUT}claude, who is to take no part in this job"},
    {"verdict": "unknown", "issues": [], "review_mode": "tests", "unknown_reasons": [NO_REVIEWER],
     "independent": False, "reviewer_calls": []},                                       # review_tests.py
]


def test_no_reviewer_text_matches_where_it_is_written():
    """The reviews above are matched by this text: it must stay the one ccx writes."""
    root = Path(__file__).resolve().parent.parent / "ccx"
    for name in ("review.py", "review_tests.py"):
        assert f'"{NO_REVIEWER}"' in (root / name).read_text(encoding="utf-8"), name


@pytest.mark.parametrize("review", NO_REVIEWER_REVIEWS)
def test_one_vendor_installed_still_gets_a_probable_verdict(tmp_path, review):
    """No reviewer from another vendor is the same as no review asked for (as before #1175)."""
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "not-run", check={"cmd": "pytest -q", "passed": True, "exit": 0}, review=review)
    assert assess(rec)["review"] == "missing"
    assert archive.is_final(rec)
    assert [v["run_id"] for v in soft_verdicts(p)] == ["one"]


@pytest.mark.parametrize("review", [
    {"verdict": "not-run", "error": "budget cap reached (--max-usd)"},
    {"verdict": "not-run", "error": "TimeoutError: review took too long"},
    {"verdict": "unknown", "review_mode": "tests", "unknown_reasons": [NO_REVIEWER],
     "reviewer_calls": [{"rung": "codex"}]},                       # a reviewer did start: not "none installed"
    {"verdict": "unknown", "review_mode": "tests", "unknown_reasons": ["reviewer stopped"]},
])
def test_a_review_that_was_due_but_did_not_finish_is_not_a_pass(tmp_path, review):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", "pytest -q passed", check={"cmd": "pytest -q", "passed": True, "exit": 0},
                     review=review)
    assert assess(rec)["review"] in ("not-run", "unknown")
    assert not archive.is_final(rec)
    assert soft_verdicts(p) == []


EDITED = {"basis_changed": True, "edited": ["tests/test_a.py"], "files": ["tests/test_a.py", "tests/test_b.py"]}


@pytest.mark.parametrize("name,review,recorded", [
    ("review passed", {"verdict": "pass"}, True),
    ("no review", None, False),
    ("no reviewer installed", {"verdict": "not-run", "error": NO_REVIEWER}, False),
    ("review did not run", {"verdict": "not-run", "error": "budget cap reached (--max-usd)"}, False),
    ("review downgraded", {"verdict": "pass", "downgraded": True}, False),
])
def test_edited_existing_tests_need_a_review_that_really_ran(tmp_path, name, review, recorded):
    """A pass on existing tests the sub-agent edited (kind stays ok): probable only after a review ran and passed."""
    p = Paths(tmp_path)
    extra = {"review": review} if review else {}
    _candidate(p, "one", "not-run", check={"cmd": "pytest -q", "passed": True, "exit": 0, "covers": EDITED}, **extra)
    assert [v["run_id"] for v in soft_verdicts(p)] == (["one"] if recorded else []), name


@pytest.mark.parametrize("name,review,recorded", [
    ("task review passed", {"verdict": "pass", "self_checked": True}, True),
    ("plain review passed", {"verdict": "pass"}, False),
    ("no review", None, False),
    ("task review downgraded", {"verdict": "pass", "self_checked": True, "downgraded": True}, False),
])
def test_own_and_edited_tests_keep_the_task_review_rule(tmp_path, name, review, recorded):
    """P0-8, kept: every test the check ran was written or changed by the sub-agent (kind ok_self_checked)."""
    p = Paths(tmp_path)
    extra = {"review": review} if review else {}
    covers = {**EDITED, "edited": ["tests/test_a.py"], "written": ["tests/test_b.py"], "self_authored": True}
    _candidate(p, "one", "not-run", kind="ok_self_checked",
               check={"cmd": "pytest -q", "passed": True, "exit": 0, "covers": covers}, **extra)
    assert [v["run_id"] for v in soft_verdicts(p)] == (["one"] if recorded else []), name


@pytest.mark.parametrize("check", [{"cmd": "t", "passed": True, "weak": "2/3 passed but judged wrong"},
                                   {"cmd": "t", "passed": True, "unchanged_tree": True}])
def test_other_weak_checks_stay_open_even_with_a_passing_review(tmp_path, check):
    p = Paths(tmp_path)
    _candidate(p, "one", "not-run", check=check, review={"verdict": "pass"})
    assert soft_verdicts(p) == []


@pytest.mark.parametrize("record", [None, "run", ["x"], 3])
def test_assessment_never_raises_on_a_record_that_is_not_a_dict(record):
    from ccx.assessment import check_status, review_status
    assert check_status(record) == review_status(record) == "unknown"
    assert assess(record) == {"version": 1, "execution": "unknown", "delivery": "unknown", "check": "unknown",
                              "review": "unknown", "decision": "unknown", "revision": "unknown"}


def test_assessment_does_not_pass_through_non_text_fields():
    got = assess({"state": {"x": 1}, "result": {"status": ["done"]}, "checked_tree": "a"}, current_tree=5)
    assert (got["execution"], got["delivery"], got["revision"]) == ("unknown", "unknown", "unknown")


class TestSelfReport(WayEnv):
    def test_manual_verdict_still_works_on_a_run_the_sweep_left_open(self):
        """`ccx verify --ok` is the way to close a run with only a self-report; the sweep never overwrites it."""
        p = Paths(self.hub)
        r = self.j("run", "--from", "codex", "--to", "claude", "--b", "3", "--mode", "write",
                   "--review", "off", "change a.py",
                   env={"FAKE_WRITE": "a.py=x = 2\n", "FAKE_VERIFY": "pytest failed: 2 tests failed"})
        run_id = r["run_id"]
        swept = self.ccx("verify", "--sweep", "--after-h", "0", env=self.env)
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertEqual(json.loads(swept.stdout)["recorded"], [])
        out = self.ccx("verify", run_id, "--ok", "1", "--note", "looked at the diff", env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIs(json.loads(out.stdout)["verdict"], True)
        self.assertEqual(json.loads(self.ccx("verify", "--sweep", "--after-h", "0", env=self.env).stdout)["recorded"], [])
        verdict = ledger.load_run(p, run_id)["verdict"]
        self.assertTrue(verdict["ok"])
        self.assertFalse(verdict.get("soft"))

    def test_review_issues_do_not_teach_a_self_reported_success(self):
        p = Paths(self.hub)
        self.j("run", "--from", "claude", "--to", "codex", "--b", "3", "--mode", "write",
               "--no-escalate", "--no-fallback", "--review", "on", "change a.py", code=2,
               env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,issues"})
        builds = [ledger.read_record(path) for path in p.runs.glob("*/run.json")]
        rejected = [r for r in builds if r.get("kind") in ("review_failed", "review_issues")]
        self.assertTrue(any((record.get("route") or {}).get("b") is not None for record in rejected))
        for record in rejected:
            self.assertFalse(record.get("learned"))

    def test_failed_text_never_teaches_a_success_or_archives(self):
        p = Paths(self.hub)
        report = "pytest failed: 2 tests failed"
        r = self.j("run", "--from", "codex", "--to", "claude", "--b", "3", "--mode", "write",
                   "--review", "off", "change a.py", env={"FAKE_WRITE": "a.py=x = 2\n", "FAKE_VERIFY": report})
        rec = ledger.load_run(p, r["run_id"])
        self.assertEqual(rec["result"]["verification"], report)
        self.assertEqual(rec["result"]["status"], "done")
        self.assertEqual(r["headline"], "UNVERIFIED")
        self.assertEqual(soft_verdicts(p, now=time.time() + 86400), [])
        self.assertFalse(archive.is_final(rec))
        self.assertFalse(rec.get("learned"))
        self.assertFalse(ledger.load_run(p, r["run_id"]).get("verdict"))
