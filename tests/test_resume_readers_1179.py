"""Review, undo and queue readers of resumed_from on disk (#1179)."""
import json
import os
import time
from types import SimpleNamespace

import pytest

from ccx import daily_quota, delegate, events, folderhold, jobcost, joblimits, ledger, queue, review, review_task, sessionguard, workspace
from ccx.commands import carry_on, workqueue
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


def test_carry_on_never_reads_an_invalid_parent(broken, monkeypatch):
    p, middle, _ = broken
    # A valid first hop brings us to the damaged link. A path like middle/../7
    # would lead to a different task, even though the file exists.
    prev = {"run_id": "latest", "cwd": str(p.hub.parent), "resumed_from": middle["run_id"]}
    (p.runs / "7" / "run.json").write_text(
        json.dumps({"run_id": "7", "route": {"carried_on": {"session": "other"}}}), encoding="utf-8")

    def unexpected(*args):
        pytest.fail("took the folder for an unrelated task")

    monkeypatch.setattr(carry_on, "_folder", unexpected)
    with carry_on.resumed(p, SimpleNamespace(), prev):
        pass


def damaged_ancestor(tmp_path, damage="", **extra):
    p, cwd = Paths(tmp_path / "hub"), tmp_path / "project"
    cwd.mkdir()
    folder = p.runs / (time.strftime("%Y%m%d") + "-120000-abcd")
    folder.mkdir(parents=True)
    rec = {"run_id": folder.name, "cwd": str(cwd), "mode": "write", "ts": time.time(), "attempts": [{"agent": "codex"}],
           "started_by": {"who": "line"}, "state": "finished", "ok": True, "kind": "ok", "result": {"status": "done"}, **extra}
    (folder / "beat").touch()
    assert ledger.claim_final(folder, "stop" if damage == "stopped" else "run")
    ledger.write_record(folder, rec)
    if damage == "marker-only":
        (folder / "final.row").touch()
    elif damage != "event-only":
        ledger.append(p, rec if damage == "legacy" else {**rec, "agent_over": True})
    if damage == "bad-flag":
        row, = ledger.rows(p)
        p.ledger.write_text(json.dumps({**row, "agent_over": 1}) + "\n", encoding="utf-8")
    if damage == "new-heartbeat":
        later = (folder / "final.row").stat().st_mtime + 5
        os.utime(folder / "beat", (later, later))
    if damage == "conflict":
        events.append(folder, "end", "ccx", {"state": "interrupted", "ok": False})
    (folder / "run.json").write_text("{", encoding="utf-8")
    prev = {"run_id": "latest", "cwd": str(cwd), "mode": "write", "resumed_from": folder.name, "job_limits": {}}
    return p, cwd, prev


@pytest.mark.parametrize("preflight", [False, True])
def test_finished_damaged_ancestor_does_not_block_the_folder_lock(tmp_path, preflight):
    p, cwd, prev = damaged_ancestor(tmp_path)
    # Only this resume can account for the ancestor. An unrelated job still sees the damaged record.
    assert prev["resumed_from"] in folderhold.at_work(p, cwd)
    with carry_on.resumed(p, SimpleNamespace(), prev, only_look=preflight):
        assert (folderhold._key(cwd) in sessionguard._sessions) is not preflight
    assert not sessionguard._sessions


@pytest.mark.parametrize("preflight", [False, True])
@pytest.mark.parametrize("damage", ["event-only", "marker-only", "stopped", "new-heartbeat", "conflict", "legacy", "bad-flag"])
def test_uncertain_ancestor_still_blocks_writing(tmp_path, preflight, damage):
    p, _, prev = damaged_ancestor(tmp_path, damage)
    with pytest.raises(delegate.SessionBusy, match=prev["resumed_from"]):
        with carry_on.resumed(p, SimpleNamespace(), prev, only_look=preflight):
            pytest.fail("the ancestor may still be writing")
    assert not sessionguard._sessions


@pytest.mark.parametrize("preflight", [False, True])
def test_the_last_exit_does_not_clear_an_earlier_attempt(tmp_path, preflight):
    # The closing process scan can see the last launch only. The first
    # attempt's unreadable child would not appear in the second tree.
    attempts = [{"agent": "codex", "ok": False}, {"agent": "codex", "ok": True}]
    p, _, prev = damaged_ancestor(tmp_path, attempts=attempts)
    with pytest.raises(delegate.SessionBusy, match=prev["resumed_from"]):
        with carry_on.resumed(p, SimpleNamespace(), prev, only_look=preflight):
            pytest.fail("earlier attempts do not have their own exit evidence")
    assert not sessionguard._sessions
    assert "agent_over" not in next(iter(ledger.rows(p)))


@pytest.mark.parametrize("extra", [
    {"pid": 42},
    {"agent_running": [{"pid": 42, "name": "private-name"}]},
    {"attempts": [{"left_running": [{"pid": 42, "name": "private-name"}]}, {"agent": "codex"}]},
    {"attempts": [{"tree_job": "private-name"}]},
    {"attempts": [None, {"agent": "codex"}]},
    {"check": {"tree_job": "private-name"}},
    {"checks": [{"tree_job": "private-name"}, {"passed": True}]},
    {"checks": [None]},
    {"checks": 1},
    {"work_left": [{"left_running": [{"pid": 42, "name": "private-name"}]}]},
])
def test_no_clearance_when_a_successful_run_may_have_left_work(tmp_path, extra):
    p, cwd, prev = damaged_ancestor(tmp_path, **extra)
    row, = ledger.rows(p)
    assert "private-name" not in json.dumps(row)
    assert "agent_over" not in row
    assert prev["resumed_from"] in (folderhold.at_work(p, cwd, damaged_parent=prev["resumed_from"]) or "")


@pytest.mark.parametrize("preflight", [False, True])
@pytest.mark.parametrize("unknown", [False, True])
def test_finished_damaged_ancestor_cannot_hide_another_writer(tmp_path, preflight, unknown):
    p, cwd, prev = damaged_ancestor(tmp_path)
    other = p.runs / (time.strftime("%Y%m%d") + "-110000-aaaa")  # scanned after the ancestor
    other.mkdir()
    live = {"run_id": other.name, "host": "elsewhere", "cwd": str(cwd), "mode": "write", "state": "running"}
    (other / "run.json").write_text("{" if unknown else json.dumps(live), encoding="utf-8")
    with pytest.raises(delegate.SessionBusy, match=other.name):
        with carry_on.resumed(p, SimpleNamespace(), prev, only_look=preflight):
            pytest.fail("missed a second writer")
    assert not sessionguard._sessions


def test_an_invalid_parent_is_not_billed_as_another_job(broken):
    p, middle, _ = broken
    found, first = jobcost.runs(p, middle)
    assert set(found) == {"middle"}
    assert first == {"middle": None}
    assert set(jobcost.in_its_folder(p, middle)) == {"middle"}
    cost = jobcost.before(p, middle)
    assert cost["chain_unknown"] > 0
    assert cost["chain_unread"] > 0


def test_cost_reader_keeps_known_history_and_an_ordinary_root(tmp_path):
    p, middle, _ = chain(tmp_path, "7")
    found, first = jobcost.runs(p, middle)
    assert set(found) == {"7", "middle"}
    assert first == {"7": None}
    assert jobcost.before(p, middle)["chain_unknown"] == 0
    assert jobcost.before(p, middle)["chain_unread"] == 0


def test_a_bad_link_keeps_the_recorded_subtotal_but_not_a_session_guess(broken):
    p, middle, _ = broken
    middle.update(cap_chain={"usd": 1.5, "tokens": 250, "cache_reads": 10},
                  resume_chain=1, route={"carried_on": {"session": "same"}})
    (p.runs / "middle" / "run.json").write_text(json.dumps(middle), encoding="utf-8")
    rows = [{"run_id": "7", "session_id": "same", "ts": 1}, {**middle, "session_id": "same", "ts": 2}]
    assert set(jobcost.whole(p, rows)) == {"7", "middle"}
    assert jobcost.root(p, middle) == "middle"
    assert jobcost.before(p, middle) == {
        "chain_usd": 1.5, "chain_tokens": 250, "chain_cache_reads": 10,
        "chain_unknown": 1, "chain_unread": 1,
    }
    assert set(jobcost.past_damaged(p, {"middle": middle}, [middle["resumed_from"]])) == {"middle"}


@pytest.mark.parametrize("newer,expected", [
    ({}, 1.7),
    ({"cap_chain": {"tokens": 250}}, 1.7),
    ({"cap_chain": {"usd": 2.0}}, 2.2),  # use the newer subtotal once when present
])
def test_legacy_subtotal_at_a_bad_link_still_stops_a_spent_job(tmp_path, newer, expected):
    p, middle, _ = chain(tmp_path, [])
    middle.update(review_of="7", max_usd_chain=[1.5, 0], max_usd_cap=1.6,
                  attempts=[{"kind": "ok", "ae_usd": 0.2}], **newer)
    cost = jobcost.before(p, middle)
    assert cost["chain_usd"] == pytest.approx(expected)
    assert cost["chain_unknown"] == cost["chain_unread"] == 1
    with pytest.raises(jobcost.JobSpent, match="unknown"):
        jobcost.take_over(p, Request(to="codex", brief="again"), middle)


@pytest.mark.parametrize("empty", [None, ""])
def test_a_missing_parent_or_a_new_job_is_not_a_broken_resume(tmp_path, empty):
    p, middle, _ = chain(tmp_path, empty)
    for row in (middle, {**middle, "continued": True, "resumed_from": "middle/../7"}):
        assert jobcost.before(p, row)["chain_unknown"] == 0
        assert jobcost.before(p, row)["chain_unread"] == 0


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
    (p.runs / "7" / "run.json").write_text('{"run_id":"7","attempts":[{"kind":"ok"}]}', encoding="utf-8")
    assert workqueue._fixed(p, middle) is None
    assert workqueue._fixed(p, {**middle, "review_of": "7"})["run_id"] == "7"


def recover_fix(p, fix, monkeypatch, *, finished=False, earlier_failure=True, neighbours=False, limit=2, previous=None):
    root = p.hub.parent / "project"
    root.mkdir()
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.setattr(workqueue, "load_config", lambda p, **kw: {"defaults": {"queue_failure_limit": limit}})
    # Stop before dispatch. Check which pieces the scheduler could take from the queue on disk.
    monkeypatch.setattr(workqueue, "_refill", lambda *args: None)
    item = queue.add(root, "piece", "look at this", mode="read", files=["x.py"])["id"]
    if neighbours:
        queue.add(root, "same file", "also x", mode="read", files=["x.py"])
        queue.add(root, "other file", "only y", mode="read", files=["y.py"])
    queue.update(root, item, status="doing", live="7", **({"run": previous} if previous else {}))
    common = {"label": f"q:{item}", "cwd": str(root), "to": "codex", "mode": "read", "ok": False}
    first = [{"kind": "error", "error": "first"}] if earlier_failure else []
    original = {**common, "ts": 1, "run_id": "7", "state": "finished", "kind": "review_issues",
                "attempts": [*first, {"kind": "ok"}]}
    latest = {**common, "ts": 2, "session_id": "s", "state": "finished" if finished else "interrupted",
              "kind": "error" if finished else "interrupted", "attempts": [{"kind": "error", "error": "second"}], **fix}
    for rec in (original, latest):
        (p.runs / rec["run_id"] / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    args = SimpleNamespace(q_cmd="resume", caller="test", max=1, lanes=0, nod=finished)
    out, _ = workqueue._locked_run(args, root)
    return queue.load(root), out


@pytest.mark.parametrize("finished", [False, True], ids=["cut-off", "finished"])
def test_recovery_does_not_retry_a_fix_with_unknown_earlier_tries(broken, monkeypatch, finished):
    p, middle, _ = broken
    q, out = recover_fix(p, middle, monkeypatch, finished=finished)
    rows = out["results"]
    assert not queue.ready(q)
    item = q["items"][q["order"][0]]
    assert item["status"] == "failed" and not item["resume"]
    assert item["failures"] == 1  # only the failure we can attribute, no invented failures to reach the cap
    assert "resumed_from" in item["summary"] and "resumed_from" in rows[0]["summary"]
    assert "retry" not in rows[0]


def partial(fix, *questions):
    return {**fix, "ok": True, "kind": "ok", "attempts": [{"kind": "ok"}],
            "result": {"status": "partial", "summary": "only half done", "open_questions": list(questions)}}


def test_partial_fix_with_a_bad_link_still_holds_same_file_work(broken, monkeypatch):
    p, middle, _ = broken
    q, out = recover_fix(p, partial(middle), monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    assert [it["id"] for it in queue.ready(q)] == [other]
    item, row = q["items"][first], out["results"][0]
    assert (item["status"], item["why"]) == (row["status"], row["why"]) == ("blocked", "partial")
    assert not item["resume"] and "retry" not in row and "try_again" not in row
    assert "resumed_from" in row["summary"] and row["restored"] == "decide"
    assert out["waiting"] == [{"id": same, "on": [first], "partial": [first]}]
    assert first in out["open"] and f"ccx q done {first}" in out["next"]


def test_partial_fix_keeps_its_question_and_its_file_hold(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    fix = {**partial(middle, "Which half?"), "attempts": [{"kind": "error", "error": "first"}, {"kind": "ok"}]}
    q, out = recover_fix(p, fix, monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    assert queue.held_by(q, q["items"][same]) == [first]
    assert out["held"][first]["question"] == "Which half?"
    assert "given_up" not in out
    assert [it["id"] for it in queue.ready(q)] == [other]


@pytest.mark.parametrize("kind,delivery,check,why,evidence", [
    ("check_baseline_failed", "partial", {}, "partial", "failed"),
    ("check_baseline_failed", "done", {}, None, "failed"),
    ("main_moved", "partial", {}, "partial", "missing"),
    ("check_broken", "partial", {"own_files_changed": ["settings.toml"]}, "partial", "broken"),
    ("check_failed", "partial", {"passed": False}, "partial", "failed"),
    ("user_stopped", "partial", {}, queue.STOPPED, "missing"),
])
def test_a_check_hold_does_not_mask_a_partial_file_hold(tmp_path, monkeypatch, kind, delivery, check, why, evidence):
    p, middle, _ = chain(tmp_path, ["7"])
    fix = {**partial(middle), "ok": kind != "user_stopped", "kind": kind, "result": {"status": delivery}}
    if check:
        fix["check"] = check
    q, out = recover_fix(p, fix, monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    item, row = q["items"][first], out["results"][0]
    assert [it["id"] for it in queue.ready(q)] == ([other] if why else [same, other])
    assert (item["status"], item.get("why")) == (row["status"], row.get("why")) == ("blocked", why)
    assert (row["assessment"]["delivery"], row["assessment"]["check"]) == (delivery, evidence)
    assert row["restored"] == "decide" and "retry" not in row
    if check.get("own_files_changed"):
        assert row["own_files_changed"] == check["own_files_changed"]


@pytest.mark.parametrize("state,kind", [("interrupted", "interrupted"), ("finished", "check_failed")])
def test_partial_fix_recovered_without_a_standing_yes_still_reports_its_hold(tmp_path, monkeypatch, state, kind):
    p, middle, _ = chain(tmp_path, ["7"])
    fix = {**partial(middle), "ok": False, "state": state, "kind": kind, "session_id": None}
    q, out = recover_fix(p, fix, monkeypatch, neighbours=True)
    first, same, other = q["order"]
    assert [it["id"] for it in queue.ready(q)] == [other] and queue.held_by(q, q["items"][same]) == [first]
    row, = out["results"]
    assert (row["status"], row["why"], row["run"]) == ("blocked", "partial", middle["run_id"])
    assert row["assessment"]["check"] == ("failed" if kind == "check_failed" else "missing")
    assert f"ccx q done {first}" in row["next"] and "ccx resume" not in row["next"]


def test_an_unanswered_partial_fix_still_holds_files_after_a_failed_check(broken, monkeypatch):
    p, middle, _ = broken
    fix = {**partial(middle, "Which half?"), "ok": False, "kind": "check_failed",
           "check": {"passed": False, "exit": 1, "tail": "missing half"}}
    q, out = recover_fix(p, fix, monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    item, row = q["items"][first], out["results"][0]
    assert queue.held_by(q, q["items"][same]) == [first]
    assert [it["id"] for it in queue.ready(q)] == [other]
    assert (item["status"], item["why"]) == (row["status"], row["why"]) == ("blocked", "partial")
    assert out["held"][first]["question"] == "Which half?" and "given_up" not in out
    assert row["assessment"]["check"] == "failed"
    assert "ccx q decide" in row["next"] and "ccx resume" not in row["next"]


def test_a_fix_waiting_for_an_answer_keeps_the_file(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, [])
    fix = {**middle, "ok": True, "kind": "ok", "result": {"status": "blocked", "open_questions": ["Which file?"]}}
    q, out = recover_fix(p, fix, monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    assert [it["id"] for it in queue.ready(q)] == [other]
    assert queue.held_by(q, q["items"][same]) == [first]
    assert out["held"][first]["question"] == "Which file?"
    assert "ccx q decide" in out["results"][0]["next"]


def retry_once(p, q, monkeypatch, outcome, *, warm=None):
    """Run the queue's retry and a later ordinary batch, with a local stand-in for the worker and no thread pool."""
    root, selected, attempts = p.hub.parent / "project", [], []
    piece = q["order"][0]
    monkeypatch.setattr(workqueue, "resolve", lambda *args: ({"to": "codex"}, {}))

    def run(req, paths):
        # As in delegate.run, a fresh attempt of the same piece inherits the earlier job limits first.
        if not req.resume_run:
            delegate.carried_on(paths, req, {})
        attempts.append(req)
        if outcome == "exception":
            raise ValueError("another error")
        good = outcome == "done"
        rec = {"run_id": req.run_id, "label": req.label, "cwd": str(root), "to": "codex", "agent": "codex", "tier": None,
               "ok": good, "state": "finished", "mode": "read", "ts": 3, "job_limits": req.job_limits,
               "kind": "ok" if good else "error", "attempts": [{"kind": "ok" if good else "error"}],
               "result": {"status": outcome, "summary": "another result"}}
        if outcome == "stale":
            rec["kind"] = "stale_receipt"
        (p.runs / req.run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return rec

    def one_round(a, root, caller, paths, cfg, width, done, *args):
        ready = workqueue._ready(a, queue.load(root), False, root)
        selected.append([it["id"] for it in ready])
        if a.retry:
            done.append(workqueue._one(ready[0], root, caller, paths, cfg, warm=warm))

    monkeypatch.setattr(workqueue, "run", run)
    monkeypatch.setattr(workqueue, "_refill", one_round)
    args = SimpleNamespace(q_cmd="run", caller="test", max=1, lanes=0, retry=piece, force=True, reason="changed")
    workqueue._check_retry_options(args.retry, args.force, args.reason, q)
    manual, _ = workqueue._locked_run(args, root)
    args.retry = args.reason = None
    later, _ = workqueue._locked_run(args, root)
    assert selected[0] == [piece]
    return queue.load(root)["items"][piece], manual["results"][0], attempts, later, selected[1]


@pytest.mark.parametrize("outcome", ["failed", "exception", "stale", "done"])
def test_a_manual_retry_does_not_grant_an_automatic_one(tmp_path, monkeypatch, outcome):
    p, middle, _ = chain(tmp_path, ["7"])
    limits = {"not_these": ["claude"]}
    q, _ = recover_fix(p, {**middle, "job_limits": limits}, monkeypatch, limit=3)
    item, row, attempts, later, selected = retry_once(p, q, monkeypatch, outcome)
    assert len(attempts) == 1 and attempts[0].job_limits == limits and not attempts[0].fallback
    if outcome != "exception":
        assert "error" not in row, row
    assert not selected and "retry" not in row, row
    if outcome == "done":
        assert item["status"] == "done" and not item.get("tries_incomplete") and "given_up" not in later
    else:
        assert item["status"] == "failed" and item["failures"] == (1 if outcome == "stale" else 2)
        assert later["given_up"][item["id"]]["tries_incomplete"] is True
        assert attempts[0].enough({"attempts": [{"kind": "error"}]})


def test_a_retry_refused_for_unknown_limits_costs_no_attempt(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, first = recover_fix(p, middle, monkeypatch, limit=3)
    item, row, attempts, later, selected = retry_once(p, q, monkeypatch, "failed")
    assert not attempts and not selected
    assert item["status"] == "failed" and item["run"] == middle["run_id"] and not item["live"]
    assert "resumed_from" in row["skipped"] and item["failures"] == 1
    assert f"ccx q done {item['id']} --ok 1" in row["next"]
    assert later["given_up"] == first["given_up"]


@pytest.mark.parametrize("session,limits,previous,finished", [
    (None, None, None, False),
    ("", None, "7", False),
    (None, {"not_these": ["claude"]}, None, False),
    ("", {"not_these": ["claude"]}, "7", False),
    (None, {}, None, False),
    ("s", {"not_these": ["claude"]}, "7", False),
    (None, None, "7", True),
    (None, {"not_these": ["claude"]}, None, True),
])
def test_retry_inherits_the_fix_limits_without_reusing_its_session(tmp_path, monkeypatch, session, limits, previous, finished):
    p, middle, _ = chain(tmp_path, ["7"])
    fix = {**middle, "session_id": session}
    if limits is not None:
        fix["job_limits"] = limits
    q, first = recover_fix(p, fix, monkeypatch, finished=finished, limit=3, previous=previous)
    piece = q["items"][q["order"][0]]
    item, row, attempts, later, selected = retry_once(p, q, monkeypatch, "failed")
    assert not selected and not piece["resume"]
    if limits is None:
        assert not attempts and "resumed_from" in row["skipped"]
        assert later["given_up"] == first["given_up"] and item["failures"] == 1
    else:
        assert len(attempts) == 1 and attempts[0].job_limits == limits
        assert not attempts[0].resume_run and attempts[0].route["again_of"] == middle["run_id"]
        if limits:
            assert not attempts[0].fallback


@pytest.mark.parametrize("previous,older", [(None, None), (None, "7"), ("7", None)])
def test_an_older_incomplete_fix_without_an_origin_cannot_start_unrestricted(tmp_path, monkeypatch, previous, older):
    p, middle, _ = chain(tmp_path, ["7"])
    q, first = recover_fix(p, middle, monkeypatch, limit=3)
    root = tmp_path / "project"
    queue.update(root, q["order"][0], run=previous, again_of=older)
    item, row, attempts, later, selected = retry_once(p, queue.load(root), monkeypatch, "failed")
    assert not attempts and not selected and "skipped" in row
    assert later["given_up"] == first["given_up"] and item["failures"] == 1


@pytest.mark.parametrize("finished", [False, True])
@pytest.mark.parametrize("review", [None, "7"])
def test_unknown_job_limits_point_to_manual_settlement(tmp_path, monkeypatch, finished, review):
    p, middle, _ = chain(tmp_path, {"id": "7"})
    if review:
        middle["review_of"] = review
    q, out = recover_fix(p, partial(middle) if finished else middle, monkeypatch, finished=finished, neighbours=True)
    piece, row = q["order"][0], out["results"][0]
    listing = workqueue.compact_ls(tmp_path / "project", q)
    for said in (str(out), listing):
        assert "ccx resume" not in said and "--retry" not in said
        assert f"ccx q done {piece} --ok 1" in said
    assert f"ccx q done {piece} --ok 1" in row["next"]
    assert not queue.judge_runs(p, q, [piece], dry_run=True)[piece].error


def test_resume_never_discards_job_limits_at_a_bad_link(broken):
    p, middle, _ = broken
    with pytest.raises(ValueError, match="resumed_from"):
        delegate.hold_limits(p, Request(to="codex", brief="again"), middle, {})
    assert joblimits.of(p, {**middle, "continued": True}) is None
    assert joblimits.of(p, {**middle, "job_limits": {"not_these": ["claude"]}}) == {"not_these": ["claude"]}


def test_missing_parent_needs_a_known_source_of_job_limits(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, "gone")
    with pytest.raises(ValueError, match="gone"):
        joblimits.of(p, middle)
    limits = {"not_these": ["claude"], "check_cmd": "a known check"}
    monkeypatch.setattr(joblimits, "asked", lambda p, rid: limits if rid == "gone" else None)
    assert joblimits.of(p, middle) == limits
    assert joblimits.of(p, {**middle, "resumed_from": "7"}) is None


def test_only_a_checked_absence_survives_a_missing_parent(tmp_path, monkeypatch):
    p, middle, req = chain(tmp_path, "gone")
    assert joblimits.saved(req, middle) == {"no_limits_from": "middle"}
    assert joblimits.saved(req, None) == {}
    assert joblimits.saved(req, {"run_id": "other"}) == {}
    for marker in (True, [], "another", "middle"):
        with pytest.raises(joblimits.UnknownLimits):
            joblimits.of(p, {**middle, "no_limits_from": marker})
    checked = {**middle, "no_limits_from": "gone"}
    assert joblimits.of(p, checked) is None
    limits = {"not_these": ["claude"]}
    monkeypatch.setattr(joblimits, "asked", lambda p, rid: limits if rid == "gone" else None)
    assert joblimits.of(p, checked) == limits
    req.job_limits = {}
    assert joblimits.saved(req, middle) == {"job_limits": {}}  # an explicit page choice, not silence


def test_a_checked_absence_also_survives_a_parent_of_which_only_the_start_is_left(tmp_path):
    p, middle, _ = chain(tmp_path, "7")
    ledger.write_record(p.runs / "7", {"run_id": "7", "to": "claude", "ts": 1, "started_by": {"who": "line"}})
    (p.runs / "7" / "run.json").unlink()
    assert joblimits.happened.began(p.runs / "7")
    assert joblimits.of(p, {**middle, "no_limits_from": "7"}) is None
    with pytest.raises(joblimits.UnknownLimits):
        joblimits.of(p, middle)


def test_checked_absence_never_hides_a_damaged_or_relinked_parent(tmp_path):
    p, middle, _ = chain(tmp_path, "7")
    checked = {**middle, "no_limits_from": "7"}
    parent = p.runs / "7" / "run.json"
    for raw in ("{", '{"run_id":"7","resumed_from":["broken"]}', '{"run_id":"7","resumed_from":"middle"}'):
        parent.write_text(raw, encoding="utf-8")
        with pytest.raises(joblimits.UnknownLimits):
            joblimits.of(p, checked)


def test_missing_record_can_still_lead_to_the_saved_limits(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, "gone")
    limits = {"not_these": ["claude"], "no_review": True, "check_cmd": "a known check"}
    (p.runs / "7" / "run.json").write_text(json.dumps({"run_id": "7", "job_limits": limits}), encoding="utf-8")
    monkeypatch.setattr(joblimits.happened, "began", lambda path: {"after": "7"})
    req = Request(to="codex", mode="write", brief="again")
    delegate.hold_limits(p, req, middle, {})
    assert req.job_limits == limits and not req.fallback
    assert req.check == limits["check_cmd"] and req.review == "off"
    monkeypatch.setattr(joblimits.happened, "began", lambda path: {"after": ["7"]})
    with pytest.raises(ValueError, match="resumed_from"):
        joblimits.of(p, middle)


@pytest.mark.parametrize("raw", [None, "{", '["7"]'], ids=["gone", "truncated", "array"])
@pytest.mark.parametrize("route", [{"again_of": "7"}, {"carried_on": {"session": "s"}}], ids=["again", "carry-on"])
def test_a_job_whose_last_record_is_lost_is_not_gone_on_with_as_a_new_one(tmp_path, route, raw):
    """What that run wrote down when it began says who came before it at most, not what was said of the job in it."""
    p, _, _ = chain(tmp_path, "7")
    folder = p.runs / "7"
    rec = {"run_id": "7", "session_id": "s", "to": "claude", "mode": "write", "ts": time.time(), "started_by": {"who": "line"},
           "attempts": [{"agent": "claude", "session_id": "s", "ok": True}], "job_limits": {"not_these": ["codex"]}, "result": {"status": "done"}}
    ledger.write_record(folder, rec)
    ledger.append(p, rec)
    assert joblimits.happened.began(folder)
    req = Request(to="claude", mode="write", brief="again", route=route)
    delegate.carried_on(p, req, {"defaults": {}})
    assert req.job_limits == {"not_these": ["codex"]}
    (folder / "run.json").unlink() if raw is None else (folder / "run.json").write_text(raw, encoding="utf-8")
    with pytest.raises(joblimits.UnknownLimits, match="run 7"):
        delegate.carried_on(p, Request(to="codex", mode="write", brief="again", route=route), {"defaults": {}})


@pytest.mark.parametrize("began,goes_on", [({"ts": 1}, False), ({"ts": 1, "new_task": True, "after": "x"}, True)])
def test_a_damaged_run_that_names_nobody_before_it_is_not_taken_for_the_first(tmp_path, monkeypatch, began, goes_on):
    """It may have begun on another conversation or as the same piece begun anew: that line does not say so."""
    p, middle, _ = chain(tmp_path, "gone")
    monkeypatch.setattr(joblimits.happened, "began", lambda path: began)
    if goes_on:
        assert joblimits.of(p, middle) is None
    else:
        with pytest.raises(joblimits.UnknownLimits, match="gone"):
            joblimits.of(p, middle)


def test_a_piece_that_asks_after_a_stop_keeps_no_reason_of_the_stop():
    fields = {"status": "todo", "why": queue.STOPPED}
    assert workqueue._settle_tries({}, {}, fields) == {} and "why" not in fields
    fields = {"status": "todo", "why": "stale_receipt"}
    assert workqueue._settle_tries({}, {}, fields) == {} and fields["why"] == "stale_receipt"


def test_after_a_stop_the_retry_keeps_its_unsent_words_at_a_bad_link(broken, monkeypatch):
    p, middle, _ = broken
    q, _ = recover_fix(p, {**middle, "attempts": [], "kind": "user_stopped", "job_limits": {},
                           "session_id": "s"}, monkeypatch, finished=True)
    (p.runs / "middle" / "follow-up.md").write_text("pending request", encoding="utf-8")
    _, _, attempts, _, _ = retry_once(p, q, monkeypatch, "done")
    [retry] = attempts
    assert retry.resume_run == "middle"
    prev = delegate.ledger.load_run(p, retry.resume_run)
    assert delegate.ledger.never_sent(prev)
    assert "pending request" in delegate._unsent(p, prev, retry.brief)


def test_followups_and_review_stop_before_an_invalid_parent(broken, monkeypatch):
    p, middle, _ = broken
    (p.runs / "7" / "follow-up.md").write_text("unrelated", encoding="utf-8")
    (p.runs / "middle" / "follow-up.md").write_text("local", encoding="utf-8")
    middle.update(attempts=[], review_round=0)

    def unexpected(path):
        pytest.fail(f"invalid parent looked up at {path}")

    monkeypatch.setattr(delegate.ledger, "look_record", unexpected)
    assert delegate.asked_here(p, middle, {"chain_from": "7", "chain_broken": True}) == "local"
    assert delegate.since_then(p, middle, report=False) == delegate.ASKED_THEN + "local"
    assert "unrelated" not in delegate.all_asked(p, middle)
    assert delegate._words_of(p, {**middle, "fresh_session": True}) is None
    assert "unrelated" not in delegate._unsent(p, middle, "")


def test_current_and_unsent_earlier_words_keep_their_order_on_a_real_link(tmp_path):
    p, middle, _ = chain(tmp_path, "7")
    for rid, text in (("7", "first request A"), ("middle", "second request B")):
        folder = p.runs / rid
        (folder / "follow-up.md").write_text(text, encoding="utf-8")
        run = delegate.ledger.load_run(p, rid)
        (folder / "run.json").write_text(json.dumps({**run, "attempts": []}), encoding="utf-8")
    middle.update(attempts=[], review_round=0)
    for text in (delegate.since_then(p, middle), delegate._unsent(p, middle, "")):
        assert text.index("first request A") < text.index("second request B")
    assert "first request A" not in delegate._unsent(p, middle, "first request A")


def test_a_stop_still_holds_the_file_when_the_fix_link_is_bad(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, out = recover_fix(p, {**middle, "kind": "user_stopped"}, monkeypatch, finished=True, neighbours=True)
    first, _, other = q["order"]
    assert queue.is_stopped(q["items"][first]) and out["results"][0]["why"] == queue.STOPPED
    assert "--retry" not in str(out) and "ccx q done" in out["results"][0]["next"]
    assert [it["id"] for it in queue.ready(q)] == [other]


def test_partial_fix_already_at_the_limit_still_mentions_the_bad_link(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, 7)
    fix = {**partial(middle), "attempts": [{"kind": "error", "error": "first"}, {"kind": "ok"}]}
    q, out = recover_fix(p, fix, monkeypatch, finished=True)
    item = q["items"][q["order"][0]]
    assert item["status"] == "blocked" and item["why"] == "partial"
    assert "only half done" in item["summary"] and "resumed_from" in item["summary"]
    assert out["given_up"][item["id"]]["tries"] == 2
    assert "resumed_from" in out["given_up"][item["id"]]["summary"]


def test_partial_fix_with_known_tries_still_continues(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, "7")
    q, out = recover_fix(p, partial(middle), monkeypatch, finished=True, earlier_failure=False, neighbours=True)
    first, _, other = q["order"]
    assert [it["id"] for it in queue.ready(q)] == [first, other]
    assert q["items"][first]["resume"] == "rest" and not q["items"][first].get("why")
    assert "given_up" not in out and "summary" not in out["results"][0]


def test_a_later_queue_summary_distinguishes_known_tries_from_the_total(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, first = recover_fix(p, middle, monkeypatch)
    item = q["items"][q["order"][0]]
    args = SimpleNamespace(q_cmd="run", caller="test", max=1, lanes=0)
    later, _ = workqueue._locked_run(args, tmp_path / "project")
    assert not later["results"] and later["given_up"] == first["given_up"]
    row = later["given_up"][item["id"]]
    assert row["tries"] == 1 and row["why"] == item["tries"][-1]["why"]
    assert row.get("tries_incomplete") is True and "resumed_from" in row["summary"]


def test_an_interrupted_fix_with_no_recorded_attempt_does_not_invent_one(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, out = recover_fix(p, {**middle, "attempts": []}, monkeypatch)
    row = out["given_up"][q["order"][0]]
    assert row["tries"] == 0 and row["tries_incomplete"] is True and "resumed_from" in row["summary"]


@pytest.mark.parametrize("legacy", [False, True])
def test_a_known_review_parent_counts_but_does_not_retry_by_itself(tmp_path, monkeypatch, legacy):
    p, middle, _ = chain(tmp_path, ["7"])
    if legacy:
        middle.pop("review_round")
    q, _ = recover_fix(p, {**middle, "review_of": "7"}, monkeypatch, earlier_failure=False)
    item = q["items"][q["order"][0]]
    assert (item["status"], item["failures"], item["tries_incomplete"]) == ("failed", 1, True) and not queue.ready(q)


def test_a_fix_cannot_count_itself_as_the_missing_review_parent(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    q, _ = recover_fix(p, {**middle, "review_of": middle["run_id"], "job_limits": {}}, monkeypatch)
    item = q["items"][q["order"][0]]
    assert not queue.ready(q) and item["tries_incomplete"] and item["failures"] == 1


@pytest.mark.parametrize("finished", [False, True], ids=["cut-off", "finished"])
@pytest.mark.parametrize("legacy,contents", [
    pytest.param(False, None, id="missing"),
    pytest.param(False, "{", id="truncated"),
    pytest.param(False, '["7"]', id="not-a-record"),
    pytest.param(True, None, id="legacy-missing"),
    pytest.param(True, "{", id="legacy-truncated"),
    pytest.param(False, '{"run_id":"gone"}', id="id-only"),
    pytest.param(True, '{"run_id":"other","attempts":[{"kind":"ok"}]}', id="legacy-wrong-run"),
    pytest.param(False, '{"attempts":[{"kind":"ok"}]}', id="no-id"),
    pytest.param(False, '{"run_id":"gone","attempts":[]}', id="no-reviewed-attempt"),
    pytest.param(False, '{"run_id":"gone","attempts":{"kind":"ok"}}', id="not-a-list"),
    pytest.param(False, '{"run_id":"gone","attempts":[7,{"kind":"ok"}]}', id="lost-attempt"),
    pytest.param(True, '{"run_id":"gone","attempts":[{}]}', id="legacy-unknown-kind"),
])
def test_recovery_needs_a_readable_review_parent_to_retry(tmp_path, monkeypatch, finished, legacy, contents):
    p, middle, _ = chain(tmp_path, ["7"])
    if legacy:
        middle.pop("review_round")
    if contents is not None:
        (p.runs / "gone").mkdir()
        (p.runs / "gone" / "run.json").write_text(contents, encoding="utf-8")
    fix = {**middle, "review_of": "gone", "job_limits": {}}
    q, out = recover_fix(p, fix, monkeypatch, finished=finished)
    item = q["items"][q["order"][0]]
    assert not queue.ready(q)
    assert item["status"] == "failed" and not item["resume"]
    assert item["tries_incomplete"] and item["failures"] == 1
    assert out["given_up"][item["id"]]["tries_incomplete"] and "retry" not in out["results"][0]


@pytest.mark.parametrize("warm", [None, "7"])
def test_a_known_review_parent_counts_tries_but_does_not_supply_the_fix_limits(tmp_path, monkeypatch, warm):
    p, middle, _ = chain(tmp_path, ["7"])
    limits = {"not_these": ["claude"]}
    fix = {**middle, "review_of": "7", "session_id": None, "job_limits": limits}
    q, _ = recover_fix(p, fix, monkeypatch, previous="7")
    piece = q["items"][q["order"][0]]
    assert piece["failures"] == 2 and piece["tries_incomplete"]
    _, _, attempts, _, _ = retry_once(p, q, monkeypatch, "failed", warm=warm)
    assert len(attempts) == 1 and attempts[0].job_limits == limits
    assert not attempts[0].resume_run and attempts[0].route["again_of"] == middle["run_id"]


def test_known_review_counts_do_not_cancel_the_file_hold_of_a_broken_link(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, ["7"])
    fix = {**partial(middle), "review_of": "7", "kind": "check_baseline_failed"}
    q, out = recover_fix(p, fix, monkeypatch, finished=True, neighbours=True)
    first, same, other = q["order"]
    assert queue.held_by(q, q["items"][same]) == [first] and [it["id"] for it in queue.ready(q)] == [other]
    assert q["items"][first]["tries_incomplete"]
    assert out["results"][0]["assessment"]["check"] == "failed"
    assert f"ccx q done {first}" in out["results"][0]["next"] and "ccx resume" not in out["next"]


def test_recovery_counts_both_failures_with_a_valid_link(tmp_path, monkeypatch):
    p, middle, _ = chain(tmp_path, "7")
    q, out = recover_fix(p, middle, monkeypatch)
    item = q["items"][q["order"][0]]
    assert item["status"] == "failed" and item["failures"] == 2
    assert out["given_up"][item["id"]] == {"tries": 2, "why": item["tries"][-1]["why"]}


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
