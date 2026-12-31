"""Pages, checks and new jobs go by the same rule for who asks as the commands do (ccx/onlyperson.py, ccx/nested.py)."""
import contextlib
import http.client
import inspect
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ccx import cli, delegate, jobcost, lead, nested, onlyperson, runners, ui, viewdata, workspace
from ccx.commands import common
from ccx.config import load_config, paths
from ccx.request import Request
from test_adapters import AdapterEnv

ROOT = Path(__file__).resolve().parents[1]
WHY = "this AI is doing a job ccx gave it"
ROUTES = sorted(set(re.findall(r'"(/api/[a-z0-9/-]+)"', inspect.getsource(ui.UI.__init__).partition("def _post(self)")[2].partition("def _chat_page")[0])))
STAY = {"/api/alive", "/api/v1/"}               # the page is open; asks with the name of whoever opened it


@pytest.fixture
def hub():
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    return p


@pytest.fixture
def served(hub):
    made = []

    def serve(**how):
        srv = ui.UI(hub, None, 7, **how)
        threading.Thread(target=srv.httpd.serve_forever, daemon=True).start()
        made.append(srv)

        def post(path, body):
            c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
            c.request("POST", path, json.dumps(body), {"X-CCX-Token": srv.token, "Origin": f"http://127.0.0.1:{srv.port}",
                                                      "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        return post
    yield serve
    for srv in made:
        srv.httpd.shutdown()
        srv.httpd.server_close()


def test_every_route_that_writes_is_known_here():
    assert STAY < set(ROUTES) and {"/api/agent-friendly", "/api/suggestion", "/api/attach", "/api/workbench/confirm",
                                   "/api/workbench/seen", "/api/act/run", "/api/say/run", "/api/chat/run"} < set(ROUTES)


@pytest.mark.parametrize("how", [{}, {"workbench": True}, {"chat": True}], ids=["overview", "workbench", "chat"])
def test_a_page_of_a_sub_agent_only_shows(served, how):
    post = served(inside=WHY, **how)
    for path in (*ROUTES, "/api/one-that-is-new"):
        if path not in STAY:
            code, said = post(path, {"enabled": True})
            assert (code, said["error"], "ccx ui" in said["why"]) == (403, "person_check_unavailable", True), path
    assert post("/api/alive", {})[0] == 200
    assert not load_config(paths()).get("ui", {}).get("agent_friendly")


def test_a_page_of_the_person_is_as_before(served):
    assert served()("/api/agent-friendly", {"enabled": True}) == (200, {"enabled": True})
    assert load_config(paths())["ui"]["agent_friendly"] is True


@pytest.mark.parametrize("flag", [[], ["--overview"], ["--workbench"], ["--chat"]])
@pytest.mark.parametrize("by", ["", "1"])
def test_who_opened_a_page_is_asked_once_when_it_opens(hub, tmp_path, monkeypatch, flag, by):
    """And the chat page still knows the project it was opened for, whoever opened it."""
    seen = []

    def serve(self):
        self.httpd.server_close()
        monkeypatch.delenv("CCX_DEPTH", raising=False)
        api = self.api.api if self.chat else self.api
        seen.append((self.inside, api.caller.kind, api.api.shared.here))
        return "stopped"
    monkeypatch.setattr(ui.UI, "serve", serve)
    if by:
        monkeypatch.setenv("CCX_DEPTH", by)
    assert cli.main(["ui", "--no-open", "--project", str(tmp_path), *flag]) == 0
    here = viewdata.shown_root(str(tmp_path)) if flag in ([], ["--chat"]) else None
    assert seen == [(WHY if by else None, "ai" if by else "person", here)]


def job(p, **more):
    """A job at work whose ccx is this process, so that what this process starts is in it."""
    rid = time.strftime("%Y%m%d-%H%M%S-asks")
    (p.runs / rid).mkdir(parents=True)
    me = {"pid": os.getpid(), "start": runners.proc_start(os.getpid()), "host": socket.gethostname(), "clock": runners.clock_base()}
    (p.runs / rid / "run.json").write_text(json.dumps({"run_id": rid, "state": "running", "host": me["host"], "started_by": me,
                                                       "ccx_pid": me["pid"], "ccx_start": me["start"], **more}), encoding="utf-8")
    return rid


def test_a_job_started_from_inside_a_job_is_refused_whatever_the_variables_say(hub, tmp_path):
    rid = job(hub)
    r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "run", "do it", "--to", "codex", "--mode", "write", "--force"],
                       cwd=tmp_path, env={**{k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")},
                                          "CCX_CODEX_BIN": str(ROOT / "tests" / "fakes" / "fake_codex.py")},
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode and "refusing to delegate from inside a sub-agent" in r.stdout + r.stderr and rid in r.stdout + r.stderr
    assert [d.name for d in hub.runs.iterdir()] == [rid]


@contextlib.contextmanager
def a_process_beside_this_one():
    """One that lives and is not above this process, not by its number either. Windows goes on naming a parent that has
    ended and may give its number to any new process. One that got such a number is passed over: what ccx says of it is
    judged in test_reused_parent_number.py, with made-up trees."""
    made = []
    try:
        while not made or made[-1].pid in (nested.ancestors() or {}):         # None: the process list cannot be read
            assert len(made) < 20, "every new process has the number of one above this process"
            made.append(subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE))
        yield made[-1]
    finally:
        for one in made:
            one.communicate(b"\n")


@pytest.mark.parametrize("pid", ["x", 2 ** 70, None, [1]])
@pytest.mark.parametrize("sure", [True, False])
def test_a_damaged_record_of_another_job_stops_nobody_for_certain(hub, pid, sure):
    rid = job(hub, ccx_pid=pid, pid=pid, started_by={"clock": 10 ** 400}, run_id="a\0b")
    said = nested.inside_job(hub, sure=sure)
    assert said is None if sure else said is None or "cannot tell" in said and "\0" not in said
    with a_process_beside_this_one() as agent:                              # its sub-agent is there
        job_file = hub.runs / rid / "run.json"
        job_file.write_text(json.dumps({**json.loads(job_file.read_text(encoding="utf-8")), "pid": agent.pid}), encoding="utf-8")
        assert nested.inside_job(hub, sure=sure) is None or not sure


def test_how_deep_goes_by_the_setting(hub, monkeypatch):
    cfg = {"defaults": {"max_depth": 1}}
    delegate.depth_guard(cfg, hub)
    monkeypatch.setattr(nested, "inside_job", lambda p, **k: WHY)
    with pytest.raises(PermissionError, match="doing a job"):
        delegate.depth_guard(cfg, hub)
    delegate.depth_guard({"defaults": {"max_depth": 2}}, hub)
    monkeypatch.setenv("CCX_DEPTH", "2")
    with pytest.raises(PermissionError, match="CCX_DEPTH=2"):
        delegate.depth_guard({"defaults": {"max_depth": 2}}, hub)


@pytest.mark.parametrize("without", [False, True], ids=["as it is", "without the variable"])
def test_a_check_cannot_change_what_may_be_spent(hub, tmp_path, without):
    f = tmp_path / "check_it.py"
    f.write_text("import os, subprocess, sys\n" + ("os.environ.pop('CCX_IN_CHECK')\n" if without else "")
                 + f"sys.exit(subprocess.call([sys.executable, {str(ROOT / 'ccx.py')!r}, 'config', 'set', 'run.max_usd', '999']))\n",
                 encoding="utf-8")
    out = workspace.run_check(f'"{sys.executable}" check_it.py', tmp_path, tail_chars=3000)
    assert out["exit"] == 2 and "a check that ccx runs started this command" in out["tail"]
    assert not (load_config(paths()).get("run") or {}).get("max_usd")
    assert len(onlyperson.waiting(hub)[0]) == 1 and not list((hub.state / "checks").iterdir())


def test_a_check_counts_as_long_as_it_runs(hub, tmp_path, monkeypatch):
    other = type(hub)(tmp_path / "other")
    monkeypatch.setenv(nested.CHECK, str(other.hub))
    assert nested.inside_job(hub, sure=True) is None and nested.inside_job(other, sure=True) == nested.IN_CHECK
    monkeypatch.delenv(nested.CHECK)
    env = {}
    ask = [sys.executable, "-c", "from ccx import nested; from ccx.config import paths; print(nested.inside_job(paths(), sure=True))"]

    def from_here():
        return subprocess.run(ask, cwd=ROOT, capture_output=True, text=True, timeout=60, check=True).stdout.strip()
    with nested.checking(hub, env):
        assert env == {nested.CHECK: str(hub.hub)} and from_here() == nested.IN_CHECK
        assert nested.inside_job(hub, sure=True) is None                    # the process that runs the check itself
        (note,) = (hub.state / "checks").iterdir()
        kept = json.loads(note.read_text(encoding="utf-8"))
    assert from_here() == "None"
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    note.write_text(json.dumps({**kept, "pid": gone.pid}), encoding="utf-8")           # that ccx was ended by force
    (hub.state / "checks" / "odd.json").write_text("[1", encoding="utf-8")
    assert from_here() == "None" and not note.exists()


@pytest.mark.parametrize("who,tell", [("claude", True), ("user", False)])
def test_a_new_job_above_the_usual_cap_is_told_when_an_ai_leads(hub, monkeypatch, who, tell):
    (hub.state / "tiers.toml").write_text("[run]\nmax_usd = 2\nmax_tokens = 1000\n", encoding="utf-8")
    monkeypatch.setattr("ccx.lead.lead_identity", lambda *a: who)

    def begin(**caps):
        jobcost.take_over(hub, Request(to="codex", brief="x", caps_named=tuple(k for k in caps if k in jobcost.CAPS), **caps), None)
    begin()
    begin(max_usd=2)
    begin(max_usd=1.5, max_tokens=10)
    begin(max_usd=80, usual_cap=True)                                       # what an MCP connection gives every job
    assert onlyperson.to_tell(hub) == []
    begin(max_usd=80)
    (hub.state / "tiers.toml").write_text('[run]\nmax_usd = "2"\nmax_tokens = 1000\n', encoding="utf-8")
    begin(max_usd=None, max_tokens=5000)                                    # typed as 0: no limit
    assert [x["line"] for x in onlyperson.to_tell(hub)] == (["ccx run --max-usd 80", "ccx run --max-usd 0 --max-tokens 5000"] if tell else [])


class TestTheNextTaskInAnOldConversation(AdapterEnv):
    def test_is_a_new_job_too(self):
        self.env.update(CCX_LEAD="claude", CCX_NO_LATE_REVIEW="1")
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[run]\nmax_usd = 2\n", encoding="utf-8")
        for cap, *more in (("1",), ("70", "--usual-cap", "--label", "q:x"), ("80",)):
            r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--review", "off", "--seat", "one",
                         "--max-usd", cap, *more, "look at it")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(encoding="utf-8"))["continued"])
        told = (self.hub / "ccx" / "only-person" / "done.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["line"] for x in told], ["ccx run --max-usd 70.0", "ccx run --max-usd 80.0"])


@pytest.mark.parametrize("by,passed", [("ai:codex", True), (None, False)])
def test_the_half_in_the_background_is_told_what_the_connection_said(hub, monkeypatch, by, passed):
    seen = []
    monkeypatch.setattr(lead, "_handed_on", by)
    monkeypatch.delenv("CCX_ASKED_BY", raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **k: seen.append(argv[-3:]))
    for flag in ("--usual-cap", "--usual"):
        common.detach(["run", "--bg", flag, "--max-usd", "80"], hub.state / "bg.log", {})
        assert (flag in seen.pop()) == passed


def test_without_a_usual_cap_none_is_above_it(hub, monkeypatch):
    monkeypatch.setattr("ccx.lead.lead_identity", lambda *a: "claude")
    jobcost.take_over(hub, Request(to="codex", brief="x", max_usd=80, caps_named=("max_usd",)), None)
    assert onlyperson.to_tell(hub) == []
