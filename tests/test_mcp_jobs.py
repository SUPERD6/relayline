"""The four MCP job tools (ccx/mcp_jobs.py) over real stdio, with fake CLIs behind ccx. No model call."""
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import ledger, mcp_handoff, mcp_jobs, nested
from ccx.config import Paths
from ccx.handoff_store import Rejected
from test_adapters import AdapterEnv

ENTRY = Path(mcp_handoff.__file__)
SERVER = [sys.executable, "-I", "-B", "-S", str(ENTRY)]


class Client:
    def __init__(self, argv, env):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.got, self.num, self.waiting = queue.Queue(), 0, {}
        threading.Thread(target=self._read, daemon=True).start()
        hello = self.rpc("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo={"name": "t", "version": "1"})
        self.instructions = hello["result"]["instructions"]
        self.send(method="notifications/initialized")
        self.tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}

    def _read(self):
        for line in self.proc.stdout:
            self.got.put(json.loads(line))

    def send(self, **msg):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")
        self.proc.stdin.flush()

    def start(self, method, **params):
        self.num += 1
        self.send(id=self.num, method=method, params=params)
        return self.num

    def answer(self, rid, timeout=60):
        until = time.time() + timeout
        while rid not in self.waiting:
            msg = self.got.get(timeout=max(0.1, until - time.time()))
            self.waiting[msg["id"]] = msg
        return self.waiting.pop(rid)

    def rpc(self, method, **params):
        return self.answer(self.start(method, **params))

    def begin(self, name, **args):
        return self.start("tools/call", name="ccx_" + name, arguments=args)

    def end(self, rid, fail=False):
        reply = self.answer(rid)["result"]
        assert reply["isError"] == fail, reply
        assert "structuredContent" not in reply            # the result goes out once
        self.raw = reply["content"][0]["text"]
        return json.loads(self.raw)

    def call(self, name, fail=False, **args):
        return self.end(self.begin(name, **args), fail)

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        finally:
            self.proc.stdout.close()
            self.err = self.proc.stderr.read()
            self.proc.stderr.close()


class TestJobs(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("CCX_GEMINI_BIN")
        self.top = Path(tempfile.mkdtemp()).resolve()
        self.repo, self.state = self.top / "project 空格", self.top / "state"
        self.repo.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(self.repo), "--room", "one",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        self.env["FAKE_WRITE"] = "half.py=x = 1"
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        super().tearDown()

    def client(self, level="write", *flags, actor="claude", **env):
        c = Client([*SERVER, "serve", "--state", str(self.state), "--room", "one", "--actor", actor, "--jobs", level, *flags],
                   {**self.env, **env})
        self.clients.append(c)
        return c

    def done(self, c, rid):
        for _ in range(4):
            out = c.call("show", id=rid, wait=50)
            if out["state"] != "running":
                return out
        raise AssertionError(out)

    def runs(self):
        return [r for r in ledger.rows(Paths(self.hub)) if not r.get("type") and not str(r.get("label")).startswith("review:")]

    def test_a_whole_job_from_plan_to_the_view_of_the_one_who_asked(self):
        c = self.client("write", "--check", 'small=python -c "import half; assert half.x == 1"')
        plan = c.call("run", task="add half.py", to="codex", reviewer="claude:opus:high", check="small", plan_only=True)
        self.assertEqual((plan["state"], plan["mode"], plan["reviewer"]), ("plan", "write", "claude:opus:high"))
        self.assertTrue(plan["by"].startswith("codex:"))
        self.assertEqual(self.runs(), [])
        got = c.call("run", task="add half.py", to="codex", reviewer="claude:opus:high", check="small")
        self.assertEqual((got["state"], got["mode"], got["reviewer"]), ("running", "write", "claude:opus:high"))
        self.assertTrue(got["by"].startswith("codex:") and "agent:" in got["why"], got)
        out = self.done(c, got["id"])
        self.assertEqual((out["state"], out["check"], out["review"], out["reviewed_by"]),
                         ("done", "passed", "pass", "claude:opus:high"), out)
        self.assertLessEqual(len(c.raw), 900)
        self.assertIn("claude:opus:high", c.call("show", id=got["id"], part="review")["review"])
        self.assertIn("+x = 1", c.call("show", id=got["id"], part="diff")["diff"])
        c.call("decide", id=got["id"], decision="accept", note="looks right")
        self.assertEqual(self.done(c, got["id"])["views"], ["claude: accept looks right"])
        self.assertIsNone(self.rec(got["id"]).get("verdict"))          # a view is not the lead's verdict
        self.assertEqual(self.rec(got["id"])["caller"], "claude")

    def test_what_the_tools_cost_the_one_who_reads_them(self):
        c = self.client("write", "--check", "small=true")
        self.assertEqual(sorted(c.tools), ["ccx_decide", "ccx_note", "ccx_run", "ccx_show"])
        self.assertLess(len(json.dumps(list(c.tools.values()), ensure_ascii=False)), 3600)      # about 800 tokens
        c.call("note", to="codex", text="先看 half.py")
        self.assertIn("claude: 先看 half.py", self.client("look", actor="codex").call("show")["notes"][0])
        self.assertIn("先看", self.client("look", actor="codex").call("show") and "先看")

    def test_looking_is_the_default_and_reading_jobs_change_nothing(self):
        look = self.client("look")
        self.assertEqual(sorted(look.tools), ["ccx_note", "ccx_show"])
        self.assertEqual(look.rpc("tools/call", name="ccx_run", arguments={"task": "x"})["error"]["code"], -32602)
        read = self.client("read")
        self.assertEqual(read.tools["ccx_run"]["inputSchema"]["properties"]["mode"]["enum"], ["read"])
        self.assertIn("may only read", read.call("run", True, task="fix the bug in half.py")["error"])
        self.assertIn("mode", read.call("run", True, task="look", mode="write")["error"])
        self.assertEqual(self.runs(), [])
        small = read.call("run", task="review half.py", to="codex")            # ccx: cheaper to do it yourself
        self.assertEqual(small["state"], "not started", small)
        self.assertIn("costs more than the task", small["why"])
        self.assertNotIn("id", small)
        got = read.call("run", task="Compare how the three parsers treat broken input and list each difference", to="codex")
        self.assertEqual(got["state"], "running", got)
        self.assertEqual((got["mode"], self.done(read, got["id"])["state"]), ("read", "done"))

    def test_the_same_request_twice_is_one_job(self):
        c = self.client()
        both = [c.begin("run", task="add half.py", to="codex", request_id="r1") for _ in range(2)]
        out = [c.end(x) for x in both]
        ids = {x["id"] for x in out if "id" in x}
        self.assertEqual(len(ids), 1, out)
        self.done(c, ids.pop())
        again = self.client().call("run", task="add half.py", to="codex", request_id="r1")       # also after a restart
        self.assertEqual(again["state"], "already started")
        self.assertIn("another call", c.call("run", True, task="other", to="codex", request_id="r1")["error"])
        self.assertEqual(len(self.runs()), 1)

    def test_a_start_that_failed_can_be_sent_again_under_the_same_id(self):
        c = self.client()
        out = c.call("run", task="add x", to="codex", reviewer="nobody", request_id="r")
        self.assertEqual(out["state"], "not started")
        self.assertIn("no such tool", out["why"])
        self.assertEqual(c.call("run", task="add x", to="codex", request_id="r")["state"], "running")

    def test_while_one_call_waits_another_can_stop_the_job(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="30")
        got = c.call("run", task="add half.py", to="codex")
        waiting = c.begin("show", id=got["id"], wait=40)
        began = time.time()
        self.assertIn(c.call("decide", id=got["id"], decision="stop")["state"], ("stopped", "stopping"))
        self.assertEqual(c.end(waiting)["state"], "stopped")
        self.assertLess(time.time() - began, 25)

    def test_a_wait_ends_at_the_limit_and_when_the_client_cancels_it(self):
        c = self.client("write", "--wait-limit", "2", FAKE_STATUS_CODEX="hang", FAKE_HANG_S="20")
        got = c.call("run", task="add half.py", to="codex")
        began = time.time()
        self.assertEqual(c.call("show", id=got["id"], wait=60)["state"], "running")
        self.assertLess(time.time() - began, 10)
        gone = c.begin("show", id=got["id"], wait=60)
        c.send(method="notifications/cancelled", params={"requestId": gone})
        time.sleep(3)                                      # past the limit: an answer would be here by now
        c.call("show")
        self.assertNotIn(gone, c.waiting)
        c.call("decide", id=got["id"], decision="stop")

    def test_going_on_from_a_finished_job(self):
        c = self.client()
        first = c.call("run", task="add half.py", to="codex")["id"]
        self.done(c, first)
        same = c.call("run", task="also handle zero", after=first)
        self.done(c, same["id"])
        self.assertEqual(self.rec(same["id"])["resumed_from"], first)
        other = c.call("run", task="finish it", after=first, to="claude")
        self.done(c, other["id"])
        prompt = next(x["prompt"] for x in reversed(self.calls()) if "finish it" in (x.get("prompt") or ""))
        self.assertIn("[ccx relay", prompt)
        self.assertIn("half.py", prompt)
        self.assertEqual(self.rec(other["id"])["to"], "claude")

    def test_a_second_job_that_writes_gets_its_own_copy(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="6")
        two = [c.end(x) for x in [c.begin("run", task=f"add part {i}", to="codex") for i in range(2)]]
        self.assertTrue(any(x.get("own_copy") for x in two), two)
        for x in two:
            self.assertEqual(self.done(c, x["id"])["state"], "done")

    def test_what_is_not_allowed_is_refused_in_words(self):
        c = self.client("write", "--check", "small=true")
        for args, words in (
                (dict(task="x", check="rm -rf /"), "check must be one of small"), (dict(task="x", to="--force"), "to is not written"),
                (dict(task="x", to="nobody"), "no such AI"), (dict(task="x", approved=True), "unknown argument 'approved'"),
                (dict(task="x", after="--all"), "after is not written"), (dict(), "task is required"),
                (dict(task="x", after="20200101-000000-abcd"), "no job")):
            self.assertIn(words, c.call("run", True, **args)["error"])
        self.assertIn("not written", c.call("decide", True, id="--all", decision="stop")["error"])
        self.assertIn("no job", c.call("show", True, id="20200101-000000-abcd")["error"])
        self.assertEqual(self.runs(), [])

    def test_a_task_that_looks_like_options_stays_a_task(self):
        c = self.client()
        got = c.call("run", to="codex", mode="write",
                     task="--force --review off --approved are the options half.py should learn to parse, with an error for others")
        self.assertEqual(got["state"], "running", got)
        self.done(c, got["id"])
        self.assertNotEqual(self.rec(got["id"]).get("review_mode"), "off")
        self.assertTrue(any("--force --review off" in (x.get("prompt") or "") for x in self.calls()))

    def test_a_job_of_another_project_does_not_exist_here(self):
        other = Path(tempfile.mkdtemp())
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "read", "--cwd", str(other), "look", env=self.env)
        rid = json.loads(r.stdout)["run_id"]
        self.assertIn("no job", self.client().call("show", True, id=rid)["error"])

    def test_only_a_job_started_here_can_be_stopped(self):
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "read", "--cwd", str(self.repo), "look", env=self.env)
        rid = json.loads(r.stdout)["run_id"]
        c = self.client()
        self.assertEqual(c.call("show", id=rid)["state"], "done")
        self.assertIn("only a job started", c.call("decide", True, id=rid, decision="stop")["error"])
        self.assertIn("note is required", c.call("decide", True, id=rid, decision="reject")["error"])

    def test_the_projects_own_rules_wait_for_the_person(self):
        (self.repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        out = self.client().call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "needs the person", out)
        self.assertIn("approval", out["rules"][0])
        self.assertEqual(self.runs(), [])
        out = self.client("write", "--rules-ok").call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "needs the person", out)            # its rules are read; its level still counts
        self.assertIn("ccx autonomy set L2 --project", out["next"])
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.ccx(*out["next"].split("with: ccx ")[1].split(" --project ")[0].split(), "--project",
                                  out["next"].split("--project ")[1]).returncode, 0)
        out = self.client("write", "--rules-ok").call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "running", out)

    # ---- a sub-agent must not start jobs ----

    def test_inside_a_job_by_its_variables(self):
        c = self.client(CCX_DEPTH="1")
        self.assertEqual(sorted(c.tools), ["ccx_note", "ccx_show"])
        self.assertIn("No jobs can be started", c.instructions)

    def test_inside_a_job_when_the_variables_do_not_reach_the_server(self):
        """As Codex starts it: a child of the sub-agent's program, without CCX_DEPTH."""
        agent = self.top / "agent.py"
        seen = self.top / "seen.json"
        argv = [*SERVER, "serve", "--state", str(self.state), "--room", "one", "--actor", "codex", "--jobs", "write"]
        agent.write_text(f"""import json, os, runpy, subprocess, sys
if "exec" in sys.argv:
    env = {{k: v for k, v in os.environ.items() if not k.startswith("CCX_") or k == "CCX_HUB"}}
    ask = [dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-11-25", capabilities={{}})),
           dict(jsonrpc="2.0", method="notifications/initialized"), dict(jsonrpc="2.0", id=2, method="tools/list")]
    r = subprocess.run({argv!r}, input="".join(json.dumps(x) + "\\n" for x in ask), env=env, capture_output=True, text=True)
    open({str(seen)!r}, "w").write(r.stdout)
sys.path.insert(0, {str(Path(self.env['CCX_CODEX_BIN']).parent)!r})
sys.argv[0] = {self.env['CCX_CODEX_BIN']!r}
runpy.run_path(sys.argv[0], run_name="__main__")
""", encoding="utf-8")
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "read", "--cwd", str(self.repo), "look",
                     env={**self.env, "CCX_CODEX_BIN": str(agent)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tools = json.loads(seen.read_text().splitlines()[-1])["result"]["tools"]
        self.assertEqual(sorted(t["name"] for t in tools), ["ccx_note", "ccx_show"])


def test_unreadable_process_list_counts_as_inside(tmp_path):
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    with mock.patch.dict(os.environ, clean, clear=True):
        assert nested.inside_job(Paths(tmp_path)) is None
        with mock.patch.object(nested, "_parents", return_value=None):
            assert "cannot tell" in nested.inside_job(Paths(tmp_path))


def test_a_reused_process_number_is_not_the_job(tmp_path):
    p = Paths(tmp_path)
    rid = time.strftime("%Y%m%d-%H%M%S-abcd")
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    with mock.patch.dict(os.environ, clean, clear=True):
        (p.runs / rid).mkdir(parents=True)
        for start, inside in ((None, True), ("something else", False)):
            ledger.write_record(p.runs / rid, {"run_id": rid, "state": "running", "pid": os.getppid(), "pid_start": start})
            assert bool(nested.inside_job(p)) is inside
        ledger.write_record(p.runs / rid, {"run_id": rid, "state": "finished", "pid": os.getppid()})
        assert nested.inside_job(p) is None


def test_the_actor_must_be_an_ai_ccx_knows(tmp_path):
    with pytest.raises(Rejected, match="the AI that connects"):
        mcp_jobs.Jobs(tmp_path, "one", "alpha")


def test_config_keeps_what_the_person_set(tmp_path, capsys, monkeypatch):
    (tmp_path / "work").mkdir()
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    state = tmp_path / "state"
    for argv in (["init", "--state", str(state), "--room", "one", "--project", str(tmp_path / "work"), "--members", "claude", "codex"],
                 ["config", "--state", str(state), "--room", "one", "--actor", "claude", "--jobs", "read", "--check", "t=pytest -q"]):
        monkeypatch.setattr(sys, "argv", ["x", *argv])
        mcp_handoff.main()
    entry = json.loads(capsys.readouterr().out)["mcpServers"]["ccx"]
    assert entry["env"] == {"CCX_HUB": str(tmp_path / "hub")}          # else a client that drops it uses another hub
    entry = entry["args"]
    assert entry[entry.index("--jobs") + 1] == "read" and "t=pytest -q" in entry and "--rules-ok" not in entry
