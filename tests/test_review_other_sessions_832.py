"""#832: in a folder shared with another session, the review is told which changed files the agent did not name, so that
their mere presence is not called out of scope. They stay in the diff."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_diff_attributes_and_cut_1162 import run_with  # noqa: E402

from ccx import review  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.delegate import Request  # noqa: E402

SAID = "The agent did not name these files among those it changed: "


def _brief(tmp_path, monkeypatch, claimed, *, shared=True, **record):
    """What the reviewer is given for a run that left mine.py and other_session.json."""
    _, run_id, wt = run_with(tmp_path, {"mine.py": b"n = 1\n", "other_session.json": b"{}\n"})
    asked = []

    def reviewer(req, p):
        asked.append(req.brief)
        return {"ok": True, "agent": req.to, "run_id": "r", "attempts": [],
                "result": {"status": "done", "summary": "REVIEW: pass", "open_questions": []}}

    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])
    if shared:                                   # the helper's run has a worktree of its own
        monkeypatch.setattr(review, "worktree_repo", lambda *a, **k: None)
    rec = {"run_id": run_id, "to": "codex", "agent": "codex", "attempts": [], "ok": True, "cwd": str(wt), "review": None,
           "result": {"status": "done", "summary": "s", "files_changed": claimed}, **record}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review="on"), paths(), {}, rec, wt,
                      paths().runs / run_id, run_agent=reviewer)
    assert rec["review"]["verdict"] == "pass" and len(asked) == 1
    assert "+++ b/mine.py" in asked[0] and "+++ b/other_session.json" in asked[0]        # nothing leaves the diff
    return asked[0]


def _named(brief):
    return brief.split(SAID)[1].split(". The folder is shared")[0] if SAID in brief else None


def test_a_file_the_agent_did_not_name_is_told_apart(tmp_path, monkeypatch):
    b = _brief(tmp_path, monkeypatch, ["mine.py"])
    assert _named(b) == "other_session.json"
    assert "that alone is no [must]" in b
    assert b.index("+++ b/other_session.json") < b.index(SAID) < b.index("## Checks")


def test_nothing_is_said_when_every_file_was_named(tmp_path, monkeypatch):
    assert _named(_brief(tmp_path, monkeypatch, ["mine.py", "other_session.json"])) is None


@pytest.mark.parametrize("claimed, told", [(None, None), ([], "mine.py, other_session.json")], ids=["no list", "none"])
def test_an_agent_that_gives_no_list_at_all_is_not_told_apart(tmp_path, monkeypatch, claimed, told):
    assert _named(_brief(tmp_path, monkeypatch, claimed)) == told


def test_nothing_is_said_in_a_worktree_of_its_own(tmp_path, monkeypatch):
    assert _named(_brief(tmp_path, monkeypatch, ["mine.py"], shared=False)) is None


def test_what_the_run_before_it_named_counts(tmp_path, monkeypatch):
    """A fix round names only what it fixed; the change under review is that of both runs."""
    first = paths().runs / "20261223-000000-aaaa"
    first.mkdir(parents=True)
    (first / "run.json").write_text(json.dumps({"run_id": first.name, "to": "codex", "attempts": [],
                                                "result": {"files_changed": ["mine.py"]}}), encoding="utf-8")
    assert _named(_brief(tmp_path, monkeypatch, [], resumed_from=first.name)) == "other_session.json"
    rec = {"run_id": "r", "result": {}, "resumed_from": first.name}         # what this run changed nobody can say
    assert review.not_named(paths(), rec, tmp_path, ["mine.py", "fix.py"]) == []


def test_a_run_before_it_that_is_gone_does_not_stop_the_review(tmp_path, monkeypatch):
    assert _named(_brief(tmp_path, monkeypatch, ["mine.py"], resumed_from="gone")) == "other_session.json"


A = {"agent": "codex", "session_id": "s1"}
B = {"agent": "claude", "session_id": "s2"}


@pytest.mark.parametrize("attempts, told", [
    ([A, B], None), ([A, {**A, "session_id": "s3"}], None),       # nobody can say what the first one changed
    ([{**A, "contributed": False}, B], "other_session.json"), ([A, A], "other_session.json"), ([B], "other_session.json"),
], ids=["another agent", "a new session", "changed nothing", "the same session", "one"])
def test_after_a_takeover_nothing_is_called_somebody_else_s(tmp_path, monkeypatch, attempts, told):
    """The one that was stopped in the middle gave no list: its files belong to this job."""
    assert _named(_brief(tmp_path, monkeypatch, ["mine.py"], attempts=attempts)) == told


def test_nor_in_the_fix_round_after_it(tmp_path):
    first = paths().runs / "20261223-000000-bbbb"
    first.mkdir(parents=True)
    (first / "run.json").write_text(json.dumps({"run_id": first.name, "attempts": [A, B],
                                                "result": {"files_changed": ["mine.py"]}}), encoding="utf-8")
    rec = {"run_id": "r", "attempts": [B], "result": {"files_changed": []}, "resumed_from": first.name}
    assert review.not_named(paths(), rec, tmp_path, ["mine.py", "half.py"]) == []


@pytest.mark.parametrize("claimed", ["/home/x/project/pkg/a.py", "D:\\project\\pkg\\a.py", "./pkg/a.py", "a.py"])
def test_a_name_written_another_way_is_the_same_file(tmp_path, monkeypatch, claimed):
    rec = {"run_id": "r", "result": {"files_changed": [claimed]}}
    assert review.not_named(paths(), rec, tmp_path, ["pkg/a.py", "pkg/data.py"]) == ["pkg/data.py"]


def test_a_long_list_is_cut_and_a_fix_round_s_brief_says_it_too():
    names = [f"f{i}.json" for i in range(25)]
    b = review.brief("r", "t", "s", "+x", 12000, others=names, focus={"issues": ["[must] a"], "delta": "+y"})
    assert _named(b).endswith("f19.json and 5 more")
