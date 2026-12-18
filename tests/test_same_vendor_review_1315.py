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


def test_a_model_other_than_the_workers_goes_first():
    cfg = {"tiers": CFG["tiers"], "review": {"also": ["codex:gpt-6-astra:medium"]}}
    got = review.same_vendor_reviewers(cfg, "codex", lambda a: a == "codex", worker_model="gpt-6-luna")
    assert got[0] == ("codex", "gpt-6-astra", "medium") and ("codex", "gpt-6-luna", "low") in got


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
        return {"ok": True, "run_id": "r", "attempts": [], "result": {"status": "done", "summary": "REVIEW: pass",
                                                                      "open_questions": []}}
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
