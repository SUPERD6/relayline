"""Current-project card, through the CLI from a separate project. conftest isolates the hub and tool homes."""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from ccx import board, ledger, queue
from ccx.config import paths
from test_workbench import _linked, _run


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    root = tmp_path / "example"
    (root / ".git").mkdir(parents=True)
    (root / "src").mkdir()
    return root


def now(root, *args):
    cli = Path(__file__).resolve().parents[1] / "ccx.py"
    result = subprocess.run([sys.executable, str(cli), "now", *args], cwd=root / "src",
                            capture_output=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert not result.stderr, result.stderr
    return json.loads(result.stdout) if "--json" in args else result.stdout


def task(root, tid, *statuses):
    folder = root / ".ccx" / "tasks" / tid
    folder.mkdir(parents=True)
    steps = [{"n": i, "title": f"Step {i}", "status": s} for i, s in enumerate(statuses, 1)]
    plan = {"id": tid, "title": "Migration", "agent": "claude", "steps": steps}
    (folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return folder


def snapshot(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in root.rglob("*")}


def test_card_groups_evidence_and_no_writes(project, tmp_path):
    p = paths()
    _run(p, project, "live", state="running", label="Import", result=None)
    _run(p, project, "sent", label="Export", check={"passed": True}, checked_tree="previous",
         review={"verdict": "pass"}, result={"status": "done", "next_step": "Inspect sample"})
    _run(p, tmp_path / "elsewhere", "foreign", label="Other project")
    queue.add(project, "Publish", "After review")
    task(project, "move", "done", "failed")
    board.post(project, "claude", "all", "@person Which format?", "choice")
    before = snapshot(tmp_path)
    card = now(project, "--json")
    text = now(project)
    assert snapshot(tmp_path) == before
    assert card["project"] == "example" and card["incomplete"] == 0
    assert datetime.fromisoformat(card["computed_at"]).tzinfo
    assert "example" in text and "complete" in text and "Other project" not in text
    assert text.strip().endswith(card["notice"]) and "not instructions" in card["notice"]

    pending = {"version": 1, "execution": "unknown", "delivery": "unknown", "check": "missing",
               "review": "missing", "decision": "pending", "revision": "unknown"}
    expected = [
        ("waiting", "message", "@person Which format?", None),
        ("stuck", "checkpoint", "Migration", {**pending, "execution": "interrupted"}),
        ("running", "run", "Import", {**pending, "execution": "running"}),
        ("queued", "queue", "Publish", pending),
        ("delivered", "run", "Export", {**pending, "execution": "finished", "delivery": "done",
                                        "check": "passed", "review": "passed"}),
    ]
    assert [(r["group"], r["source"], r["title"], r.get("facts")) for r in card["items"]] == expected
    assert "facts" not in card["items"][0]
    assert card["items"][1]["worker"] == "claude" and "1/2" in text
    assert card["items"][2]["worker"] == "codex" and "Inspect sample" in text
    headings = ["Waiting for you", "Stuck or failed", "Running", "Queued", "Delivered"]
    pos = 0
    for heading, (_, _, title, facts) in zip(headings, expected):
        line = text.index(title, text.index(heading, pos))
        pos = text.index("\n", line)
        for key in ("execution", "delivery", "check", "review", "decision"):
            if facts:
                assert f"{key} {facts[key]}" in text[line:pos]
        assert ("version unknown" in text[line:pos]) == bool(facts)


def test_linked_once_and_independent_task_with_same_title(project):
    task(project, "linked", "doing")
    task(project, "independent", "done", "todo")
    _run(paths(), project, "active", label="Migration", task="linked", step=1, state="running", result=None)
    rows = now(project, "--json")["items"]
    assert sorted(r["task"] for r in rows) == ["independent", "linked"]
    assert next(r for r in rows if r["task"] == "linked")["run_id"] == "active"
    assert next(r for r in rows if r["task"] == "independent")["next"] == "Step 2"


def test_old_unresolved_runs_and_soft_decision_remain(project):
    old = time.time() - 30 * 86400
    p = paths()
    for rid, extra in [("pending", {}), ("soft", {"verdict": {"ok": True, "soft": True}}),
                       ("failed", {"ok": False, "kind": "check_failed"})]:
        _run(p, project, rid, ts=old, **extra)
        os.utime(p.runs / rid / "run.json", (old, old))
    rows = now(project, "--json")["items"]
    assert {r["run_id"]: r["group"] for r in rows} == {
        "failed": "stuck", "pending": "delivered", "soft": "delivered"}


def test_empty_card(project, tmp_path):
    before = snapshot(tmp_path)
    assert "No open work" in now(project)
    assert now(project, "--json")["items"] == []
    assert snapshot(tmp_path) == before


def test_no_transient_writes_network_or_processes(project, tmp_path, monkeypatch):
    # A directory snapshot alone would miss a temporary file created and immediately removed.
    _run(paths(), project, "live", state="running", result=None)
    task(project, "pause", "done", "todo")
    (tmp_path / "sitecustomize.py").write_text(
        "import os, sys\n"
        "def audit(event, args):\n"
        "    write = event == 'open' and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR)\n"
        "    if write or event in ('os.remove', 'os.mkdir', 'os.rename', 'subprocess.Popen', 'socket.connect'):\n"
        "        print('unexpected side effect', event, args[0], file=sys.stderr)\n"
        "        raise PermissionError(event)\n"
        "sys.addaudithook(audit)\n", encoding="utf-8", newline="")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert len(now(project, "--json")["items"]) == 2


def test_refresh_excludes_closed_work(project):
    p = paths()
    _run(p, project, "accepted", verdict={"ok": True})
    ledger.append_event(p, {"type": "verify", "run_id": "accepted", "ok": True})
    queue.add(project, "Queued", "brief")
    question = board.post(project, "codex", "all", "@person approve?", "decision")
    assert [r["group"] for r in now(project, "--json")["items"]] == ["waiting", "queued"]
    board.post(project, "user", "codex", "Yes", reply_to=question["id"])
    queue.update(project, "q1", status="done", verdict=True)
    assert now(project, "--json")["items"] == []


def test_linked_checkout_sees_main_project_board_and_tasks(project):
    tree = _linked(project, "feature")
    (tree / "src").mkdir()
    board.post(project, "codex", "all", "@person which?", "decision")
    task(project, "move", "todo")
    assert [r["source"] for r in now(tree, "--json")["items"]] == ["message", "checkpoint"]


@pytest.mark.parametrize("source", ["run", "checkpoint", "board", "queue", "ledger", "catalog", "end"])
def test_corrupt_record_keeps_the_rest(project, source):
    p = paths()
    _run(p, project, "good")
    queue.add(project, "To do", "brief")
    board.post(project, "codex", "all", "@person pick?", "topic")
    folder = task(project, "broken", "todo")
    (p.runs / "bad").mkdir()
    file = {"run": p.runs / "bad" / "run.json", "checkpoint": folder / "plan.json",
            "board": project / ".ccx" / "board.jsonl", "queue": queue.qdir(project) / "queue.jsonl",
            "ledger": p.ledger, "catalog": p.state / "projects.json", "end": p.runs / "good" / "end.json"}[source]
    with file.open("ab") as f:
        f.write(b"{bad\n")
    card = now(project, "--json")
    assert card["incomplete"] == 1
    assert {r["source"] for r in card["items"]} >= {"message", "run", "queue"}
    text = now(project)
    assert "incomplete (1 record unreadable)" in text and "good" in text


def test_limit_counts_whole_items_and_all_restores_them(project):
    for n in range(20):
        _run(paths(), project, f"id-{n}", label="Long title " + "x" * 100)
    short = now(project)
    assert len(short) <= 1200
    omitted = int(re.search(r"(\d+) more", short)[1])
    assert "ccx now --all" in short and omitted + short.count("Long title") == 20
    assert now(project, "--all").count("Long title") == len(now(project, "--json")["items"]) == 20
