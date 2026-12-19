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


@pytest.mark.parametrize("summary", ["REVIEW: pass", "REVIEW: issues", "looked at it"])
@pytest.mark.parametrize("item", [
    "REVIEW: issues [must] a.py:3 — bug",
    "- **[must]** a.py:3 — bug",
    "1. `[must]` a.py:3 — bug",
    "[note] style\n[must] a.py:3 — bug",
    "two things:\n- [must] a.py:3 — bug",
])
def test_must_counts_however_its_line_starts(summary, item):
    result = review.verdict({"summary": summary, "open_questions": [item]})
    assert (result["verdict"], result["issues"]) == ("issues", ["[must] a.py:3 — bug"])


def test_must_keeps_its_own_lines_and_code_marks():
    must = "[must] `f` is wrong\n[note] seen with f(0)"
    assert review.verdict({"summary": "REVIEW: pass", "open_questions": [must]})["issues"] == [must]


@pytest.mark.parametrize("first", ["**REVIEW: issues**", "REVIEW: pass.", "REVIEW: pass — fine", "**[note]** naming",
                                   "[note] there are no [must] items"])
def test_formatted_review_lines_and_notes_are_no_problem(first):
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": [first, "[note] style"]})
    assert (result["verdict"], result["issues"]) == ("pass", [])


def test_problem_after_the_review_line_is_kept():
    result = review.verdict({"summary": "REVIEW: issues",
                             "open_questions": ["REVIEW: issues — the loop is off by one", "[note] style"]})
    assert (result["verdict"], result["issues"]) == ("issues", ["the loop is off by one"])
