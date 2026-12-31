"""Look while --bg has returned but its child is held before its first write (#2167)."""
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ccx import apijobs, apiread, cli, desk_events, desk_seen, ledger, now, runners, standby, ui, viewdata, viewreader, workbench
from ccx.commands import delegation, go_on
from ccx.config import Paths
from test_api_starts import Calls


@pytest.fixture
def start(tmp_path, monkeypatch):
    p = Paths(tmp_path / "hub")
    here = tmp_path / "project"
    here.mkdir()
    monkeypatch.chdir(tmp_path)       # --cwd need not be the launching terminal's folder
    monkeypatch.delenv("CCX_BG_ID", raising=False)
    monkeypatch.setenv("CCX_HUB", str(p.hub))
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


def api(p, monkeypatch):
    reads = apiread.Reads(p)
    monkeypatch.setattr(reads, "_agents", lambda *a: [])
    monkeypatch.setattr(reads, "_needs", lambda *a: [])
    monkeypatch.setattr(reads, "_spend", lambda *a: {})
    return reads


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
    reads = api(p, monkeypatch)
    caller = apiread.Caller("ai", "codex", project)
    out = reads.look({"only": ["jobs", "projects"]}, caller)
    assert unrelated.name not in json.dumps(out)
    assert out["projects"] == []  # scope the notice to its owner without making it a selectable project
    # nothing is unreadable here: it only has no record yet
    assert out["starting"] == [{"id": d.name, "project": caller.project}] and "unread" not in out
    assert not out["jobs"] and not any(out["counts"].values())
    assert "starting" not in reads.look({"only": ["projects"]}, caller)
    with pytest.raises(apiread.Refused) as unknown:
        reads.look({"project": caller.project, "only": ["jobs", "projects"]}, caller)
    assert unknown.value.code == "not_found"
    with pytest.raises(apiread.Refused, match="first run record") as pending:
        reads.job({"id": d.name, "lang": "en"}, caller)
    assert pending.value.code == "unreadable"
    with pytest.raises(apiread.Refused) as outside:
        reads.job({"id": unrelated.name}, caller)
    assert outside.value.code == "not_found"


def pending_question(root):
    from ccx import board, decisions, queue
    queue.add(root, "piece", "read notes")
    decisions.hold(root, "q1", "Which file?", "old,new")
    board.post(root, "codex:one", "all", "@person which file?", "topic")


class TestStartTargets(Calls):
    def setUp(self):
        super().setUp()
        from ccx import projects
        from test_workbench import _run
        projects.save(self.p, {"projects": []})
        self.a = self.work.with_name("alpha")
        self.a.mkdir()
        self.aid = viewdata.project_key(self.a)
        _run(self.p, self.work, "beta", tier="T2", ts=time.time() - 60)

    def test_look_and_plan_keep_the_same_project_with_pending_or_exited_starts(self):
        from test_workbench import _run
        wish = {"task": "read notes", "mode": "read", "to": {"agent": "codex"}}
        before = self.ask("look")["projects"]
        assert [x["id"] for x in before] == [self.pid]
        rid = ledger.new_run_id(self.p)
        ledger.note_background(self.p.runs / rid, self.a, False, 42, "first")
        with patch.object(runners, "win_unread", return_value=False), patch.object(runners, "starting") as alive:
            for live in (True, False):
                alive.return_value = live
                got = self.ask("look")
                assert got["starting"] == [{"id": rid, "project": self.aid, **({} if live else {"gone": True})}]
                assert "unread" not in got and got["projects"] == before
                assert self.ask("plan", wish=wish, open=got["projects"][0]["id"])["plan"]["project"] == before[0]
                self.no("not_found", "plan", wish=wish, project=self.aid)
            _run(self.p, self.a, "older", tier="T2", ts=time.time() - 120)
            for live in (True, False):
                alive.return_value = live
                rows = self.ask("look")["projects"]
                assert [x["id"] for x in rows] == [self.pid, self.aid]
                assert rows[1]["open"] == 0 and rows[1]["last_at"] < rows[0]["last_at"]
                assert self.ask("plan", wish=wish, open=rows[0]["id"])["plan"]["project"] == before[0]
                # The plan returns the resolved path even when TEMP used a Windows 8.3 alias.
                assert self.ask("plan", wish=wish, project=self.aid)["plan"]["project"]["folder"] == str(self.a.resolve())

    def test_an_old_queue_answer_cannot_use_a_start_as_its_target(self):
        from ccx import projects, queue
        pending_question(self.a)
        self.known(self.a)
        need, = self.ask("look")["needs"]
        assert need["project"] == self.aid and [o["key"] for o in need["options"]] == ["old", "new"]
        projects.save(self.p, {"projects": []})
        assert not self.ask("look")["needs"]
        ledger.note_background(self.p.runs / ledger.new_run_id(self.p), self.a, False, None)
        self.no("changed", "answer", need=need["id"], option="new", request_id="old-answer")
        assert not self.ask("look")["needs"] and queue.open_question(queue.load(self.a)["items"]["q1"])
        self.known(self.a)
        assert self.ask("look")["needs"] == [need]
        assert self.ask("answer", need=need["id"], option="new", request_id="new-answer")["done"]["did"]
        assert not queue.open_question(queue.load(self.a)["items"]["q1"])


@pytest.mark.parametrize("gone", [False, True])
def test_overview_start_does_not_open_a_project_map(tmp_path, monkeypatch, gone):
    from ccx import board
    from test_workbench import _run
    p, root, known = Paths(tmp_path / "hub"), tmp_path / "unlisted", tmp_path / "known"
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    root.mkdir()
    _run(p, known, "known-run")
    board.post(root, "codex:one", "all", "unlisted thread", "topic")
    board.post(known, "codex:two", "all", "listed thread", "other")
    monkeypatch.setattr(runners, "starting", lambda rec: not gone)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    pending = p.runs / ledger.new_run_id(p)
    ledger.note_background(pending, root, False, 42)
    with patch.object(ui, "board_entries", wraps=ui.board_entries) as reads:
        home = overview(p, None, monkeypatch)
    folders = {call.args[1] for call in reads.call_args_list}
    assert known in folders and root not in folders
    notice, = [pr for pr in home["projects"] if pr["path"] == str(root)]
    task, = notice["tasks"]
    assert task["kind"] == "start" and task["pieces"][0]["run_id"] == pending.name
    assert [m["id"] for m in home["maps"]] == [ui.project_key(known)]
    assert [t["text"] for t in home["maps"][0]["threads"]] == ["listed thread"]
    assert "unlisted thread" not in json.dumps(home)


@pytest.mark.parametrize("gone", [False, True])
def test_workbench_only_reads_a_queue_and_board_with_an_independent_project(tmp_path, monkeypatch, gone):
    from ccx import project
    from test_workbench import _run
    p, a, b = Paths(tmp_path / "hub"), tmp_path / "alpha", tmp_path / "beta"
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    a.mkdir()
    pending_question(a)
    project.handoff(a, "codex", "claude", "previous handoff")
    _run(p, b, "beta", ts=time.time() - 60)
    desk = workbench.Desk(p, None, 7)
    before = desk.snapshot()
    assert [x["path"] for x in before["projects"]] == [str(b)]
    rid = ledger.new_run_id(p)
    monkeypatch.setattr(runners, "starting", lambda rec: not gone)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    ledger.note_background(p.runs / rid, a, False, 42, "first")
    got = desk.snapshot()
    assert got["projects"] == before["projects"]
    assert {x["run_id"] for x in got["tasks"]} == {"beta", rid}
    row, = [x for x in got["tasks"] if x["run_id"] == rid]
    assert row["status"] == ("stale" if gone else "queued")
    assert not row["actions"] and not desk.detail(row["key"])["handoffs"]
    notice, = [c for c in desk_seen.report(p, got, 7)["changes"] if c["run_id"] == rid]
    assert notice["project"] == a.name and notice["cwd"] == str(a)
    with pytest.raises(FileNotFoundError):
        desk.project_root(row["project"])
    _run(p, a, "older", ts=time.time() - 120)
    known = desk.snapshot()
    assert {x["source"] for x in known["tasks"] if x["project"] == row["project"]} == {"run", "message", "queue"}
    assert desk.project_root(row["project"]) == a
    assert any("reply" in x["actions"] for x in known["tasks"])
    assert any(x.get("answer_with") for x in known["tasks"])


def test_api_poll_refreshes_the_affected_project_before_and_after_publication(start, monkeypatch):
    p, project, launch, _ = start
    reads = api(p, monkeypatch)
    mine = apiread.Caller("ai", "codex", project)
    other = apiread.Caller("ai", "codex", project.with_name("other"))
    query = {"only": ["jobs"]}
    before = reads.look(query, mine)
    d = launch()
    notice = reads.changes({"since": before["upto"]}, mine)
    assert "jobs" in notice["again"] and not notice["jobs"]
    pending = reads.look(query, mine)
    assert [x["id"] for x in pending["starting"]] == [d.name] and not pending.get("unread") and not pending["jobs"]
    outside = reads.look(query, other)
    assert not outside.get("starting") and not outside.get("unread") and not outside["jobs"]
    ledger.atomic_json(d / "run.json", dict(run_id=d.name, cwd=str(project), state="running",
                                           ts=1800000000, mode="read", to="codex"))
    os.utime(d / "run.json", (1800000000, 1800000000))
    news = reads.changes({"since": pending["upto"]}, mine)
    assert [j["id"] for j in news["jobs"]] == [d.name]
    after = reads.look(query, mine)
    assert not after.get("starting") and not after.get("unread") and [j["id"] for j in after["jobs"]] == [d.name]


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
    p, project, launch, _ = start
    d = launch()
    rd = viewreader.Reader(p)
    for days, at in ((1 / 86400, 1800000002), (None, 1800000000 + viewdata.STALE_MIN * 60 + 1)):
        index, _ = workbench.collect(rd, project, days, now=at)
        assert not index["tasks"] and not index["incomplete"]
    marker = d / "bg.pending"
    marker.write_text("{", encoding="utf-8")
    os.utime(marker, (1800000000, 1800000000))
    index, _ = workbench.collect(rd, project, None)
    assert index["incomplete"] == 1 and not index["tasks"] and d.name not in json.dumps(index)
    assert desk_seen.report(p, index, 7)["incomplete"] == 1
    expired, _ = workbench.collect(rd, project, None, now=1800000000 + viewdata.STALE_MIN * 60 + 1)
    assert not expired["incomplete"] and not expired["tasks"]


def test_spawn_failure_does_not_suggest_a_missing_job(start):
    p, project, launch, spawn = start
    spawn.side_effect = OSError("could not launch")
    with pytest.raises(OSError):
        launch()
    for file in p.runs.glob("*/bg.log"):        # time.time() is mocked, file stamps are not
        os.utime(file, (1800000000, 1800000000))
    index, _ = workbench.collect(viewreader.Reader(p), project, None)
    assert not index["tasks"] and not index["incomplete"]


@pytest.mark.parametrize("source", ["chat", "alarm"])
@pytest.mark.parametrize("failed", [False, True])
def test_background_log_does_not_prove_launch_or_project(start, monkeypatch, source, failed):
    p, project, _, spawn = start
    other = project.with_name("unrelated")
    other.mkdir()
    spawn.return_value.pid = None
    if failed:
        spawn.side_effect = OSError("could not launch")
    if source == "chat":
        with patch("threading.Thread"):       # no watcher for this mock process
            answer = ui.execute_chat(p, ["ccx", "run", "--cwd", str(project), "--", "private body"], project)
        assert answer["ok"] is not failed
    else:
        monkeypatch.setattr(go_on, "_never", lambda *a: False)
        monkeypatch.setattr(standby, "starts", lambda *a: True)
        with patch.object(standby, "not_started") as rollback:
            one = {"why": "restart", "rec": {"run_id": "previous", "cwd": str(project), "dismissed": True}}      # put away, the new run is not
            if failed:
                with pytest.raises(OSError):
                    go_on._start(p, one)
                rollback.assert_called_once_with(p, "previous")
            else:
                go_on._start(p, one)
                rollback.assert_not_called()
    assert spawn.call_count == 1
    folder, = p.runs.iterdir()
    if (folder / "bg.log").exists():
        os.utime(folder / "bg.log", (1800000000, 1800000000))
    for root in (other, project):
        card = now.collect(p, root, offline=True)
        expected = [folder.name] if root == project and not failed else []
        assert not card["incomplete"] and [r["run_id"] for r in card["items"]] == expected
        assert "private body" not in json.dumps(card)
    assert not overview(p, other, monkeypatch)["unreadable_lines"]
    elsewhere = api(p, monkeypatch).look({"only": ["jobs"]}, apiread.Caller("ai", "codex", other))
    assert "unread" not in elsewhere and "starting" not in elsewhere


@pytest.mark.parametrize("label,visible", [("way:plan", True), ("discuss:plan", True), ("review:plan", False)])
def test_pending_label_uses_the_run_filter(start, label, visible):
    p, project, _, _ = start
    rec = dict(label=label, cwd=str(project), state="running", ts=1800000000)
    answer = delegation._background(["run", "--bg", "test"], p, cwd=project,
                                    hidden=delegation._hidden_start(SimpleNamespace(**rec)))
    rd, rid = viewreader.Reader(p), answer["run_id"]
    for published in (False, True):
        if published:
            ledger.atomic_json(p.runs / rid / "run.json", dict(rec, run_id=rid))
        card, _ = workbench.collect(rd, project, None)
        assert not card["incomplete"] and bool(card["tasks"]) == visible


def test_going_on_from_a_run_that_was_put_away_is_seen(start):
    """The run before is off the lists. The one that goes on from it is new work, and its record will say so."""
    p, project, _, _ = start
    before = dict(run_id="before", label="plan", cwd=str(project), state="finished", dismissed=True)
    assert ledger.hidden_on_list(before) and not delegation._hidden_start(SimpleNamespace(), before)
    assert delegation._hidden_start(SimpleNamespace(), {**before, "label": "review:plan"})


@pytest.mark.parametrize("reader", ["workbench", "api", "ui"])
def test_record_published_while_fetching_a_bad_marker_takes_precedence(start, monkeypatch, reader):
    p, project, launch, _ = start
    folder = launch()
    marker, record = folder / "bg.pending", folder / "run.json"
    os.utime(marker, (1800000000, 1800000000))
    read = Path.read_text
    def publish_first(path, *args, **kwargs):
        if path == marker:
            ledger.atomic_json(record, dict(run_id=folder.name, cwd=str(project), ts=1800000000, state="running"))
            os.utime(record, (1800000000, 1800000000))
            return "{"
        return read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", publish_first)
    if reader == "workbench":
        out = now.collect(p, project, offline=True)
        assert not out["incomplete"] and [r["status"] for r in out["items"]] == ["running"]
    elif reader == "api":
        job = apijobs.collect(viewreader.Reader(p))[folder.name]
        assert not job.unreadable and job.last["state"] == "running"
    else:
        out = overview(p, project, monkeypatch)
        assert not out["unreadable_lines"] and out["projects"][0]["tasks"][0]["pieces"][0]["live"]


def test_project_trial_is_hidden_but_an_inside_worktree_is_shown(start):
    p, project, launch, _ = start
    (project / ".git").mkdir()
    trial = project / ".ccx" / "trial"
    checkout = project / ".ccx" / "worktrees" / "real"
    trial.mkdir(parents=True)
    checkout.mkdir(parents=True)
    hidden, real = launch(trial), launch(checkout)
    card = now.collect(p, project, offline=True)
    assert [r["run_id"] for r in card["items"]] == [real.name]
    assert not card["incomplete"] and hidden.name not in json.dumps(card)


def test_dead_child_is_not_reported_as_running_or_finished(start, monkeypatch):
    p, project, launch, spawn = start
    spawn.return_value.pid = 42
    monkeypatch.setattr(runners, "proc_start", lambda pid: "first")
    monkeypatch.setattr(runners, "ccx_alive", lambda rec: False)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    d = launch()
    events = desk_seen.report(p, desk_events.collect(p, project, 7), 7)
    change, = events["changes"]
    assert change["run_id"] == d.name and change["stuck_basis"] == "process_gone"
    row, = now.collect(p, project, offline=True)["items"]
    assert row["status"] == "stale" and row["facts"]["execution"] == "unknown"
    assert not (d / "run.json").exists()


@pytest.mark.parametrize("existing, waiting", [(30, 1), (32, 31)])
def test_regular_page_keeps_recent_tasks_and_older_stop_buttons(start, monkeypatch, existing, waiting):
    p, project, launch, _ = start
    records = [launch() for _ in range(existing)]
    for i, folder in enumerate(records):
        f = folder / "run.json"
        ledger.atomic_json(f, dict(run_id=folder.name, cwd=str(project), ts=time.time() - 90 + i,
                                   state="finished" if i else "running", mode="read", to="codex"))
        os.utime(f, (time.time(), time.time()))
    pending = {launch().name for _ in range(waiting)}
    page = overview(p, project, monkeypatch)
    tasks = page["projects"][0]["tasks"]
    ids = [task["pieces"][0]["run_id"] for task in tasks]
    assert set(ids[:waiting]) == pending
    recent = [d.name for d in reversed(records[-30:])]
    if existing > 30:       # one older live run, one older finished run
        recent.append(records[0].name)
    assert ids[waiting:] == recent
    run, = page["running"]
    assert run["run_id"] == records[0].name and run["btn"] and run["cmd"] == f"ccx stop {records[0].name}"


def test_regular_page_distinguishes_an_exit_from_a_damaged_record(start, monkeypatch):
    p, project, launch, spawn = start
    spawn.return_value.pid = 42
    monkeypatch.setattr(runners, "proc_start", lambda pid: "first")
    monkeypatch.setattr(runners, "ccx_alive", lambda rec: False)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    gone = launch()
    page = overview(p, project, monkeypatch)
    assert not page["unreadable_lines"] and not page["running"]
    task, = page["projects"][0]["tasks"]
    piece, = task["pieces"]
    assert gone.name == piece["run_id"] and gone.name in task["title"]
    assert piece["status"] == "start_gone"
    assert not piece["live"] and not piece["act"] and not piece["ctl"] and not task["ctl"]
    assert gone.name not in json.dumps(overview(p, project.parent / "elsewhere", monkeypatch))
    f = gone / "run.json"
    f.write_text("{", encoding="utf-8")
    os.utime(f, (time.time(), time.time()))
    damaged = overview(p, project, monkeypatch)
    assert damaged["unreadable_lines"] == 1 and not damaged["projects"]
    ledger.atomic_json(f, dict(run_id=gone.name, cwd=str(project), state="running", ts=time.time()))
    os.utime(f, (time.time(), time.time()))
    published = overview(p, project, monkeypatch)
    assert not published["unreadable_lines"] and [r["run_id"] for r in published["running"]] == [gone.name]
    assert len(published["projects"][0]["tasks"]) == 1


def test_an_unreadable_process_is_not_known_to_have_exited(start, monkeypatch):
    p, project, launch, spawn = start
    spawn.return_value.pid = 42
    monkeypatch.setattr(runners, "proc_start", lambda pid: "nt:123")
    monkeypatch.setattr(runners, "ccx_alive", lambda rec: False)
    monkeypatch.setattr(runners, "win_unread", lambda *a: True)
    launch()
    row, = desk_events.collect(p, project, 7)["tasks"]
    assert row["owner_alive"] is None and row["event"]["state"] == "unknown"
    page = overview(p, project, monkeypatch)
    assert not page["unreadable_lines"] and page["projects"][0]["tasks"][0]["pieces"][0]["status"] == "starting"


def test_unknown_scope_and_write_failure_never_launch_twice(start, monkeypatch):
    p, project, launch, spawn = start
    with patch.object(ledger, "atomic_json", side_effect=PermissionError):
        d = launch()
    assert spawn.call_count == 1
    os.utime(d / "bg.pending", (1800000000, 1800000000))
    other = project.with_name("other")
    other.mkdir()
    for root in (project, other):
        card = now.collect(p, root, offline=True)
        assert card["incomplete"] == 1 and d.name not in json.dumps(card)
    assert overview(p, other, monkeypatch)["unreadable_lines"] == 1
    result = api(p, monkeypatch).look({"only": ["jobs"]}, apiread.Caller("person"))
    assert result.get("unread") == ["jobs"] and not result["jobs"] and d.name not in json.dumps(result)


def test_reserved_ids_and_hidden_launches_are_not_work(start):
    p, project, _, _ = start
    assert delegation._hidden_start(SimpleNamespace(no_ab=True))
    assert delegation._hidden_start(None, {"route": {"no_ab": True}})
    ledger.new_run_id(p)
    log = p.runs / ledger.new_run_id(p) / "bg.log"
    log.touch()
    os.utime(log, (1800000000, 1800000000))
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


@pytest.mark.parametrize("previous, options, visible", [
    ("", ["--seat", "demo", "--label", "eval-x"], True),
    ("eval-x", [], False),
    ("eval-x", ["--label", "ordinary"], True),
    ("review:parent", [], True),
])
def test_start_follows_the_seat_or_inherited_label(start, monkeypatch, capsys, previous, options, visible):
    p, project, _, spawn = start
    if previous:
        prev = p.runs / ledger.new_run_id(p)
        ledger.atomic_json(prev / "run.json", dict(run_id=prev.name, cwd=str(project), label=previous, kind="ok",
                                                    state="finished", mode="read", to="claude", ts=time.time() - 60))
        options = ["--after", prev.name, *options]
    argv = ["run", "--bg", "--to", "codex", "--mode", "read", "--cwd", str(project), *options, "read notes"]
    monkeypatch.setattr("sys.argv", ["ccx", *argv])
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "")):
        assert delegation._cmd_run(cli.parse(argv)) == 0
    rid = json.loads(capsys.readouterr().out)["run_id"]
    assert spawn.call_count == 1 and not (p.runs / rid / "run.json").exists()
    card, _ = workbench.collect(viewreader.Reader(p), project, None)
    assert not card["incomplete"] and (rid in {r["run_id"] for r in card["tasks"]}) == visible


@pytest.mark.parametrize("has_task", [False, True])
def test_start_cannot_offer_or_redirect_a_handoff(tmp_path, monkeypatch, has_task):
    from ccx import project
    from test_ui import linked_worktree, put_run
    p, main = Paths(tmp_path / "hub"), tmp_path / "main"
    linked = linked_worktree(main, "topic")
    monkeypatch.setattr(ui.quotaview, "_lead_ready", lambda *a: True)
    monkeypatch.setattr(runners, "starting", lambda rec: False)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    if has_task:
        put_run(p.hub, "real", main, caller="claude")
    else:
        project.handoff(linked, "codex", "claude", "previous handoff")
    rid = ledger.new_run_id(p)
    ledger.note_background(p.runs / rid, linked, False, 42, "first")
    pr, = overview(p, main, monkeypatch)["projects"]
    assert pr["tasks"][0]["pieces"][0]["run_id"] == rid
    controls = pr["lead_switch"]["ctl"]
    if has_task:
        assert controls and all(b["argv"][-2:] == ["--cwd", str(main.resolve())] for b in controls)
    else:
        assert not controls


def test_start_and_ephemeral_record_cannot_authorize_chat_or_keep_a_confirmation(tmp_path):
    from test_ui import put_run
    p, root = Paths(tmp_path / "hub"), tmp_path / "work"
    root.mkdir()
    rid = ledger.new_run_id(p)
    ledger.note_background(p.runs / rid, root, False, None)
    srv = ui.UI(p)
    srv.demo = True
    want = {"project": ui.project_key(root), "text": "read notes"}
    try:
        with pytest.raises(ValueError, match="select a project"):
            srv.prepare_chat(want)
        ledger.atomic_json(p.runs / rid / "run.json", {"cwd": str(root)})
        with pytest.raises(ValueError, match="select a project"):
            srv.prepare_chat(want)
        put_run(p.hub, rid, root)
        preview = srv.prepare_chat(want)
        assert preview["argv"][4:6] == ["--cwd", str(root.resolve())]
        put_run(p.hub, rid, root, ephemeral=True)
        with pytest.raises(LookupError, match="preview again"):
            srv.run_chat(preview["nonce"], False)
        with pytest.raises(ValueError, match="select a project"):
            srv.prepare_chat(want)
    finally:
        srv.httpd.server_close()


def test_no_silent_loss_of_a_batch(start, monkeypatch):
    p, project, launch, _ = start
    folders = [launch() for _ in range(20)]
    ids = {d.name for d in folders}
    def publish(d):
        rec = dict(run_id=d.name, cwd=str(project), state="running", ts=1800000000)
        ledger.atomic_json(d / "run.json", rec)
        os.utime(d / "run.json", (1800000000, 1800000000))
    for d in folders[:16]:
        publish(d)
    # Pause the scan on the first missing record. Publish the other three on a writer thread,
    # then let the scan finish. No scheduler luck, no sleep, no repeated launch of a real process.
    barrier = threading.Barrier(2, timeout=10)
    read, paused = viewdata.background_start, []
    def during(folder, *args):
        if not paused:
            paused.append(folder)
            barrier.wait()
            barrier.wait()
        return read(folder, *args)
    def write():
        barrier.wait()
        for d in folders[16:]:
            if d != paused[0]:
                publish(d)
        barrier.wait()
    monkeypatch.setattr(viewdata, "background_start", during)
    with ThreadPoolExecutor(max_workers=1) as pool:
        done = pool.submit(write)
        mid = now.collect(p, project, offline=True)
        done.result()
    assert [r["run_id"] for r in mid["items"] if r["status"] == "queued"] == [paused[0].name]
    publish(paused[0])
    final = now.collect(p, project, offline=True)
    for card in (mid, final):
        assert not card["incomplete"] and len(card["items"]) == 20
        assert {i["run_id"] for i in card["items"]} == ids
    assert {r["status"] for r in final["items"]} == {"running"}


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check the background start in the workbench")
@pytest.mark.parametrize("scoped, gone", [(True, False), (False, False), (False, True)])
def test_workbench_does_not_send_a_background_start_to_the_queue(tmp_path, monkeypatch, scoped, gone):
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, project = Paths(tmp_path / "hub"), tmp_path / "work"
    project.mkdir()
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    rid = ledger.new_run_id(p)
    monkeypatch.setattr(runners, "starting", lambda rec: not gone)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    ledger.note_background(p.runs / rid, project, False, 42, "first")
    srv = ui.UI(p, project=project if scoped else None, idle_s=60, workbench=True)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#detail h1')")
        expected = (("en", "exited"), ("zh", "已退出")) if gone else (("en", "first run record"), ("zh", "首条运行记录"))
        for lang, words in expected:
            browser.evaluate(f"localStorage.setItem('ccx-lang', '{lang}')")
            browser.call("Page.reload", {})
            browser.wait_for(f"document.documentElement.lang === '{lang}' && !!document.querySelector('#detail .panel')")
            text = browser.evaluate("document.querySelector('#detail .panel').innerText")
            assert words in text and "queue" not in text and "原队列" not in text
            assert rid in browser.evaluate("document.querySelector('#detail').innerText")
            assert not browser.evaluate("!!document.querySelector('#decision')")
            assert project.name in browser.evaluate("document.querySelector('#tasks .task').innerText")
            assert not browser.evaluate("!!document.querySelector('#detail .tabs')")
            if not scoped:
                assert browser.evaluate("document.querySelectorAll('#projects button').length") == 1  # All projects
                assert browser.evaluate("document.querySelector('#healthbar').hidden")
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check pending details on the regular page")
def test_regular_ui_never_asks_for_judgment_before_a_record(tmp_path, monkeypatch):
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, project = Paths(tmp_path / "hub"), tmp_path / "work"
    project.mkdir()
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    rid = ledger.new_run_id(p)
    ledger.note_background(p.runs / rid, project, False, None)
    data = overview(p, project, monkeypatch)
    monkeypatch.setattr(ui, "collect", lambda *a, **kw: data)
    pr, = data["projects"]
    task, = pr["tasks"]
    address = f"#/{pr['id']}/{task['id']}"
    srv = ui.UI(p, project=project, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#nav')")
        browser.evaluate(f"location.hash = {address!r}; true")
        browser.wait_for("!!document.querySelector('.piece')")
        browser.evaluate("""window.judgments = []; const send = window.fetch;
            window.fetch = (url, ...args) => {
                if (String(url).includes('/api/judge/')) window.judgments.push(url);
                return send(url, ...args);
            };
            document.querySelector('.piece').click(); true""")
        browser.wait_for("!!document.querySelector('#drawer .what')")
        assert rid in browser.evaluate("document.querySelector('#drawer').innerText")
        assert not browser.evaluate("window.judgments")
        assert not browser.evaluate("!!document.querySelector('#drawer .judge, #drawer [data-btn]')")
        assert browser.evaluate("document.querySelector('#drawer .st').innerText") in ("Awaiting first record", "等首条运行记录")
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check the regular page with a burst of starts")
def test_regular_ui_shows_stop_and_read_only_exited_start_in_both_languages(tmp_path, monkeypatch):
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, project = Paths(tmp_path / "hub"), tmp_path / "work"
    project.mkdir()
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    for name in ("quota_view", "leads"):
        monkeypatch.setattr(ui, name, lambda *a, **kw: [])
    for name in ("month_view", "today_view", "_inbox"):
        monkeypatch.setattr(ui, name, lambda *a, **kw: None)
    monkeypatch.setattr(runners, "starting", lambda rec: False)
    monkeypatch.setattr(runners, "win_unread", lambda *a: False)
    live = ledger.new_run_id(p)
    ledger.atomic_json(p.runs / live / "run.json", dict(run_id=live, cwd=str(project), ts=time.time() - 60,
                                                        state="running", mode="read", to="codex"))
    pending = [ledger.new_run_id(p) for _ in range(31)]
    for rid in pending:
        ledger.note_background(p.runs / rid, project, False, None)
    gone = ledger.new_run_id(p)
    ledger.note_background(p.runs / gone, project, False, 42, "first")
    srv = ui.UI(p, project=project, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#nav .task')")
        browser.evaluate("location.hash = '#/all'; true")
        browser.wait_for("!!document.querySelector('#main .pcard')")
        links = browser.evaluate("[...document.querySelectorAll('#nav .task')].map(a => a.innerText)")
        assert len(links) == 33 and all(any(rid in title for title in links) for rid in pending)
        button, = browser.evaluate("[...document.querySelectorAll('.runrow [data-rbtn]')].map(b => ({...b.dataset}))")
        pr, task, piece = button["key"].split("|")
        target = srv.find_button(dict(project=pr, task=task, piece=piece, btn=button["rbtn"]))
        assert target["argv"] == ["ccx", "stop", live]
        browser.evaluate(f"""document.querySelector('#nav .task[href$="run-{gone}"]').click(); true""")
        browser.wait_for("!!document.querySelector('.piece')")
        browser.evaluate("document.querySelector('.piece').click(); true")
        browser.wait_for("!!document.querySelector('#drawer .what')")
        for lang, word in (("en", "exited"), ("zh-CN", "已退出")):
            if browser.evaluate("document.documentElement.lang") != lang:
                browser.evaluate("document.querySelector('[data-do=lang]').click(); true")
            for where in ("#nav .task.cur", "#main h1", "#drawer"):
                text = browser.evaluate(f"document.querySelector('{where}').innerText")
                assert gone in text and word in text
            assert word in browser.evaluate("document.querySelector('#drawer .st').innerText")
            assert not browser.evaluate("!!document.querySelector('#drawer .judge, #drawer button, #main [data-tbtn]')")
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.fixture
def picker_hub(tmp_path, monkeypatch):
    for name in ("quota_view", "leads"):
        monkeypatch.setattr(ui, name, lambda *a, **kw: [])
    for name in ("month_view", "today_view", "_inbox"):
        monkeypatch.setattr(ui, name, lambda *a, **kw: None)
    return Paths(tmp_path / "hub")


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check dispatch before the first task")
@pytest.mark.parametrize("source", ["project", "catalog", "board"])
def test_first_chat_does_not_require_a_run(tmp_path, picker_hub, source):
    from ccx import board, projects
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, root, other = picker_hub, tmp_path / "first", tmp_path / "other"
    (root / ".git").mkdir(parents=True)
    if source == "catalog":
        projects.save(p, {"projects": [{"name": "first", "path": str(root)}]})
    if source == "board":
        (other / ".git").mkdir(parents=True)
        projects.save(p, {"projects": [{"name": d.name, "path": str(d)} for d in (other, root)]})
        board.post(root, "codex:one", "all", "first discussion", "topic")
    pid = ui.project_key(root)
    srv = ui.UI(p, project=root if source == "project" else None, idle_s=60)
    srv.demo = True
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        if source == "board":
            browser.evaluate(f"location.hash = '#/conv/{pid}'; true")
            browser.wait_for(f"document.querySelector('#chat-project')?.value === '{pid}'")
        assert browser.evaluate("document.querySelector('#chat-project').value") == pid
        assert not browser.evaluate("document.querySelector('[data-chat=preview]').disabled")
        browser.evaluate("""document.querySelector('#chat-input').value = 'read notes';
            document.querySelector('#chat-input').dispatchEvent(new Event('input', {bubbles:true}));
            document.querySelector('[data-chat=preview]').click(); true""")
        browser.wait_for("!!document.querySelector('[data-chat=confirm]')")
        with srv.lock:
            job, = srv.chats.values()
            assert job["root"] == root.resolve()
        assert not p.ledger.exists()
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.parametrize("window, sent", [
    (None, {"main": "main", "alpha": "alpha", "beta": "beta", "other": "other"}),
    ("main", {"main": "main", "alpha": "alpha", "beta": "beta"}),
    ("alpha", {"main": "alpha", "alpha": "alpha", "beta": "beta"}),
    ("docs", {"docs": "main"}),
])
def test_a_task_beside_a_conversation_works_where_it_always_did(tmp_path, picker_hub, window, sent):
    """Which folder an AI works in, by window and conversation: a worktree's stays the worktree (#1174)."""
    from ccx import board
    from test_ui import linked_worktree, put_run
    main, other = tmp_path / "main", tmp_path / "other"
    folders = {"main": main, "alpha": linked_worktree(main, "alpha"), "beta": linked_worktree(main, "beta"),
               "docs": main / "docs", "other": other}
    (main / "docs").mkdir()
    (other / ".git").mkdir(parents=True)
    for name, folder in folders.items():
        if name != "docs":
            put_run(picker_hub.hub, f"r-{name}", folder)
        board.post(folder, "codex:one", "all", "question", "topic")
    srv = ui.UI(picker_hub, project=folders.get(window))
    try:
        data = ui.collect(picker_hub, project=folders.get(window))
        ids = {ui.project_key(f.resolve()): name for name, f in folders.items()}
        targets = {ids[c["id"]]: c["chat_target"]["id"] for c in data["conversations"]}
        names = {ids[c["id"]]: c["chat_target"]["name"] for c in data["conversations"]}
        for name, folder in sent.items():
            assert srv.chat_root(targets[name]) == folders[folder].resolve(), (window, name)
            assert folder in names[name], (window, name)
        if window:
            with pytest.raises(ValueError, match="select a project"):
                srv.chat_root(ui.project_key(other.resolve()))
    finally:
        srv.httpd.server_close()


@pytest.mark.parametrize("known", ["catalog", "old run"])
def test_the_only_repository_known_can_be_given_a_first_task(tmp_path, picker_hub, monkeypatch, known):
    from ccx import projects
    from test_ui import linked_worktree, put_run
    main = tmp_path / "main"
    linked = linked_worktree(main, "topic")
    if known == "catalog":
        projects.save(picker_hub, {"projects": [{"name": n, "path": str(f)} for n, f in (("main", main), ("topic", linked))]})
    else:
        put_run(picker_hub.hub, "r-old", linked)
        long_ago = time.time() - 30 * 86400
        os.utime(picker_hub.runs / "r-old" / "run.json", (long_ago, long_ago))
        for name, cwd in (("r-number", 5), ("r-nul", "a\0b")):      # odd old records are passed over
            put_run(picker_hub.hub, name, linked)
            record = picker_hub.runs / name / "run.json"
            record.write_text(json.dumps({**json.loads(record.read_text(encoding="utf-8")), "cwd": cwd}), encoding="utf-8")
            os.utime(record, (long_ago, long_ago))
        real = ui.project_root

        def looked_up(cwd):                          # Windows with Python 3.13 raises nothing for it
            assert "\0" not in cwd
            return real(cwd)

        monkeypatch.setattr(ui, "project_root", looked_up)
    data = ui.collect(picker_hub)
    assert data["projects"] == []
    assert data["start"]["chat"]["id"] == ui.project_key(main.resolve())
    # A task sent there that has no record yet must not take the place away.
    ledger.note_background(picker_hub.runs / ledger.new_run_id(picker_hub), main, False, None)
    data = ui.collect(picker_hub)
    assert [t["kind"] for pr in data["projects"] for t in pr["tasks"]] == ["start"]
    assert data["start"]["chat"]["id"] == ui.project_key(main.resolve())


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check a first try in a temporary folder")
def test_a_first_try_in_a_temporary_folder_has_a_target(tmp_path, picker_hub, monkeypatch):
    from ccx import projects
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    root = tmp_path / "trial"
    (root / ".git").mkdir(parents=True)
    projects.save(picker_hub, {"projects": [{"name": "trial", "path": str(root)}]})
    monkeypatch.setattr(ui, "scratch_roots", lambda *_: [root.resolve()])
    srv = ui.UI(picker_hub, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        assert browser.evaluate("""[document.querySelector('#chat-project').selectedOptions[0].textContent,
            document.querySelector('[data-chat=preview]').disabled]""") == ["trial", False]
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check what the task box offers")
def test_the_box_offers_the_folder_of_the_page(tmp_path, picker_hub, monkeypatch):
    """A worktree in a temporary folder counts as a test for the lists; the person who opens it still works in it."""
    from ccx import board
    from test_ui import linked_worktree, put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, main = picker_hub, tmp_path / "main"
    alpha, beta = linked_worktree(main, "alpha"), linked_worktree(main, "beta")
    for name, folder in (("main", main), ("alpha", alpha), ("beta", beta)):
        put_run(p.hub, f"r-{name}", folder)
        board.post(folder, "codex:one", "all", f"question in {name}", "topic")
    monkeypatch.setattr(ui, "scratch_roots", lambda *_: [beta.resolve()])
    mid, aid, bid = (ui.project_key(f.resolve()) for f in (main, alpha, beta))
    browser = None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        box = "[document.querySelector('#chat-project').value, document.querySelector('[data-chat=preview]').disabled]"
        offered = "[...document.querySelector('#chat-project').options].map(o => o.value)"

        def conversation(pid, name):
            browser.evaluate(f"location.hash = '#/conv/{pid}'; true")
            browser.wait_for(f"document.querySelector('#main').textContent.includes('question in {name}')")

        for project in (beta, None):
            srv = ui.UI(p, project=project, idle_s=60)
            thread = _serve(srv)
            try:
                browser.call("Page.navigate", {"url": srv.url})
                browser.wait_for("!!document.querySelector('#chat-project')")
                assert browser.evaluate(box) == [bid if project else mid, False]
                conversation(bid, "beta")                   # hidden from the lists, reached from the map
                assert browser.evaluate(box) == [bid, False]
                if project:
                    continue
                conversation(aid, "alpha")
                browser.evaluate("""const i = document.querySelector('#chat-input'); i.value = 'read notes';
                    i.dispatchEvent(new Event('input', {bubbles:true})); i.blur(); true""")
                board.journal(alpha).unlink()               # its worktree is done: the text waits for a choice
                browser.wait_for("document.querySelector('#chat-project').value === ''")
                conversation(bid, "beta")
                assert browser.evaluate(box) == ["", True] and bid in browser.evaluate(offered)
                browser.evaluate(f"""const s = document.querySelector('#chat-project'); s.value = '{bid}';
                    s.dispatchEvent(new Event('change', {{bubbles:true}})); true""")
                assert browser.evaluate(box) == [bid, False]
                assert browser.evaluate("document.querySelector('#chat-input').value") == "read notes"
            finally:
                srv.stop()
                thread.join(5)
    finally:
        if browser:
            browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check dispatch from another folder's board")
@pytest.mark.parametrize("source", ["worktree", "subfolder", "all", "catalog"])
def test_board_reply_and_chat_dispatch_use_their_own_folders(tmp_path, picker_hub, monkeypatch, source):
    from ccx import board, projects
    from test_ui import linked_worktree, put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, main = picker_hub, tmp_path / "main"
    scope = None
    if source == "subfolder":
        (main / ".git").mkdir(parents=True)
        scope = board_dir = main / "docs"
        board_dir.mkdir()
    else:
        board_dir = linked_worktree(main, "beta")
        if source == "worktree":
            scope = linked_worktree(main, "alpha")
        if source == "catalog":
            projects.save(p, {"projects": [{"name": "beta", "path": str(board_dir)}]})
        else:
            put_run(p.hub, "one", board_dir)
    first = (scope if source == "worktree" else main).resolve()
    # A task sent beside a worktree's conversation works in that worktree, as it always did, never in the repository.
    target = (main if source == "subfolder" else board_dir).resolve()
    board.post(board_dir, "codex:one", "all", "question", "topic")
    dispatched = []

    def fake_chat(p, argv, root):
        dispatched.append((root, argv))
        return {"ok": True, "started": True, "action": "fake"}

    monkeypatch.setattr(ui, "execute_chat", fake_chat)
    srv = ui.UI(p, project=scope, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        assert browser.evaluate("document.querySelector('#chat-project').value") == ui.project_key(first)
        browser.evaluate(f"location.hash = '#/conv/{ui.project_key(board_dir)}/topic'; true")
        browser.wait_for("!!document.querySelector('#saytext')")
        browser.evaluate("""document.querySelector('#saytext').value = 'board reply';
            document.querySelector('#saytext').dispatchEvent(new Event('input', {bubbles:true}));
            document.querySelector('[data-do=say-prep]').click(); true""")
        browser.wait_for("!!document.querySelector('[data-do=say-run]')")
        browser.evaluate("document.querySelector('[data-do=say-run]').click(); true")
        browser.wait_for("document.querySelector('.chat').textContent.includes('board reply')")
        assert [m["text"] for m in board.entries(board_dir)] == ["question", "board reply"]
        assert not board.journal(first).exists()

        browser.evaluate("""document.querySelector('#chat-input').value = 'read notes';
            document.querySelector('#chat-input').dispatchEvent(new Event('input', {bubbles:true}));
            document.querySelector('[data-chat=preview]').click(); true""")
        browser.wait_for("!!document.querySelector('[data-chat=confirm], .ui-chat [role=status]')")
        assert browser.evaluate("!!document.querySelector('[data-chat=confirm]')"), browser.evaluate(
            "document.querySelector('.ui-chat [role=status]').innerText")
        with srv.lock:
            job, = srv.chats.values()
            assert job["root"] == target
            assert job["argv"][4:6] == ["--cwd", str(target)]
        # The box names the folder it sends to; the worktree is offered only while it is the one chosen.
        assert browser.evaluate("document.querySelector('#chat-project').value") == ui.project_key(target)
        named = browser.evaluate("document.querySelector('#chat-project').selectedOptions[0].textContent")
        assert named == ("main" if source == "subfolder" else "main · beta")
        assert named in browser.evaluate("document.querySelector('[data-chat=confirm]').textContent")
        assert browser.evaluate("document.querySelector('#chat-project').options.length") == (1 if target == first else 2)
        browser.evaluate("document.querySelector('[data-chat=confirm]').click(); true")
        browser.wait_for("!!document.querySelector('.ui-chat [role=status]')")
        assert dispatched == [(target, job["argv"])]
        said = ["UI run: read notes"]                # on the board of the folder the work is in
        assert [m["text"] for m in board.entries(board_dir)] == ["question", "board reply"] + (said if target == board_dir else [])
        assert [m["text"] for m in board.entries(target)][-1:] == said
        if source in ("worktree", "all"):            # the others have no map to go back to
            browser.evaluate("location.hash = '#/'; true")
            browser.wait_for("!!document.querySelector('#main [data-map-project]')")
            assert browser.evaluate("[...document.querySelector('#chat-project').options].map(o => [o.value, o.selected])") == [
                [ui.project_key(first), True]]
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check a start alongside hidden tasks")
def test_start_does_not_reveal_a_hidden_map_or_switch(tmp_path, picker_hub, monkeypatch):
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, root = picker_hub, tmp_path / "hidden"
    (root / ".git").mkdir(parents=True)
    put_run(p.hub, "r-eval", root, label="eval-7c:r1:memory:1:mem-log:hubmem")
    monkeypatch.setattr(ui.quotaview, "_lead_ready", lambda *a: True)
    rid = ledger.new_run_id(p)
    ledger.note_background(p.runs / rid, root, False, None)
    pid = ui.project_key(root)
    srv = ui.UI(p, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for(f"document.querySelector('#nav').textContent.includes('{rid}')")
        assert not browser.evaluate("!!document.querySelector('#main .map')")
        # The one repository known can be given a task, as on any page; its hidden runs stay hidden.
        assert browser.evaluate("[document.querySelector('#chat-project').value, document.querySelector('[data-chat=preview]').disabled]") == [
            pid, False]
        browser.evaluate(f"location.hash = '#/{pid}'; true")
        browser.wait_for(f"document.querySelector('#main').textContent.includes('{rid}')")
        assert not browser.evaluate("!!document.querySelector('#leadpanel,[data-lbtn]')")
        browser.evaluate("document.querySelector('[data-do=tests]').click(); true")
        browser.wait_for("!!document.querySelector('[data-lbtn]')")
        browser.evaluate("location.hash = '#/'; true")
        browser.wait_for("!!document.querySelector('#main .map')")
        browser.evaluate("document.querySelector('[data-do=tests]').click(); true")
        browser.wait_for("!document.querySelector('#main .map')")
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check chat targets across regular page polls")
def test_chat_poll_never_selects_a_start_or_reuses_a_vanished_project(tmp_path, picker_hub):
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser, daily_role
    from test_workbench import _serve
    p, a, b = picker_hub, tmp_path / "alpha", tmp_path / "beta"
    for root in (a, b):
        (root / ".git").mkdir(parents=True)
    daily_role(a)
    put_run(p.hub, "beta", b)
    rid = ledger.new_run_id(p)
    ledger.note_background(p.runs / rid, a, False, None)
    aid, bid = ui.project_key(a), ui.project_key(b)
    srv = ui.UI(p, idle_s=60)
    srv.demo = True
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        options = "[...document.querySelector('#chat-project').options].map(o => o.value)"
        assert browser.evaluate(options) == [bid]
        assert rid in browser.evaluate("document.querySelector('#nav').textContent")
        def choose(pid):
            browser.evaluate(f"""document.querySelector('#chat-project').value = '{pid}';
                document.querySelector('#chat-project').dispatchEvent(new Event('change', {{bubbles:true}})); true""")
        def preview(root):
            browser.evaluate("document.querySelector('[data-chat=preview]').click(); true")
            browser.wait_for("!!document.querySelector('[data-chat=confirm]')")
            with srv.lock:
                job = list(srv.chats.values())[-1]
                assert job["root"] == root.resolve() and job["argv"][4:6] == ["--cwd", str(root.resolve())]
            assert root.name in browser.evaluate("document.querySelector('.ui-chat .cmd pre').textContent")
        put_run(p.hub, rid, a)
        browser.wait_for(f"{options}.includes('{aid}')")
        choose(aid)
        browser.wait_for("!!document.querySelector('[data-chat-role=build]')")
        browser.evaluate("""document.querySelector('#chat-input').value = 'read notes';
            document.querySelector('#chat-input').dispatchEvent(new Event('input', {bubbles:true}));
            document.querySelector('[data-chat-role=build]').click(); true""")
        preview(a)
        browser.evaluate("document.querySelector('#chat-input').focus(); true")
        put_run(p.hub, rid, a, ephemeral=True)
        browser.wait_for(f"!{options}.includes('{aid}')")
        assert browser.evaluate("document.querySelector('#chat-project').value") == ""
        assert browser.evaluate("document.querySelector('[data-chat=preview]').disabled")
        assert not browser.evaluate("!!document.querySelector('[data-chat=confirm], .ui-chat .cmd, [data-chat-role], #chat-mode')")
        assert browser.evaluate("document.querySelector('#chat-input').value") == "read notes"
        choose(bid)
        preview(b)
        assert not p.ledger.exists()
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check the box beside the project map")
def test_map_page_keeps_the_picked_project_and_text_no_project_holds(tmp_path, picker_hub):
    from ccx import board, projects
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, a, b, c = picker_hub, tmp_path / "alpha", tmp_path / "beta", tmp_path / "gamma"
    for root in (a, b, c):
        (root / ".git").mkdir(parents=True)
    aid, bid, cid = map(ui.project_key, (a, b, c))
    srv = ui.UI(p, idle_s=60)
    srv.demo = True
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-input')")
        # `redraw` is what the next poll with news does while the person is not in the box.
        browser.evaluate("""window.chosen = () => document.querySelector('#chat-project').value;
            window.text = () => document.querySelector('#chat-input').value;
            window.title = () => document.querySelector('#main h1').textContent;
            window.redraw = () => document.querySelector('[data-do=lang]').click();
            window.choose = pid => { const s = document.querySelector('#chat-project'); s.value = pid;
                s.dispatchEvent(new Event('change', {bubbles:true})); };
            window.type = words => { const i = document.querySelector('#chat-input'); i.value = words;
                i.dispatchEvent(new Event('input', {bubbles:true})); }; true""")
        browser.evaluate("type('typed before any project'); true")
        put_run(p.hub, "beta", b)
        browser.wait_for(f"chosen() === '{bid}'")
        assert browser.evaluate("text()") == "typed before any project"

        # A project with a board and no task has no map. Picking it must not fall back to the map shown before.
        projects.save(p, {"projects": [{"name": "gamma", "path": str(c)}]})
        board.post(c, "codex:one", "all", "first discussion", "topic")
        browser.wait_for(f"[...document.querySelector('#chat-project').options].some(o => o.value === '{cid}')")
        browser.evaluate(f"type(''); choose('{cid}'); true")
        for _ in range(2):
            assert browser.evaluate("chosen()") == cid and "gamma" in browser.evaluate("title()")
            browser.evaluate("redraw(); true")
        browser.evaluate("type('read notes'); document.querySelector('[data-chat=preview]').click(); true")
        browser.wait_for("!!document.querySelector('[data-chat=confirm]')")
        assert "gamma" in browser.evaluate("document.querySelector('[data-chat=confirm]').textContent")
        with srv.lock:
            assert list(srv.chats.values())[-1]["root"] == c.resolve()

        # The project of the text goes away: the map moves on, the text waits for a new choice.
        put_run(p.hub, "alpha", a)
        browser.wait_for(f"[...document.querySelector('#chat-project').options].some(o => o.value === '{aid}')")
        browser.evaluate(f"choose('{aid}'); type('fix the parser'); true")
        put_run(p.hub, "alpha", a, ephemeral=True)
        browser.wait_for(f"![...document.querySelector('#chat-project').options].some(o => o.value === '{aid}')")
        waits = "[chosen(), text(), document.querySelector('[data-chat=preview]').disabled]"
        for _ in range(2):
            assert browser.evaluate(waits) == ["", "fix the parser", True]
            browser.evaluate("redraw(); true")
        browser.evaluate(f"location.hash = '#/conv/{cid}'; true")      # looking at another conversation is no choice
        browser.wait_for("document.querySelector('#main').textContent.includes('first discussion')")
        assert browser.evaluate(waits) == ["", "fix the parser", True]
        browser.evaluate("location.hash = '#/'; true")
        browser.wait_for("!!document.querySelector('#main [data-map-project]')")
        assert browser.evaluate(waits) == ["", "fix the parser", True]
        browser.evaluate(f"choose('{bid}'); true")
        browser.wait_for("title().includes('beta')")
        assert browser.evaluate("[chosen(), text()]") == [bid, "fix the parser"]
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check the first run of a window for one worktree")
def test_first_run_of_a_worktree_window_shows_the_map(tmp_path, picker_hub):
    """The box sends to the worktree, the map is the repository's: the text in the box must not name the map."""
    from test_ui import linked_worktree, put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, main = picker_hub, tmp_path / "main"
    alpha = linked_worktree(main, "alpha")
    srv = ui.UI(p, project=alpha, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        browser.evaluate("""const i = document.querySelector('#chat-input'); i.value = 'read notes';
            i.dispatchEvent(new Event('input', {bubbles:true})); true""")
        put_run(p.hub, "one", alpha)
        browser.wait_for("!!document.querySelector('#main [data-map-project]')")
        assert browser.evaluate("document.querySelector('#main [data-map-project]').dataset.mapProject") == ui.project_key(main)
        assert browser.evaluate("!!document.querySelector('#main .map')")
        assert browser.evaluate("[document.querySelector('#chat-project').value, document.querySelector('#chat-input').value]") == [
            ui.project_key(alpha), "read notes"]
        # An address with the worktree's own name (picking it in the box makes one) leads to the same map.
        browser.evaluate(f"location.hash = '#/map/{ui.project_key(alpha)}'; dispatchEvent(new Event('hashchange')); true")
        browser.wait_for("!!document.querySelector('#main [data-map-project]')")
        assert browser.evaluate("document.querySelector('#main [data-map-project]').dataset.mapProject") == ui.project_key(main)
        assert browser.evaluate("!!document.querySelector('#main .map')")
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check text written before any map exists")
def test_first_run_elsewhere_does_not_take_the_text_away(tmp_path, picker_hub):
    from ccx import board, projects
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser
    from test_workbench import _serve
    p, b, c = picker_hub, tmp_path / "beta", tmp_path / "gamma"
    for root in (b, c):
        (root / ".git").mkdir(parents=True)
    projects.save(p, {"projects": [{"name": d.name, "path": str(d)} for d in (b, c)]})
    board.post(c, "codex:one", "all", "first discussion", "topic")
    cid = ui.project_key(c)
    srv = ui.UI(p, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#chat-project')")
        browser.evaluate(f"""const s = document.querySelector('#chat-project'); s.value = '{cid}';
            s.dispatchEvent(new Event('change', {{bubbles:true}}));
            const i = document.querySelector('#chat-input'); i.value = 'read notes';
            i.dispatchEvent(new Event('input', {{bubbles:true}})); true""")
        put_run(p.hub, "beta", b)
        browser.wait_for("document.querySelector('#nav').textContent.includes('beta')")
        browser.evaluate("document.querySelector('[data-do=lang]').click(); true")
        assert browser.evaluate("[document.querySelector('#chat-project').value, document.querySelector('#chat-input').value]") == [cid, "read notes"]
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to check the copy-only project picker")
def test_start_is_not_a_copy_target_or_a_reason_to_change_the_default(tmp_path, picker_hub, monkeypatch):
    from ccx import settings
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser, request
    from test_workbench import _serve
    p, a, b, c = picker_hub, tmp_path / "alpha", tmp_path / "beta", tmp_path / "gamma"
    for root in (a, b, c):
        (root / ".git").mkdir(parents=True)
    monkeypatch.setattr(ui.personcheck, "status", lambda: {"available": False, "why": "not_built"})
    settings.set_setting(p, "ui.agent_friendly", "on")
    put_run(p.hub, "alpha", a, ts=time.time() - 100)
    put_run(p.hub, "beta", b, ts=time.time() - 60)
    for root in (a, c):
        ledger.note_background(p.runs / ledger.new_run_id(p), root, False, None)
    srv = ui.UI(p, idle_s=60)
    thread, browser = _serve(srv), None
    try:
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#compose #project')")
        options = browser.evaluate("[...document.querySelector('#project').options].map(o => o.value)")
        assert options == [ui.project_key(b), ui.project_key(a)]
        assert request(srv, "/api/copy-project/" + ui.project_key(c)) == (200, {})
        assert request(srv, "/api/copy-project/" + ui.project_key(b))[1]["path"] == str(b.resolve())
    finally:
        if browser:
            browser.close()
        srv.stop()
        thread.join(5)
