"""#1315: with only one vendor installed, an automatic review falls back to a fresh read-only session of the same
vendor (marked "not an independent review"); when even that cannot start, needs_lead says nothing independent saw it."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from test_autonomy import record_of  # noqa: E402,F401
from test_diff_attributes_and_cut_1162 import run_with  # noqa: E402

from ccx import delegate, review  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.delegate import Request, compact  # noqa: E402

CFG = {"tiers": {"T1": {"codex": {"model": "gpt-6-luna", "effort": "low"},
                         "claude": {"model": "haiku", "effort": "low"}}}}


def test_same_vendor_candidates_are_the_cheapest_rung_of_the_workers_own_agent():
    only_codex = lambda a: a == "codex"  # noqa: E731
    assert review.reviewers(CFG, "codex", only_codex) == []        # no other vendor: still none (the cross-vendor rule)
    assert review.same_vendor_reviewers(CFG, "codex", only_codex) == [("codex", "gpt-6-luna", "low")]
    assert review.same_vendor_reviewers(CFG, "codex", lambda a: False) == []


def test_the_costlier_also_rungs_are_never_used_for_the_same_vendor_fallback():
    cfg = {"tiers": CFG["tiers"], "review": {"also": ["codex:gpt-6-astra:medium"]}}
    assert review.same_vendor_reviewers(cfg, "codex", lambda a: a == "codex") == [("codex", "gpt-6-luna", "low")]


def test_the_allowlist_still_applies_to_the_same_vendor_fallback():
    cfg = {**CFG, "security": {"allowed_models": ["codex:gpt-6-astra"]}}
    left: list = []
    assert review.same_vendor_reviewers(cfg, "codex", lambda a: a == "codex", unlisted=left) == []
    assert left == ["codex:gpt-6-luna"]


def _compactable(record):
    return {"run_id": "r1", "to": "codex", "tier": "T1", "attempts": [{"model": "m", "effort": "low"}],
            "result": {"status": "done", "summary": "did it"}, "ok": True, "state": "finished", "cwd": "/w",
            "review": record["review"]}


def _review(tmp_path, monkeypatch, cross, same, mode="on"):
    _, run_id, wt = run_with(tmp_path, {"n.py": b"n = 1\n"})
    asked = []

    def reviewer(req, p):
        asked.append((req.to, req.mode))
        return {"ok": True, "agent": req.to, "run_id": "r", "attempts": [],
                "result": {"status": "done", "summary": "REVIEW: pass", "open_questions": []}}
    monkeypatch.setattr(delegate, "run", reviewer)
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: cross)
    monkeypatch.setattr(review, "same_vendor_reviewers", lambda *a, **k: same)
    record = {**record_of(run_id), "review": None,
              "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review=mode), paths(), {}, record, wt,
                      paths().runs / run_id)
    return record, asked


def test_only_one_vendor_installed_is_reviewed_by_a_fresh_read_only_session_of_it(tmp_path, monkeypatch):
    record, asked = _review(tmp_path, monkeypatch, [], [("codex", "gpt-6-luna", "low")])
    assert asked == [("codex", "read")]
    rv = record["review"]
    assert rv["verdict"] == "pass" and rv["independent"] is False and rv["same_vendor"] is True
    assert "same vendor" in rv["note"] and "not an independent" in rv["note"]


def test_another_vendor_is_still_preferred_and_is_independent(tmp_path, monkeypatch):
    record, asked = _review(tmp_path, monkeypatch, [("claude", "haiku", "low")], [("codex", "gpt-6-luna", "low")])
    assert asked == [("claude", "read")] and not record["review"].get("same_vendor")


def test_nothing_to_review_with_says_there_was_no_independent_review(tmp_path, monkeypatch):
    record, asked = _review(tmp_path, monkeypatch, [], [])
    assert asked == [] and record["review"]["verdict"] == "not-run"
    assert record["review"]["error"] == "no reviewer from another vendor installed"
    out = compact(_compactable(record))
    assert "no independent review" in out["needs_lead"]


def test_review_off_still_means_no_review(tmp_path, monkeypatch):
    record, asked = _review(tmp_path, monkeypatch, [], [("codex", "gpt-6-luna", "low")], mode="off")
    assert asked == [] and not record.get("review")


def test_the_same_vendor_review_is_in_the_compact_result(tmp_path, monkeypatch):
    record, _ = _review(tmp_path, monkeypatch, [], [("codex", "gpt-6-luna", "low")])
    rv = compact(_compactable(record))["review"]
    assert rv["independent"] is False and "same vendor" in rv["note"]


def _res(**review_fields):
    return {"run_id": "r1", "status": "done", "ok": True, "check": {"cmd": "pytest -q", "passed": True, "exit": 0},
            "review": {"verdict": "pass", "by": "codex:gpt-6-luna:low", **review_fields}}


def test_the_one_line_receipt_keeps_the_not_independent_mark():
    from ccx import leadview
    out, _ = leadview.render(_res(independent=False, same_vendor=True, note="same vendor"), {})
    assert out["review"].get("independent") is False and out["review"].get("note") == "same vendor"
    assert leadview.clean(_res(independent=False)) is False
    assert leadview.clean(_res()) is True


def test_a_same_vendor_pass_is_not_independent_evidence_for_the_headline():
    from ccx import leadview
    weak = _res(independent=False)
    weak["check"] = {"cmd": "pytest -q", "passed": True, "exit": 0, "weak": True}
    assert leadview.receipt_headline(weak) == "UNVERIFIED"
    other = _res()
    other["check"] = weak["check"]
    assert leadview.receipt_headline(other) == "DONE"


def test_a_same_vendor_pass_does_not_stand_in_for_the_self_checked_warning():
    from ccx.coverage import reviewed_ok
    assert reviewed_ok({"review": {"self_checked": True, "verdict": "pass"}}) is True
    assert reviewed_ok({"review": {"self_checked": True, "verdict": "pass", "independent": False}}) is False


def test_a_failed_same_vendor_review_reports_needs_lead(tmp_path, monkeypatch):
    _, run_id, wt = run_with(tmp_path, {"n.py": b"n = 1\n"})
    monkeypatch.setattr(delegate, "run", lambda req, p: {"ok": False, "run_id": "r", "attempts": [], "error": "quota"})
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [])
    monkeypatch.setattr(review, "same_vendor_reviewers", lambda *a, **k: [("codex", "gpt-6-luna", "low")])
    record = {**record_of(run_id), "review": None,
              "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review="on"), paths(), {}, record, wt,
                      paths().runs / run_id)
    assert record["review"]["verdict"] == "not-run"
    out = compact(_compactable(record))
    assert "no independent review" in out["needs_lead"]


def test_the_no_independent_review_line_is_added_to_an_earlier_needs_lead():
    rec = _compactable({"review": {"verdict": "not-run", "error": "no reviewer from another vendor installed"}})
    rec.update(kind="check_baseline_failed")
    out = compact(rec)
    assert "no independent review" in out["needs_lead"] and "check_baseline_failed" in out["needs_lead"]


def test_the_fallback_says_when_the_allowlist_blocked_the_other_vendors(tmp_path, monkeypatch):
    def blocked(cfg, worker, installed, *a, unlisted=None, **k):
        unlisted.append("claude:haiku")
        return []
    monkeypatch.setattr(review, "reviewers", blocked)
    _, run_id, wt = run_with(tmp_path, {"n.py": b"n = 1\n"})
    monkeypatch.setattr(delegate, "run", lambda req, p: {"ok": True, "agent": req.to, "run_id": "r", "attempts": [],
                                                       "result": {"status": "done", "summary": "REVIEW: pass",
                                                                  "open_questions": []}})
    monkeypatch.setattr(review, "same_vendor_reviewers", lambda *a, **k: [("codex", "gpt-6-luna", "low")])
    record = {**record_of(run_id), "review": None,
              "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review="on"), paths(), {}, record, wt,
                      paths().runs / run_id)
    assert "security.allowed_models" in record["review"]["note"] and "claude:haiku" in record["review"]["note"]


# ---- a same-vendor pass is never the independent review an automatic merge, a verdict or an accept needs ----

def test_review_status_is_not_passed_for_a_same_vendor_pass():
    from ccx.assessment import review_status
    assert review_status({"review": {"verdict": "pass"}}) == "passed"
    assert review_status({"review": {"verdict": "pass", "independent": False}}) == "not-independent"
    assert review_status({"review": {"verdict": "issues", "independent": False}}) == "issues"


def test_l2_does_not_merge_on_a_same_vendor_review(tmp_path):
    from test_autonomy import L2, git, repo_with_run
    from test_autonomy_merge_commits import edit_record
    from ccx import automerge
    repo, run_id = repo_with_run(tmp_path)
    edit_record(run_id, review={"verdict": "pass", "by": "codex:gpt-6-luna:low", "independent": False})
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("same vendor" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_same_vendor_pass_is_no_review_evidence_for_the_soft_verdict_or_accept():
    from ccx.assessment import assess
    rec = {"run_id": "r", "state": "finished", "ok": True, "kind": "ok", "result": {"status": "done"},
           "check": {"cmd": "pytest -q", "passed": True, "exit": 0},
           "review": {"verdict": "pass", "independent": False}}
    assert assess(rec)["review"] == "not-independent"
