"""#1134: execution, self-reports and checked results must not share a success flag."""
import time

import pytest

from ccx import archive, ledger
from ccx.assessment import assess, positive_self_report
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
                                    "pending", None, False, {"passed": True}])
def test_self_report_does_not_clear_pending_work(tmp_path, report):
    p = Paths(tmp_path)
    rec = _candidate(p, "one", report)
    assert soft_verdicts(p) == []
    assert not ledger.load_run(p, "one").get("verdict")
    assert not archive.is_final(rec)


@pytest.mark.parametrize("report", ["pytest -q passed", "0 failed, 8 passed", "pytest 通过", "passed"])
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


class TestSelfReport(WayEnv):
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
