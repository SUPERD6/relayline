"""Review, undo and queue readers of resumed_from on disk (#1179)."""
import json

import pytest

from ccx import daily_quota, review, review_task, workspace
from ccx.commands import workqueue
from ccx.config import Paths
from ccx.request import Request


@pytest.fixture(params=[7, ["7"], {"id": "7"}, 0, [], {}, "middle/../7"],
                ids=["number", "list", "object", "zero", "empty-list", "empty-object", "path"])
def broken(tmp_path, request):
    return chain(tmp_path, request.param)


def chain(tmp_path, parent):
    # A real "7" exists. Neither converting 7 to text nor following a path to it is safe.
    p = Paths(tmp_path / "hub")
    first = p.runs / "7"
    first.mkdir(parents=True)
    (first / "run.json").write_text('{"run_id": "7", "user_task": "original task"}', encoding="utf-8")
    (first / "brief.md").write_text("original brief", encoding="utf-8")
    (first / "undo.json").write_text('{"base": "original"}', encoding="utf-8")
    middle = {"run_id": "middle", "resumed_from": parent, "review_round": 1}
    (p.runs / "middle").mkdir()
    (p.runs / "middle" / "run.json").write_text(json.dumps(middle), encoding="utf-8")
    fix = Request(to="codex", brief="fix the issues", review_round=1, resume_run="middle")
    return p, middle, fix


def test_snapshot_stops_at_the_bad_link(broken):
    p, middle, _ = broken
    assert workspace.run_snapshot(p, middle) is None


def test_assigned_task_marks_the_incomplete_source(broken):
    p, _, fix = broken
    task, source = review_task.assigned_task(p, fix, {})
    assert task == "fix the issues"
    assert "resumed_from" in source


def test_find_task_warns_that_the_first_task_is_unknown(broken):
    p, _, fix = broken
    task, why = review_task.find_task(p, fix)
    assert task == "fix the issues"
    assert why and "resumed_from" in why and "not known" in why


def test_task_for_review_keeps_the_fix_brief(broken):
    p, _, fix = broken
    assert review_task.task_for_review(p, fix) == "fix the issues"


def test_pending_fix_does_not_count_an_unrelated_run(broken):
    p, middle, _ = broken
    assert workqueue._fixed(p, middle) is None
    assert workqueue._fixed(p, {**middle, "review_of": "7"})["run_id"] == "7"


def test_a_review_cannot_claim_a_complete_change_list_or_start(broken):
    p, middle, _ = broken
    record = {**middle, "result": {"files_changed": ["here.py"]}}
    assert review.own_words(p, record) == ({"here.py"}, False, False)
    assert review_task.first_commit(p, record, {"head": "near"}) == ("near", "middle")


def running(p, middle):
    (p.runs / "middle" / "run.json").write_text(
        json.dumps({**middle, "state": "running"}), encoding="utf-8")


def test_an_unknown_live_parent_blocks_undo_without_lending_it_an_id(broken):
    p, middle, _ = broken
    running(p, middle)
    assert workspace.chain_running(p, "7") == ("middle", "middle")
    assert workspace.chain_running(p, "other") == ("middle", "middle")


def test_undo_names_the_record_holding_the_bad_link(tmp_path):
    p, middle, _ = chain(tmp_path, {"bad": 1})
    live = p.runs / "latest"
    live.mkdir()
    (live / "run.json").write_text(
        json.dumps({"run_id": "latest", "state": "running", "resumed_from": middle["run_id"]}),
        encoding="utf-8")
    assert workspace.chain_running(p, "7") == ("latest", "middle")
    assert workspace.chain_running(p, "middle") == ("latest", None)


def test_quota_does_not_count_an_unreadable_link_as_a_root_or_a_live_resume(broken):
    p, middle, _ = broken
    running(p, middle)
    assert not daily_quota._is_new_root(p, middle)
    assert daily_quota._is_new_root(p, {**middle, "quota_stop": True})
    assert daily_quota._running_resumes(p, {}) == {}


def test_readers_follow_a_valid_resume(tmp_path):
    p, middle, fix = chain(tmp_path, "7")
    assert workspace.run_snapshot(p, middle) == {"base": "original", "began_in": "7"}
    assert review_task.assigned_task(p, fix, {}) == ("original task", "user_task (resumed run.json)")
    assert review_task.find_task(p, fix) == ("original brief", None)
    assert review_task.task_for_review(p, fix) == "original brief"
    assert workqueue._fixed(p, middle)["run_id"] == "7"
    running(p, middle)
    assert workspace.chain_running(p, "7") == ("middle", None)
    assert workspace.chain_running(p, "other") is None
    assert daily_quota._running_resumes(p, {}) == {"7": ["middle"]}
    assert daily_quota._is_new_root(p, middle)
    assert review_task.first_commit(p, middle, {"head": "near"}) == ("near", "")


def test_a_nearer_brief_survives_a_broken_user_task_search(tmp_path):
    p, middle, fix = chain(tmp_path, 7)
    folder = p.runs / "middle"
    (folder / "brief.md").write_text("nearer brief", encoding="utf-8")
    (folder / "undo.json").write_text('{"base": "nearer"}', encoding="utf-8")
    assert workspace.run_snapshot(p, middle)["base"] == "nearer"
    assert review_task.find_task(p, fix) == ("nearer brief", None)
    task, source = review_task.assigned_task(p, fix, {})
    assert task == "nearer brief"
    assert "resumed_from" in source


def test_find_task_notices_a_bad_link_in_the_last_record_it_reads(tmp_path):
    p, _, fix = chain(tmp_path, 7)
    for i in range(4):
        folder = p.runs / f"r{i}"
        folder.mkdir()
        (folder / "run.json").write_text(json.dumps({"resumed_from": fix.resume_run}), encoding="utf-8")
        fix.resume_run = folder.name
    task, why = review_task.find_task(p, fix)
    assert task == "fix the issues"
    assert why and "resumed_from" in why
