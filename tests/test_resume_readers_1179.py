"""Review, undo and queue readers of resumed_from on disk (#1179)."""
import json
from types import SimpleNamespace

import pytest

from ccx import daily_quota, queue, review, review_task, workspace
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


def recover_fix(p, fix, monkeypatch, *, finished=False, earlier_failure=True):
    root = p.hub.parent / "project"
    root.mkdir()
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.setattr(workqueue, "load_config", lambda p: {"defaults": {"queue_failure_limit": 2}})
    # Stop before dispatch. Check which pieces the scheduler could take from the queue on disk.
    monkeypatch.setattr(workqueue, "_refill", lambda *args: None)
    item = queue.add(root, "piece", "look at this", mode="read")["id"]
    queue.update(root, item, status="doing", live="7")
    common = {"label": f"q:{item}", "cwd": str(root), "to": "codex", "mode": "read", "ok": False}
    first = [{"kind": "error", "error": "first"}] if earlier_failure else []
    original = {**common, "ts": 1, "run_id": "7", "state": "finished", "kind": "review_issues",
                "attempts": [*first, {"kind": "ok"}]}
    latest = {**common, **fix, "ts": 2, "session_id": "s", "state": "finished" if finished else "interrupted",
              "kind": "error" if finished else "interrupted", "attempts": [{"kind": "error", "error": "second"}]}
    for rec in (original, latest):
        (p.runs / rec["run_id"] / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    args = SimpleNamespace(q_cmd="resume", caller="test", max=1, lanes=0, nod=finished)
    out, _ = workqueue._locked_run(args, root)
    return queue.load(root), out["results"]


@pytest.mark.parametrize("finished", [False, True], ids=["cut-off", "finished"])
def test_recovery_does_not_retry_a_fix_with_unknown_earlier_tries(broken, monkeypatch, finished):
    p, middle, _ = broken
    q, rows = recover_fix(p, middle, monkeypatch, finished=finished)
    assert not queue.ready(q)
    item = q["items"][q["order"][0]]
    assert item["status"] == "failed" and not item["resume"]
    assert item["failures"] == 1  # only the failure we can attribute, no invented failures to reach the cap
    assert "resumed_from" in item["summary"] and "resumed_from" in rows[0]["summary"]
    assert "retry" not in rows[0]


def test_a_known_review_parent_still_allows_a_remaining_try(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, _ = recover_fix(p, {**middle, "review_of": "7"}, monkeypatch, earlier_failure=False)
    assert [it["failures"] for it in queue.ready(q)] == [1]


def test_recovery_counts_both_failures_with_a_valid_link(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, "7")
    q, _ = recover_fix(p, middle, monkeypatch)
    item = q["items"][q["order"][0]]
    assert item["status"] == "failed" and item["failures"] == 2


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


def test_undo_names_the_running_job_even_when_its_own_link_is_bad(broken):
    p, middle, _ = broken
    running(p, middle)
    out = workspace.undo(p, "7", apply=True)
    assert not out["applied"] and out.get("running") == "middle"
    assert "resumed_from" in out["refused"] and "10 minutes" not in out["refused"]
    assert "unreadable" not in out and workspace.undo_exit(out) == 2


def test_an_unreadable_neighbour_cannot_hide_the_running_job_with_a_bad_link(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    running(p, middle)
    other = p.runs / "other"
    other.mkdir()
    (other / "run.json").write_text("{", encoding="utf-8")
    (other / "beat").write_text("1", encoding="utf-8")
    # The unreadable record is seen first, independent of filesystem order.
    folder = type(p.runs)
    iterdir = folder.iterdir
    monkeypatch.setattr(folder, "iterdir", lambda d: iter([other, d / "middle"]) if d == p.runs else iterdir(d))
    out = workspace.undo(p, "7", apply=True)
    assert out.get("running") == "middle" and "10 minutes" not in out["refused"]


def test_undo_names_the_record_holding_the_bad_link(tmp_path):
    p, middle, _ = chain(tmp_path, {"bad": 1})
    live = p.runs / "latest"
    live.mkdir()
    (live / "run.json").write_text(
        json.dumps({"run_id": "latest", "state": "running", "resumed_from": middle["run_id"]}),
        encoding="utf-8")
    assert workspace.chain_running(p, "7") == ("latest", "middle")
    assert workspace.chain_running(p, "middle") == ("latest", None)
    out = workspace.undo(p, "7", apply=True)
    assert out["running"] == "latest" and "middle" in out["refused"] and "resumed_from" in out["refused"]


def following(p, rec, count, **last):
    for i in range(1, count + 1):
        folder = p.runs / f"link{i}"
        folder.mkdir()
        rec = {"run_id": folder.name, "resumed_from": rec["run_id"]}
        if i == count:
            rec.update(last)
        (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    return rec


def test_undo_checks_the_last_link_read_at_the_six_run_limit(broken):
    p, middle, _ = broken
    following(p, middle, 6, state="running")
    assert workspace.chain_running(p, "7") == ("link6", "middle")
    out = workspace.undo(p, "7", apply=True)
    assert not out["applied"] and out["running"] == "link6" and "middle" in out["refused"]


def test_quota_checks_the_last_link_read_at_the_twenty_run_limit(broken):
    p, middle, _ = broken
    latest = following(p, middle, 20, quota_fallback={"from": "codex"})
    assert not daily_quota._is_new_root(p, latest)
    assert daily_quota._is_new_root(p, {**latest, "quota_stop": True})


def test_a_valid_link_at_the_limit_does_not_extend_the_search(tmp_path):
    p, middle, _ = chain(tmp_path, "7")
    (p.runs / "7" / "run.json").write_text('{"run_id": "7", "quota_stop": true}', encoding="utf-8")
    latest = following(p, middle, 20, state="running", quota_fallback={"from": "codex"})
    assert workspace.chain_running(p, "link14") == ("link20", None)
    assert workspace.chain_running(p, "link13") is None
    assert daily_quota._is_new_root(p, latest)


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
