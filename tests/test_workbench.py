"""Live workbench (experimental, read only) contracts. Only isolated projects, synthetic records and local HTTP."""
import http.client
import json
import os
import subprocess
import threading
import time

import pytest

from ccx import board, ledger, projects, queue, ui, verdicts, workspace
from ccx.config import Paths
from ccx.workbench import Desk
from test_ui_conv import get, post
from test_deep_nested_1156 import DEPTH, deep_object


def _run(p, root, rid="receipt", **kw):
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").is_file():
        (root / ".git").mkdir(exist_ok=True)
    rec = {"run_id": rid, "kind": "ok", "cwd": str(root), "to": "codex", "mode": "read",
           "state": "finished", "ts": time.time(), "label": "Same title", "ok": True,
           "result": {"status": "done", "summary": "delivered"}, "attempts": [], **kw}
    folder = p.runs / rid
    folder.mkdir(parents=True)
    ledger.write_record(folder, rec)
    ledger.append(p, rec)
    return rec


def _find(work, **match):
    rows = [r for r in work.snapshot()["tasks"] if all(r.get(k) == v for k, v in match.items())]
    assert len(rows) == 1, rows
    return rows[0]


def _files(top):
    """Every file and folder under `top` with its kind and modification time: a new, changed or removed one shows."""
    return {f: (f.is_dir(), f.stat().st_mtime_ns) for f in top.rglob("*")}


def _git(root, *args):
    return subprocess.check_output(["git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
                                    *args], cwd=root, encoding="utf-8").strip()


@pytest.fixture
def desk(tmp_path, monkeypatch):
    p = Paths(tmp_path / "hub")
    for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        monkeypatch.setenv(key, str(tmp_path / "fake" / key))
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    return Desk(p, None, 7)


def test_index_no_title_join_no_small_project_cap_and_no_writes(tmp_path, desk):
    a, b = tmp_path / "a", tmp_path / "b"
    _run(desk.p, a, "start")
    _run(desk.p, b, "other", resumed_from="start")
    _run(desk.p, a, "next", resumed_from="start")
    _run(desk.p, a, "third", resumed_from="next")
    _run(desk.p, a, "exclude", ephemeral=True)
    _run(desk.p, a, "test", label="eval-sample")
    _run(desk.p, a, "gone", dismissed=True)
    cat = projects.store(desk.p)
    cat.parent.mkdir(parents=True, exist_ok=True)
    catalog = [{"path": str(tmp_path / str(i)), "name": str(i)} for i in range(40)]
    cat.write_text(json.dumps({"projects": catalog}), "utf-8")
    root = tmp_path / "38"
    board.post(root, "codex", "all", "@person view?", "t")
    before = _files(tmp_path)
    data = desk.snapshot()
    assert len(data["projects"]) == 42 and len(data["tasks"]) == 5
    assert len({e["key"] for e in data["tasks"]}) == 5
    assert _find(desk, run_id="start")["project"] != _find(desk, run_id="other")["project"]
    assert {e["run_id"] for e in desk.detail(_find(desk, run_id="next")["key"])["related"]} == {"start", "third"}
    assert desk.detail(_find(desk, run_id="other")["key"])["related"] == []
    assert _find(desk, source="message")["status"] == "asks"
    scoped = Desk(desk.p, a, 7)
    assert len(scoped.snapshot()["tasks"]) == 3
    assert len(scoped.snapshot()["projects"]) == 1
    assert before == _files(tmp_path)


@pytest.mark.parametrize("fields,status,can_accept", [
    ({"result": {"status": "partial"}}, "partial", False),
    ({"state": "running"}, "running", False),
    ({"result": None}, "blocked", False),
    ({"kind": "quota", "ok": False}, "quota", False),
    ({"check": {"passed": False}}, "rework", False),
    ({"review": {"verdict": "pass", "status": "partial"}}, "rework", False),
    ({"review": {"verdict": "issues"}}, "rework", False),
    ({"review": {"verdict": "not-run"}}, "rework", False),
    # No reviewer from another vendor installed: no review was possible, the same as none asked for (#1170).
    ({"review": {"verdict": "not-run", "error": "no reviewer from another vendor installed"},
      "check": {"passed": True}}, "review", True),
    ({"review": {"verdict": "not-run", "error": "no reviewer from another vendor installed"}}, "unverified", True),
    ({"review": {"verdict": "pass"}, "review_skip": {"unmet": ["scope"]},
      "check": {"passed": True}}, "review", True),
    ({"review": {"verdict": "skipped"}, "review_skip": {"unmet": []},
      "check": {"passed": True}}, "review", True),
    ({"check": {"passed": True, "broken": True}}, "rework", False),
    ({"stop_requested": True}, "stale", False),
    ({"check": {"passed": True, "weak": True}}, "unverified", True),
    ({"verdict": {"ok": True, "soft": True}}, "unverified", True),
    ({"check": {"passed": True}}, "review", True),
])
def test_evidence_drives_status(tmp_path, desk, fields, status, can_accept):
    _run(desk.p, tmp_path / "work", **fields)
    row = _find(desk, run_id="receipt")
    assert row["status"] == status
    assert ("accept" in row["actions"]) == can_accept


def test_probable_verdict_in_both_journals_is_not_a_human_queue_decision(tmp_path, desk):
    root = tmp_path / "job"
    rec = _run(desk.p, root, check={"passed": True, "cmd": "test"})
    verdicts._soft_verdict(desk.p, rec, True, "", "probable only")
    _run(desk.p, root, "new-work", continued=True, resumed_from=rec["run_id"])
    queue.add(root, "job", "brief")
    queue.update(root, "q1", run=rec["run_id"], status="done")
    row = _find(desk, queue_id="q1")
    assert row["status"] == "review" and row["facts"]["decision"] == "provisional"
    assert desk.detail(row["key"])["related"] == []
    assert desk.detail(_find(desk, run_id="new-work")["key"])["related"] == []


def test_queue_live_id_names_current_run_without_counting_it_twice(tmp_path, desk):
    root = tmp_path / "job"
    _run(desk.p, root, "now", state="running")
    queue.add(root, "job", "brief")
    queue.update(root, "q1", run="earlier", live="now", status="doing")
    row = _find(desk, run_id="now")
    assert row["queue_id"] == "q1" and row["status"] == "running" and not row["actions"]


def test_no_queue_rebinding_or_unmerged_release(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root)
    queue.add(root, "job", "do it")
    queue.update(root, "q1", status="done", run="receipt")
    assert "accept" in _find(desk, queue_id="q1")["actions"]
    queue.update(root, "q1", worktree="unmerged")
    assert "accept" not in _find(desk, queue_id="q1")["actions"]
    queue.update(root, "q1", run="other")
    _run(desk.p, tmp_path / "elsewhere", "other")
    assert _find(desk, queue_id="q1")["status"] == "conflict"


@pytest.mark.parametrize("location", ["sibling", "inside"])
def test_worktree_belongs_to_the_project_and_a_newer_attempt_replaces_it(tmp_path, desk, location):
    root = tmp_path / "original"
    root.mkdir()
    (root / ".git").mkdir()
    cwd = workspace.worktree_path(root, "first", location)
    _run(desk.p, cwd, "first", step=1, task="feature", ts=10, check={"passed": False})
    row = _find(desk, run_id="first")
    assert desk.detail(row["key"])["cwd"] == str(cwd)
    assert desk.snapshot()["projects"][0]["path"] == str(root)
    assert row["actions"] == ["reject"]
    _run(desk.p, root, "follow", step=1, task="feature", ts=20, state="running")
    assert _find(desk, run_id="first")["status"] == "history"
    assert desk.detail(row["key"])["related"][0]["run_id"] == "follow"


def test_transferred_message_does_not_replace_or_join_previous_work(tmp_path, desk):
    root = tmp_path / "p"
    _run(desk.p, root, "first", task="feature", step=1, ts=10)
    _run(desk.p, root, "message", resumed_from="first", resume_chain=0, task="feature", step=1, ts=20)
    row = _find(desk, run_id="first")
    assert "accept" in row["actions"]
    assert not desk.detail(row["key"])["related"]
    side = _find(desk, run_id="message")
    assert side["status"] == "history" and not side["actions"]


def test_one_sided_receipt_is_shown_as_unconfirmed(tmp_path, desk):
    # What an interrupted `ccx verify` leaves: the run record has the verdict, the ledger has none.
    rec = _run(desk.p, tmp_path / "work")
    ledger.write_record(desk.p.runs / "receipt", {**rec, "verdict": {"ok": True, "note": "read result", "ts": 1.0}})
    broken = _find(desk, run_id="receipt")
    assert broken["status"] == "conflict" and not broken["actions"]
    assert broken["facts"]["decision"] == "unconfirmed"
    detail = desk.detail(broken["key"])
    assert detail["receipts"] == {"run": True, "ledger": None, "queue": None}
    assert detail["note"] == "read result"


def test_queue_membership_must_be_readable_and_unique(tmp_path, desk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root, label="q:q1")
    queue.add(root, "job", "brief")
    queue.update(root, "q1", run="receipt", status="done")
    assert "accept" in _find(desk, queue_id="q1")["actions"]
    with monkeypatch.context() as m:
        m.setattr(queue, "load", lambda path: (_ for _ in ()).throw(OSError("cannot read queue")))
        missing = _find(desk, run_id="receipt")
        assert missing["status"] == "conflict" and not missing["actions"]
    _run(desk.p, root, "other", label="q:q1", resumed_from="receipt", resume_chain=1)
    assert _find(desk, queue_id="q1")["status"] == "history"
    orphan = _find(desk, run_id="other")
    assert orphan["status"] == "conflict" and not orphan["actions"]


@pytest.mark.parametrize("content,status", [
    ('{"ts": 123, "not_restored": ["file.txt"]}', "undo_partial"),
    ('{"ts": 123, "new_left": ["file.txt"], "lists_scope": "group"}', "undo_partial"),
    ('{"ts": 123, "not_moved": []}', "undone"),
    ("{", "undo_unknown"),
])
def test_partial_or_unreadable_undo_is_not_a_clean_undo(tmp_path, desk, content, status):
    _run(desk.p, tmp_path / "work", mode="write")
    (desk.p.runs / "receipt" / "undone.json").write_text(content, "utf-8")
    row = _find(desk, run_id="receipt")
    assert row["status"] == status and not row["actions"]
    info = desk.detail(row["key"])
    if status == "undo_partial":
        assert "file.txt" in str(info["undo"]["undo_left"])


def test_recent_heartbeat_keeps_an_old_run_visible_without_claiming_progress(tmp_path, desk):
    _run(desk.p, tmp_path / "work", state="running", current={"agent": "claude", "model": "sonnet"},
         attempts=[{"agent": "codex", "model": "old", "seconds": 30}])
    directory = desk.p.runs / "receipt"
    old = time.time() - 10 * 86400
    os.utime(directory / "run.json", (old, old))
    (directory / "beat").write_text(str(time.time()), "utf-8")
    row = _find(desk, run_id="receipt")
    assert row["status"] == "running" and row["worker"] == "claude" and row["model"] == "sonnet"
    assert row["heartbeat"] > old and row["at"] < row["heartbeat"]
    stopped = time.time() - 1800
    os.utime(directory / "beat", (stopped, stopped))
    assert _find(desk, run_id="receipt")["status"] == "stale"


def test_direct_reply_receipt_survives_a_long_thread(tmp_path, desk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root)
    monkeypatch.setattr(ui, "CONV_MSGS_MAX", 2)
    prompt = board.post(root, "codex:one", "all", "@person date?", "thread")
    answer = board.post(root, "user", "codex:one", "Friday", reply_to=prompt["id"])
    for i in range(4):
        board.post(root, "codex:one", "all", str(i), "thread")
    row = _find(desk, status="answered")
    detail = desk.detail(row["key"])
    assert [m["id"] for m in detail["messages"]][:2] == [prompt["id"], answer["id"]]
    assert len(detail["messages"]) + detail["omitted"] == 6


def test_progress_counts_work_once_without_messages_or_superseded_runs(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "old", kind="quota", ok=False)
    _run(desk.p, root, "next", resumed_from="old", resume_chain=1)
    _run(desk.p, root, "open", state="running")
    board.post(root, "claude", "all", "@person scope?", "scope")
    queue.add(root, "third", "brief")
    verdicts.verify(desk.p, "next", True, "read result")      # the person's verdict, from the command line
    project = desk.snapshot()["projects"][0]
    assert project["progress"] == {"total": 3, "accepted": 1}
    assert project["counts"]["running"] == 1 and project["counts"]["asks"] == 1
    older = _find(desk, run_id="old")
    assert desk.detail(older["key"])["related"][0]["status"] == "accepted"


def test_active_writer_blocks_newer_step_and_then_releases_it(tmp_path, desk):
    root = tmp_path / "work"
    rec = _run(desk.p, root, "first", mode="write", state="running", ts=10, task="one", step=1)
    _run(desk.p, root, "second", ts=20, task="one", step=1)
    assert _find(desk, run_id="first")["status"] == "running"
    row = _find(desk, run_id="second")
    assert row["status"] == "conflict" and not row["actions"]
    assert desk.detail(row["key"])["overlap"] == ["first"]
    ledger.write_record(desk.p.runs / "first", {**rec, "state": "finished"})
    assert _find(desk, run_id="first")["status"] == "history"
    assert "accept" in _find(desk, run_id="second")["actions"]


def test_local_process_missing_is_not_hidden_by_recent_heartbeat(tmp_path, desk, monkeypatch):
    import socket
    from ccx import runners
    monkeypatch.setattr(runners, "ccx_alive", lambda record: False)
    _run(desk.p, tmp_path / "work", state="running", host=socket.gethostname(), ccx_pid=1234)
    (desk.p.runs / "receipt" / "beat").write_text(str(time.time()), "utf-8")
    row = _find(desk, run_id="receipt")
    assert row["status"] == "stale" and not row["actions"]
    assert row["owner_alive"] is False


def test_activity_uses_only_this_runs_local_event_metadata(tmp_path, desk):
    start = time.time() - 90
    _run(desk.p, tmp_path / "work", state="running", ts=start)
    f = desk.p.runs / "receipt" / "events.0.log"
    msg = {"type": "item.completed", "ts": start + 12, "item": {
        "type": "command_execution", "command": "not for the overview", "exit_code": 1}}
    f.write_text(json.dumps(msg) + "\n", "utf-8")
    row = _find(desk, run_id="receipt")
    assert row["activity"] == {"ts": start + 12, "kind": "command", "phase": "completed", "exit": 1}
    assert "not for the overview" not in json.dumps(desk.detail(row["key"]))
    assert not row["actions"]


def test_invalid_meter_never_counts_as_zero_or_breaks_other_projects(tmp_path, desk):
    _run(desk.p, tmp_path / "work", "good")
    rec = _run(desk.p, tmp_path / "other", "unknown")
    rec["attempts"] = [{"seconds": 0, "usage": {"missing": True}}]
    ledger.write_record(desk.p.runs / "unknown", rec)
    detail = desk.detail(_find(desk, run_id="unknown")["key"])
    assert detail["usage"] == {"tokens": None, "ae_usd": None, "seconds": 0, "count": 1}
    rec["attempts"][0]["seconds"] = float("nan")
    (desk.p.runs / "unknown" / "run.json").write_text(json.dumps(rec), "utf-8")
    data = desk.snapshot()
    assert any(r.get("run_id") == "good" for r in data["tasks"])
    assert data["incomplete"] >= 1
    json.dumps(data, allow_nan=False)


def test_missing_queue_binding_reported_with_an_existing_run(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, label="q:q2")
    queue.add(root, "job", "brief")
    queue.update(root, "q1", status="done", run="receipt")
    row = _find(desk, run_id="receipt")
    assert row["status"] == "conflict" and not row["actions"]


@pytest.mark.parametrize("scoped", [False, True])
def test_sibling_resumes_and_old_queued_sources_never_regain_a_decision(tmp_path, desk, scoped):
    root = tmp_path / "work"
    _run(desk.p, root, "a", ts=10)
    _run(desk.p, root, "b", ts=20, resumed_from="a", resume_chain=1)
    if scoped:
        desk = Desk(desk.p, root, 1)
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="done", run="b")
    assert "accept" in _find(desk, run_id="b")["actions"]
    _run(desk.p, root, "c", ts=30, state="running", resumed_from="a", resume_chain=1)
    assert _find(desk, run_id="b")["status"] == "history"
    old = time.time() - 10 * 86400
    for rid in ("a", "b", "c"):
        os.utime(desk.p.runs / rid / "run.json", (old, old))
    desk = Desk(desk.p, root, 1)
    assert not _find(desk, queue_id="q1")["actions"]


def test_active_side_message_keeps_the_main_step_pending(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "job", ts=10, task="feature", step=1)
    assert "accept" in _find(desk, run_id="job")["actions"]
    _run(desk.p, root, "side", ts=20, state="running", task="feature", step=1,
         resumed_from="job", resume_chain=0, mode="write")
    assert _find(desk, run_id="side")["status"] == "running"
    assert not _find(desk, run_id="job")["actions"]


def test_checkpoint_session_change_without_a_new_run_removes_the_decision(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "job", task="feature", step=1, session_id="first")
    f = root / ".ccx" / "tasks" / "feature" / "plan.json"
    f.parent.mkdir(parents=True)
    step = {"n": 1, "status": "doing", "session": "first", "name": "phase"}
    f.write_text(json.dumps({"steps": [step]}), "utf-8")
    assert "accept" in _find(desk, run_id="job")["actions"]
    step["session"] = "other"
    f.write_text(json.dumps({"steps": [step]}), "utf-8")
    row = _find(desk, run_id="job")
    assert row["status"] == "conflict" and not row["actions"] and row["checkpoint"] == "other_session"


@pytest.mark.parametrize("nested", [False, True])
def test_git_linked_checkouts_share_checkpoints_even_in_a_single_project_view(tmp_path, desk, nested):
    # nested: a ccx worktree made from a linked Git checkout (`.ccx-worktrees/<checkout>/<name>`).
    root = tmp_path / "primary"
    other = tmp_path / "linked"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "commit", "--allow-empty", "-qm", "initial")
    _git(root, "worktree", "add", "--detach", "-q", str(other))
    _run(desk.p, root, "one", task="shared", step=1, ts=10)
    desk = Desk(desk.p, root, 7)
    assert "accept" in _find(desk, run_id="one")["actions"]
    if nested:
        other = workspace.worktree_path(other, "two", "sibling")
        _git(root, "worktree", "add", "--detach", "-q", str(other))
    _run(desk.p, other, "two", task="shared", step=1, ts=20, state="running")
    assert not _find(desk, run_id="one")["actions"]
    assert len(desk.snapshot()["projects"]) == 1


def test_same_task_and_step_in_two_projects_stay_apart(tmp_path, desk, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    _run(desk.p, a, "in-a", task="feature", step=1, ts=10)
    _run(desk.p, b, "in-b", task="feature", step=1, ts=20)
    for root in (a, b):
        plan = root / ".ccx" / "tasks" / "feature" / "plan.json"
        plan.parent.mkdir(parents=True)
        plan.write_text(json.dumps({"steps": [{"n": 1, "status": "doing"}]}), "utf-8")
    monkeypatch.setenv("CHECKPOINT_ROOT", str(b))     # what a ccx command sets for its own project
    for rid in ("in-a", "in-b"):
        row = _find(desk, run_id=rid)
        assert "accept" in row["actions"] and row["checkpoint"] == "matched", row


@pytest.mark.parametrize("closed", ["task", "step"])
def test_finished_checkpoint_beats_provisional_verdict(tmp_path, desk, closed):
    root = tmp_path / "work"
    _run(desk.p, root, task="feature", step=1, verdict={"ok": True, "soft": True})
    plan = root / ".ccx" / "tasks" / "feature" / "plan.json"
    plan.parent.mkdir(parents=True)
    data = {"steps": [{"n": 1, "status": "doing"}]}
    plan.write_text(json.dumps(data), "utf-8")
    assert "reject" in _find(desk, run_id="receipt")["actions"]
    if closed == "task":
        data["finished"] = "2026-12-01T12:00:00Z"
    else:
        data["steps"][0]["status"] = "done"
    plan.write_text(json.dumps(data), "utf-8")
    row = _find(desk, run_id="receipt")
    assert row["status"] == "conflict" and not row["actions"] and row["checkpoint"] == "already_done"


def test_a_persons_verdict_closing_the_step_is_not_a_conflict(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, task="feature", step=1, verdict={"ok": True, "note": "ok", "ts": 1.0})
    plan = root / ".ccx" / "tasks" / "feature" / "plan.json"
    plan.parent.mkdir(parents=True)
    plan.write_text(json.dumps({"steps": [{"n": 1, "status": "done"}]}), "utf-8")
    assert _find(desk, run_id="receipt")["checkpoint"] == "matched"


def test_side_message_repair_never_replaces_the_real_task(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "main", task="feature", step=1, ts=10)
    _run(desk.p, root, "followup", task="feature", step=1, ts=20, resumed_from="main", resume_chain=0)
    repair = _run(desk.p, root, "repair", task="feature", step=1, ts=30, resumed_from="followup",
                  resume_chain=1, review_of="followup", review_round=1, state="running")
    assert not _find(desk, run_id="main")["actions"]
    assert _find(desk, run_id="repair")["status"] == "running"
    ledger.write_record(desk.p.runs / "repair", {**repair, "state": "finished"})
    row = _find(desk, run_id="repair")
    assert row["status"] == "history" and not row["actions"] and desk.detail(row["key"])["side_step"]
    assert "accept" in _find(desk, run_id="main")["actions"]


# ---------------------------------------------------------------- the server: read only, opt-in, overview unchanged
def _raw(srv, path):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{srv.port}"})
    r = c.getresponse()
    return r.status, r.read()


def _serve(srv):
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    return t


def test_workbench_server_is_read_only(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "one", check={"passed": True})
    _run(desk.p, root, "two", mode="write", check={"passed": True})
    board.post(root, "codex:1", "all", "@person which?", "t")
    before = _files(tmp_path)
    srv = ui.UI(desk.p, workbench=True)
    t = _serve(srv)
    try:
        api = "/api/workbench"
        assert "/workbench#k=" in srv.url
        for page in ("/", "/workbench"):
            status, body = _raw(srv, page)
            assert status == 200 and b"/workbench.js" in body
        assert _raw(srv, "/workbench.js")[0] == 200
        assert _raw(srv, "/app.js")[0] == 404 and _raw(srv, "/runs/one")[0] == 404
        assert get(srv, api, token="bad")[0] == 403
        rows = get(srv, api)[1]["tasks"]
        row = next(r for r in rows if r["source"] == "message")
        assert get(srv, api + "/" + row["key"])[1]["messages"][0]["id"] == row["message_id"]
        for r in rows:
            assert get(srv, api + "/" + r["key"])[0] == 200
        for rid in ("one", "two"):
            assert get(srv, "/api/judge/" + rid)[0] == 200          # the page's "recorded diff"
        assert get(srv, api + "/" + "0" * 32)[0] == 404
        # The overview's own reads are not part of the workbench.
        for path in ("/api/data", "/api/quota", "/api/runs", "/api/runs/one", "/api/run/one", "/api/chat/result/x",
                     "/api/ability", "/api/roles", "/api/conv/x", "/api/tokens", "/api/leadcost", "/api/nothing"):
            assert get(srv, path)[0] == 404, path
        # Edges of the allow-list: only "/api/judge/<one run id>" is passed on, anything else stops here.
        for path in ("/api/workbench/", "/api/judge/..", "/api/judge/", "/api/judge/one/", "/api/judge/a/b",
                     "/api/judge/" + "a" * 65, "/api/data?x=/api/judge/"):
            assert get(srv, path)[:2] == (404, {"error": "not found"}), path
        for path, body in (("/api/workbench/prepare", {"key": row["key"], "action": "reply", "text": "OK"}),
                           ("/api/workbench/run", {"nonce": "x"}), ("/api/act/prepare", {}),
                           ("/api/say/prepare", {}), ("/api/chat/prepare", {}), ("/api/suggestion", {})):
            assert post(srv, path, body) == (403, {"error": "read_only"}), path
        assert post(srv, "/api/alive", {})[0] == 200
        time.sleep(1.5)                     # the overview would post run notes to the board by now (observe_runs)
        assert _files(tmp_path) == before
        assert len(board.entries(root)) == 1
    finally:
        srv.stop()
        t.join(5)


@pytest.mark.parametrize("name", ["undo.json", "end.json", "run.json"])
def test_a_deeply_nested_record_hides_only_its_own_run(tmp_path, desk, name):
    root = tmp_path / "work"
    _run(desk.p, root, "good")
    _run(desk.p, root, "deep", mode="write")
    # deep enough to be refused on every Python and platform (5000 parsed fine on Linux 3.13)
    (desk.p.runs / "deep" / name).write_text(deep_object(DEPTH), "utf-8")
    srv = ui.UI(desk.p, workbench=True)
    t = _serve(srv)
    try:
        status, data, _ = get(srv, "/api/workbench")
        assert status == 200 and data["incomplete"] >= 1
        assert [r["run_id"] for r in data["tasks"]] == ["good"]
    finally:
        srv.stop()
        t.join(5)


def test_a_field_of_the_wrong_type_shows_as_unreadable(tmp_path, desk):
    _run(desk.p, tmp_path / "work", "odd", result={"status": "done", "files_changed": 5})
    srv = ui.UI(desk.p, workbench=True)
    t = _serve(srv)
    try:
        row = next(r for r in get(srv, "/api/workbench")[1]["tasks"] if r["run_id"] == "odd")
        status, info, _ = get(srv, "/api/workbench/" + row["key"])
        assert status == 200 and info["unreadable"] is True and info["run_id"] == "odd"
    finally:
        srv.stop()
        t.join(5)


def test_overview_unchanged_without_the_flag(tmp_path, desk):
    _run(desk.p, tmp_path / "work", "one")
    srv = ui.UI(desk.p)
    t = _serve(srv)
    try:
        assert "/workbench" not in srv.url
        status, body = _raw(srv, "/")
        assert status == 200 and b"/app.js" in body
        for path in ("/workbench", "/workbench.js", "/workbench.css"):
            assert _raw(srv, path)[0] == 404, path
        assert get(srv, "/api/workbench")[0] == 404
        assert get(srv, "/api/data")[0] == 200
    finally:
        srv.stop()
        t.join(5)


def test_workbench_cannot_export(tmp_path, capsys):
    from ccx import cli
    assert cli.main(["ui", "--workbench", "--export", str(tmp_path / "x.html")]) == 2
    assert not (tmp_path / "x.html").exists()
    assert "--workbench" in capsys.readouterr().err


@pytest.mark.skipif(not os.environ.get("CCX_UI_BROWSER"), reason="set CCX_UI_BROWSER for the workbench smoke")
def test_workbench_in_browser_shows_projects_and_never_writes(tmp_path, desk):
    from test_ui_runs import HeadlessBrowser
    root = tmp_path / "one"
    _run(desk.p, root, "one", check={"passed": True})
    _run(desk.p, tmp_path / "two", "two", check={"passed": True})
    board.post(root, "codex:one", "all", "@person proceed?", "topic")
    keys = {r.get("run_id"): r["key"] for r in desk.snapshot()["tasks"]}
    before = _files(tmp_path)
    srv = ui.UI(desk.p, idle_s=60, workbench=True)
    thread = _serve(srv)
    b = None
    try:
        b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#decision')")
        assert b.evaluate("/^#task=[0-9a-f]{32}$/.test(location.hash) && !location.search")
        assert b.evaluate("document.querySelectorAll('#projects button').length") == 3
        assert b.evaluate("!document.querySelector('textarea, dialog, select, [data-action]')")
        b.evaluate(f"""document.querySelector('.task[data-key="{keys["one"]}"]').click()""")
        b.wait_for(f"""location.hash==='#task={keys["one"]}' && !!document.querySelector('#detail h1')""")
        assert b.evaluate("document.querySelector('#detail').innerText.includes('ccx ui')")
        b.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 820, "deviceScaleFactor": 1, "mobile": True})
        b.call("Page.reload", {})
        b.wait_for("document.body?.classList.contains('showItem') && !!document.querySelector('#detail h1')")
        assert b.evaluate("location.hash") == "#task=" + keys["one"]
        assert b.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert _files(tmp_path) == before
    finally:
        if b:
            b.close()
        srv.stop()
        thread.join(5)
