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
    "(1) [must] a.py:3 — bug",
    "– [must] a.py:3 — bug",
    "- [ ] [must] a.py:3 — bug",
    "REVIEW: issues, **[must]** a.py:3 — bug",
    "[must] (out of scope) no lock\n[must] a.py:3 — bug",
    "[note] style\n[must] a.py:3 — bug",
    "two things:\n- [must] a.py:3 — bug",
])
def test_must_counts_however_its_line_starts(summary, item):
    result = review.verdict({"summary": summary, "open_questions": [item]})
    assert (result["verdict"], result["issues"]) == ("issues", ["[must] a.py:3 — bug"])


@pytest.mark.parametrize("summary", ["REVIEW: pass\n[must] a.py:3 — bug", "REVIEW: issues [must] a.py:3 — bug"])
def test_must_only_in_the_summary_counts(summary):
    result = review.verdict({"summary": summary, "open_questions": []})
    assert (result["verdict"], result["issues"]) == ("issues", ["[must] a.py:3 — bug"])


def test_must_in_the_summary_keeps_the_listed_problems():
    result = review.verdict({"summary": "REVIEW: issues\n[must] a.py:3 — bug",
                             "open_questions": ["b.py:9 — returns None", "[note] style"]})
    assert result["issues"] == ["[must] a.py:3 — bug", "b.py:9 — returns None"]


@pytest.mark.parametrize("summary", ["REVIEW: pass\n[must] a.py:3 — bug", "REVIEW: issues\n[must] a.py:3 — bug"])
def test_out_of_scope_item_does_not_hide_the_summary(summary):
    result = review.verdict({"summary": summary, "open_questions": ["[must] (out of scope) no lock"]})
    assert (result["verdict"], result["issues"]) == ("issues", ["[must] a.py:3 — bug"])


def test_problem_above_tagged_notes_is_kept():
    item = "a.py:3 — the loop skips the last row.\n\nNotes:\n- [note] naming"
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": [item]})
    assert result["verdict"] == "issues" and "skips the last row" in result["issues"][0]


@pytest.mark.parametrize("summary,items", [
    ("REVIEW: pass — no [must] items", []),
    ("REVIEW: pass\n[must] none", []),
    ("REVIEW: pass", ["[must] none", "[note] style"]),
    ("REVIEW: pass — [must] from the first review is fixed", []),
])
def test_saying_there_is_no_must_is_no_must(summary, items):
    assert review.verdict({"summary": summary, "open_questions": items})["verdict"] == "pass"


def test_must_keeps_its_own_lines_and_code_marks():
    must = "[must] `f` is wrong\n[note] seen with f(0)"
    assert review.verdict({"summary": "REVIEW: pass", "open_questions": [must]})["issues"] == [must]


@pytest.mark.parametrize("first", ["**REVIEW: issues**", "REVIEW: pass.", "**[note]** naming",
                                   "[note] there are no [must] items"])
def test_formatted_review_lines_and_notes_are_no_problem(first):
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": [first, "[note] style"]})
    assert (result["verdict"], result["issues"]) == ("pass", [])


@pytest.mark.parametrize("item,kept", [
    ("REVIEW: issues — the loop is off by one", "the loop is off by one"),
    ("REVIEW: pass on the API, but the loop is off by one", "REVIEW: pass on the API, but the loop is off by one"),
    ("Review pass over the rows skips the last one", "Review pass over the rows skips the last one"),
])
def test_problem_on_the_review_line_is_kept(item, kept):
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": [item, "[note] style"]})
    assert (result["verdict"], result["issues"]) == ("issues", [kept])


@pytest.mark.parametrize("items", [
    ["a.py:3 — the loop skips the last row\n[must] b.py:1 — returns None"],
    ["a.py:3 — the loop skips the last row", "[must] b.py:1 — returns None", "[note] naming"],
])
def test_an_untagged_problem_beside_a_must_is_kept_as_a_note(items):
    """#1437: only the [must] starts a fix round, as the reviewer was told; the other problem is not lost."""
    result = review.verdict({"summary": "REVIEW: issues", "open_questions": items})
    assert (result["verdict"], result["issues"]) == ("issues", ["[must] b.py:1 — returns None"])
    assert result["notes"] == ["a.py:3 — the loop skips the last row"]
