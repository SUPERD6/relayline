"""A review cannot pass with outstanding findings (#1392)."""
import pytest

from ccx import assessment, review


def test_must_overrides_pass_summary():
    must = "[must] a.py:3 — wrong result for zero"
    result = review.verdict({"summary": "REVIEW: pass", "open_questions": [must]})
    assert result["verdict"] == "issues"
    assert result["issues"] == [must]


def test_note_does_not_clear_untagged_issue():
    issue = "a.py:3 — wrong result for zero"
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": [issue, "[note] naming"]})
    assert result["verdict"] == "issues"
    assert result["issues"] == [issue]


@pytest.mark.parametrize("field", ["issues", "issues_full"])
def test_saved_pass_with_must_is_not_passed(field):
    saved = {"verdict": "pass", field: ["[must] a.py:3 — wrong result for zero"]}
    assert assessment.review_status({"review": saved}) == "issues"


@pytest.mark.parametrize("summary,items", [
    ("REVIEW: issues", ["[note] naming", "[note] style"]),
    ("REVIEW: pass", []),
])
def test_notes_only_or_clean_pass(summary, items):
    result = review.verdict({"summary": summary, "open_questions": items})
    assert result["verdict"] == "pass"
    assert result["issues"] == []
    assert assessment.review_status({"review": result}) == "passed"
