"""Look while --bg has returned but its child is held before its first write (#2167)."""
import json
import os
import subprocess
from unittest.mock import patch

import pytest

from ccx import apijobs, apiread, cli, desk_events, desk_seen, ledger, now, runners, ui, viewdata, viewreader, workbench
from ccx.commands import delegation
from ccx.config import Paths


@pytest.fixture
def start(tmp_path, monkeypatch):
    p = Paths(tmp_path / "hub")
    here = tmp_path / "project"
    here.mkdir()
    monkeypatch.chdir(tmp_path)       # --cwd need not be the launching terminal's folder
    monkeypatch.delenv("CCX_BG_ID", raising=False)
    monkeypatch.setattr(delegation.personcheck, "hand_on", lambda *a: "1")
    monkeypatch.setattr("time.sleep", lambda *_: pytest.fail("listing must not wait for starts"))
    monkeypatch.setattr(now.now_github, "collect", lambda *a, **kw: ([], "not applicable", False))
    monkeypatch.setattr(now.now_sessions, "collect", lambda *a, **kw: ([], []))
    with patch("time.time", return_value=1800000000), patch("subprocess.Popen") as spawn:
        def launch(folder=here):
            argv = ["run", "--bg", "--cwd", str(folder), "--worktree", "task words are private"]
            answer = delegation._background(argv, p, cwd=folder)
            return p.runs / answer["run_id"]
        yield p, here, launch, spawn


def overview(p, root, monkeypatch):
    for name in ("quota_view", "month_view", "_inbox", "today_view", "measured_ref", "start_hint"):
        monkeypatch.setattr(ui, name, lambda *a: {})
    monkeypatch.setattr(ui, "leads", lambda *a: [])
    return ui.collect(p, root)


def test_started_ids_have_no_authority_and_keep_their_project(start, monkeypatch):
    p, project, launch, spawn = start
    other = project.with_name("unrelated")
    other.mkdir()
    unrelated = launch(other)
    d = launch(project / ".." / project.name)
    assert spawn.call_count == 2 and not (d / "run.json").exists()
    assert all("task words" not in f.read_text(encoding="utf-8") for f in d.iterdir())
    rd = viewreader.Reader(p)
    index, entries = workbench.collect(rd, project, None)
    assert not index["incomplete"] and unrelated.name not in json.dumps(index)
    row, = index["tasks"]
    assert row["run_id"] == d.name and row["status"] == "queued" and not row["actions"]
    assert row["facts"]["execution"] == "unknown" and not entries[row["key"]].record
    assert not entries[row["key"]].detail(rd, entries)["brief"]
    card = now.collect(p, project, offline=True)
    assert d.name in now.render(card, True) and unrelated.name not in json.dumps(card)
    events = desk_seen.report(p, desk_events.collect(p, project, 7), 7)
    assert [c["run_id"] for c in events["changes"]] == [d.name]
    jobs = apijobs.collect(rd)
    assert jobs[d.name].root == project and jobs[d.name].unreadable and not jobs[d.name].runs
    home = overview(p, project, monkeypatch)
    piece, = home["projects"][0]["tasks"][0]["pieces"]
    assert piece["run_id"] == d.name and not piece["ctl"] and not piece["act"]
    assert not home["running"] and unrelated.name not in json.dumps(home)
    reads = apiread.Reads(p)
    monkeypatch.setattr(reads, "_agents", lambda *a: [])
    monkeypatch.setattr(reads, "_needs", lambda *a: [])
    monkeypatch.setattr(reads, "_spend", lambda *a: {})
    caller = apiread.Caller("ai", "codex", project)
    out = reads.look({"project": caller.project, "only": ["jobs", "projects"]}, caller)
    assert unrelated.name not in json.dumps(out)
    assert out["projects"][0]["open"] == 1
    job, = out["jobs"]
    assert job["id"] == d.name and job["proof"] == "unknown" and not job["can"] and job["lane"] == "doing"


def test_published_run_wins_even_on_the_same_polling_reader(start, monkeypatch):
    p, project, launch, _ = start
    d = launch()
    rd = viewreader.Reader(p)
    first, = workbench.collect(rd, project, None)[0]["tasks"]
    f = d / "run.json"
    f.write_text("{", encoding="utf-8")
    os.utime(f, (1800000000, 1800000000))
    bad = workbench.collect(rd, project, None)[0]
    assert not bad["tasks"] and bad["incomplete"] == 1
    home = overview(p, project, monkeypatch)
    assert not home["projects"] and home["unreadable_lines"] == 1
    rec = dict(run_id=d.name, ts=1800000000, state="running", cwd=str(project), label="now running")
    f.write_text(json.dumps(rec), encoding="utf-8")
    os.utime(f, (1800000000, 1800000000))
    row, = workbench.collect(rd, project, None)[0]["tasks"]
    assert row["key"] == first["key"] and row["status"] == "running" and row["title"] == "now running"
    assert not apijobs.collect(rd)[d.name].unreadable
    f.write_text(json.dumps(dict(rec, state="finished", ephemeral=True)), encoding="utf-8")
    assert not workbench.collect(rd, project, None)[0]["tasks"]       # a refusal is final too


def test_missing_identity_expiry_and_window(start):
    p, project, launch, spawn = start
    d = launch()
    rd = viewreader.Reader(p)
    for days, at in ((1 / 86400, 1800000002), (None, 1800000000 + viewdata.STALE_MIN * 60 + 1)):
        index, _ = workbench.collect(rd, project, days, now=at)
        assert not index["tasks"] and not index["incomplete"]
    (d / "bg.pending").write_text("{", encoding="utf-8")
    index, _ = workbench.collect(rd, project, None)
    assert index["incomplete"] == 1 and not index["tasks"] and d.name not in json.dumps(index)
    assert desk_seen.report(p, index, 7)["incomplete"] == 1
    spawn.side_effect = OSError("could not launch")
    with pytest.raises(OSError):
        launch()
    assert not workbench.collect(rd, project, None)[0]["tasks"]


def test_dead_child_is_not_reported_as_running_or_finished(start, monkeypatch):
    p, project, launch, spawn = start
    spawn.return_value.pid = 42
    monkeypatch.setattr(delegation, "proc_start", lambda pid: "first")
    monkeypatch.setattr(runners, "ccx_alive", lambda rec: False)
    d = launch()
    events = desk_seen.report(p, desk_events.collect(p, project, 7), 7)
    change, = events["changes"]
    assert change["run_id"] == d.name and change["stuck_basis"] == "process_gone"
    row, = now.collect(p, project, offline=True)["items"]
    assert row["status"] == "stale" and row["facts"]["execution"] == "unknown"
    assert not (d / "run.json").exists()


def test_unknown_scope_and_write_failure_never_launch_twice(start, monkeypatch):
    p, project, launch, spawn = start
    with patch.object(ledger, "atomic_json", side_effect=PermissionError):
        d = launch()
    assert spawn.call_count == 1
    os.utime(d / "bg.log", (1800000000, 1800000000))
    other = project.with_name("other")
    other.mkdir()
    for root in (project, other):
        card = now.collect(p, root, offline=True)
        assert card["incomplete"] == 1 and d.name not in json.dumps(card)
    assert overview(p, other, monkeypatch)["unreadable_lines"] == 1


def test_reserved_ids_and_hidden_launches_are_not_work(start):
    p, project, _, _ = start
    ledger.new_run_id(p)
    delegation._background(["run", "--bg", "test"], p, cwd=project, hidden=True)
    index, _ = workbench.collect(viewreader.Reader(p), project, None)
    assert not index["tasks"] and not index["incomplete"]


def test_dispatch_uses_the_parsed_project_not_its_own_folder(start, monkeypatch, capsys):
    p, project, _, spawn = start
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    argv = ["run", "--bg", "--to", "codex", "--mode", "read", "--cwd", str(project), "review"]
    monkeypatch.setattr("sys.argv", ["ccx", *argv])
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "")):  # no git repository
        assert delegation._cmd_run(cli.parse(argv)) == 0
    answer = json.loads(capsys.readouterr().out)
    assert spawn.call_count == 1 and answer["state"] == "started"
    row, = now.collect(p, project, offline=True)["items"]
    assert row["run_id"] == answer["run_id"]


def test_no_silent_loss_of_a_batch(start):
    p, project, launch, _ = start
    folders = [launch() for _ in range(20)]
    ids = {d.name for d in folders}
    for d in folders[:16]:
        rec = dict(run_id=d.name, cwd=str(project), state="running", ts=1800000000)
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    card = now.collect(p, project, offline=True)
    assert not card["incomplete"] and len(card["items"]) == 20
    assert {i["run_id"] for i in card["items"]} == ids
