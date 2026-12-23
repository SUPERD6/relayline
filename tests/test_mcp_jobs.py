"""The four MCP job tools (ccx/mcp_jobs.py) over real stdio, with fake CLIs behind ccx. No model call."""
import json
import os
import queue
import shlex
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from _own_procs import noted
from ccx import holds, ledger, mcp_handoff, mcp_jobs, nested, runners
from ccx.config import Paths
from ccx.handoff_store import Rejected
from test_adapters import AdapterEnv

ENTRY = Path(mcp_handoff.__file__)
SERVER = [sys.executable, "-I", "-B", "-S", str(ENTRY)]


class Kept:
    """A connection that stays open when its user closes it."""
    def __init__(self, db):
        self.db, self.execute = db, db.execute

    def __enter__(self):
        return self.db.__enter__()

    def __exit__(self, *a):
        return self.db.__exit__(*a)

    def close(self):
        pass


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
        until = time.time() + 20                           # a job still writing would meet the removal of its folders
        while (left := self._going()) and time.time() < until:
            for rid in left:
                self.ccx("stop", rid, "--wait", "5")
            time.sleep(0.02)
        super().tearDown()
        self.assertEqual(left, [], "still running after ccx stop")

    def _going(self):
        """The jobs a test really started (the made-up records have no bg.pid) and left behind. One whose record has
        ended still writes for a moment (its ledger line, its log): it is gone when its process is."""
        out = []
        for d in Paths(self.hub).runs.glob("*/bg.pid"):
            f = d.parent / "run.json"
            if (any(not runners.unreaped(pid) for pid in noted(d))       # not a process that took the number over since
                    or f.exists() and ledger.read_record(f).get("state") == "running"):
                out.append(d.parent.name)
        return out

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

    def test_who_went_on_after_a_quota_stop_or_why_nobody_did(self):
        long = "Compare how the three parsers treat broken input and list each difference"
        c = self.client("read", FAKE_STATUS_CLAUDE="quota", FAKE_WRITE="")
        out = self.done(c, c.call("run", task=long, to="claude")["id"])
        self.assertEqual((out["state"], out["moved"], "not_moved" in out), ("done", "claude -> codex", False), out)
        c = self.client("read", FAKE_STATUS="quota", FAKE_WRITE="")
        out = self.done(c, c.call("run", task=long, to="claude")["id"])
        self.assertEqual((out["moved"], out["not_moved"]), ("claude -> codex", "it has already moved to another vendor once"), out)

    def test_the_one_who_asked_is_told_of_the_cost_cap(self):
        for name in ("gemini", "antigravity"):
            self.env[f"CCX_{name.upper()}_BIN"] = str(Path(__file__).parent / "fakes" / f"fake_{name}.py")
        c = self.client("write", "--max-usd", "0.0001", FAKE_STATUS="hang", FAKE_HANG_S="60")
        plan = c.call("run", task="look at half.py", to="gemini:flash", mode="read", plan_only=True)
        self.assertEqual(plan["cost_cap"], "gemini cannot be stopped by it while it works", plan)
        self.assertNotIn("cost_cap", c.call("run", task="add half.py", to="codex", plan_only=True))
        free = c.call("run", task="look at a", to="antigravity:gemini-4-hydrogen-medium", mode="read")
        self.assertEqual(free["cost_cap"], "it leaves out what has no known price", free)
        self.done(c, free["id"])
        more = c.call("run", task="go on", after=free["id"], mode="read", plan_only=True)
        self.assertIn("in the session of", more["by"])
        self.assertEqual(more["cost_cap"], free["cost_cap"], more)
        early = self._record_of(state="finished", ok=False, kind="error", session_id="s",
                                mode="read", first_rung="codex:gpt-6-luna:low")
        more = c.call("run", task="go on", after=early, mode="read", plan_only=True)     # stopped before an attempt
        self.assertIn("in the session of", more["by"])
        self.assertNotIn("cost_cap", more)
        out = self.done(c, c.call("run", task="add half.py", to="codex:gpt-6-luna:low")["id"])
        self.assertEqual(out["state"], "stopped at its cost cap", out)
        self.assertRegex(out["cost_cap"], r"^reached: about \$\d+\.\d\d of \$0.0001, the rest of the attempt did not run$")

    def test_what_the_tools_cost_the_one_who_reads_them(self):
        c = self.client("write", "--check", "small=true")
        self.assertEqual(sorted(c.tools), ["ccx_decide", "ccx_note", "ccx_run", "ccx_show"])
        self.assertLess(len(json.dumps(list(c.tools.values()), ensure_ascii=False)), 3600)      # about 800 tokens
        c.call("note", to="codex", text="先看 half.py")
        codex = self.client("look", actor="codex")
        self.assertEqual(codex.call("show")["notes"], ["claude: 先看 half.py"])
        self.assertIn("先看", codex.raw)                                    # as written, not as \\u escapes
        for i in range(12):                                                # its own notes do not push the other's out
            codex.call("note", to="claude", text=f"n{i}")
        self.assertEqual(codex.call("show")["notes"], ["claude: 先看 half.py"])
        self.assertEqual(c.call("show")["notes"][-1], "and 7 older ones")

    def test_an_ai_can_ask_who_can_take_work_now(self):
        c = self.client("look")
        got = c.call("show", part="agents")
        self.assertIn("claude", [line.split(":")[0] for line in got["agents"]])
        self.assertIn(got["best placed now"], ("claude", "codex", "gemini", "antigravity"))
        self.assertLess(len(c.raw), 900)
        c.call("show", fail=True, part="agents", id="20260101-000000-abcdef")
        self.assertEqual([x for x in self.calls() if x["prompt"]], [])       # no model was asked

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
        self.assertEqual(self.rec(same["id"])["mode"], "write")
        prompt = next(x["prompt"] for x in reversed(self.calls()) if "finish it" in (x.get("prompt") or ""))
        self.assertIn("[ccx relay: you go on from a job another agent finished", prompt)
        self.assertIn("Done by: codex", prompt)
        self.assertNotIn("did not finish", prompt)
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
        self.assertIn("only a job you started", c.call("decide", True, id=rid, decision="stop")["error"])
        self.assertIn("note is required", c.call("decide", True, id=rid, decision="reject")["error"])

    def test_the_projects_own_rules_wait_for_the_person(self):
        (self.repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        out = self.client().call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "needs the person", out)
        self.assertEqual(out["rules"], ["- Ask the owner for approval before any change."])
        self.assertEqual(self.runs(), [])
        out = self.client("write", "--rules-ok").call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "needs the person", out)            # its rules are read; its level still counts
        self.assertIn("ccx autonomy set L2 --project", out["next"])
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.ccx(*shlex.split(out["next"].split("with: ccx ")[1])).returncode, 0)
        out = self.client("write", "--rules-ok").call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "running", out)

    def test_settings_the_repository_brings_wait_for_the_person(self):
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "hooks.json").write_text('{"hooks": {"PreToolUse": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        c = self.client("write", CCX_ANTIGRAVITY_BIN=str(Path(__file__).parent / "fakes" / "fake_antigravity.py"))
        out = c.call("run", task="Compare how the three parsers treat broken input and list each difference",
                     to="antigravity", mode="read", request_id="one")
        if out["state"] == "running":                                       # it had only just begun
            out = self.done(c, out["id"])
        self.assertEqual(out["state"], "needs the person", out)
        self.assertIn(f'ccx held "{self.repo.resolve()}" --kind antigravity --ok', out["for_the_person"])
        self.assertIn("for them to type", out["next"])
        again = c.call("run", task="Compare how the three parsers treat broken input and list each difference", to="codex",
                       mode="read", request_id="one")
        self.assertEqual(again["state"], "running", again)

    def test_only_the_job_that_was_meant_is_forgotten(self):
        """A place in the table is given again once its row is gone."""
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE jobs (seq INTEGER PRIMARY KEY, run_id TEXT)")
        db.execute("INSERT INTO jobs VALUES (1, 'later')")
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p, jobs._db = Paths(self.hub), lambda: Kept(db)
        for rid, left in (("earlier", 1), ("later", 0)):
            jobs._forget(1, rid)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], left)

    def test_both_answers_show_the_person_the_same_words(self):
        """The one given at once and the one of ccx_show."""
        words = "Waiting for you\n  ccx held \"/w/a\" --kind claude --ok"
        rec = {"run_id": "r1", "to": "deepseek", "tier": "T1", "mode": "write", "cwd": "/w/a", "ok": False, "state": "finished",
               "kind": "refused", "first_rung": "x", "attempts": [], "error": "not started, a person has to look first",
               "repo_settings_stop": {"agent": "deepseek", "kind": "claude", "why": "x", "for_the_person": words}}
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p = Paths(self.hub)
        with mock.patch.object(ledger, "load_run", return_value=rec):
            answers = jobs._started("r1", "write", "asked"), jobs._short("r1", rec, False)
        for out in answers:
            self.assertEqual((out["state"], out["for_the_person"]), ("needs the person", words), out)
            self.assertNotIn("not started, a person", str(out))               # said once

    def test_what_a_job_changed_in_such_settings_is_said(self):
        first = {"repo_settings_changed": [".agents/hooks.json"]}
        self.assertIn("changed .agents/hooks.json, .mcp.json", mcp_jobs._to_look_at(
            {"repo_settings_changed": [".mcp.json"]}, first)["settings_to_look_at"])       # corrected after its review
        for rec, says in (({"repo_settings_changed": [".agents/hooks.json"]}, "this job changed .agents/hooks.json"),
                          ({"repo_settings_not_compared": "OSError: x"}, "could not tell")):
            self.assertIn(says, mcp_jobs._to_look_at(rec)["settings_to_look_at"])
        self.assertEqual(mcp_jobs._to_look_at({"repo_settings_stop": {"agent": "x", "why": "cannot look through them"}}), {})
        self.assertEqual(mcp_jobs._to_look_at({}), {})

    def test_what_a_job_changed_in_gits_own_settings_is_said(self):
        """#1656: an ordinary key in one line; one that starts a program with what the person has to type, not cut off."""
        config = self.repo / ".git" / "config"
        plain = config.read_text(encoding="utf-8")
        c = self.client(FAKE_WRITE=f"half.py=x = 1;{config}={plain}[user]\n\tname = somebody\n")
        out = self.done(c, c.call("run", task="add half.py", to="codex")["id"])
        self.assertEqual(out["state"], "done", out)
        self.assertIn("user.name", out["git_settings"])
        c = self.client(FAKE_WRITE=f"other.py=x = 2;{config}={plain}[core]\n\tpager = sh x.sh\n")
        out = self.done(c, c.call("run", task="add other.py", to="codex")["id"])
        self.assertEqual(out["state"], "needs the person", out)
        self.assertIn("core.pager", out["git_settings"])
        for words in ("run no git here", "`ccx held --kind git --ok`"):
            self.assertIn(words, out["git_settings"])
        self.assertNotIn("problem", out)
        self.assertRegex(c.call("show", id=out["id"], part="diff")["diff"], "^not read. held: .*ccx held .* --kind git --ok")
        out = c.call("run", task="add third.py", to="codex")                 # and the next one, before it starts
        if out["state"] == "running":                                        # it had only just begun
            out = self.done(c, out["id"])
        self.assertEqual(out["state"], "needs the person", out)
        self.assertRegex(out["why"], "ccx held .* --kind git --ok")

    def test_every_refusal_of_a_held_repository_ends_with_what_to_type(self):
        """At once, when it is read later, and while another job changes files here (then git is asked first)."""
        cwd = self.top / ("a long name " * 6).strip()
        why = holds.said({"kind": "git", "cwd": str(cwd), "names": ["core.pager"], "look_at": str(cwd / ".git" / "config"),
                          "why": "ccx starts no git here, because run r0 changed settings", "file": self.top / "h.json"})
        rec = {"run_id": "r1", "to": "codex", "tier": "T1", "mode": "write", "cwd": str(self.repo), "ok": False,
               "state": "finished", "kind": "refused", "first_rung": "x", "attempts": [], "error": why}
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p = Paths(self.hub)
        with mock.patch.object(ledger, "load_run", return_value=rec):
            answers = [jobs._started("r1", "write", "asked"), jobs._short("r1", rec, False)]
        jobs._apart_from = mock.Mock(side_effect=holds.Held(why))
        jobs._detached, jobs._forget = lambda rid: False, mock.Mock()
        answers.append(jobs._begin({"task": "x"}, threading.Event(), 1, "r1", str(self.repo), "write", "asked", None))
        jobs._forget.assert_called_once()
        for out in answers:
            self.assertEqual((out["state"], out["why"]), ("needs the person", why), out)
            self.assertEqual(str(out).count("--ok"), 1)

    def test_a_job_held_for_git_that_also_ended_for_another_reason_says_both(self):
        words = mcp_jobs._to_look_at({"git_held": ["core.pager"], "git_config_changed": ["core.pager"]})["git_settings"]
        rec = {"run_id": "r1", "to": "codex", "agent": "codex", "model": "m", "tier": "T1", "mode": "write", "cwd": str(self.repo),
               "ok": False, "state": "finished", "kind": "quota", "attempts": [], "error": "usage limit reached",
               "git_held": ["core.pager"]}
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p, jobs.project = Paths(self.hub), self.repo
        jobs._apart = jobs._views = lambda rec: None
        with mock.patch.object(ledger, "load_run", return_value=rec):
            out = jobs._short("r1", rec, False)
        self.assertEqual((out["state"], out["problem"], out["git_settings"]), ("needs the person", "usage limit reached", words))

    def test_going_on_waits_for_the_person_as_a_new_job_does(self):
        (self.repo / "AGENTS.md").write_text("# Rules\n- Keep it small.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        c = self.client()                                                  # level L1: reads go, edits wait
        look = c.call("run", task="Compare how the three parsers treat broken input and list each difference",
                      to="codex", mode="read")
        self.done(c, look["id"])
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "write", "--cwd", str(self.repo), "--approved",
                     "add half.py", env=self.env)
        before = len(self.runs())
        for after in (look["id"], json.loads(r.stdout)["run_id"]):         # a read turned into a write; an approved write
            for to in ({}, {"to": "claude"}):
                out = c.call("run", task="now change it", after=after, mode="write", **to)
                self.assertEqual(out["state"], "needs the person", out)
        plan = c.call("run", task="add half.py", to="claude", mode="write", plan_only=True)
        self.assertEqual(plan["state"], "plan", plan)                      # who would do it can be told to the person
        self.assertIn("wait for the person", plan["needs the person"])
        (self.repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval first.\n", encoding="utf-8")
        self.assertEqual(c.call("run", task="and the others?", after=look["id"])["state"], "needs the person")
        self.assertEqual(len(self.runs()), before)

    def test_a_job_of_a_project_inside_this_one_keeps_that_ones_rules(self):
        inner = self.repo / "foo"
        inner.mkdir()
        (inner / "AGENTS.md").write_text("# Foo\n- Ask the owner for approval first.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=inner, check=True)
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.repo)).returncode, 0)
        rid = self._record_of(state="finished", ok=True, kind="ok", session_id="s", cwd=str(inner))
        out = self.client("write", "--rules-ok").call("run", task="go on", after=rid, mode="read")
        self.assertEqual((out["state"], out["rules"]), ("needs the person", ["- Ask the owner for approval first."]))
        self.assertIn("another project (foo)", out["next"])

    def test_a_look_into_a_project_inside_this_one_does_not_open_it_for_edits(self):
        inner = self.repo / "foo"
        inner.mkdir()
        (inner / "AGENTS.md").write_text("# Foo\n- Keep it small.\n", encoding="utf-8")
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["add", "AGENTS.md"], ["commit", "-q", "-m", "foo"]):
            subprocess.run(["git", *args], cwd=inner, check=True, capture_output=True)
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.repo)).returncode, 0)
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "write", "--worktree", "--cwd", str(inner), "--approved",
                     "add half.py", env=self.env)
        first = json.loads(r.stdout)["run_id"]
        c = self.client("write", "--rules-ok")
        look = c.call("run", task="and what does it do?", after=first, mode="read")
        self.assertEqual(look["state"], "running", look)                   # level L1 lets it read
        self.done(c, look["id"])
        out = c.call("run", task="now change it", after=look["id"], mode="write")
        self.assertEqual(out["state"], "needs the person", out)
        self.assertIn('--project "foo"', out["next"])

    def test_a_project_listed_by_a_link_is_asked_for_too(self):
        (self.repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change.\n", encoding="utf-8")
        link = self.top.parent / f"{self.top.name}-link"
        try:
            link.symlink_to(self.top, target_is_directory=True)
        except OSError:
            self.skipTest("this machine makes no links")
        self.addCleanup(link.unlink)
        subprocess.run(["git", "worktree", "add", "-q", str(self.top / "side")], cwd=self.repo, check=True, capture_output=True)
        self.assertEqual(self.ccx("projects", "scan", "--root", str(link)).returncode, 0)
        jobs = self._jobs()
        jobs.project = self.top / "side"                                   # a worktree of it, connected by itself
        (jobs.project / "AGENTS.md").write_text("# Rules\n- This branch is frozen.\n", encoding="utf-8")
        self.assertEqual(jobs._consent("read", None)["rules"], ["- This branch is frozen."])       # its own file, not the repository's
        placed = jobs._place()
        self.assertEqual((placed[0], Path(placed[1]).resolve()), ("--project", jobs.project))
        r = self.ccx("run", "--from", "user", "--to", "codex", "--mode", "read", "--tier", "T2", *placed, "look")
        self.assertEqual(Path(self.rec(json.loads(r.stdout)["run_id"])["cwd"]).resolve(), jobs.project, r.stderr)
        out = self.client().call("run", task="add half.py", to="codex")
        self.assertEqual((out["state"], out.get("rules")),
                         ("needs the person", ["- Ask the owner for approval before any change."]), out)
        c = self.client("write", "--rules-ok")
        look = c.call("run", task="Compare how the three parsers treat broken input and list each difference",
                      to="codex", mode="read")
        self.assertEqual(look["state"], "running", look)
        self.done(c, look["id"])
        out = c.call("run", task="now change it", after=look["id"], mode="write")
        self.assertIn("ccx autonomy set L2", out.get("next", ""), out)

    def test_an_old_name_of_another_project_does_not_send_the_job_there(self):
        old = self.top / "release-1"
        old.mkdir()
        cat = Paths(self.hub).state / "projects.json"
        cat.parent.mkdir(parents=True, exist_ok=True)
        cat.write_text(json.dumps({"projects": [                           # that name was a link to release-1 at the scan
            {"name": "release-1", "path": str(old), "aliases": [], "also_at": [str(self.repo)]},
            {"name": "bad", "path": "a\0b", "aliases": []}]}), encoding="utf-8")
        jobs = self._jobs()
        self.assertEqual(jobs._place(), ["--cwd", str(self.repo)])
        self.assertIn(os.path.normcase(old), jobs._catalog())
        self.assertNotIn(os.path.normcase(self.repo), jobs._catalog())

    def test_the_list_holds_only_what_can_be_looked_at(self):
        for name in ("app", "other"):
            (self.repo / name).mkdir()
        self.state = self.top / "state2"
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(self.repo / "app"), "--room", "one",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        ids = [self._record_of(state="finished", ok=True, kind="ok", cwd=str(self.repo / d), brief=f"in {d}")
               for d in ("app", "other")]
        c = self.client()
        listed = " ".join(c.call("show")["jobs"])
        self.assertIn(ids[0], listed)
        self.assertNotIn(ids[1], listed)
        self.assertIn("no job", c.call("show", True, id=ids[1])["error"])

    def test_later_edits_are_not_put_down_to_the_job(self):
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(self.done(c, rid)["files"], ["half.py"])          # from git, not the a.py the fake claims
        self.assertNotIn("edited after", c.call("show", id=rid, part="diff")["diff"])
        (self.repo / "mine.py").write_text("y = 2\n", encoding="utf-8")
        out = c.call("show", id=rid)
        self.assertEqual((out["files"], out.get("files_from")), (["half.py"], None))
        self.assertIn("edited after this job", c.call("show", id=rid, part="diff")["diff"])

    def test_a_file_git_did_not_track_before_the_job_is_told_apart_too(self):
        """#1558: in the diff when the job changed it; not when only the person did, after the job."""
        (self.repo / "notes.txt").write_text("before\n", encoding="utf-8")
        (self.repo / "half.py").write_text("x = 0  # half\n", encoding="utf-8")
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(self.done(c, rid)["files"], ["half.py"])
        said = c.call("show", id=rid, part="diff")["diff"]
        self.assertIn("half.py", said)
        self.assertNotIn("edited after", said)
        (self.repo / "notes.txt").write_text("a private line of mine\n", encoding="utf-8")
        said = c.call("show", id=rid, part="diff")["diff"]
        self.assertNotIn("private", said)
        self.assertNotIn("notes.txt", said)
        (self.repo / "half.py").write_text("x = 3  # by hand\n", encoding="utf-8")
        self.assertIn("edited after this job", c.call("show", id=rid, part="diff")["diff"])
        self.assertEqual(c.call("show", id=rid)["files"], ["half.py"])

    def test_a_job_whose_copy_was_removed_can_still_be_looked_at(self):
        slow = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="6")
        first, second = [slow.call("run", task=f"add part {i}", to="codex") for i in range(2)]
        slow.call("decide", id=first["id"], decision="stop")
        self.done(slow, second["id"])
        c = self.client()
        third = c.call("run", task="add half.py", after=second["id"])      # one with a file in it, in the same copy
        self.assertEqual(third["state"], "running", third)
        before = self.done(c, third["id"])
        subprocess.run(["git", "worktree", "remove", "--force", second["own_copy"]], cwd=self.repo, check=True, capture_output=True)
        out = c.call("show", id=third["id"])
        self.assertEqual((out["state"], out["files"]), (before["state"], before["files"]), out)
        self.assertEqual(c.call("show", id=third["id"], part="diff")["diff"], "the folder of this job is gone")

    def test_consent_to_the_rules_covers_the_whole_project(self):
        (self.repo / "sub").mkdir()
        (self.repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval first.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        rid = self._record_of(state="finished", ok=True, kind="ok", cwd=str(self.repo / "sub"))
        ask = dict(task="Compare how the three parsers treat broken input and list each difference", after=rid,
                   mode="read", to="claude")
        self.assertEqual(self.client().call("run", **ask)["state"], "needs the person")
        self.assertEqual(self.client("write", "--rules-ok").call("run", **ask)["state"], "running")

    def test_what_a_stop_says_is_passed_on_as_it_is(self):
        jobs = self._jobs()
        nothing, soon = "not running: nothing to stop", "not running: nothing to stop yet. Its review fix round may start"
        for said, state in (({"why": nothing}, "had already ended"), ({"why": soon}, "not stopped yet"),
                            ({"why": nothing, "status": "stop_unknown"}, "not known to have stopped"),
                            ({"stopped": True, "status": "stop_unknown"}, "not known to have stopped"),
                            ({"stopped": True}, "stopped")):
            with mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx", return_value=said), \
                    mock.patch.object(jobs, "_record", return_value=({"run_id": "r"}, True)), \
                    mock.patch.object(jobs, "_started_here", return_value=True):
                self.assertEqual(jobs.decide({"id": "r", "decision": "stop"}, None)["state"], state, said)

    def _jobs(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return mcp_jobs.Jobs(self.state, "one", "claude", "write")

    def test_a_stop_before_the_job_has_a_record_is_heeded(self):
        jobs, real = self._jobs(), mcp_jobs.Jobs._ccx

        def slow(this, *argv, rid=None):                                   # the stop comes while `ccx run --bg` starts
            if rid:
                self.assertIn(jobs.decide({"id": rid, "decision": "stop"}, None)["state"], ("stopping", "stopped"))
            return real(this, *argv, rid=rid)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(mcp_jobs.Jobs, "_ccx", slow):
            out = jobs.call("ccx_run", {"task": "add half.py", "to": "codex"})
            until = time.time() + 20
            while (now := jobs.call("ccx_show", {"id": out["id"]}))["state"] == "running" and time.time() < until:
                time.sleep(0.2)
        self.assertEqual(now["state"], "stopped", now)
        self.assertEqual([x for x in self.calls() if x.get("agent") == "codex" and x.get("prompt")], [])

    def test_a_job_that_started_is_kept_when_what_ccx_said_is_lost(self):
        jobs, real = self._jobs(), mcp_jobs.Jobs._ccx

        def garbled(this, *argv, rid=None):
            real(this, *argv, rid=rid)
            raise Rejected("ccx: not json")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(mcp_jobs.Jobs, "_ccx", garbled):
            out = jobs.call("ccx_run", {"task": "add half.py", "to": "codex", "request_id": "r"})
            self.assertEqual(out["state"], "running")
            self.assertEqual(jobs.call("ccx_run", {"task": "add half.py", "to": "codex", "request_id": "r"})["id"], out["id"])
        self.done(self.client(), out["id"])

    def test_the_fifth_job_waits_for_one_of_the_four(self):
        alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            c = self.client()
            db = sqlite3.connect(self.state / "receipts.sqlite3")
            started = {"pid": alive.pid, "start": runners.proc_start(alive.pid), "host": socket.gethostname(),
                       "clock": runners.clock_base()}                       # as every run writes it
            for i in range(mcp_jobs.LIVE):
                rid = self._record_of(state="running", ccx_pid=alive.pid, ccx_start=runners.proc_start(alive.pid),
                                      host=socket.gethostname(), started_by=started)
                with db:
                    db.execute("INSERT INTO jobs (room,sender,request_id,digest,created,folder,writes,run_id) "
                               "VALUES('one','claude',?,'d',?,'x',0,?)", (f"r{i}", time.time(), rid))
            db.close()
            self.assertIn("4 jobs are running already", c.call("run", True, task="add half.py", to="codex")["error"])
        finally:
            alive.kill()
            alive.wait()

    def _record_of(self, **more):
        p = Paths(self.hub)
        rid = ledger.new_run_id(p)
        ledger.write_record(p.runs / rid, {"run_id": rid, "cwd": str(self.repo), "to": "codex", "agent": "codex", "mode": "write",
                                           "tier": "T2", "result": {"status": "done", "summary": "added"}, "attempts": [], "ts": time.time() - 90, **more})
        return rid

    def test_a_record_that_cannot_be_read_holds_jobs_back_only_for_now(self):
        rid = self._record_of(state="running")
        d = Paths(self.hub).runs / rid
        (d / "run.json").write_text('{"state": "runn', encoding="utf-8")
        c = self.client()                                       # starts while it cannot be read: the tools stay
        with self.assertRaisesRegex(AssertionError, "ask again in a few minutes"):
            c.call("run", task="add half.py", to="codex")
        jobs = self._jobs()
        self.assertTrue(jobs._live(rid))
        with self.assertRaisesRegex(Rejected, rid):             # it may be changing files in the folder
            jobs._apart_from(1, str(self.repo), False)
        for f in d.iterdir():
            os.utime(f, (time.time() - nested.QUIET - 60,) * 2)
        self.assertFalse(jobs._live(rid))
        self.assertEqual(self.done(c, c.call("run", task="add half.py", to="codex")["id"])["state"], "done")

    def test_found_problems_and_no_fix_round_is_an_end(self):
        """The cap was reached, or somebody stopped it: ccx gives a fix round 30 s to appear, then this is the result."""
        rid = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s1",
                              review={"verdict": "issues", "issues": ["half.py: x is wrong"], "by": "claude:haiku:low"})
        c = self.client()
        self.assertEqual(c.call("show", id=rid)["state"], "running")
        old = time.time() - 40
        os.utime(Paths(self.hub).runs / rid / "run.json", (old, old))
        out = c.call("show", id=rid)
        self.assertEqual((out["state"], out["review"], out["findings"]), ("review found problems", "issues", ["half.py: x is wrong"]), out)

    def test_a_second_writer_without_git_is_told_to_wait(self):
        (self.repo / ".git").rename(self.top / "was.git")                  # Windows: git's files are read-only, so not removed
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="15")
        first = c.call("run", task="add half.py", to="codex")
        self.assertIn(first["id"] + " is changing files", c.call("run", True, task="add other.py", to="codex")["error"])
        c.call("decide", id=first["id"], decision="stop")

    def test_going_on_in_a_folder_another_job_is_changing_waits(self):
        c = self.client(FAKE_HANG_S="15")
        first = c.call("run", task="add half.py", to="codex")["id"]
        self.done(c, first)
        slow = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="15")
        busy = slow.call("run", task="add other.py", to="codex")["id"]
        self.assertIn(busy + " is changing files", slow.call("run", True, task="go on", after=first)["error"])
        slow.call("decide", id=busy, decision="stop")

    def _dead_start(self, request_id):
        """As after a crash of the detached ccx before its record: an id in the table, a log, a process that is gone."""
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        p = Paths(self.hub)
        rid = ledger.new_run_id(p)
        (p.runs / rid / "bg.log").write_text("ccx: error: the disk is full\n", encoding="utf-8")
        (p.runs / rid / "bg.pid").write_text(str(gone.pid), encoding="ascii")
        import hashlib
        digest = hashlib.sha256(json.dumps({"task": "add x", "to": "codex"}, sort_keys=True).encode()).hexdigest()
        db = sqlite3.connect(self.state / "receipts.sqlite3")
        with db:
            db.execute("INSERT INTO jobs (room,sender,request_id,digest,created,folder,writes,run_id) VALUES(?,?,?,?,?,?,?,?)",
                       ("one", "claude", request_id, digest, time.time(), str(self.repo), 1, rid))
        db.close()
        return rid

    def test_a_job_that_died_before_its_record_is_not_running_for_ever(self):
        c = self.client()
        ids = [self._dead_start(f"r{i}") for i in range(mcp_jobs.LIVE)]
        out = c.call("show", id=ids[0])
        self.assertEqual((out["state"], out["problem"]), ("failed", "it ended before it began: ccx: error: the disk is full"))
        self.assertEqual(c.call("show", id=ids[0], part="diff")["diff"], "none")
        self.assertIn("never began", c.call("run", True, task="go on", after=ids[0])["error"])
        again = c.call("run", task="add x", to="codex", request_id="r0")
        self.assertEqual(again["state"], "running", again)
        self.assertNotIn("own_copy", again)
        self.done(c, again["id"])
        other = c.call("run", task="add y instead", to="codex", request_id="r1")      # nothing ran: free for another task too
        self.assertEqual(other["state"], "running", other)
        self.done(c, other["id"])

    def test_a_job_whose_ccx_is_gone_shows_as_interrupted_at_once(self):
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        rid = self._record_of(state="running", ccx_pid=gone.pid, host=socket.gethostname())
        self.assertEqual(self.client().call("show", id=rid)["state"], "interrupted")

    def test_a_project_inside_a_repository_sees_its_own_copies(self):
        inner = self.repo / "app"
        inner.mkdir()
        (inner / "a.txt").write_text("a", encoding="utf-8")
        for args in (["add", "app"], ["commit", "-q", "-m", "app"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        self.state = self.top / "state2"
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(inner), "--room", "one",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="20")
        two = [c.call("run", task=f"add part {i}", to="codex") for i in range(2)]
        self.assertIn("own_copy", two[1])
        for x in two:
            self.assertIn(c.call("decide", id=x["id"], decision="stop")["state"], ("stopped", "stopping"))

    def test_a_cancelled_start_leaves_no_job_behind(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="60")
        gone = c.begin("run", task="add half.py", to="codex", request_id="r")
        time.sleep(0.3)
        c.send(method="notifications/cancelled", params={"requestId": gone})
        until, again = time.time() + 90, {}
        while time.time() < until and not again.get("id"):
            time.sleep(0.3)
            reply = c.answer(c.begin("run", task="add half.py", to="codex", request_id="r"))["result"]
            again = json.loads(reply["content"][0]["text"])
            if reply["isError"]:
                self.assertIn("being stopped", again["error"])
        self.assertEqual(again["state"], "running", again)
        while time.time() < until and not (at := [r["run_id"] for r in nested.look(Paths(self.hub))[0]]):
            time.sleep(0.3)                                                # it may answer before it has a record
        self.assertEqual(at, [again["id"]])                                # the new one alone
        c.call("decide", id=again["id"], decision="stop")

    def test_the_request_id_of_a_cancelled_start_is_free_once_its_job_has_stopped(self):
        """`ccx stop` may answer before the run has ended (still preparing, or a slow machine), or not at all."""
        jobs, real, a = self._jobs(), mcp_jobs.Jobs._ccx, {"task": "add half.py", "to": "codex"}
        for ends in ("hang", "done"):
            gone, a["request_id"], asked = threading.Event(), ends, []

            def ccx(this, *argv, rid=None):
                if argv[0] == "stop":
                    asked.append(argv)
                    raise subprocess.TimeoutExpired("ccx", 90)
                out = real(this, *argv, rid=rid)
                gone.set()                                                 # cancelled while it starts
                return out
            with mock.patch.dict(os.environ, self.env | {"FAKE_STATUS_CODEX": ends, "FAKE_HANG_S": "60"}, clear=True):
                with mock.patch.object(mcp_jobs.Jobs, "_ccx", ccx), self.assertRaises(subprocess.TimeoutExpired):
                    jobs.run(a, gone)
                rid = asked[0][1]
                if ends == "hang":
                    with self.assertRaisesRegex(Rejected, "being stopped"):
                        jobs.run(a, threading.Event())
                    real(jobs, *asked[0])
                until = time.time() + 60
                while jobs._live(rid) and time.time() < until:
                    time.sleep(0.2)
                with self.assertRaisesRegex(Rejected, "used for another call"):       # it did run: not free for another task
                    jobs.run({**a, "task": "something else"}, threading.Event())
                again = jobs.run(a, threading.Event())
                if ends == "hang":
                    self.assertEqual(again["state"], "running", again)
                    self.assertNotEqual(again["id"], rid)
                    real(jobs, "stop", again["id"], "--wait", "10")
                else:                                                      # its work is there: not done a second time
                    self.assertEqual((again["id"], again["state"]), (rid, "already started"))

    def test_a_row_is_not_forgotten_for_another_job(self):
        jobs, a = self._jobs(), {"task": "x", "request_id": "r"}
        with mock.patch.dict(os.environ, self.env, clear=True):
            seq, first, _ = jobs._reserve(a, "f", False)
            jobs._forget(seq, first)
            seq, second, _ = jobs._reserve(a, "f", False)                  # sqlite gives the number again
            jobs._forget(seq, first)
            self.assertTrue(jobs._started_here(second))

    def test_a_stopped_job_is_listed_as_stopped(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="60")
        rid = c.call("run", task="add half.py", to="codex")["id"]
        c.call("decide", id=rid, decision="stop")
        self.assertEqual(self.done(c, rid)["state"], "stopped")
        self.assertIn(f"{rid} stopped", c.call("show")["jobs"][0])

    def test_a_client_that_leaves_does_not_lose_the_job_it_asked_for(self):
        c = self.client()
        c.begin("run", task="add half.py", to="codex", request_id="r")
        c.close()
        self.clients.remove(c)
        c = self.client()
        out = c.call("run", task="add half.py", to="codex", request_id="r")
        self.assertEqual(out["state"], "already started")
        self.assertEqual(self.done(c, out["id"])["state"], "done")

    def test_a_client_that_leaves_ends_the_waiting(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="20")
        rid = c.call("run", task="add half.py", to="codex")["id"]
        c.begin("show", id=rid, wait=50)
        began = time.time()
        c.close()                                                          # waits for the server to end
        self.clients.remove(c)
        self.assertLess(time.time() - began, 6)
        self.client().call("decide", id=rid, decision="stop")

    def test_a_long_task_arrives_whole(self):
        c = self.client()
        text = "把解析器改成能报告每一处错误。" * 1500                           # 22,500 characters, sent as \\uXXXX
        self.done(c, c.call("run", task=text, to="codex", mode="write")["id"])
        self.assertTrue(any(text in (x.get("prompt") or "") for x in self.calls()))

    def test_one_part_of_a_job_still_running_says_so(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="15")
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(c.call("show", id=rid, part="review")["state"], "running")
        self.assertIn("only a job you started", self.client(actor="codex").call("decide", True, id=rid, decision="stop")["error"])
        c.call("decide", id=rid, decision="stop")

    # ---- a sub-agent must not start jobs ----

    def test_a_job_whose_record_comes_after_the_server_is_still_seen(self):
        c = self.client()
        self.assertIn("ccx_run", c.tools)
        p = Paths(self.hub)
        rid = ledger.new_run_id(p)
        ledger.write_record(p.runs / rid, {"run_id": rid, "state": "running", "ccx_pid": os.getpid(), "cwd": str(self.repo)})
        self.assertIn(f"doing the ccx job {rid}", c.call("run", True, task="add half.py", to="codex")["error"])
        self.assertIn(f"doing the ccx job {rid}", c.call("decide", True, id=rid, decision="accept")["error"])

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
        mine = runners.proc_start(os.getppid())
        for start, inside in ((None, True), (mine, True), (mine[:-1] + str((int(mine[-1]) + 1) % 10), False)):
            ledger.write_record(p.runs / rid, {"run_id": rid, "state": "running", "pid": os.getppid(), "pid_start": start})
            assert bool(nested.inside_job(p)) is inside
        ledger.write_record(p.runs / rid, {"run_id": rid, "state": "finished", "pid": os.getppid()})
        assert nested.inside_job(p) is None


@pytest.mark.parametrize("held", ["refused", "damaged", "no object", "deep"])
def test_a_job_whose_record_cannot_be_read_counts_as_one_this_may_be_inside(tmp_path, held):
    p = Paths(tmp_path)
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    with mock.patch.dict(os.environ, clean, clear=True):
        rid = ledger.new_run_id(p)
        d = p.runs / rid
        ledger.write_record(d, {"run_id": rid, "state": "running", "pid": os.getppid()})
        assert "is doing the ccx job" in nested.inside_job(p)
        real = ledger.read_record

        def refuse(f):                                     # Windows: another program has the file open
            if f.parent.name == rid:
                raise PermissionError(13, "in use")
            return real(f)
        if held != "refused":
            (d / "run.json").write_text({"damaged": '{"state": "runn', "no object": "[]", "deep": "[" * 200_000}[held],
                                        encoding="utf-8")
        with mock.patch.object(ledger, "read_record", refuse if held == "refused" else real):
            why = nested.inside_job(p)
            assert why and "cannot tell" in why and rid in why
            assert nested.inside_job(p, lasting=True) is None
            for away in (-nested.QUIET - 60, 86400):       # nothing was written there for a while (a live run does,
                for f in d.iterdir():                      # `beat`), or the clock was set back since
                    os.utime(f, (time.time() + away,) * 2)
                assert nested.inside_job(p) is None


def test_a_folder_of_jobs_that_cannot_be_listed_counts_as_inside(tmp_path):
    p = Paths(tmp_path)
    p.runs.mkdir(parents=True)
    (p.runs / "notes").mkdir()                             # not a job's folder
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    with mock.patch.dict(os.environ, clean, clear=True):
        real = os.listdir

        def refuse(d="."):
            if d == p.runs:
                raise PermissionError(13, "no")
            return real(d)
        with mock.patch.object(nested.os, "listdir", refuse):
            assert "the list of jobs cannot be read" in nested.inside_job(p)
        assert nested.inside_job(p) is None


def test_a_job_in_another_container_cannot_be_told_apart(tmp_path):
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    starts = {123: "linux:boot:11:7:500"}
    with mock.patch.dict(os.environ, clean, clear=True), \
            mock.patch.object(nested.runners, "proc_start", lambda pid: starts.get(pid, "linux:boot:22:7:900")):
        ledger.write_record(p.runs / rid, {"run_id": rid, "state": "running", "pid": 123, "pid_start": starts[123], "host": "box"})
        assert "cannot tell" in nested.inside_job(p)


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
