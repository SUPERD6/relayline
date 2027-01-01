"""Existing reads beside v1 (#2312). Compare individual records in the same project.

MCP has no project list and ccx_progress counts only checkpoints. The panel is web-only.
Only the workbench and ui --changes share a last look.
"""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from ccx import ledger, projects, ui
from ccx.commands.ui import _interface
from ccx.config import paths
from _api_answers import answer_faults
from test_adapters import AdapterEnv
from test_api_reads import SPEC
from test_available import claude_quota
from test_mcp_jobs import JobsEnv
from test_ui import pieces
from test_ui_conv import post
from test_ui_panels_1423 import fetch
from test_ui_runs import quota_result
from test_workbench import _run, _serve


@contextmanager
def page(project, *, workbench=False):
    p = paths()
    srv = ui.UI(p, project, workbench=workbench, api=lambda: _interface(p, None))
    thread = _serve(srv)
    try:
        yield srv
    finally:
        srv.stop()
        thread.join()


def read(srv, name, *, ok=True, **args):
    status, out = post(srv, "/api/v1/" + name, {"trial": True, **args})
    assert status == 200 and out["ok"] is ok, out
    assert answer_faults(SPEC, name, out) == []
    return out["data"] if ok else out["error"]


class TestJobReads(JobsEnv):
    def setUp(self):
        super().setUp()
        self.work = self.repo  # run the CLI in the project bound to ccx_show

    def job(self, rid, code=0):
        out = self.j("api", "v1", "job", json.dumps({"id": rid}), "--trial", code=code, env={"CCX_LEAD": "claude"})
        assert answer_faults(SPEC, "job", out) == []
        assert out["ok"] is (code == 0)
        return out["data"]["job"] if out["ok"] else out["error"]

    def test_a_passed_check_is_neither_a_review_nor_acceptance(self):
        rid = "20260101-120000-aaaa"
        _run(paths(), self.repo, rid, tier="T2", mode="write", review_mode="off",
             check={"cmd": "python -m unittest", "passed": True, "exit": 0})
        shown = self.client("look").call("show", id=rid)
        assert (shown["id"], shown["state"], shown["check"]) == (rid, "done", "passed")
        item, = self.j("now", "--offline", "--json")["items"]
        facts = item["facts"]
        assert (item["run_id"], facts["delivery"], facts["decision"]) == (rid, "done", "pending")
        assert (facts["check"], facts["review"]) == ("passed", "missing")
        with page(self.repo) as srv:
            web = read(srv, "job", id=rid)
        for row in (self.job(rid), web["job"]):
            assert (row["id"], row["state"], row["proof"]) == (rid, "said_done", "not_reviewed")
            assert (row["check"], row["review"]) == ("passed", "missing")
            assert "taken" not in row

    def test_an_unknown_job_is_refused_in_each_callers_format(self):
        rid = "20260101-120000-bbbb"
        assert rid in self.client("look").call("show", fail=True, id=rid)["error"]
        assert self.job(rid, code=1)["code"] == "not_found"
        with page(self.repo) as srv:
            assert read(srv, "job", id=rid, ok=False)["code"] == "not_found"

    def test_two_changes_to_one_job_give_its_current_state(self):
        p, rid = paths(), "20260101-120000-aaaa"
        running = _run(p, self.repo, rid, tier="T2", mode="write", state="running",
                       ccx_pid=os.getpid(), ok=False, result=None)
        client = self.client("look")
        mcp = client.call("show")["upto"]
        with page(self.repo) as srv:
            first = read(srv, "look", only=["jobs"])
            assert [(j["id"], j["state"]) for j in first["jobs"]] == [(rid, "running")]
            done = {**running, "state": "finished", "ok": True, "result": {"status": "done"},
                    "check": {"cmd": "python -m unittest", "passed": True, "exit": 0}}
            # Both readers see the pending review. A slower reader still has the original cursors.
            ledger.write_record(p.runs / rid, {**done, "review": {"verdict": "not-run", "owed": True}})
            heard, = client.call("show", since=mcp)["jobs"]
            row, = read(srv, "changes", since=first["upto"])["jobs"]
            assert (heard["id"], heard["state"]) == (rid, "not reviewed yet")
            assert (row["id"], row["state"], row["review"]) == (rid, "said_done", "not_yet")
            ledger.write_record(p.runs / rid, {**done, "review": {"verdict": "pass", "by": "claude", "late": True}})
            for news in (client.call("show", since=mcp), read(srv, "changes", since=first["upto"])):
                assert [(j["id"], j["state"]) for j in news["jobs"]] == [(rid, "done")]
                assert not news.get("more")
            assert [s["what"] for s in read(srv, "job", id=rid)["steps"]] == ["checked", "reviewed"]

    def test_reading_news_does_not_mark_the_workbench_seen(self):
        _run(paths(), self.repo, "20260101-120000-aaaa", tier="T2")
        changes = ("ui", "--changes", "--project", str(self.repo))
        assert self.j(*changes, "--seen")["marked"]
        client = self.client("look")
        mcp = client.call("show")["upto"]
        with page(self.repo) as srv:
            project, = read(srv, "look", only=["projects"])["projects"]
            cursor = read(srv, "look", project=project["id"])["upto"]
            rid = "20260101-120000-bbbb"
            _run(paths(), self.repo, rid, tier="T2")
            _run(paths(), self.top / "other", "20260101-120000-cccc", tier="T2")
            heard = client.call("show", since=mcp)
            news = read(srv, "changes", since=cursor, project=project["id"])
            assert [j["id"] for j in heard["jobs"]] == [j["id"] for j in news["jobs"]] == [rid]
            assert client.call("show", since=heard["upto"]) == {"upto": heard["upto"]}
            quiet = read(srv, "changes", since=news["upto"], project=project["id"])
            assert (quiet["jobs"], quiet["again"], quiet["more"]) == ([], [], False)
        item, = self.j(*changes)["changes"]
        assert (item["run_id"], item["what"]) == (rid, ["new"])
        with page(self.repo, workbench=True) as srv:
            tasks = fetch(srv, "/api/workbench")["tasks"]
            assert [(t["run_id"], t["changed"]) for t in tasks if t.get("changed")] == [(rid, ["new"])]


class TestExistingLists(AdapterEnv):
    def test_empty_and_truncated_catalog_with_a_job_on_disk(self):
        _run(paths(), self.work, "one", tier="T2")
        assert self.ccx("projects", "show").returncode == 2  # missing name, before reading the catalog
        empty = self.j("projects")
        assert empty["projects"] == [] and empty["next"]
        with page(self.work) as srv:
            listed, = fetch(srv, "/api/data")["projects"]
            look = read(srv, "look", only=["projects"])
            assert "unread" not in look
            found, = look["projects"]
            assert Path(listed["path"]) == Path(found["folder"]) == self.work.resolve()
            projects.store(paths()).write_bytes(b'{"projects": [')
            assert self.j("projects", code=3)["error"]
            look = read(srv, "look", only=["projects", "jobs"])
            assert look["unread"] == ["projects"]
            assert [(j["id"], j["state"]) for j in look["jobs"]] == [("one", "said_done")]

    def test_a_bad_ledger_line_leaves_the_question_readable(self):
        _run(paths(), self.work, "zone", tier="T2", ok=False,
             result={"status": "blocked", "summary": "waiting", "open_questions": ["Which zone?"]})
        with paths().ledger.open("ab") as f:
            f.write(b'{"ts":\n')
        card = self.j("now", "--offline", "--json")
        assert card["incomplete"] == 1
        assert [(i["run_id"], i["status"]) for i in card["items"]] == [("zone", "asks")]
        with page(self.work) as srv:
            data = fetch(srv, "/api/data")
            assert data["unreadable_lines"] == 1
            assert [p["run_id"] for p in pieces(data)] == ["zone"]
            look = read(srv, "look")
            assert "spend" in look["unread"]
            assert [(n["job"], n["ask"]) for n in look["needs"]] == [("zone", "Which zone?")]
        with page(self.work, workbench=True) as srv:
            desk = fetch(srv, "/api/workbench")
            assert desk["incomplete"] == 1
            assert [(t["run_id"], t["question"]) for t in desk["tasks"]] == [("zone", "Which zone?")]

    def test_quota_reset_during_a_cached_read(self):
        now = int(time.time())
        with page(self.work) as srv, patch("time.time", return_value=now) as clock:
            claude_quota(.25, resets_in_h=10 / 3600)
            before = next(r for r in quota_result(srv)["quota"] if r["agent"] == "claude")
            assert (before["used"], before["resets_at"]) == (.25, now + 10)
            # The page still has its scan from before the reset, and says nothing of the old window from that second on.
            for seconds, used in ((9, .25), (10, None), (11, None)):
                clock.return_value = now + seconds
                for path in ("/api/quota", "/api/data"):
                    row = next(r for r in fetch(srv, path)["quota"] if r["agent"] == "claude")
                    assert (row["used"], row["resets_at"], row["stale"]) == (used, now + 10, False), (seconds, path)
            panel = fetch(srv, "/api/panel/quota")
            assert panel["ok"] and not panel["stale"]
            fresh = next(r for r in panel["data"]["rows"] if r["vendor"] == "claude")
            assert (fresh["used"], fresh["resets_at"]) == (None, now + 10)

    def test_old_reading_and_reset_window_are_different(self):
        claude_quota(.25, age_min=120)
        claude_quota(.80, age_min=120, resets_in_h=-1, window="seven_day", minutes=10080)
        windows = self.j("quota")["windows"]["claude"]
        assert windows["five_hour"]["used"] == .25 and windows["seven_day"]["used"] is None
        with page(self.work) as srv:
            for data in (quota_result(srv), fetch(srv, "/api/data")):
                rows = [r for r in data["quota"] if r["agent"] == "claude"]
                assert {r["window"]: (r["used"], r["stale"]) for r in rows} == {
                    "five_hour": (.25, True), "seven_day": (None, True)}
            panel = fetch(srv, "/api/panel/quota")
            assert panel["ok"] and not panel["stale"]  # fresh snapshot of old readings
            assert {r["window"]: r["used"] for r in panel["data"]["rows"] if r["vendor"] == "claude"} == {
                "five_hour": .25, "seven_day": None}
            agent = next(a for a in read(srv, "look", only=["agents"])["agents"] if a["agent"] == "claude")
            assert {q["minutes"]: q.get("left_pct") for q in agent["quota"]} == {300: 75, 10080: None}
