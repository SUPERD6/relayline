"""Live workbench (experimental) contracts: its index, and its two-step writes (reply, accept, return). Only isolated
projects, synthetic records, local HTTP and `ccx` itself in-process; never a real agent CLI."""
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ccx import board, cli, demo, lead, ledger, projects, queue, ui, verdicts, viewdata, workbench_actions, workspace
from ccx.config import Paths
from ccx.workbench import Desk
from ccx.workbench_actions import Clerk, Invalid, Refused, Unconfirmed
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


def _job(row, action="accept", text="read the result"):
    return {"key": row["key"], "revision": row["revision"], "action": action, "text": text}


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


def test_queue_lowered_failure_limit_blocks_without_writing(tmp_path, desk):
    root = tmp_path / "job"
    _run(desk.p, root, "other")
    queue.add(root, "job", "brief")
    queue.update(root, "q1", failures=1)
    (desk.p.hub / "ccx" / "tiers.toml").write_text(
        "[defaults]\nqueue_failure_limit = 1\n", encoding="utf-8", newline="")
    assert _find(desk, queue_id="q1")["status"] == "blocked"
    assert queue.load(root)["items"]["q1"]["status"] == "todo"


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


def test_queue_membership_must_be_readable_and_unique(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, label="q:q1")
    queue.add(root, "job", "brief")
    queue.update(root, "q1", run="receipt", status="done")
    assert "accept" in _find(desk, queue_id="q1")["actions"]
    f = queue.journal(root)
    kept = f.rename(f.with_name("kept"))
    f.mkdir()                                       # there, but it cannot be opened (#1567: read by ui.Reader.records)
    kept_row = _find(desk, queue_id="q1")           # as read before, with nothing to press
    assert kept_row["status"] == "unverified" and not kept_row["actions"]
    assert desk.snapshot()["incomplete"] == 1
    missing = _find(type(desk)(desk.p, desk.project, desk.days), run_id="receipt")      # nothing was read before
    assert missing["status"] == "conflict" and not missing["actions"]
    f.rmdir()
    kept.rename(f)
    assert "accept" in _find(desk, queue_id="q1")["actions"]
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
    monkeypatch.setattr(viewdata, "CONV_MSGS_MAX", 2)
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


def test_a_part_of_the_usage_is_not_shown_as_all_of_it(tmp_path, desk):
    """#2084: a run that was cut, and one that ran and of which nothing could be read."""
    read = {"input_tokens": 100, "output_tokens": 10}
    whole = {"agent": "codex", "started_at": 1, "kind": "ok", "seconds": 2, "ae_usd": .5, "usage": read}
    part = {**whole, "kind": "user_stopped", "ae_usd": .02, "usage_partial": True}
    nothing = {**whole, "kind": "timeout", "ae_usd": None, "usage": {"input_tokens": 0, "output_tokens": 0}}

    rec = _run(desk.p, tmp_path / "work")

    def usage(*attempts):
        ledger.write_record(desk.p.runs / "receipt", {**rec, "attempts": list(attempts)})
        got = desk.detail(_find(desk, run_id="receipt")["key"])
        return got["usage"], [bool(a.get("usage_partial")) for a in got["attempts"]]
    assert usage(whole, whole) == ({"tokens": 220, "ae_usd": 1.0, "seconds": 4, "count": 2}, [False, False])
    assert usage(whole, part) == ({"tokens": 220, "ae_usd": .52, "seconds": 4, "count": 2, "at_least": True}, [False, True])
    assert usage(whole, nothing)[0] == {"tokens": None, "ae_usd": None, "seconds": 4, "count": 2}
    none_seen = {**part, "ae_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}
    assert usage(none_seen)[0] == {"tokens": 0, "ae_usd": 0, "seconds": 2, "count": 1, "at_least": True}


def test_running_and_recovered_totals_over_http(tmp_path, desk):
    """#2099: time can be missing even when usage is complete, and the current attempt is not in the record yet."""
    root = tmp_path / "work"
    read = {"agent": "codex", "seconds": 3, "ae_usd": .25, "usage": {"input_tokens": 20, "output_tokens": 5}}
    lost = {**read, "recovered": True, "seconds": 0, "seconds_unknown": True}
    _run(desk.p, root, "busy", state="running", attempts=[read])
    _run(desk.p, root, "mixed", attempts=[read, lost])
    _run(desk.p, root, "lost", attempts=[lost])
    _run(desk.p, root, "new", state="running")
    _run(desk.p, root, "unmetered", state="running", attempts=[{"ae_usd": .25, "seconds": 0, "seconds_unknown": False}])
    srv = ui.UI(desk.p, workbench=True)
    thread = _serve(srv)
    try:
        api = "/api/workbench"
        rows = get(srv, api)[1]["tasks"]
        details = {r["run_id"]: get(srv, api + "/" + r["key"])[1] for r in rows}
        assert details["busy"]["usage"] == {"count": 1, "tokens": 25, "ae_usd": .25, "seconds": 3,
                                             "at_least": True, "seconds_at_least": True}
        assert details["mixed"]["usage"] == {"count": 2, "tokens": 50, "ae_usd": .5, "seconds": 3, "seconds_at_least": True}
        assert details["mixed"]["attempts"][1]["seconds"] is None
        assert details["lost"]["usage"]["seconds"] is None
        assert all(details["new"]["usage"][k] is None for k in ("tokens", "ae_usd", "seconds"))
        usage = details["unmetered"]["usage"]
        assert usage["at_least"] and usage["ae_usd"] == .25 and usage["tokens"] is None and usage["seconds"] == 0
    finally:
        srv.stop()
        thread.join(5)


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


# ---------------------------------------------------------------- the board: who answered whom
def test_a_direct_reply_answers_its_own_question_only(tmp_path):
    a = board.post(tmp_path, "codex:one", "all", "@person which file?", "scope")
    b = board.post(tmp_path, "claude:two", "all", "@person which date?", "scope")
    board.post(tmp_path, "user", "claude:two", "Friday", reply_to=b["id"])
    assert [w["id"] for w in board.waiting_on_person(board.entries(tmp_path), {})] == [a["id"]]
    board.post(tmp_path, "user", "all", "All settled", "scope")        # a plain message still settles the thread
    assert not board.waiting_on_person(board.entries(tmp_path), {})


# ---------------------------------------------------------------- writes: preview, then confirm once
@pytest.fixture
def clerk(desk):
    return Clerk(desk.p, None, 7)


def _verdict_events(p, rid):
    return [{k: v for k, v in e.items() if k not in ("ts", "run_id")} for e in ledger.rows(p)
            if e.get("type") == "verify" and e.get("run_id") == rid]


def test_reply_writes_what_ccx_reply_writes_and_answers_its_question(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root)
    first = board.post(root, "codex:aa", "all", "@person which file?", "topic")
    second = board.post(root, "claude:bb", "all", "@person which date?", "topic")
    row = _find(desk, message_id=second["id"])
    preview = clerk.prepare(_job(row, "reply", "  Friday <b>&</b> --help  "))
    assert preview["to"] == "claude:bb" and preview["text"] == "Friday <b>&</b> --help"
    assert preview["writes"] == ["board"] and preview["starts_agent"] is False
    assert preview["cmd"].startswith(f"ccx reply {second['id']} ")
    assert len(board.entries(root)) == 2                                # a preview writes nothing
    receipt = clerk.confirm({"nonce": preview["nonce"]})
    assert receipt["delivery"] == "recorded" and receipt["posted"]["reply_to"] == second["id"]
    written = board.entries(root)[-1]
    assert {k: written[k] for k in ("from", "to", "reply_to", "thread", "text", "via")} == {
        "from": "user", "to": "claude:bb", "reply_to": second["id"], "thread": "topic",
        "text": "Friday <b>&</b> --help", "via": "ui"}
    assert _find(desk, message_id=second["id"])["status"] == "answered"
    assert _find(desk, message_id=first["id"])["status"] == "asks"     # the other question still waits
    again = clerk.confirm({"nonce": preview["nonce"]})                  # a second click: the same receipt
    assert again["repeat"] is True and again["posted"] == receipt["posted"]
    assert len(board.entries(root)) == 3


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("ok", [True, False])
def test_verdict_writes_what_the_command_line_writes(tmp_path, desk, clerk, ok, queued):
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    for root, rid in ((ours, "mine"), (theirs, "cli")):
        _run(desk.p, root, rid, check={"passed": True, "cmd": "pytest"}, task="feature", step=1)
        plan = root / ".ccx" / "tasks" / "feature" / "plan.json"
        plan.parent.mkdir(parents=True)
        plan.write_text(json.dumps({"id": "feature", "title": "Feature", "steps": [{"n": 1, "title": "one", "status": "doing"}]}), "utf-8")
        if queued:
            queue.add(root, "piece", "brief")
            queue.add(root, "after", "then this", deps=["q1"])
            queue.update(root, "q1", status="done", run=rid, why="was stuck")
    row = _find(desk, run_id="mine")
    action = "accept" if ok else "reject"
    preview = clerk.prepare(_job(row, action, "looked at the totals"))
    assert preview["writes"] == ["run", "ledger", "checkpoint", *(["queue"] if queued else [])]
    receipt = clerk.confirm({"nonce": preview["nonce"]})
    assert receipt["verdict"] is ok and receipt["run_id"] == "mine"
    flag = "1" if ok else "0"
    argv = (["q", "done", "q1", "--ok", flag, "--note", "looked at the totals", "--cwd", str(theirs)] if queued else
            ["verify", "cli", "--ok", flag, "--note", "looked at the totals"])
    assert cli.main(argv) == 0
    strip = lambda v: {k: x for k, x in v.items() if k not in ("ts", "who", "by")}
    page, line = (ledger.load_run(desk.p, x)["verdict"] for x in ("mine", "cli"))
    assert strip(page) == strip(line)
    assert (page["who"], "by" in page) == ("page", False)               # who said it is written down, and is not the same
    assert {k: line.get(k) for k in ("who", "by")} == {"by": None, **lead.behind()}
    assert _verdict_events(desk.p, "mine") == _verdict_events(desk.p, "cli")
    for root in (ours, theirs):                        # checkpoint step, as `ccx verify` leaves it
        plan = json.loads((root / ".ccx" / "tasks" / "feature" / "plan.json").read_text("utf-8"))
        assert plan["steps"][0]["status"] == ("done" if ok else "failed"), plan
    if queued:
        keep = lambda it: {k: it.get(k) for k in ("status", "verdict", "why", "run")}
        a, b = queue.load(ours)["items"], queue.load(theirs)["items"]
        assert keep(a["q1"]) == {**keep(b["q1"]), "run": "mine"}
        assert a["q2"]["status"] == b["q2"]["status"] == ("todo" if ok else "dep_blocked")
    assert _find(desk, run_id="mine")["status"] == ("accepted" if ok else "rejected")
    assert len(list(desk.p.runs.iterdir())) == 2                        # nothing was started


def test_return_needs_words_and_a_known_reason(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", check={"passed": False})
    row = _find(desk, run_id="receipt")
    assert row["actions"] == ["reject"]
    with pytest.raises(Invalid, match="text_required"):
        clerk.prepare(_job(row, "reject", "   "))
    for bad in ({**_job(row, "reject"), "reason": "lazy"}, {**_job(row, "reject"), "cmd": "ccx run"},
                {**_job(row, "reject"), "text": "x" * (ui.SAY_MAX + 1)}, {**_job(row, "reject"), "text": "a\0b"},
                {**_job(row, "reject"), "text": "\ud800"}, {**_job(row), "key": "../../x"}, {"key": row["key"]}):
        with pytest.raises(Invalid):
            clerk.prepare(bad)
    with pytest.raises(Refused, match="changed"):                       # not offered: a failed check
        clerk.prepare(_job(row, "accept"))
    receipt = clerk.confirm({"nonce": clerk.prepare({**_job(row, "reject", "fix the date"), "reason": "wrong"})["nonce"]})
    assert receipt["verdict"] is False
    assert ledger.load_run(desk.p, "receipt")["verdict"]["reason"] == "wrong"


def test_accepting_without_a_passed_check_needs_your_note(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", result={"status": "done", "verification": "ran it myself"})
    row = _find(desk, run_id="receipt")
    assert row["status"] == "unverified"
    with pytest.raises(Invalid) as e:
        clerk.prepare(_job(row, text=""))
    assert e.value.code == "note_required" and e.value.info == {"why": "unverified"}
    preview = clerk.prepare(_job(row, text="opened the page, totals match"))
    assert preview["note_why"] == "unverified"
    clerk.confirm({"nonce": preview["nonce"]})
    assert ledger.load_run(desk.p, "receipt")["verdict"]["note"] == "opened the page, totals match"


def test_a_write_run_is_accepted_only_as_previewed(tmp_path, desk, clerk):
    root = tmp_path / "work"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.txt").write_text("one\n", "utf-8")
    _git(root, "add", "--", "a.txt")
    _git(root, "commit", "-qm", "start")
    (root / "a.txt").write_text("two\n", "utf-8")                     # what the run delivered
    _run(desk.p, root, mode="write", check={"passed": True}, checked_tree=workspace.full_tree(root))
    row = _find(desk, run_id="receipt")
    preview = clerk.prepare(_job(row, text=""))                         # same tree as checked: no note needed
    assert preview["version"] == "same" and preview["note_why"] is None
    (root / "a.txt").write_text("three\n", "utf-8")                   # edited after the preview
    with pytest.raises(Refused, match="workspace_changed"):
        clerk.confirm({"nonce": preview["nonce"]})
    assert "verdict" not in ledger.load_run(desk.p, "receipt")
    with pytest.raises(Invalid) as e:                                   # what is there now is not what was checked
        clerk.prepare(_job(row, text=""))
    assert e.value.info == {"why": "version_changed"}
    preview = clerk.prepare(_job(row, text="read the new line too"))
    assert preview["version"] == "changed"
    assert clerk.confirm({"nonce": preview["nonce"]})["verdict"] is True
    assert not _git(root, "status", "--porcelain").startswith("M  ")   # the real index was not touched


@pytest.mark.parametrize("action", ["reply", "accept"])
def test_two_windows_confirming_at_once_write_once(tmp_path, desk, action):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    question = board.post(root, "codex:aa", "all", "@person which?", "thread")
    row = _find(desk, message_id=question["id"]) if action == "reply" else _find(desk, run_id="receipt")
    windows = [Clerk(desk.p, None, 7), Clerk(desk.p, None, 7)]          # two servers on one hub
    previews = [w.prepare(_job(row, action, "yes")) for w in windows]

    def confirm(pair):
        try:
            return pair[0].confirm({"nonce": pair[1]["nonce"]})
        except Refused as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, zip(windows, previews)))
    assert sorted(map(str, (isinstance(r, dict) for r in results))) == ["False", "True"], results
    assert "changed" in results
    if action == "reply":
        assert [e["text"] for e in board.entries(root)] == ["@person which?", "yes"]
    else:
        assert len(_verdict_events(desk.p, "receipt")) == 1


def test_a_record_that_changed_after_the_preview_is_not_written(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root, "first", ts=10, task="feature", step=1, check={"passed": True})
    question = board.post(root, "codex:aa", "all", "@person ready?", "thread")
    accept = clerk.prepare(_job(_find(desk, run_id="first")))
    reply = clerk.prepare(_job(_find(desk, message_id=question["id"]), "reply", "yes"))
    _run(desk.p, root, "second", ts=20, task="feature", step=1, state="running")    # a newer attempt
    board.post(root, "codex:aa", "all", "never mind, the date moved", thread="thread")
    with pytest.raises(Refused) as e:
        clerk.confirm({"nonce": accept["nonce"]})
    assert e.value.code == "changed" and e.value.info["now"]["status"] in ("history", "conflict")
    with pytest.raises(Refused, match="changed"):
        clerk.confirm({"nonce": reply["nonce"]})
    with pytest.raises(Refused, match="stale"):                         # a refused confirmation is spent
        clerk.confirm({"nonce": accept["nonce"]})
    assert "verdict" not in ledger.load_run(desk.p, "first")
    assert len(board.entries(root)) == 2


def test_a_step_another_session_took_over_is_not_written(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root, "job", task="feature", step=1, session_id="first", check={"passed": True})
    plan = root / ".ccx" / "tasks" / "feature" / "plan.json"
    plan.parent.mkdir(parents=True)
    step = {"n": 1, "status": "doing", "session": "first"}
    plan.write_text(json.dumps({"steps": [step]}), "utf-8")
    preview = clerk.prepare(_job(_find(desk, run_id="job")))
    plan.write_text(json.dumps({"steps": [{**step, "session": "other"}]}), "utf-8")
    with pytest.raises(Refused, match="changed"):
        clerk.confirm({"nonce": preview["nonce"]})
    assert json.loads(plan.read_text("utf-8"))["steps"][0]["session"] == "other"
    assert "verdict" not in ledger.load_run(desk.p, "job")


def test_a_message_added_inside_the_board_lock_window_is_caught(tmp_path, desk, clerk, monkeypatch):
    # `ccx reply` in a terminal posts between the workbench's last read and its board write.
    root = tmp_path / "work"
    _run(desk.p, root)
    question = board.post(root, "codex:aa", "all", "@person which?", "thread")
    preview = clerk.prepare(_job(_find(desk, message_id=question["id"]), "reply", "from the page"))
    real = clerk._find

    def find_then_cli_reply(*a):
        found = real(*a)
        board.post(root, "user", "codex:aa", "from the terminal", reply_to=question["id"])
        return found

    monkeypatch.setattr(clerk, "_find", find_then_cli_reply)
    with pytest.raises(Refused, match="changed"):
        clerk.confirm({"nonce": preview["nonce"]})
    assert [e["text"] for e in board.entries(root)][1:] == ["from the terminal"]


def test_a_running_queue_refuses_a_verdict(tmp_path, desk, clerk):
    from ccx.queueruns import RUNNER
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="done", run="receipt")
    row = _find(desk, queue_id="q1")
    preview = clerk.prepare(_job(row))
    lock = queue.qdir(root) / RUNNER
    lock.write_text(json.dumps({"pid": os.getpid(), "started": time.time()}), "utf-8")   # a live `ccx q run`
    with pytest.raises(Refused, match="queue_busy"):
        clerk.confirm({"nonce": preview["nonce"]})
    with pytest.raises(Refused, match="queue_busy"):
        clerk.prepare(_job(row))
    lock.unlink()
    assert queue.load(root)["items"]["q1"].get("verdict") is None
    assert clerk.confirm({"nonce": clerk.prepare(_job(row))["nonce"]})["queue_id"] == "q1"


def test_confirmations_expire_and_are_used_once(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", check={"passed": True})
    row = _find(desk, run_id="receipt")
    old = clerk.prepare(_job(row))
    clerk.pending[old["nonce"]]["until"] = 0
    for body, code in (({"nonce": old["nonce"]}, "expired"), ({"nonce": old["nonce"]}, "stale"),
                       ({"nonce": "never-issued"}, "stale")):
        with pytest.raises(Refused, match=code):
            clerk.confirm(body)
    for body in ({}, {"nonce": 5}, {"nonce": "x", "text": "more"}, {"nonce": "x" * 65}):
        with pytest.raises(Invalid):
            clerk.confirm(body)
    for _ in range(workbench_actions.PENDING_MAX):
        clerk.prepare(_job(row))
    with pytest.raises(Refused, match="too_many"):
        clerk.prepare(_job(row))
    assert "verdict" not in ledger.load_run(desk.p, "receipt")


def test_a_write_that_cannot_be_read_back_is_reported_not_retried(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    question = board.post(root, "codex:aa", "all", "@person which?", "thread")
    calls = []

    def ledger_down(*a, **kw):
        calls.append(a)
        raise OSError("ledger unavailable")

    preview = clerk.prepare(_job(_find(desk, run_id="receipt")))
    monkeypatch.setattr(ledger, "append_event", ledger_down)
    for _ in range(2):
        with pytest.raises(Unconfirmed):
            clerk.confirm({"nonce": preview["nonce"]})
    assert len(calls) == 1                                              # the second click wrote nothing more
    broken = _find(desk, run_id="receipt")                              # the run record alone: shown, not decidable
    assert broken["status"] == "conflict" and not broken["actions"]
    monkeypatch.undo()
    reply = clerk.prepare(_job(_find(desk, message_id=question["id"]), "reply", "yes"))
    real, reads = board.entries, []

    def lost_after_the_write(where):                                    # post's own read works; the read back not
        reads.append(where)
        return real(where) if len(reads) == 1 else []

    monkeypatch.setattr(board, "entries", lost_after_the_write)
    with pytest.raises(Unconfirmed):
        clerk.confirm({"nonce": reply["nonce"]})
    monkeypatch.undo()
    assert [e["text"] for e in board.entries(root)] == ["@person which?", "yes"]


def _wb_post(srv, path, body, **kw):
    return post(srv, "/api/workbench/" + path, body, **kw)


def test_workbench_writes_over_http_keep_the_overviews_request_checks(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    question = board.post(root, "codex:1", "all", "@person which?", "t")
    srv = ui.UI(desk.p, workbench=True)
    t = _serve(srv)
    try:
        rows = get(srv, "/api/workbench")[1]["tasks"]
        ask = next(r for r in rows if r.get("message_id") == question["id"])
        run = next(r for r in rows if r.get("run_id") == "receipt")
        body = _job(ask, "reply", "OK")
        assert _wb_post(srv, "prepare", body, origin="https://other.invalid")[0] == 403
        assert _wb_post(srv, "prepare", body, origin=None)[0] == 403
        c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
        c.request("POST", "/api/workbench/prepare", body=json.dumps(body), headers={
            "Host": f"evil.invalid:{srv.port}", "X-CCX-Token": srv.token, "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{srv.port}"})
        assert c.getresponse().status == 403
        c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
        c.request("POST", "/api/workbench/prepare", body=json.dumps(body), headers={
            "Host": f"127.0.0.1:{srv.port}", "X-CCX-Token": "bad", "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{srv.port}"})
        assert c.getresponse().status == 403
        assert _wb_post(srv, "prepare", None, raw=b"not json")[0] == 400
        assert _wb_post(srv, "prepare", None, raw=b"x" * (ui.SAY_BODY_MAX + 1))[0] == 400
        assert _wb_post(srv, "prepare", None, raw=b"[1]")[0] == 400
        assert _wb_post(srv, "prepare", {**body, "text": ""}) == (400, {"error": "text_required"})
        assert _wb_post(srv, "prepare", {**_job(run), "text": "", "action": "accept"})[0] == 200
        status, preview = _wb_post(srv, "prepare", body)
        assert status == 200 and len(board.entries(root)) == 1
        assert _wb_post(srv, "confirm", {"nonce": preview["nonce"], "text": "no"}) == (400, {"error": "bad_request"})
        status, receipt = _wb_post(srv, "confirm", {"nonce": preview["nonce"]})
        assert status == 200 and receipt["posted"]["reply_to"] == question["id"]
        assert _wb_post(srv, "confirm", {"nonce": preview["nonce"]})[1]["repeat"] is True
        status, refused = _wb_post(srv, "prepare", body)                # answered now: not offered
        assert status == 409 and refused["error"] == "changed" and refused["now"]["status"] == "answered"
        assert _wb_post(srv, "confirm", {"nonce": "nope"}) == (409, {"error": "stale"})
        assert len(board.entries(root)) == 2
    finally:
        srv.stop()
        t.join(5)


def test_demo_workbench_practises_all_three_inside_the_demo_folder(tmp_path, monkeypatch):
    base = tmp_path / "demo"
    outside = tmp_path / "outside"
    for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME", "CCX_HUB"):
        monkeypatch.setenv(key, str(outside / key))                     # what a real machine would have
    (outside / "CODEX_HOME").mkdir(parents=True)
    p = demo.build(base)
    demo.seed_workbench(p)
    assert demo.env(base)["CODEX_SQLITE_HOME"].startswith(str(base))
    for key, value in demo.env(base).items():
        monkeypatch.setenv(key, value)                                  # as cmd_demo does
    # Outside the demo folder only (inside it, the demo's fake session file has a path past 260 characters).
    before = {**_files(outside), **{f: f.stat().st_mtime_ns for f in tmp_path.iterdir()}}
    hub = _files(p.hub)
    srv = ui.UI(p, workbench=True)
    t = _serve(srv)
    try:
        rows = get(srv, "/api/workbench")[1]["tasks"]
        ask = next(r for r in rows if r["status"] == "asks")
        good = next(r for r in rows if r.get("run_id") == "demo-wb-links")
        bare = next(r for r in rows if r.get("run_id") == "demo-wb-terms")
        assert "accept" in good["actions"] and bare["status"] == "unverified"
        note = next(r for r in rows if r.get("thread") == "docs-progress")
        assert note["status"] == "message" and note["actions"] == ["reply"]           # answerable, nobody waits
        index = get(srv, "/api/workbench")[1]
        names = {p["key"]: p["name"] for p in index["projects"]}
        assert any(not any(p["counts"].values()) for p in index["projects"])          # one to fold away
        tree = [r for r in rows if r.get("run_id") == "demo-wb-tree"]
        if shutil.which("git"):
            assert names[tree[0]["project"]] == demo.SHOP and sorted(names.values()) == sorted(set(names.values()))
        for row, action, text in ((ask, "reply", "Ship it"), (good, "accept", ""),
                                  (bare, "reject", "say which chapter")):
            status, preview = _wb_post(srv, "prepare", _job(row, action, text))
            assert status == 200, preview
            assert _wb_post(srv, "confirm", {"nonce": preview["nonce"]})[0] == 200
        assert _wb_post(srv, "prepare", _job(bare, "accept", ""))[0] == 409   # decided already
    finally:
        srv.stop()
        t.join(5)
    assert {**_files(outside), **{f: f.stat().st_mtime_ns for f in tmp_path.iterdir()}} == before
    assert _files(p.hub) != hub                                         # the three writes went to the demo hub


def test_demo_workbench_in_a_reused_folder_starts_again(tmp_path, monkeypatch):
    for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME", "CCX_HUB"):
        monkeypatch.setenv(key, str(tmp_path / "outside" / key))
    base = tmp_path / "demo"

    def seeded():
        p = demo.build(base)                                            # `ccx demo --workbench --dir` again
        demo.seed_workbench(p)
        docs = base / "projects" / demo.DOCS
        return sorted(d.name for d in p.runs.iterdir()), len(board.entries(docs))
    assert seeded() == seeded()


# ---------------------------------------------------------------- the server: opt-in, its own routes, overview unchanged
def _raw(srv, path):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{srv.port}"})
    r = c.getresponse()
    return r.status, r.read()


def _serve(srv):
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    return t


def test_workbench_server_writes_only_on_a_confirmed_preview(tmp_path, desk):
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
        # Nor are the overview's writes: only the workbench's own two.
        for path in ("/api/workbench/run", "/api/workbench/", "/api/workbench/prepare/", "/api/act/prepare",
                     "/api/act/run", "/api/say/prepare", "/api/say/run", "/api/chat/prepare", "/api/chat/run",
                     "/api/suggestion", "/api/nothing"):
            assert post(srv, path, {"nonce": "x"}) == (403, {"error": "not_on_workbench"}), path
        assert post(srv, "/api/alive", {})[0] == 200
        status, preview = post(srv, api + "/prepare", _job(row, "reply", "OK"))
        assert status == 200 and preview["nonce"] and preview["starts_agent"] is False
        time.sleep(1.5)                     # the overview would post run notes to the board by now (observe_runs)
        assert _files(tmp_path) == before   # reads and a preview write nothing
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


# ---------------------------------------------------------------- review round 1 (#1189)
def _queued(desk, root, rid="receipt", **kw):
    _run(desk.p, root, rid, check={"passed": True}, **kw)
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="done", run=rid)
    return _find(desk, run_id=rid)


def test_the_command_shown_quotes_the_queue_id(tmp_path):
    from types import SimpleNamespace
    entry = SimpleNamespace(row={"queue_id": "q1;x"}, root=tmp_path, item={"id": "q1;x"})
    assert workbench_actions._command(entry, "reject", "").startswith('ccx q done "q1;x" --ok 0 --cwd ')


def test_a_queue_piece_is_returned_without_a_reason(tmp_path, desk, clerk):
    row = _queued(desk, tmp_path / "work")
    with pytest.raises(Invalid, match="bad_request"):                  # `ccx q done` cannot write a reason
        clerk.prepare({**_job(row, "reject", "redo the totals"), "reason": "wrong"})
    preview = clerk.prepare(_job(row, "reject", "redo the totals"))
    assert preview["reason"] == "" and "--reason" not in preview["cmd"]


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_the_tree_comparison_has_a_time_limit_and_ends_git_and_its_filter(tmp_path, monkeypatch):
    import sys
    import tempfile
    from ccx.runners import pid_alive
    root = tmp_path / "work"
    root.mkdir()
    _git(root, "init", "-q")
    # A clean filter that takes 30 s: `git add` waits on it. It writes its own pid and its parent's (git, or the
    # shell git started it through) before sleeping.
    seen = tmp_path / "filter.pids"
    script = tmp_path / "slow_filter.py"
    script.write_text("import os, sys, time\n"
                      f"open({str(seen)!r}, 'w').write(f'{{os.getpid()}} {{os.getppid()}}')\n"
                      "time.sleep(30)\nsys.stdout.write(sys.stdin.read())\n", "utf-8")
    exe, path = Path(sys.executable).as_posix(), script.as_posix()
    _git(root, "config", "filter.slow.clean", f'"{exe}" "{path}"')
    (root / ".gitattributes").write_text("*.txt filter=slow\n", "utf-8")
    (root / "a.txt").write_text("one\n", "utf-8")
    subprocess.run([sys.executable, "-c", "pass"], check=True)      # a cold interpreter start is not the filter's time
    made, real_mkdtemp = [], tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **kw: made.append(real_mkdtemp(*a, **kw)) or made[-1])
    t0 = time.monotonic()
    assert workspace.full_tree(root, timeout=5) is None
    took = time.monotonic() - t0
    print(f"full_tree(timeout=5) returned None after {took:.1f} s")
    assert took < 20 and seen.is_file()          # 5 s, then at most about 5 s for the tree to end: far below the 30 s
    pids = [int(x) for x in seen.read_text("utf-8").split()]
    deadline = time.monotonic() + 5
    while any(pid_alive(x) for x in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not any(pid_alive(x) for x in pids), pids                   # the filter and the git above it are gone
    assert made and not any(Path(d).exists() for d in made)            # the throwaway index is removed


def test_a_tree_that_cannot_be_compared_at_confirm_is_refused(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root, mode="write", check={"passed": True}, checked_tree="abc")
    asked = []
    monkeypatch.setattr(workspace, "full_tree", lambda cwd, timeout=None: asked.append(timeout) or
                        ("abc" if len(asked) == 1 else None))           # git answers at the preview, not later
    preview = clerk.prepare(_job(_find(desk, run_id="receipt"), text=""))
    assert preview["version"] == "same"
    with pytest.raises(Refused, match="workspace_unknown") as e:
        clerk.confirm({"nonce": preview["nonce"]})
    assert e.value.info == {"at": "confirm"}
    assert asked == [workbench_actions.TREE_TIMEOUT_S] * 2 and "verdict" not in ledger.load_run(desk.p, "receipt")


def test_a_tree_the_preview_could_not_compare_is_refused_even_if_it_can_now(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root, mode="write", check={"passed": True}, checked_tree="abc")
    asked = []
    monkeypatch.setattr(workspace, "full_tree", lambda cwd, timeout=None: asked.append(timeout) or
                        (None if len(asked) == 1 else "abc"))           # git too slow at the preview, fine later
    preview = clerk.prepare(_job(_find(desk, run_id="receipt"), text="checked by hand"))
    assert preview["version"] == "unknown"
    with pytest.raises(Refused) as e:
        clerk.confirm({"nonce": preview["nonce"]})
    assert (e.value.code, e.value.info) == ("workspace_unknown", {"at": "preview"})
    assert "verdict" not in ledger.load_run(desk.p, "receipt")


def test_a_spent_confirmation_cleared_later_never_reads_as_unwritten(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", check={"passed": True})
    _run(desk.p, tmp_path / "other", "other", check={"passed": True})
    done = clerk.prepare(_job(_find(desk, run_id="receipt")))
    clerk.confirm({"nonce": done["nonce"]})
    clerk.pending[done["nonce"]]["until"] = 0
    clerk.prepare(_job(_find(desk, run_id="other")))                    # a later preview clears old confirmations
    assert done["nonce"] not in clerk.pending
    with pytest.raises(Refused) as e:
        clerk.confirm({"nonce": done["nonce"]})
    assert e.value.code == "stale"                                      # "look at the records", not "nothing written"


def _half_written(tmp_path, desk, clerk, monkeypatch, move):
    root = tmp_path / "work"
    row = _queued(desk, root)
    preview = clerk.prepare(_job(row))
    real, load = verdicts.verify, queue.load

    def verify_then_move(*a, **kw):          # another process changes the piece between the two writes
        out = real(*a, **kw)
        move(root)
        return out

    monkeypatch.setattr(verdicts, "verify", verify_then_move)
    with pytest.raises(Unconfirmed) as e:
        clerk.confirm({"nonce": preview["nonce"]})
    assert e.value.code == "queue_not_updated"
    assert ledger.load_run(desk.p, "receipt")["verdict"]["ok"] is True
    assert (load(root)["items"]["q1"].get("verdict"), load(root)["items"]["q1"].get("note")) != (True, "read the result")
    logged = [json.loads(x)["workbench"] for x in (desk.p.state / "ui-actions.jsonl").read_text("utf-8").splitlines()]
    assert logged[-1] == {"action": "accept", "run_id": "receipt", "queue_id": "q1", "ok": True, "partial": True}
    # No command to finish it by hand: `ccx q done` would verify whatever run the piece points at now.
    assert "cmd" not in e.value.info and "ccx " not in json.dumps(e.value.info)
    return e.value.info


def test_a_verdict_written_while_its_queue_piece_moved_to_another_run_says_so(tmp_path, desk, clerk, monkeypatch):
    info = _half_written(tmp_path, desk, clerk, monkeypatch, lambda root: queue.update(root, "q1", run="later"))
    assert (info["queue_id"], info["run_id"], info["bound"], info["changed"]) == ("q1", "receipt", "later", ["run"])


def test_a_verdict_written_while_its_queue_piece_changed_status_says_so(tmp_path, desk, clerk, monkeypatch):
    info = _half_written(tmp_path, desk, clerk, monkeypatch, lambda root: queue.update(root, "q1", status="failed"))
    assert (info["queue_id"], info["run_id"], info["status"], info["bound"]) == ("q1", "receipt", "failed", "receipt")
    assert info["changed"] == ["status"] and info["gone"] is False


def test_a_verdict_given_in_a_terminal_meanwhile_is_not_called_a_status_change(tmp_path, desk, clerk, monkeypatch):
    # The piece is already "done" and waits for a verdict; `ccx q done q1 --ok 1` typed meanwhile sets its verdict only.
    info = _half_written(tmp_path, desk, clerk, monkeypatch, lambda root: queue.update(root, "q1", verdict=True))
    assert (info["changed"], info["status"], info["gone"]) == (["verdict"], "done", False)


def test_a_verdict_written_while_its_queue_piece_left_the_queue_says_so(tmp_path, desk, clerk, monkeypatch):
    real = queue.load

    def without_q1(root):
        q = real(root)
        return {**q, "items": {k: v for k, v in q["items"].items() if k != "q1"}}

    info = _half_written(tmp_path, desk, clerk, monkeypatch,
                         lambda root: monkeypatch.setattr(queue, "load", without_q1))
    assert (info["gone"], info["status"], info["bound"]) == (True, None, None)


def test_a_half_written_verdict_still_says_so_when_its_log_line_cannot_be_written(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    row = _queued(desk, root)
    preview = clerk.prepare(_job(row))
    real = verdicts.verify

    def verify_then_move(*a, **kw):
        out = real(*a, **kw)
        queue.update(root, "q1", run="later")
        _no_log(monkeypatch)
        return out

    monkeypatch.setattr(verdicts, "verify", verify_then_move)
    with pytest.raises(Unconfirmed) as e:
        clerk.confirm({"nonce": preview["nonce"]})
    assert e.value.code == "queue_not_updated" and e.value.info["bound"] == "later"


def _no_log(monkeypatch):
    real = open

    def refuse(f, *a, **kw):
        if str(f).endswith("ui-actions.jsonl"):
            raise PermissionError(13, "read-only", str(f))
        return real(f, *a, **kw)

    monkeypatch.setattr("builtins.open", refuse)


def test_a_written_verdict_and_reply_stay_confirmed_when_the_log_cannot_be_written(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    asked = board.post(root, "codex:aa", "all", "@person which file?", "topic")
    accept = clerk.prepare(_job(_find(desk, run_id="receipt")))
    reply = clerk.prepare(_job(_find(desk, source="message"), "reply", "the second one"))
    _no_log(monkeypatch)
    out = clerk.confirm({"nonce": accept["nonce"]})
    assert (out["ok"], out["logged"]) == (True, False) and ledger.load_run(desk.p, "receipt")["verdict"]["ok"] is True
    out = clerk.confirm({"nonce": reply["nonce"]})
    assert (out["ok"], out["logged"]) == (True, False) and board.entries(root)[-1]["reply_to"] == asked["id"]


def _said(infos):
    """halfWritten from the page, run by node with the Chinese wording, for each answer from the server."""
    import subprocess
    js = (Path(workbench_actions.__file__).parent / "ui_static" / "workbench.js").read_text("utf-8")
    fn = js[js.index("  function halfWritten("):js.index("  const writeError")]
    code = "const t=(zh,en)=>zh;\n" + fn + "\nconsole.log(JSON.stringify(" + json.dumps(infos) + ".map(halfWritten)));"
    out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_says_which_half_by_what_really_changed():
    base = {"queue_id": "q1", "run_id": "r1", "gone": False}
    rebound, status, verdict, tree, gone = _said([
        {**base, "changed": ["run"], "status": "done", "bound": "r2"},
        {**base, "changed": ["status"], "status": "failed", "bound": "r1"},
        {**base, "changed": ["verdict"], "status": "done", "bound": "r1"},
        {**base, "changed": ["worktree"], "status": "done", "bound": "r1"},
        {**base, "changed": [], "gone": True, "status": None, "bound": None}])
    assert "现在指向另一次运行 r2" in rebound and "只记在运行 r1 上" in rebound
    assert "状态已被改成 failed" in status
    assert "别处已给过决定" in verdict and "状态" not in verdict
    assert "工作树变了" in tree and "状态" not in tree
    assert "条目已经不在队列里了" in gone
    assert all("刷新" in x and "ccx" not in x for x in (rebound, status, verdict, tree, gone))


def test_a_reply_expiring_while_waiting_for_the_lock_is_not_written(tmp_path, desk, clerk, monkeypatch):
    root = tmp_path / "work"
    _run(desk.p, root)
    board.post(root, "codex:aa", "all", "@person which file?", "topic")
    preview = clerk.prepare(_job(_find(desk, source="message"), "reply", "the second one"))
    real = clerk._find

    def late(*a):                            # the lock came after the confirmation's time ran out
        clerk.pending[preview["nonce"]]["until"] = 0
        return real(*a)

    monkeypatch.setattr(clerk, "_find", late)
    with pytest.raises(Refused, match="expired"):
        clerk.confirm({"nonce": preview["nonce"]})
    assert len(board.entries(root)) == 1


def test_a_broken_line_in_a_thread_does_not_block_replies(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root)
    asked = board.post(root, "codex:aa", "all", "@person which file?", "topic")
    with open(root / ".ccx" / "board.jsonl", "a", encoding="utf-8") as fh:  # no addressee: the list skips it
        fh.write(json.dumps({"id": asked["id"] + 1, "thread": "topic", "from": "codex:aa", "text": "x"}) + "\n")
    preview = clerk.prepare(_job(_find(desk, source="message"), "reply", "the second one"))
    assert clerk.confirm({"nonce": preview["nonce"]})["posted"]["reply_to"] == asked["id"]


def test_a_folder_that_cannot_be_resolved_keeps_the_page(tmp_path, desk, monkeypatch):
    from ccx import gitpaths, workbench
    _linked(tmp_path / "repo", "loop")
    (tmp_path / "repo" / ".git" / "HEAD").parent.mkdir(parents=True, exist_ok=True)
    _run(desk.p, tmp_path / "repo" / ".claude" / "worktrees" / "loop", "looped", check={"passed": True})

    def loop(_):
        raise RuntimeError("Symlink loop")   # what Path.resolve raises on a symlink loop in 3.11 and 3.12
    monkeypatch.setattr(gitpaths, "_owner", loop)
    srv = ui.UI(desk.p, idle_s=60, workbench=True)
    t = _serve(srv)
    try:
        status, data = get(srv, "/api/workbench")[:2]
        assert status == 200 and [r["run_id"] for r in data["tasks"]] == ["looped"]
        assert data["projects"][0]["path"].endswith("loop")
    finally:
        srv.stop()
        t.join(5)
    assert workbench._group(tmp_path) == tmp_path


def test_rows_carry_the_folder_their_queue_and_board_live_in(tmp_path, desk):
    main = tmp_path / "repo"
    (main / ".git").mkdir(parents=True)
    tree = _linked(main, "feature")
    _run(desk.p, tree, "in-tree")
    row = _find(desk, run_id="in-tree")
    assert row["home"] == str(tree.resolve()) and row["home"] != _find_project(desk, row)["path"]


def _find_project(desk, row):
    return next(p for p in desk.snapshot()["projects"] if p["key"] == row["project"])


@pytest.mark.parametrize("case", ["after_run", "off", "archived already", "failed before", "no session"])
def test_the_preview_says_when_a_verdict_archives_the_session(tmp_path, desk, clerk, monkeypatch, case):
    from ccx import archive
    # Keep archive selection and the journal real. Stub only the external session command.
    attempted = []

    def codex(verb, sid):
        attempted.append((verb, sid))
        return True, ""

    monkeypatch.setattr(archive, "_codex", codex)
    fields = {} if case == "no session" else {"session_id": "s-1",
                                              "attempts": [{"agent": "codex", "session_id": "s-1", "seconds": 1}]}
    _run(desk.p, tmp_path / "work", check={"passed": True}, **fields)
    row = _find(desk, run_id="receipt")
    assert "archive" not in clerk.prepare(_job(row))["writes"]           # tests switch auto-archiving off
    monkeypatch.delenv("CCX_NO_AUTO_ARCHIVE")
    if case == "off":
        monkeypatch.setattr(archive, "mode", lambda p: "off")
    session = [["codex", "s-1", None]]
    if case == "archived already":
        archive._record(desk.p, {"run_id": "receipt", "sessions": session, "why": "after_run"})
    if case == "failed before":
        archive._record(desk.p, {"run_id": "receipt", "sessions": [], "archive_failed": ["s-1"],
                                 "failed_agents": {"s-1": "codex"}, "why": "after_run"})
    before = archive._entries(desk.p)
    job = clerk.prepare(_job(row))
    said = "archive" in job["writes"]
    assert not attempted and archive._entries(desk.p) == before
    clerk.confirm({"nonce": job["nonce"]})
    assert said == bool(attempted) == (case in ("after_run", "failed before"))
    assert attempted == ([("archive", "s-1")] if said else [])
    entries = archive._entries(desk.p)
    assert entries[:len(before)] == before and len(entries) == len(before) + int(said)
    if said:
        assert entries[-1]["run_id"] == "receipt" and entries[-1]["why"] == "after_run"
        assert entries[-1]["sessions"] == session and "archive_failed" not in entries[-1]
    assert ("receipt" in archive.archived_ids(desk.p)) == (said or case == "archived already")


# ---------------------------------------------------------------- linked Git worktrees
def _linked(main, name, broken=False):
    """A folder made by `git worktree add`: its `.git` file points into the main repository's `.git/worktrees`."""
    (main / ".git" / "worktrees" / name).mkdir(parents=True, exist_ok=True)
    (main / ".git" / "worktrees" / name / "commondir").write_text("../..\n", encoding="utf-8")
    tree = main / ".claude" / "worktrees" / name
    tree.mkdir(parents=True)
    (tree / ".git").write_text("not a gitdir line\n" if broken else
                               f"gitdir: {main / '.git' / 'worktrees' / name}\n", encoding="utf-8")
    return tree


def test_linked_worktrees_show_under_their_repository_and_write_in_their_own_folder(tmp_path, desk, clerk):
    main = tmp_path / "repo"
    (main / ".git").mkdir(parents=True)
    tree, broken = _linked(main, "feature"), _linked(main, "bad", broken=True)
    _run(desk.p, main, "on-main", check={"passed": True})
    _run(desk.p, tree, "in-tree", check={"passed": True})
    _run(desk.p, broken, "in-broken", check={"passed": True})
    for root, rid in ((main, "on-main"), (tree, "in-tree")):       # each folder has its own queue, both "q1"
        queue.add(root, "piece", "brief")
        queue.update(root, "q1", status="done", run=rid)
    board.post(tree, "codex:aa", "all", "@person which file?", "topic")
    data = desk.snapshot()
    by_path = {Path(p["path"]): p for p in data["projects"]}
    assert set(by_path) == {main.resolve(), broken.resolve()}       # one repository; a broken .git file stays apart
    repo = by_path[main.resolve()]
    assert repo["counts"] == {"review": 2, "asks": 1} and repo["progress"] == {"total": 2, "accepted": 0}
    rows = {r.get("run_id") or "message": r for r in data["tasks"]}
    assert rows["on-main"]["project"] == rows["in-tree"]["project"] == rows["message"]["project"] == repo["key"]
    assert rows["in-broken"]["project"] == by_path[broken.resolve()]["key"]
    assert len({r["key"] for r in data["tasks"]}) == len(data["tasks"]) == 4
    assert {r["run_id"] for r in Desk(desk.p, main, 7).snapshot()["tasks"] if r.get("run_id")} == {"on-main", "in-tree"}
    # Writes go where the records are: the worktree's own queue and board, never the main repository's.
    before = queue.load(main)["items"]["q1"]
    preview = clerk.prepare(_job(rows["in-tree"]))
    assert preview["path"] == str(tree.resolve()) and f"--cwd {ui._q(str(tree.resolve()))}" in preview["cmd"]
    clerk.confirm({"nonce": preview["nonce"]})
    assert queue.load(tree)["items"]["q1"]["verdict"] is True and queue.load(main)["items"]["q1"] == before
    answer = clerk.prepare(_job(_find(desk, source="message"), "reply", "the second one"))
    clerk.confirm({"nonce": answer["nonce"]})
    assert board.entries(tree)[-1]["text"] == "the second one" and not board.entries(main)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER for the workbench smoke")
def test_workbench_in_browser_replies_accepts_and_returns_only_on_confirm(tmp_path, desk):
    from test_ui_runs import HeadlessBrowser
    root, other = tmp_path / "one", tmp_path / "two"
    _run(desk.p, root, "one", check={"passed": True})
    _run(desk.p, other, "two", check={"passed": True})
    asked = board.post(root, "codex:one", "all", "@person proceed?", "topic")
    board.post(other, "codex:two", "claude:lead", "built, tests pass", "notice")      # a note: nobody waits
    cat = projects.store(desk.p)
    cat.parent.mkdir(parents=True, exist_ok=True)
    cat.write_text(json.dumps({"projects": [{"path": str(tmp_path / f"idle{i}"), "name": f"idle{i}"}
                                            for i in range(3)]}), "utf-8")
    tasks = desk.snapshot()["tasks"]
    keys = {r.get("run_id"): r["key"] for r in tasks}
    question = next(r["key"] for r in tasks if r.get("status") == "asks")
    note = next(r["key"] for r in tasks if r.get("status") == "message")
    written = (desk.p.hub, root / ".ccx", other / ".ccx")           # the only places a confirmation may write

    def elsewhere():
        return {f: v for f, v in _files(tmp_path).items() if not any(f == w or w in f.parents for w in written)}

    before, hub_before = elsewhere(), _files(desk.p.hub)
    srv = ui.UI(desk.p, idle_s=60, workbench=True)
    thread = _serve(srv)
    b = None

    def open_task(key):
        b.evaluate(f"""document.querySelector('.task[data-key="{key}"]').click()""")
        b.wait_for(f"""location.hash==='#task={key}' && !!document.querySelector('#decision #draft')""")

    def preview(verb, text, reason=""):
        b.evaluate(f"""(()=>{{const d=document.querySelector('#draft'); d.value={json.dumps(text)};
            d.dispatchEvent(new Event('input'));
            const r=document.querySelector('#reason'); if (r) {{ r.value={json.dumps(reason)}; r.dispatchEvent(new Event('change')); }}
            document.querySelector('[data-verb="{verb}"]').click();}})()""")
        b.wait_for("document.querySelector('#confirm').open && !document.querySelector('#commit').disabled")
        return b.evaluate("document.querySelector('#preview').innerText")

    try:
        b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#decision')")
        assert b.evaluate("/^#task=[0-9a-f]{32}$/.test(location.hash) && !location.search")
        # Projects with no recent task fold into one line; it opens on a click, and the search finds them anyway.
        assert b.evaluate("document.querySelectorAll('#projects button').length") == 4
        fold = "document.querySelector('#projects button.more')"
        assert b.evaluate(f"{fold}.getAttribute('aria-expanded')") == "false"
        assert not b.evaluate("document.querySelector('#projects').innerText.includes('idle1')")
        b.evaluate(f"{fold}.click()")
        b.wait_for("document.querySelector('#projects').innerText.includes('idle1')")
        assert b.evaluate(f"{fold}.getAttribute('aria-expanded')") == "true"
        b.evaluate(f"{fold}.click()")
        b.wait_for("!document.querySelector('#projects').innerText.includes('idle1')")
        # A message that waits for nobody offers a reply but never says it waits for you.
        open_task(note)
        assert not b.evaluate("document.querySelector('#decision').classList.contains('question')")
        heading = b.evaluate("document.querySelector('#decision h2').innerText")
        assert "等你答复" not in heading and "Waiting" not in heading
        open_task(question)
        assert b.evaluate("document.querySelector('#decision').classList.contains('question')")
        # Reply: the preview names the question and writes nothing; the confirmation writes one board message.
        shown = preview("reply", "yes, go on")
        assert f"#{asked['id']}" in shown and "yes, go on" in shown
        assert _files(desk.p.hub) == hub_before and len(board.entries(root)) == 1
        b.evaluate("document.querySelector('#commit').click()")
        b.wait_for("!document.querySelector('#confirm').open")
        reply = board.entries(root)[-1]
        assert (reply["from"], reply["reply_to"], reply["text"], reply["via"]) == ("user", asked["id"], "yes, go on", "ui")
        # A draft begun before the record changed: the reminder shows until a preview of the current version; after
        # that preview is cancelled, typing on does not bring it back.
        stale = "document.querySelector('#decision').innerText"
        warned = "(t => t.includes('预览前请先看一眼最新内容') || t.includes('Check the latest before previewing'))"
        open_task(keys["one"])
        b.evaluate("""(()=>{const d=document.querySelector('#draft'); d.value='first words';
            d.dispatchEvent(new Event('input'));})()""")
        run_one = desk.p.runs / "one" / "run.json"
        rec = json.loads(run_one.read_text(encoding="utf-8"))
        run_one.write_text(json.dumps({**rec, "touched": 1}), encoding="utf-8")
        b.evaluate("document.querySelector('#refresh').click()")
        b.wait_for(f"{warned}({stale})")
        preview("reject", "first words")
        b.evaluate("document.querySelector('#cancel').click()")
        b.wait_for("!document.querySelector('#confirm').open")
        b.evaluate("""(()=>{const d=document.querySelector('#draft'); d.value='first words, and more';
            d.dispatchEvent(new Event('input'));})()""")
        open_task(keys["two"])
        open_task(keys["one"])
        assert b.evaluate("document.querySelector('#draft').value") == "first words, and more"
        assert not b.evaluate(f"{warned}({stale})")
        # Accept: the preview shows the equivalent command; the confirmation records the verdict.
        assert "ccx verify one --ok 1" in preview("accept", "read the result")
        from ccx import ability
        hold = ability._lock(desk.p, name="workbench.lock")              # another window is writing: this one waits
        hold.__enter__()
        try:
            b.evaluate("document.querySelector('#commit').click()")
            b.wait_for("document.querySelector('#cancel').disabled")
            for kind in ("keyDown", "keyUp") * 2:                           # Esc twice while it writes
                b.call("Input.dispatchKeyEvent", {"type": kind, "key": "Escape", "code": "Escape",
                                                  "windowsVirtualKeyCode": 27})
            assert b.evaluate("document.querySelector('#confirm').open")
        finally:
            hold.__exit__(None, None, None)
        b.wait_for("!document.querySelector('#confirm').open")
        assert json.loads((desk.p.runs / "one" / "run.json").read_text(encoding="utf-8"))["verdict"]["ok"] is True
        # Return, overtaken: another writer records a verdict after the preview; the page writes nothing and says so.
        open_task(keys["two"])
        assert "--ok 0 --reason wrong" in preview("reject", "use UTC", "wrong")
        verdicts.verify(desk.p, "two", True, "accepted elsewhere")
        b.evaluate("document.querySelector('#commit').click()")
        b.wait_for("!document.querySelector('#cancel').disabled && document.querySelector('#commit').disabled")
        said = b.evaluate("document.querySelector('#confirmError').innerText")
        assert "Nothing was written" in said or "什么也没写" in said
        assert json.loads((desk.p.runs / "two" / "run.json").read_text(encoding="utf-8"))["verdict"]["ok"] is True
        b.evaluate("document.querySelector('#cancel').click()")
        b.wait_for("!document.querySelector('#confirm').open")
        b.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 820, "deviceScaleFactor": 1, "mobile": True})
        b.call("Page.reload", {})
        b.wait_for("document.body?.classList.contains('showItem') && !!document.querySelector('#detail h1')")
        assert b.evaluate("location.hash") == "#task=" + keys["two"]
        assert b.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert elsewhere() == before
    finally:
        if b:
            b.close()
        srv.stop()
        thread.join(5)


def _unverified(desk, root):
    """A read-only piece whose result nobody checked: the page offers to accept it."""
    _run(desk.p, root, "receipt", label="q:q1")
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="unverified", run="receipt")
    return _find(desk, run_id="receipt")


@pytest.mark.parametrize("where", ["page", "terminal"])
def test_an_accept_taken_back_by_ccx_verify_reads_the_same_wherever_it_was_given(tmp_path, desk, clerk, monkeypatch, where):
    root = tmp_path / "work"
    row = _unverified(desk, root)
    if where == "page":
        clerk.confirm({"nonce": clerk.prepare(_job(row))["nonce"]})
    else:
        assert cli.main(["q", "done", "q1", "--ok", "1", "--note", "read the result", "--cwd", str(root)]) == 0
    monkeypatch.chdir(root)
    assert cli.main(["verify", "receipt", "--ok", "0", "--note", "the totals are wrong after all"]) == 0
    item = queue.load(root)["items"]["q1"]
    assert (item["verdict"], _find(desk, run_id="receipt")["status"]) == (False, "rejected")


def test_a_done_piece_accepted_in_the_terminal_and_taken_back_reads_rejected(tmp_path, desk, monkeypatch):
    """#1626: not "contradicting records" with nothing to press."""
    root = tmp_path / "work"
    _unverified(desk, root)
    queue.update(root, "q1", status="done")
    assert cli.main(["q", "done", "q1", "--ok", "1", "--note", "read the result", "--cwd", str(root)]) == 0
    monkeypatch.chdir(root)
    assert cli.main(["verify", "receipt", "--ok", "0", "--note", "the totals are wrong after all"]) == 0
    assert (queue.load(root)["items"]["q1"]["verdict"], _find(desk, run_id="receipt")["status"]) == (False, "rejected")


@pytest.mark.parametrize("held", [False, True])
def test_an_accept_whose_parents_cannot_be_updated_now_still_counts(tmp_path, desk, clerk, monkeypatch, held):
    """#1629: the verdict and the queue are written; only the update after them met a busy queue. `held`: another
    program has the queue file open, so that it cannot be read back either."""
    root = tmp_path / "work"
    row = _unverified(desk, root)

    def busy(*_, **__):
        if not held:
            raise RuntimeError("queue lock still busy")
        mp.setattr(queue, "load", busy)
        raise queue.QueueUnreadable("queue file still busy")
    with monkeypatch.context() as mp:
        mp.setattr(queue, "close_parents", busy)
        out = clerk.confirm({"nonce": clerk.prepare(_job(row))["nonce"]})
    assert "still busy" in str(out) and "ccx q run" in str(out), out
    assert queue.load(root)["items"]["q1"]["verdict"] is True
