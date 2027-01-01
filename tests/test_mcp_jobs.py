"""The four MCP job tools (ccx/mcp_jobs.py) over real stdio, with fake CLIs behind ccx. No model call."""
import json
import os
import queue
import re
import shlex
import shutil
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

from _own_procs import noted, written
from ccx import firstchange, holds, jsonfile, ledger, mcp_handoff, mcp_jobs, nested, projects, recover, runners
from ccx.autonomy import HOW
from ccx.config import Paths
from ccx.handoff_store import Rejected
from test_adapters import AdapterEnv
from test_ccx import FAKES

ENTRY = Path(mcp_handoff.__file__)
SERVER = [sys.executable, "-I", "-B", "-S", str(ENTRY)]
PATIENT = [*SERVER[:-1], str(FAKES / "mcp_in_no_hurry.py")]     # for a test of what a start is answered once the job has a record (#2033)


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


class JobsEnv(AdapterEnv):
    agreed = True          # that AIs change its project: the server starts with -S and loads no tests/agreed

    def setUp(self):
        super().setUp()
        # Only the two fakes unless a case adds another. CCX_NO_LOCATE still allows PATH.
        self.env.update(CCX_GEMINI_BIN="none", CCX_ANTIGRAVITY_BIN="none", CCX_DSH_BIN="none")
        self.top = Path(tempfile.mkdtemp()).resolve()
        self.repo, self.state = self.top / "project 空格", self.top / "state"
        self.repo.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(self.repo), "--room", "one",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        if self.agreed:
            firstchange.agree(self.repo, hub=Path(self.hub))
        self.env["FAKE_WRITE"] = "half.py=x = 1"
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        until = time.time() + 20                           # a job still writing would meet the removal of its folders
        while (left := self._going()) and time.time() < until:
            said = [self.ccx("stop", rid, "--wait", "5").stdout for rid in left]
            time.sleep(0.02)
        if left:                                           # with what it takes to tell a stop that failed from a slow end
            left = [(rid, (d := Paths(self.hub).runs / rid / "run.json").exists() and
                     {k: v for k, v in ledger.read_record(d).items() if k in ("state", "kind", "pid", "ccx_pid", "ts", "seconds")},
                     (d.parent / "bg.pid").read_text(encoding="ascii"), said) for rid in left]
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

    def _over(self, rid):
        """Its process has ended too: until then it holds its task, and the same task sent again is not started (#1983)."""
        until = time.time() + 60

        def going():
            if rid in self._going():                       # also while it has no record yet
                return True
            rec = ledger.look_record(Paths(self.hub).runs / rid / "run.json")[0] or {}       # begun by hand: no bg.pid
            return runners.ccx_alive(rec) and not runners.unreaped(rec["ccx_pid"])
        while (still := going()) and time.time() < until:
            time.sleep(0.05)
        self.assertFalse(still, f"{rid} has not ended")

    def client(self, level="write", *flags, actor="claude", server=SERVER, **env):
        c = Client([*server, "serve", "--state", str(self.state), "--room", "one", "--actor", actor, "--jobs", level, *flags],
                   {**self.env, **env})
        self.clients.append(c)
        return c

    def done(self, c, rid):
        for _ in range(4):
            out = c.call("show", id=rid, wait=50)
            if out["state"] != "running":
                self._over(rid)
                return out
        raise AssertionError(out)

    def runs(self):
        """The ids of the jobs that were started, reviews left out: by their folders, as the line in the ledger comes a moment
        after the record that says the job has ended (#2003), and one just started has none yet."""
        ids = {f.parent.name for name in ("run.json", "bg.log") for f in Paths(self.hub).runs.glob("*/" + name)}
        return sorted(i for i in ids if not str((ledger.look_record(Paths(self.hub).runs / i / "run.json")[0] or {}).get("label"))
                      .startswith("review:"))


class TestJobs(JobsEnv):
    def test_a_whole_job_from_plan_to_the_view_of_the_one_who_asked(self):
        c = self.client("write", "--check", 'small=python -c "import half; assert half.x == 1"', server=PATIENT)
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
        self.assertEqual(out["check_reached"], "unknown")                    # nobody looked, and it says so
        whole = c.call("show", id=got["id"], part="check")["check"]
        for said in ("command: ", "exit: 0", "passed: True", 'tested the change: unknown, nobody looked'):
            self.assertIn(said, whole)
        self.assertIn("claude:opus:high", c.call("show", id=got["id"], part="review")["review"])
        self.assertIn("+x = 1", c.call("show", id=got["id"], part="diff")["diff"])
        c.call("decide", id=got["id"], decision="accept", note="looks right")
        self.assertEqual(self.done(c, got["id"])["views"], ["claude: accept looks right"])
        self.assertIsNone(self.rec(got["id"]).get("verdict"))          # a view is not the lead's verdict
        self.assertEqual(self.rec(got["id"])["caller"], "claude")
        self.assertEqual({k: self.rec(got["id"])["started_by"].get(k) for k in ("who", "by")}, {"who": "ai", "by": "claude"})

    def test_a_named_ai_starts_and_only_to_keeps_the_others_out(self):
        long = "Compare how the three parsers treat broken input and list each difference"
        c = self.client("read", FAKE_STATUS_CLAUDE="quota", FAKE_WRITE="")
        for rule in ("another may go on when it stops", '"only this one"', "just a name, or a named model, is not that"):
            self.assertIn(rule, mcp_jobs.INSTRUCTIONS)
        begun = c.call("run", task=long, to="claude", only_to=True)
        self.assertTrue(begun["only_to"])
        out = self.done(c, begun["id"])
        self.assertEqual((out["state"], "moved" in out), ("failed", False), out)
        self.assertIn("--no-fallback", out["not_moved"])
        self.assertTrue(self.rec(out["id"])["no_fallback"])
        for to in ("claude", "codex"):                                     # it stays so, in its session and with another AI
            self.assertTrue(c.call("run", task="go on", after=out["id"], to=to, plan_only=True)["only_to"], to)
        self.assertTrue(c.call("run", task=long, to="claude", only_to=True, plan_only=True)["only_to"])
        self.assertNotIn("only_to", c.call("run", task=long, to="claude", plan_only=True))
        after = c.call("run", task="go on", after=out["id"], to="codex")
        self.assertTrue(after["only_to"], after)
        self.done(c, after["id"])
        self.assertTrue(self.rec(after["id"])["no_fallback"])
        out = self.done(c, c.call("run", task=long, to="claude", only_to=False)["id"])
        self.assertEqual((out["state"], out["moved"]), ("done", "claude -> codex"), out)

    def test_who_went_on_after_a_quota_stop_or_why_nobody_did(self):
        long = "Compare how the three parsers treat broken input and list each difference"
        c = self.client("read", FAKE_STATUS_CLAUDE="quota", FAKE_WRITE="")
        out = self.done(c, c.call("run", task=long, to="claude")["id"])
        self.assertEqual((out["state"], out["moved"], "not_moved" in out), ("done", "claude -> codex", False), out)
        c = self.client("read", FAKE_STATUS="quota", FAKE_WRITE="")
        out = self.done(c, c.call("run", task=long, to="claude")["id"])
        self.assertEqual(out["moved"], "claude -> codex", out)
        for said in ("claude: out of quota", "codex: out of quota", "no other tool is set up and allowed"):
            self.assertIn(said, out["not_moved"])
        c = self.client("read", FAKE_STATUS_CODEX="auth", FAKE_WRITE="")
        out = self.done(c, c.call("run", task=long, to="codex")["id"])
        self.assertEqual((out["state"], out["moved"]), ("done", "codex -> claude"), out)
        self.assertEqual(out["needs_login"], ["codex looks logged out: log in once with `codex login`"])

    def test_a_record_with_a_damaged_list_of_moves_is_still_shown(self):
        jobs = self._jobs()
        rec = {"run_id": "r1", "to": "codex", "tier": "T1", "mode": "read", "cwd": str(self.repo), "ok": False, "state": "finished",
               "kind": "error", "attempts": [], "error": "x"}
        for moves, says in (("x", None), ([3], None), ([3, {"action": "stop"}], "capacity")):
            with self.subTest(moves=moves):
                out = jobs._short("r1", {**rec, "capacity_recovery": moves}, False)
                self.assertEqual((out["state"], "moved" in out), ("failed", False))
                self.assertIn(says, out["not_moved"]) if says else self.assertNotIn("not_moved", out)

    def test_a_receipt_masks_a_password_before_the_cut(self):
        """Every line of it: a cut could leave the middle of one."""
        said = 'run it with --password "hunter2 correct horse" now ' + "x" * 600
        rec = {"run_id": "r1", "to": "codex", "tier": "T1", "mode": "write", "cwd": str(self.repo), "ok": False, "state": "finished", "kind": "error",
               "attempts": [], "error": said, "quota_no_switch": {"why": said},
               "result": {"status": "done", "summary": said, "open_questions": [said], "stay_in_folder": said},
               "review": {"verdict": "not-run", "error": said, "passed_over": [said], "issues": [said]}}
        jobs = self._jobs()
        for out in (jobs._short("r1", rec, False), jobs._part("r1", rec, "summary"), jobs._part("r1", {**rec, "result": {}}, "summary")):
            text = json.dumps(out)
            self.assertIn("--password [redacted]", text)
            for word in ("hunter2", "correct"):
                self.assertNotIn(word, text)
        self.assertEqual(mcp_jobs._cut("take over at " + "ab12" * 10, 240), "take over at " + "ab12" * 10)     # a commit
        self.assertEqual(mcp_jobs._cut("sign with " + "ab12" * 16, 240), "sign with [redacted]")

    def test_what_a_stopped_job_left_behind_is_named(self):
        rec = {"run_id": "r1", "to": "codex", "tier": "T1", "mode": "write", "cwd": str(self.repo), "ok": False, "state": "stopped",
               "kind": "user_stopped", "attempts": [{"left_running": [{"pid": 4242, "name": "server", "started": "2026-12-26 01:00:00"}]}]}
        self.assertEqual(self._jobs()._short("r1", rec, False)["left_running"], ["4242 (server)"])
        self.assertNotIn("left_running", self._jobs()._short("r1", {**rec, "attempts": []}, False))

    def test_who_went_on_when_a_model_was_at_capacity_or_why_nobody_did(self):
        c = self.client("read", CCX_CODEX_BIN=str(Path(__file__).parent / "fakes" / "fake_capacity.py"), FAKE_CAPACITY_MODELS="all", FAKE_WRITE="",
                        FAKE_STATUS_CLAUDE="trickle", FAKE_HANG_S="6")
        got = c.call("run", task="Compare how the three parsers treat broken input and list each difference", to="codex")
        end = time.time() + 40
        while "claude" not in (now := c.call("show", id=got["id"])).get("step", "") and now["state"] == "running" and time.time() < end:
            time.sleep(0.05)
        self.assertEqual((now["state"], now["by"].split(":")[0], now.get("moved"), now.get("step")),
                         ("running", "claude", "codex -> claude", "claude went on after codex stopped"), now)
        out = self.done(c, got["id"])
        self.assertEqual((out["state"], out["moved"], "not_moved" in out), ("done", "codex -> claude", False), out)
        out = self.done(c, c.call("run", task="Compare how the two readers treat an empty line and list each difference", to="codex:gpt-6.3-astra:low")["id"])
        self.assertEqual((out["state"], "moved" in out, bool(out.get("not_moved"))), ("failed", False, True), out)

    def test_the_one_who_asked_is_told_of_the_cost_cap(self):
        for name in ("gemini", "antigravity"):
            self.env[f"CCX_{name.upper()}_BIN"] = str(Path(__file__).parent / "fakes" / f"fake_{name}.py")
        c = self.client("write", "--max-usd", "0.0001", server=PATIENT, FAKE_STATUS="hang", FAKE_HANG_S="60")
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
        self.assertEqual(out["state"], "stopped", out)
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

    def test_the_end_of_a_long_note_can_be_read(self):
        c, codex = self.client("look"), self.client("look", actor="codex")
        since = codex.call("show")["upto"]
        text = "Look at half.py first.\n" + "x" * 280 + "TAIL"
        c.call("note", to="codex", text=text)
        c.call("note", to="codex", text="and then rest")
        self.assertEqual(codex.call("show", since=since)["notes"], ["claude: " + text, "claude: and then rest"])        # told once: in full
        short = next(n for n in codex.call("show")["notes"] if "half.py" in n)             # told each time: its beginning, and how to read on
        self.assertNotIn("TAIL", short)
        self.assertLess(len(short), 320)
        again = codex.call("show", since=re.search(r'since "([\d.]+)"', short).group(1))
        self.assertEqual((again["notes"][0], "jobs" in again), ("claude: " + text, False))
        c.call("note", to="codex", text='run it with --password "hunter2 and more", then stop')
        told = codex.call("show", since=again["upto"])["notes"]                         # in full, but no password
        self.assertNotIn("hunter2", str(told))
        self.assertIn("then stop", str(told))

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
        read = self.client("read", server=PATIENT)
        self.assertEqual(read.tools["ccx_run"]["inputSchema"]["properties"]["mode"]["enum"], ["read"])
        self.assertIn("may only read", read.call("run", True, task="fix the bug in half.py")["error"])
        self.assertIn("mode", read.call("run", True, task="look", mode="write")["error"])
        self.assertEqual(self.runs(), [])
        small = read.call("run", task="review half.py")                        # ccx: cheaper to do it yourself
        self.assertEqual(small["state"], "not started", small)
        self.assertIn("costs more than the task", small["why"])
        self.assertIn("send it again with `to`", small["next"])                # and not: add --force
        self.assertNotIn("id", small)
        named = read.call("run", task="review half.py", to="codex")            # so it goes to who is named
        self.assertEqual((named["state"], named["by"].split(":")[0]), ("running", "codex"), named)
        self.assertEqual(self.done(read, named["id"])["state"], "done")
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
        self.assertEqual(sum(bool(x.get("repeated")) for x in out), 1, out)
        c2 = self.client()                                                                         # also after a restart
        again = c2.call("run", task="add half.py", to="codex", request_id="r1")
        self.assertEqual((again["state"], again["repeated"]), ("done", True))                      # its result at once
        self.assertEqual(c2.call("show", request_id="r1")["id"], again["id"])                      # and without sending it
        self.assertEqual(c2.call("show", request_id="r2"),
                         {"state": "not started", "why": "nothing runs or has ended under this request_id; the same call may be sent again"})
        self.assertEqual(self.client(actor="codex").call("show", request_id="r1")["state"], "not started")     # another's ids
        self.assertIn("not both", c2.call("show", True, request_id="r1", id=again["id"])["error"])
        self.assertIn("another call", c.call("run", True, task="other", to="codex", request_id="r1")["error"])
        self.assertEqual(len(self.runs()), 1)

    def test_a_task_another_job_is_doing_is_not_started_again(self):
        task = "Read all of it and say what each of the modules is for"
        self.env |= {"FAKE_STATUS_CODEX": "hang", "FAKE_HANG_S": "8"}
        for mode in ("read", "write"):                     # a job that writes would get a copy of its own: the same task all the same
            byhand = json.loads(self.ccx("run", "--from", "claude", "--to", "codex", "--mode", mode, "--cwd", str(self.repo), "--bg",
                                         task).stdout)["run_id"]
            locks, until = Paths(self.hub).state / "task-locks", time.time() + 20
            while not any(byhand in written(f) for f in locks.glob("*.run")) and time.time() < until:
                time.sleep(0.05)                                                   # its detached half holds the task from then on
            c = self.client()
            got = c.call("run", to="codex", mode=mode, task=task, request_id=mode)
            self.assertEqual((got["state"], got["same_as"]), ("not started", byhand), got)
            until = time.time() + 60
            while not (Paths(self.hub).runs / byhand / "run.json").exists() and time.time() < until:
                time.sleep(0.05)                                                   # until then ccx_show knows of no such job (#2034)
            self.assertNotIn("same_as", c.call("show", id=byhand, wait=30))
            self._over(byhand)
            again = c.call("run", to="codex", mode=mode, task=task, request_id=mode)        # that one is over: now it is done
            self.assertEqual(again["state"], "running", again)
        self.assertNotEqual(again["id"], byhand)

    def test_an_upto_of_an_earlier_store_leaves_nothing_out(self):
        c = self.client()
        got = self.done(c, c.call("run", task="add half.py", to="codex")["id"])
        self.assertIn(got["id"], [j["id"] for j in c.call("show", since="5000.3")["jobs"]])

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
        self.assertIn(c.call("decide", id=got["id"], decision="stop")["state"], ("stopped", "running"))
        self.assertEqual(c.end(waiting)["state"], "stopped")
        self.assertLess(time.time() - began, 25)

    def test_a_running_job_says_what_is_being_done_and_what_it_cost(self):
        c = self.client("write", "--max-usd", "1.5", FAKE_STATUS_CODEX="hang", FAKE_HANG_S="30")
        rid = c.call("run", task="add half.py", to="codex")["id"]
        until = time.time() + 20
        while "doing the task" not in (out := c.call("show", id=rid)).get("step", "") and time.time() < until:
            time.sleep(0.2)
        self.assertTrue(out["step"].startswith("codex is doing the task"), out)
        self.assertEqual(out["usd_cap"], 1.5)
        self.assertNotIn("usd_so_far", out)                                # no step has ended: what it cost is not known yet
        c.call("decide", id=rid, decision="stop")

    def test_the_step_of_a_running_job(self):
        jobs, p = self._jobs(), Paths(self.hub)
        base = dict(state="running", ccx_pid=os.getpid(), host=socket.gethostname(), max_usd_cap=2,
                    attempts=[{"agent": "codex", "ae_usd": 0.25}])

        def step(**more):
            rid = self._record_of(**{**base, **more})
            n = (more.get("current") or {}).get("log", (more.get("current") or {}).get("n", 0))
            (p.runs / rid / f"events.{n}.log").write_text("".join(json.dumps(
                {"type": "item.completed", "item": {"type": kind, **item}}) + "\n" for kind, item in (
                    ("command_execution", {"command": "pytest -q --token sk-ant-api03-" + "a" * 40}),
                    ("agent_message", {"text": "I am nearly done"}))), encoding="utf-8")
            out = jobs._short(rid, ledger.load_run(p, rid), True)
            return rid, out
        now = {"current": {"agent": "codex", "n": 1}, "attempts": [{"agent": "codex", "ae_usd": 0.25}]}
        rid, out = step(current={"agent": "codex", "n": 0})                # it stays in the record until the job ends
        self.assertIn("between two steps: ccx runs the check", out["step"])
        rid, out = step(**now)
        self.assertTrue(out["step"].startswith("codex is doing the task; last seen: ran pytest -q"), out)
        self.assertNotIn("sk-ant", out["step"])
        self.assertEqual((out["usd_so_far"], out["usd_cap"]), (0.25, 2))
        self.assertIn("claude went on after codex stopped",
                      (moved := (out := step(current={"agent": "claude", "rung": "claude:opus:high", "n": 1, "log": 0},
                                             actual_first_rung="codex:x:high", takeover={"from": "codex", "to": "claude"})[1])["step"]))
        self.assertEqual((out["by"], out["moved"]), ("claude:opus:high", "codex -> claude"))
        self.assertNotIn("last seen", moved)                               # what codex did is not what claude does
        out = step(current={"agent": "claude", "n": 1}, attempts=[{"agent": "codex", "ae_usd": None, "usage": {"input": 5}}])[1]
        self.assertEqual((out.get("usd_so_far"), out["steps_without_price"]), (None, 1))    # unknown, not free
        fix = step(**now, review_round=1, max_usd_chain=[0.5, 0])[1]
        self.assertIn("codex is correcting what the review found", fix["step"])
        self.assertEqual(fix["usd_so_far"], 0.75)
        rid, out = step()
        self.assertIn("between two steps", out["step"])
        self._record_of(state="running", ccx_pid=os.getpid(), host=socket.gethostname(), label=f"review:{rid}", to="claude")
        self.assertEqual(jobs._short(rid, ledger.load_run(p, rid), True)["step"], "claude is reviewing the change")

    def test_a_job_says_when_the_cap_cut_it_short(self):
        rid = self._record_of(state="finished", ok=True, kind="ok", max_usd_cap=0.1,
                              max_usd={"cap": 0.1, "spent": 0.2, "stopped_before": "review"})
        out = self.client().call("show", id=rid)
        self.assertEqual((out["state"], out["usd_cap"], out["cost_cap"]),
                         ("stopped", 0.1, "reached: about $0.20 of $0.1, the review did not run"))

    def test_a_job_whose_usage_was_not_read_did_not_cost_nothing(self):
        for attempt, usd, unknown in (({"usage": {}, "ae_usd": None}, None, 1), ({"usage": {}, "ae_usd": 0.0}, 0, None),
                                      ({"usage": {}, "ae_usd": 0.25, "usage_partial": True}, 0.25, 1)):
            with self.subTest(attempt=attempt):
                rid = self._record_of(state="finished", ok=True, kind="ok",
                                      attempts=[{"agent": "codex", "kind": "ok", "started_at": "t", **attempt}])
                out = self.client().call("show", id=rid)
                self.assertEqual((out.get("usd"), out.get("steps_without_price")), (usd, unknown))

    def test_what_is_new_since_the_last_look(self):
        c, other = self.client(), self.client(actor="codex", FAKE_STATUS_CODEX="hang", FAKE_HANG_S="4")
        first = c.call("show")["upto"]
        self.assertEqual(c.call("show", since=first), {"upto": first})     # nothing: told in a few characters
        waiting = c.begin("show", since=first, wait=40)
        rid = other.call("run", task="add half.py", to="codex")["id"]      # another AI's job of this project too
        out = c.end(waiting)
        self.assertEqual(out["jobs"], [{"id": rid, "state": "running", "title": "add half.py"}])
        until = time.time() + 60
        while (more := c.call("show", since=out["upto"], wait=40)) == {"upto": out["upto"]} and time.time() < until:
            pass
        self.assertEqual(more["jobs"], [{"id": rid, "state": "done", "title": "add half.py"}])      # the end comes by itself
        self.assertEqual(c.call("show", since=out["upto"])["jobs"], more["jobs"])      # an answer that was lost can be asked again
        self.assertEqual(c.call("show", since=more["upto"]), {"upto": more["upto"]})
        other.call("note", to="claude", text="see half.py")
        out = c.call("show", since=more["upto"])
        self.assertEqual((out["notes"], "jobs" in out), (["codex: see half.py"], False))
        self.assertEqual(c.call("show", since=out["upto"]), {"upto": out["upto"]})
        for bad in (dict(since="yesterday"), dict(since="0.0", id=rid), dict(since="0.0", part="agents")):
            self.assertIn("since", c.call("show", True, **bad)["error"])

    def test_news_of_a_job_that_waits_for_the_person(self):
        self._waits_for_the_person()
        c = self.client()
        upto = c.call("show")["upto"]
        states = []

        def news():
            nonlocal upto
            out = c.call("show", since=upto, wait=10)
            upto = out["upto"]
            states.extend(j["state"] for j in out.get("jobs", []))
        ask = dict(task="add half.py", to="codex")
        rid = c.call("run", **ask)["id"]
        news()
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        news()                                                             # the person agreed: told without a call for that job
        self.assertEqual(states, ["needs the person", "not started"])
        self.assertEqual(self.ccx("config", "set", "routing.mode", "off").returncode, 0)
        self.assertEqual(c.call("run", **ask)["state"], "not started")     # it could not start after all
        news()
        self.assertEqual(states[-1], "not started")
        c.call("decide", id=rid, decision="stop")
        news()
        self.assertEqual(states[-1], "stopped")

    def _job_row(self, jobs, rid, request="r1", created=None, *, sender="claude"):
        db = jobs._db()
        with db:
            db.execute("INSERT INTO jobs (room,sender,request_id,digest,created,folder,writes,run_id) VALUES(?,?,?,?,?,?,?,?)",
                       (jobs.room, sender, request, "", created or time.time(), "", 0, rid))
        db.close()

    def _told(self, jobs, upto="0.0"):
        jobs._observe()
        return [(j["id"], j["state"]) for j in jobs._news(upto).get("jobs", [])]

    def _in_env(self, fn, *args, **more):
        with mock.patch.dict(os.environ, {**self.env, **more}, clear=True):
            return fn(*args)

    def test_an_ended_job_is_told_once_however_much_happens_after_it(self):
        jobs, rid = self._jobs(), self._record_of(state="finished", ok=True, kind="ok")
        self.assertEqual(self._told(jobs), [(rid, "done")])
        upto, db = jobs._news()["upto"], jobs._db()
        with db:
            for i in range(2500):
                jobs._saw(db, f"20991222-000000-{i:04x}", "done")
        db.close()
        new = self._record_of(state="finished", ok=True, kind="ok")
        got = []
        while (out := (jobs._observe(), jobs._news(upto))[1]).get("jobs"):
            got += [j["id"] for j in out["jobs"]]
            upto = out["upto"]
        self.assertEqual((got.count(rid), got.count(new), len(got)), (0, 1, 2501))

    def test_two_connections_do_not_overwrite_each_other_about_a_waiting_job(self):
        jobs = self._jobs()
        with mock.patch.dict(os.environ, self.env, clear=True):
            other = mcp_jobs.Jobs(self.state, "one", "codex", "write", rules_ok=True)
        rid = jobs._put_off({"task": "add half.py", "to": "codex"}, "write", {})["id"]
        with mock.patch.object(jobs, "_consent", return_value={"state": "needs the person"}), \
                mock.patch.object(other, "_consent", return_value=None):   # the rules are settled for that one only
            for each in (jobs, other) * 3:
                self.assertEqual(self._told(each), [(rid, "needs the person")])
        self.assertEqual(jobs._news()["upto"], "1.0")
        again = self._jobs()                                               # the same name, connected with --rules-ok since
        with mock.patch.object(jobs, "_consent", return_value={"state": "needs the person"}), \
                mock.patch.object(again, "_consent", return_value=None):
            for each in (jobs, again) * 3:
                self._told(each)
        self.assertEqual((jobs._news()["upto"], self._told(jobs)), ("2.0", [(rid, "not started")]))
        self._in_env(jobs.call, "ccx_decide", {"id": rid, "decision": "stop"})
        self.assertEqual(self._told(other), [(rid, "stopped")])            # told to all, also when the one that asked looks no more

    def test_consent_that_was_taken_back_and_given_again_is_told_again(self):
        jobs, ask = self._jobs(), {"task": "add half.py", "to": "codex"}
        rid = jobs._put_off(ask, "write", {})["id"]
        for upto in ("0.0", "2.0"):
            with mock.patch.object(jobs, "_consent", return_value=None):
                self.assertEqual(self._told(jobs, upto), [(rid, "not started")])
            self.assertEqual(jobs._put_off(ask, "write", {})["id"], rid)   # the same call, and the level was set back
            self.assertEqual([j["state"] for j in jobs._news(upto)["jobs"]], ["needs the person"])

    def test_an_id_that_was_told_stays_known_when_its_record_is_gone(self):
        jobs, rid = self._jobs(), self._record_of(state="finished", ok=True, kind="ok")       # as `ccx run` leaves it
        self.assertEqual(self._told(jobs), [(rid, "done")])
        with mock.patch.object(jobs, "_follow", side_effect=AssertionError("looked at again")):
            jobs._observe()
        shutil.rmtree(jobs.p.runs / rid)
        self.assertEqual(jobs.call("ccx_show", {"id": rid})["state"], "done")

    def test_a_late_fix_round_is_part_of_its_job(self):
        jobs = self._jobs()
        rid = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s1",
                              review={"verdict": "issues", "issues": ["x"], "by": "claude"})
        os.utime(jobs.p.runs / rid / "run.json", (time.time() - 40,) * 2)
        self.assertEqual(self._told(jobs), [(rid, "review found problems")])
        self._record_of(state="finished", ok=True, kind="ok", review_round=1, resumed_from=rid, review_of=rid, session_id="s1")
        self.assertEqual(self._told(jobs), [(rid, "done")])

    def test_a_job_not_reviewed_yet_is_told_again_when_its_review_comes(self):
        jobs = self._jobs()
        done = {"state": "finished", "ok": True, "kind": "ok", "session_id": "s1", "result": {"status": "done"}}
        owed = {"verdict": "not-run", "owed": True, "since": 5, "waiting_for": ["codex"], "until": 9, "error": "not reviewed yet: x"}
        rid = self._record_of(**done, review=owed)
        self.assertEqual(self._told(jobs), [(rid, "not reviewed yet")])
        began = time.monotonic()
        said = jobs.show({"id": rid, "wait": 30}, threading.Event())                # nothing to wait for now
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual({k: said[k] for k in ("state", "review", "since", "waiting_for", "until")},
                         {"state": "not reviewed yet", "review": "not reviewed yet", "since": 5, "waiting_for": ["codex"],
                          "until": 9})
        for review, kind, state in (({"verdict": "issues", "issues": ["x"], "by": "codex", "late": True}, "review_issues",
                                     "review found problems"),
                                    ({"verdict": "pass", "mutual": True, "independent": False, "by": "codex"}, "ok", "done")):
            rid, upto = self._record_of(**done, review=owed), jobs._news()["upto"]
            self.assertEqual(self._told(jobs, upto), [(rid, "not reviewed yet")])
            upto, rec = jobs._news()["upto"], ledger.load_run(jobs.p, rid)
            ledger.write_record(jobs.p.runs / rid, {**rec, "kind": kind, "review": review})
            os.utime(jobs.p.runs / rid / "run.json", (time.time() - 40,) * 2)
            self.assertEqual(self._told(jobs, upto), [(rid, state)])
        self.assertEqual(jobs.show({"id": rid}, threading.Event())["review"], "reviewed by each other")

    def test_a_job_of_a_project_inside_this_one_is_told_to_both(self):
        inner = self.repo / "sub"
        inner.mkdir()
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(inner), "--room", "two",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        rid = self._record_of(state="finished", ok=True, kind="ok", cwd=str(inner))
        for jobs in (self._jobs(), self._in_env(mcp_jobs.Jobs, self.state, "two", "claude", "write")):
            self.assertEqual(self._told(jobs), [(rid, "done")])

    def test_the_end_of_a_job_is_told_however_late_somebody_looks(self):
        jobs, rid = self._jobs(), self._record_of(state="finished", ok=True, kind="ok")
        self._job_row(jobs, rid, created=time.time() - 9 * 86400)
        db = jobs._db()
        with db:
            jobs._saw(db, rid, "running")
        db.close()
        with mock.patch.object(jobs, "_items", return_value=[]):           # also when the list no longer shows it
            self.assertEqual(self._told(jobs), [(rid, "done")])

    def test_an_ai_that_is_not_installed_is_refused_at_once(self):
        c = self.client(CCX_GEMINI_BIN="none")
        self.assertIn("gemini is not installed", c.call("run", True, task="look", to="gemini", mode="read")["error"])
        self.assertEqual(self.runs(), [])

    def test_too_little_disk_is_said_before_a_person_is_asked(self):
        own = Paths(self.hub).user_tiers
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text("[run]\nmin_free_mb = 1e12\n", encoding="utf-8")
        self._waits_for_the_person()
        c = self.client()
        self.assertIn("MB more must be free", c.call("run", True, task="add half.py", to="codex")["error"])
        self.assertEqual(self.runs(), [])

    def test_a_start_given_up_for_a_new_one_is_not_told_as_running(self):
        jobs, ask = self._jobs(), {"task": "add half.py", "to": "codex", "request_id": "r"}
        dead = self._in_env(jobs._reserve, ask, str(self.repo), True)[1]   # the server dies here
        os.utime(jobs.p.runs / dead, (time.time() - 9000,) * 2)
        new = self._in_env(jobs.call, "ccx_run", ask)["id"]
        self.done(self.client(), new)
        self.assertEqual(self._told(jobs), [(dead, "not started"), (new, "done")])
        self.assertEqual(jobs.call("ccx_show", {"id": dead})["state"], "not started")       # an id that was told is known

    def test_a_refused_start_has_an_id_that_can_be_looked_at(self):
        c = self.client()
        out = c.call("run", task="add half.py", to="codex", reviewer="nobody")
        self.assertEqual(out["state"], "not started")
        self.assertEqual(c.call("show", since="0.0")["jobs"], [{"id": out["id"], "state": "not started", "title": "add half.py"}])
        self.assertEqual(c.call("show", id=out["id"])["state"], "not started")

    def test_a_job_cancelled_after_it_began_is_told_as_stopped(self):
        jobs, cancel, real = self._jobs(), threading.Event(), mcp_jobs.Jobs._started

        def cancelled(this, rid, *rest):
            until = time.time() + 20
            while not (jobs.p.runs / rid / "run.json").exists() and time.time() < until:
                time.sleep(0.1)
            cancel.set()
            return real(this, rid, *rest)
        ask = mcp_jobs.Jobs._ccx

        def ended(this, *argv, **more):
            """`ccx stop` answers after a moment also when the job has not closed yet (docs/features.md), which takes
            longer on a slow machine (#1864); until then it is running, and told so."""
            out, until = ask(this, *argv, **more), time.time() + 60
            while argv[0] == "stop" and this._live(argv[1]) and time.time() < until:
                time.sleep(0.1)
            return out
        with mock.patch.object(mcp_jobs.Jobs, "_started", cancelled), mock.patch.object(mcp_jobs.Jobs, "_ccx", ended), \
                self.assertRaisesRegex(mcp_jobs.Rejected, "cancelled"):
            with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": "hang", "FAKE_HANG_S": "20"}, clear=True):
                jobs.run({"task": "add half.py", "to": "codex"}, cancel)
        (rid, state), = [(j["id"], j["state"]) for j in jobs._news("0.0")["jobs"]]     # at once, not at the next look
        self.assertEqual((state, jobs.call("ccx_show", {"id": rid})["state"]), ("stopped", "stopped"))

    def test_a_job_that_was_only_slow_is_not_started_twice(self):
        jobs, ask = self._jobs(), {"task": "add half.py", "to": "codex"}
        slow = self._record_of(state="running", ccx_pid=os.getpid(), host=socket.gethostname())
        self._job_row(jobs, slow, "r")
        with mock.patch.object(jobs, "_nothing_ran", return_value=True):   # it looked dead when the same call was put off
            held = jobs._put_off({**ask, "request_id": "r"}, "write", {})["id"]
        self.assertNotEqual(held, slow)
        self.assertEqual(self._in_env(jobs._reserve, ask, str(self.repo), True)[2]["id"], slow)

    def test_news_of_a_job_the_person_started(self):
        jobs = self._jobs()
        rid = self._record_of(state="running", ccx_pid=os.getpid(), host=socket.gethostname(), task="mine")
        self.assertEqual(self._told(jobs), [(rid, "running")])
        upto = jobs._news()["upto"]
        ledger.write_record(jobs.p.runs / rid, {**ledger.load_run(jobs.p, rid), "state": "finished", "ok": True, "kind": "ok"})
        jobs._observe(listed=False)                                        # between two looks at the list
        self.assertEqual([j["state"] for j in jobs._news(upto)["jobs"]], ["done"])

    def test_a_damaged_record_does_not_hide_the_news_of_others(self):
        jobs = self._jobs()
        bad, good = (self._record_of(state="finished", ok=True, kind="ok", **more) for more in ({"check": "x"}, {}))
        for rid in (bad, good):
            self._job_row(jobs, rid, rid)
        self.assertIn((good, "done"), self._told(jobs))
        self._record_of(state="finished", ok=True, kind=["x"])
        self.assertIn(good, " ".join(jobs.call("ccx_show", {})["jobs"]))

    def test_news_stays_in_its_room(self):
        other = self.top / "other"
        other.mkdir()
        subprocess.run([*SERVER, "init", "--state", str(self.state), "--project", str(other), "--room", "two",
                        "--members", "claude", "codex"], check=True, capture_output=True)
        jobs = self._jobs()
        self._job_row(jobs, self._record_of(state="finished", ok=True, kind="ok"))
        self.assertEqual(len(self._told(jobs)), 1)
        self.assertEqual(self._told(self._in_env(mcp_jobs.Jobs, self.state, "two", "claude", "write")), [])

    def test_a_cancelled_job_with_something_left_at_work_is_not_forgotten(self):
        """Else the same request_id would start a second job beside what may still run."""
        jobs, cancel, real = self._jobs(), threading.Event(), mcp_jobs.Jobs._ccx

        def wait_for(what, there):                                         # a busy machine is slow to start and end it (#1801)
            until = time.monotonic() + 60
            while not there():
                self.assertLess(time.monotonic(), until, f"no {what} of the job after a minute")
                time.sleep(0.1)

        def stop(this, *argv, **more):
            if argv[0] != "stop":
                out = real(this, *argv, **more)
                if more.get("rid"):
                    wait_for("record", (jobs.p.runs / more["rid"] / "run.json").exists)
                    cancel.set()
                return out
            real(this, *argv, **more)
            return {"stopped": True, "status": "stop_unknown"}             # it stopped, a job it had started maybe not
        ask = {"task": "add half.py", "to": "codex", "request_id": "r"}
        with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": "hang", "FAKE_HANG_S": "20"}, clear=True):
            with mock.patch.object(mcp_jobs.Jobs, "_ccx", stop), self.assertRaisesRegex(Rejected, "cancelled"):
                jobs.run(ask, cancel)
            rid, = self.runs()
            self._over(rid)
            self.assertEqual(jobs.run(ask, threading.Event())["id"], rid)
        self.assertEqual(self.runs(), [rid])

    def test_a_fix_round_is_told_as_part_of_its_job(self):
        jobs, was = self._jobs(), time.time() - 300
        first = self._record_of(state="finished", ok=False, kind="review_issues", ts=was,
                                review={"verdict": "issues", "issues": ["x is wrong"], "by": "claude"})
        fix = self._record_of(state="running", review_round=1, resumed_from=first, ccx_pid=os.getpid(),
                              review={"verdict": "pass", "by": "claude"})
        rec = ledger.load_run(jobs.p, fix)
        self.assertGreaterEqual(jobs._short(first, rec, True)["seconds"], 300)
        for rid in (first, fix):                                           # its own id may be known from the list
            said = jobs._part(rid, rec, "review")
            self.assertTrue("x is wrong" in said and f"{fix}: pass" in said, said)
        with mock.patch.dict(os.environ, self.env, clear=True):            # one job in the list, under the id it began with
            self.assertEqual([x.split()[0] for x in jobs.call("ccx_show", {})["jobs"]], [first])
            good = (at := jobs.p.runs / first / "run.json").read_text(encoding="utf-8")
            at.write_text("{", encoding="utf-8")
            self.assertIn(f"{fix} running", jobs.call("ccx_show", {})["jobs"][0])       # the first record is damaged
            at.write_text(good, encoding="utf-8")
        rec["takeover"] = {"not_switched": "nobody took over: no quota"}
        rec["quota_fallback"] = {"from": "codex", "to": "claude"}          # it had moved before
        out = jobs._short(first, rec | {"state": "finished", "ok": False, "kind": "error", "agent": "claude", "model": "x"}, False)
        self.assertEqual((out["moved"], out["not_moved"]), ("codex -> claude", "nobody took over: no quota"))
        self.assertNotIn("not_confirmed", out)
        out = jobs._short(first, rec | {"state": "finished", "ok": True, "agent": "claude", "model": "x", "read_guard_unchecked": 2}, False)
        self.assertIn("2 shell commands were asked for in a read-only run", out["not_confirmed"])

    def test_a_damaged_record_hides_no_other_job(self):
        jobs, good = self._jobs(), self._record_of(state="finished", ok=True, kind="ok")
        with mock.patch.dict(os.environ, self.env, clear=True):
            for bad in ("[" * 200_000, "[]", "{", '{"state": "finished"}'):
                rid = self._record_of(state="running", ccx_pid=os.getpid(), host=socket.gethostname())
                (jobs.p.runs / rid / "run.json").write_text(bad, encoding="utf-8")
                with self.subTest(bad=bad[:30]):
                    self.assertIn(good, str(jobs.call("ccx_show", {})["jobs"]))
                    self.assertIn("upto", jobs.call("ccx_show", {"since": "0.0"}))
                    self.assertTrue(jobs._live(rid))
                    self.assertFalse(jobs._nothing_ran(rid))
                    with mock.patch.object(jobs, "_started_here", return_value=True), self.assertRaisesRegex(Rejected, "just now"):
                        jobs.call("ccx_show", {"id": rid})
                shutil.rmtree(jobs.p.runs / rid)

    def test_a_wait_for_news_ends_when_it_is_cancelled_or_the_server_closes(self):
        for how in ("cancel", "closing"):
            jobs, cancel = self._jobs(), threading.Event()
            threading.Timer(0.5, (cancel if how == "cancel" else jobs.closing).set).start()
            began = time.time()
            self.assertEqual(jobs._wait_for_news({"since": "0.0", "wait": 40}, cancel), {"upto": "0.0"})
            self.assertLess(time.time() - began, 15, how)

    def test_jobs_that_wait_alike_are_asked_about_once(self):
        jobs = self._jobs()
        for i in range(12):
            jobs._put_off({"task": f"add half{i}.py", "to": "codex"}, "write", {})
        with mock.patch.object(jobs, "_consent", return_value={"state": "needs the person"}) as asked:
            jobs._observe()
        self.assertEqual(asked.call_count, 1)

    def test_much_news_comes_in_pages_and_none_is_lost(self):
        a, b = self._jobs(), self._jobs()
        db = a._db()
        with db:
            for i in range(23):
                a._saw(db, f"20991222-000000-{i:04x}", "running", f"t{i}")
        db.close()
        got, upto = [], "0.0"
        for _ in range(3):
            out = b._news(upto)
            got += [j["title"] for j in out["jobs"]]
            upto = out["upto"]
            self.assertEqual(out.get("more"), True if len(got) < 23 else None)
        self.assertEqual(got, [f"t{i}" for i in range(23)])
        db = a._db()
        with db:
            a._saw(db, "20991222-000000-0003", "done", was="running")
            b._saw(db, "20991222-000000-0003", "running", was="")          # an older look that is written late changes nothing
        db.close()
        self.assertEqual([(j["title"], j["state"]) for j in b._news(upto)["jobs"]], [("t3", "done")])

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

    def test_a_client_that_gives_up_on_a_long_wait_gets_short_ones_and_the_job_goes_on(self):
        jobs, rid = self._jobs(), self._record_of(state="running", ccx_pid=os.getpid(), host=socket.gethostname())
        jobs.wait_limit, ask, waited = 600, {"id": rid, "wait": 500}, []
        show = jobs.show

        def seen(args, cancel):
            waited.extend([args["wait"]] if "wait" in args else [])
            return show(args, cancel)
        stopped = threading.Event()
        stopped.set()
        with mock.patch.object(jobs, "show", seen), mock.patch.object(mcp_jobs, "SHORT_WAIT", 6):     # a wait of 1 second was a long one
            stop = threading.Event()
            first = threading.Thread(target=jobs.call, args=("ccx_show", ask, stop))
            first.start()
            time.sleep(0.3)
            jobs.call("ccx_show", ask, stopped)                         # stopped at once: a person's doing, nothing is learned
            jobs.call("ccx_show", ask, stopped)
            self.assertEqual(waited, [500, 500, 500])
            time.sleep(1)
            jobs.call("ccx_show", ask, stopped)                         # the first still waits: it may have given up without a word
            jobs.call("ccx_show", {"since": jobs.call("ccx_show", {})["upto"], "wait": 500}, stopped)   # not the same question
            self.assertEqual((waited[3], waited[-1]), (6, 500))
            stop.set()                                                  # it says so: short ones for a while, not for good
            first.join(10)
            self.assertFalse(first.is_alive())
            jobs.call("ccx_show", ask, stopped)
            self.assertEqual(waited[-1], 6)
            jobs.short_until = time.monotonic()
            jobs.call("ccx_show", ask, stopped)
            self.assertEqual((waited[-1], jobs.waits), (500, {}))
        self.assertEqual(jobs.call("ccx_show", {"id": rid})["state"], "running")

    def test_a_long_wait_ends_with_the_job_its_death_and_what_the_person_has_to_do(self):
        c = self.client("write", "--wait-limit", "600")
        began = time.time()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(c.call("show", id=rid, wait=600)["state"], "done")
        self.assertLess(time.time() - began, 60)
        jobs = self._jobs()
        jobs.wait_limit = 600
        gone = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"])
        rid = self._record_of(state="running", ccx_pid=gone.pid, host=socket.gethostname())
        threading.Thread(target=gone.wait, daemon=True).start()
        began = time.time()
        self.assertEqual(jobs.call("ccx_show", {"id": rid, "wait": 600})["state"], "interrupted")
        self.assertLess(time.time() - began, 15)                            # not only at the next sweep, 20 seconds later
        with mock.patch.object(jobs, "_waits", return_value={"run_id": "x"}), \
                mock.patch.object(jobs, "_still_waiting", return_value={"id": "x", "state": "needs the person"}):
            began = time.time()
            self.assertEqual(jobs.call("ccx_show", {"id": rid, "wait": 600})["state"], "needs the person")
            self.assertLess(time.time() - began, 1.5)                        # the person is told now, not in 50 seconds

    def test_the_entry_for_a_client_says_how_long_it_may_wait(self):
        for actor, args, wait, more in (("claude", (), "600", {}), ("codex", (), "600", {"tool_timeout_sec": 660}),
                                        ("codex", ("--wait-limit", "50"), "50", {}), ("codex", ("--wait-limit", "0"), "0", {})):
            out = json.loads(subprocess.check_output([*SERVER, "config", "--state", str(self.state), "--room", "one", "--actor", actor,
                                                      "--jobs", "read", *args], env=self.env))["mcpServers"]["ccx"]
            self.assertEqual(out["args"][out["args"].index("--wait-limit") + 1], wait)
            self.assertEqual({k: v for k, v in out.items() if k not in ("command", "args", "env")}, more)
        self.assertIn("at most 50", self.client().tools["ccx_show"]["inputSchema"]["properties"]["wait"]["description"])

    def test_each_call_is_counted_with_numbers_only(self):
        c = self.client()
        rid = c.call("run", task="add half.py, a secret word", to="codex")["id"]
        self.done(c, rid)
        for tool, args in (("show", {"id": "a secret id"}), ("show", {"id": "20261223-000000-secret"}), ("note", {"id": {"a": "secret"}}), ("decide", {"id": 5})):
            c.call(tool, True, **args)
        named = c.call("run", task="add other.py", to="codex", request_id="mine")["id"]
        self.done(c, named)
        self.assertEqual(c.call("show", request_id="mine")["id"], named)
        text = (Paths(self.hub).state / "mcp-calls.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual([(r["tool"], r["run_id"], r["by"]) for r in rows[:2]], [("ccx_run", rid, "claude"), ("ccx_show", rid, "claude")])
        self.assertEqual([r["run_id"] for r in rows if r["tool"] in ("ccx_note", "ccx_decide")], [None, None])
        self.assertEqual((rows[-1]["tool"], rows[-1]["run_id"]), ("ccx_show", named))         # asked by request_id: counted for its job
        self.assertTrue(all(r["got"] > 20 and r["sent"] > 5 for r in rows), rows)
        self.assertNotIn("secret", text)

    def test_a_refused_start_says_whether_a_job_may_have_started(self):
        c = self.client()
        self.assertEqual(c.call("run", True, task="look", to="gemini", mode="read")["started"], "no")
        self.assertEqual(c.call("run", True, task="look", mode="nothing")["started"], "no")
        self.assertNotIn("started", c.call("show", True, id="20200101-000000-abcd"))
        ask = {"task": "add half.py", "to": "codex", "request_id": "r"}
        rid = c.call("run", **ask)["id"]
        self.done(c, rid)
        got = c.call("run", True, **ask | {"task": "add half.py, please"})          # that job may still be at it
        self.assertEqual(got["started"], "unknown", got)
        self.assertIn(rid, got["error"])
        self.assertEqual(c.call("run", True, **ask, check="gone")["started"], "unknown")          # refused for its form: the same
        self.assertEqual(c.call("run", True, **ask | {"request_id": "s"}, check="gone")["started"], "no")
        self.assertEqual(self.client("read").call("run", True, **ask, mode="write")["started"], "unknown")
        record = Paths(self.hub).runs / rid / "run.json"
        kept = record.read_bytes()
        record.write_text("{", encoding="utf-8")
        got = c.call("run", True, **ask)
        record.write_bytes(kept)
        self.assertEqual(got["started"], "unknown", got)
        api = mcp_handoff.Endpoint(None, self._jobs())
        with mock.patch.object(mcp_jobs.Jobs, "_begin", side_effect=OSError("disk")):
            got = json.loads(api.job("ccx_run", {"task": "add half.py", "to": "codex"}, None)["content"][0]["text"])
        self.assertEqual((got["started"], got["error"]), ("unknown", "ccx could not do this (OSError)"))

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
        prompt = next(x["prompt"] for x in reversed(self.calls()) if "finish it" in (x.get("prompt") or "")
                      and "[ccx review of" not in x["prompt"])        # its reviewer reads the whole of what was asked
        self.assertIn("[ccx relay: you go on from a job another agent finished", prompt)
        self.assertIn("Done by: codex", prompt)
        self.assertNotIn("did not finish", prompt)
        self.assertIn("half.py", prompt)
        self.assertEqual(self.rec(other["id"])["to"], "claude")

    def test_a_second_job_that_writes_gets_its_own_copy(self):
        c = self.client(server=PATIENT, FAKE_STATUS_CODEX="hang", FAKE_HANG_S="6")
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
        self.assertIn("ccx autonomy set L2 --project", out["only_the_person"])
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.ccx(*shlex.split(out["only_the_person"].split("run: ccx ")[1])).returncode, 0)
        out = self.client("write", "--rules-ok").call("run", task="add half.py", to="codex")
        self.assertEqual(out["state"], "running", out)

    def test_rules_written_since_the_last_scan_count_too(self):
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        (self.repo / "CLAUDE.md").write_text("# Rules\n- Ask the owner for approval before any change.\n", encoding="utf-8")
        out = self.client().call("run", task="add half.py", to="codex")
        self.assertEqual((out["state"], out.get("rules")), ("needs the person", ["- Ask the owner for approval before any change."]), out)
        self.assertEqual(self.runs(), [])

    def test_the_rules_of_the_folders_around_a_worktree_count_for_it(self):
        side = self.top / "group" / "side"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b", "side", str(side)], check=True)
        (side.parent / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change here.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        jobs = mcp_jobs.Jobs(self.state, "one", "claude", "write")
        for jobs.project, want in ((side, ["- Ask the owner for approval before any change here."]), (self.repo, None)):
            with mock.patch.dict(os.environ, self.env):
                jobs.p = Paths(self.hub)
                self.assertEqual((jobs._consent("read", None) or {}).get("rules"), want)

    def test_the_rules_of_a_folder_inside_a_listed_project_count_for_it(self):
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)
        part = self.repo / "part"
        part.mkdir()
        (part / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change here.\n", encoding="utf-8")
        jobs = mcp_jobs.Jobs(self.state, "one", "claude", "write")
        jobs.project = part
        with mock.patch.dict(os.environ, self.env):
            jobs.p = Paths(self.hub)
            self.assertEqual((jobs._consent("read", None) or {}).get("rules"), ["- Ask the owner for approval before any change here."])

    def test_the_list_of_projects_is_needed_once_there_is_one(self):
        self._waits_for_the_person()
        listed = Paths(self.hub).state / "projects.json"
        good, c = listed.read_text(encoding="utf-8"), self.client()
        mend = "run `ccx doctor` and put the file it names right"
        listed.write_text(good[:40], encoding="utf-8")
        for task, mode in (("add half.py", "write"), ("Compare how the three parsers treat broken input and list each one", "read")):
            out = c.call("run", task=task, to="codex", mode=mode)
            self.assertEqual((out["state"], out.get("only_the_person")), ("needs the person", mend), out)
            self.assertIn("cannot be read", out["why"])
        for text in ("{}", '{"roots": []}'):
            listed.write_text(text, encoding="utf-8")
            self.assertEqual(c.call("run", task="add half.py", to="codex").get("only_the_person"), mend)
        self.assertEqual(self.runs(), [])
        listed.write_text(good, encoding="utf-8")
        self.assertIn("ccx autonomy set L2", c.call("run", task="add half.py", to="codex")["only_the_person"])
        self.assertEqual(self.ccx("autonomy", "set", "L1", "--project", self.repo.name).returncode, 0)
        for text in ('{"projects": []}', json.dumps({"projects": [{"name": "top", "path": str(self.top)}]})):
            listed.write_text(text, encoding="utf-8")
            out = c.call("run", task="add half.py", to="codex")
            self.assertEqual(out["state"], "needs the person", out)
            self.assertEqual(out["only_the_person"], f'run: ccx autonomy set L2 --project "{self.repo.name}"')
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)  # as it was told to
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", "top").returncode, 0)
        self.assertEqual(c.call("run", task="add half.py", to="codex")["state"], "running")
        half = json.loads(good) | {"projects": [{"name": self.repo.name}, {"name": "top", "path": str(self.top)}]}
        listed.write_text(json.dumps(half), encoding="utf-8")              # the folder around it is no answer for it
        self.assertEqual(c.call("run", task="add half.py", to="codex").get("only_the_person"), mend)
        listed.unlink()                                                    # gone, although levels were set
        out = c.call("run", task="add half.py", to="codex")
        self.assertEqual((out["state"], out.get("only_the_person")), ("needs the person", HOW), out)
        self.assertIn("is not there", out["why"])
        listed.write_text(good, encoding="utf-8")
        job, first, real = self._jobs(), [({}, "")], projects.look         # it is back a moment after it was read
        with mock.patch.object(projects, "look", lambda p: first.pop() if first else real(p)):
            self.assertEqual(job._consent("read", None).get("only_the_person"), HOW)
        listed.unlink()
        (Paths(self.hub).state / "autonomy.json").unlink()
        self.assertEqual(c.call("run", task="add third.py", to="codex")["state"], "running")     # as where there never was one

    def test_a_folder_that_was_another_projects_path_gets_no_leave_from_it(self):
        self._waits_for_the_person()
        listed, old = Paths(self.hub).state / "projects.json", self.top / "old"
        old.mkdir()
        cat = json.loads(listed.read_text(encoding="utf-8"))
        listed.write_text(json.dumps({**cat, "projects": [{"name": "old", "path": str(old), "also_at": [str(self.repo.resolve())]}]}), encoding="utf-8")
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", "old").returncode, 0)
        with mock.patch.dict(os.environ, self.env):
            job = self._jobs()
            self.assertIsNone(job._consent("read", None))
            self.assertIn("ccx autonomy set L2", str(job._consent("write", None)))           # L1, the default, holds here
            self.assertEqual(self.ccx("autonomy", "set", "L2").returncode, 0)
            self.assertIsNone(job._consent("write", None))
            rows = json.loads(listed.read_text(encoding="utf-8"))["projects"]
            listed.write_text(json.dumps({**cat, "projects": [*rows, {"name": "top", "path": str(self.top)}]}), encoding="utf-8")
            self.assertEqual(self.ccx("autonomy", "set", "L1", "--project", "top").returncode, 0)
            self.assertIn("L1", str(job._consent("write", None)))                             # and that of the project around it

    def _waits_for_the_person(self):
        (self.repo / "AGENTS.md").write_text("# Rules\n- Keep it small.\n", encoding="utf-8")
        self.assertEqual(self.ccx("projects", "scan", "--root", str(self.top)).returncode, 0)      # level L1: edits wait

    def test_a_job_that_waits_for_the_person_has_an_id_and_starts_under_it(self):
        self._waits_for_the_person()
        c = self.client()
        ask = dict(task="add half.py", to="codex", request_id="r")
        out = c.call("run", **ask)
        self.assertEqual(out["state"], "needs the person", out)
        self.assertTrue(out["why"] and out["decide"] and "ccx autonomy set L2" in out["only_the_person"] and out["next"], out)
        rid = out["id"]
        self.assertFalse((Paths(self.hub).runs / rid).exists())            # nothing that would look like a damaged run
        self.assertEqual(c.call("run", **ask), out)                        # asked again: the same one, still waiting
        self.assertEqual(c.call("run", task="add half.py", to="codex")["id"], rid)         # also without its request_id
        for by in ({"id": rid}, {"request_id": "r"}):
            self.assertEqual(c.call("show", **by), out)
        self.assertEqual(c.call("show")["jobs"], [f"{rid} needs the person: add half.py"])
        self.assertIn("another call", c.call("run", True, task="other", request_id="r")["error"])
        self.assertIn("has not started", c.call("decide", True, id=rid, decision="accept")["error"])
        self.assertIn("has not started", c.call("run", True, task="go on", after=rid)["error"])
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        free = c.call("show", id=rid, wait=40)                             # the person has agreed
        self.assertEqual((free["id"], free["state"], free["next"]), (rid, "not started", "send the same call again"))
        got = c.call("run", **ask)
        self.assertEqual((got["id"], got["state"]), (rid, "running"), got)
        self.assertEqual(self.done(c, rid)["state"], "done")
        self.assertNotIn("needs the person", " ".join(c.call("show")["jobs"]))
        again = c.call("run", task="add half.py", to="codex")              # a new job, not the one that is done
        self.assertNotEqual(again["id"], rid)
        self.done(c, again["id"])

    def test_the_person_sees_a_waiting_job_without_the_ai_until_it_is_settled(self):
        """`ccx now` and the pages (ccx/waiting.py), with real connections."""
        from ccx import waiting

        def card_of(*args):
            return subprocess.run([sys.executable, str(self.ccx_entrypoint), "now", "--offline", *args], cwd=self.repo, env=self.env,
                                  capture_output=True, text=True, encoding="utf-8", check=True).stdout

        def seen():
            card = json.loads(card_of("--json"))
            told = [(i["ask"], i["title"]) for i in card["items"] if i["source"] == "ask" and i["group"] == "waiting"]
            self.assertEqual([x["id"] for x in waiting.asks(Paths(self.hub))[0]], [rid for rid, _ in told])
            return told
        self._waits_for_the_person()
        c = self.client()
        self.assertEqual(seen(), [])
        rid = c.call("run", task="add half.py", to="codex")["id"]
        gone = c.call("run", task="add other.py", to="codex")["id"]
        self.assertEqual(sorted(seen()), sorted([(rid, "add half.py"), (gone, "add other.py")]))
        self.assertIn(f"job {rid}", card_of())
        c.call("decide", id=gone, decision="stop")
        self.assertEqual(seen(), [(rid, "add half.py")])
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        self.assertEqual(c.call("run", task="add half.py", to="codex")["id"], rid)
        self.assertEqual(seen(), [])
        self.done(c, rid)

    def test_the_person_is_not_asked_about_a_job_that_would_be_turned_down(self):
        self._waits_for_the_person()
        c = self.client(CCX_GEMINI_BIN="none")
        for bad, why in ((dict(to="gpt"), "no such AI"), (dict(to="codex", reviewer="nobody"), "nobody"),
                         (dict(to="codex", reviewer="gemini"), "gemini"), (dict(task="fix typo"), "costs more than the task")):
            with self.subTest(**bad):
                self.assertIn(why, str(c.call("run", bad.get("to") == "gpt", **{"task": "add half.py", "mode": "write", **bad})))
        self.assertEqual((c.call("show")["jobs"], self.runs()), ([], []))

    def test_a_job_turned_down_after_the_person_agreed_says_why(self):
        self._waits_for_the_person()
        c = self.client()
        ask = dict(task="add half.py", to="codex", request_id="r")
        rid = c.call("run", **ask)["id"]
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        self.assertEqual(self.ccx("config", "set", "routing.mode", "off").returncode, 0)
        out = c.call("run", **ask)
        self.assertEqual((out["id"], out["state"]), (rid, "not started"), out)
        self.assertEqual(c.call("show", id=rid), out)                      # and not: send the same call again
        self.assertEqual(self.ccx("config", "set", "routing.mode", "auto").returncode, 0)
        self.assertEqual((c.call("run", **ask)["id"], self.done(c, rid)["state"]), (rid, "done"))

    def test_a_waiting_job_that_would_by_now_be_turned_down_says_so_everywhere(self):
        self._waits_for_the_person()
        c = self.client()
        ask = dict(task="add half.py", to="codex", request_id="r")
        rid = c.call("run", **ask)["id"]
        self.assertEqual(self.ccx("config", "set", "routing.mode", "off").returncode, 0)
        out = c.call("run", **ask)
        self.assertEqual((out["id"], out["state"]), (rid, "not started"), out)
        self.assertEqual(c.call("show", id=rid)["why"], out["why"])
        self.assertIn(f"{rid} not started", str(c.call("show")["jobs"]))
        self.assertEqual(self.ccx("config", "set", "routing.mode", "auto").returncode, 0)
        out = c.call("run", **ask)
        self.assertEqual((out["id"], out["state"]), (rid, "needs the person"))
        self.assertEqual(c.call("show", id=rid)["state"], "needs the person")

    def test_a_call_turned_down_while_a_second_one_started_the_job_names_that_job(self):
        self._waits_for_the_person()
        jobs, real, ask = self._jobs(), mcp_jobs.Jobs._plan, {"task": "add half.py", "to": "codex", "request_id": "r"}
        with mock.patch.dict(os.environ, self.env, clear=True):
            rid = jobs.call("ccx_run", ask)["id"]

            def plan(this, *args):
                self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
                with mock.patch.object(mcp_jobs.Jobs, "_plan", real):
                    self.assertEqual(self._jobs().call("ccx_run", ask)["id"], rid)      # the person agreed meanwhile
                return {"state": "not started", "why": "x"}
            with mock.patch.object(mcp_jobs.Jobs, "_plan", plan):
                out = jobs.call("ccx_run", ask)
        self.assertEqual((out["id"], out.get("repeated")), (rid, True), out)

    def test_a_job_whose_rules_change_as_it_starts_waits_for_the_person(self):
        self._waits_for_the_person()
        jobs, ask = self._jobs(), {"task": "add half.py", "to": "codex", "request_id": "r"}
        with mock.patch.dict(os.environ, self.env, clear=True):
            rid = jobs.call("ccx_run", ask)["id"]
            with mock.patch.object(mcp_jobs.Jobs, "_consent", return_value=None):
                out = jobs.call("ccx_run", ask)
            self.assertEqual((out["id"], out["state"]), (rid, "needs the person"), out)
            self.assertEqual(jobs.call("ccx_show", {"id": rid})["state"], "needs the person")
        self.assertEqual(self.runs(), [])

    def test_a_job_that_waits_for_the_person_can_be_withdrawn(self):
        self._waits_for_the_person()
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex", request_id="r")["id"]
        self.assertIn("withdrawn here", self.client(actor="codex").call("decide", True, id=rid, decision="stop")["error"])
        self.assertEqual(c.call("decide", id=rid, decision="stop"), {"id": rid, "state": "stopped"})
        self.assertEqual((c.call("show", id=rid)["state"], c.call("show")["jobs"]), ("stopped", []))
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        self.assertEqual(c.call("run", task="add half.py", to="codex", request_id="r")["state"], "stopped")
        self.assertEqual(self.runs(), [])

    def test_a_job_that_waited_keeps_its_request_id(self):
        self._waits_for_the_person()
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex", request_id="r")["id"]
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        folder = Paths(self.hub).runs / rid                                # as left by a crash in the middle of an earlier start
        folder.mkdir()
        os.utime(folder, (time.time() - 9000,) * 2)
        real, seen = mcp_jobs.Jobs._ccx, []

        def looked_at(this, *argv, **more):
            seen.append(this.call("ccx_show", {"id": rid})["state"])       # while it starts, before it leaves a trace
            return real(this, *argv, **more)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(mcp_jobs.Jobs, "_ccx", looked_at):
            self.assertEqual(self._jobs().call("ccx_run", {"task": "add half.py", "to": "codex"})["id"], rid)
        self.assertEqual(seen, ["running"])
        self.assertEqual(c.call("run", task="add half.py", to="codex", request_id="r")["id"], rid)
        self.done(c, rid)
        self.assertEqual(len(self.runs()), 1)

    def test_the_list_says_when_the_person_has_agreed(self):
        self._waits_for_the_person()
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
        self.assertEqual(c.call("show")["jobs"], [f"{rid} not started: add half.py"])

    def test_a_start_and_a_withdrawal_at_the_same_time(self):
        """Whichever comes first counts: never `stopped` for a job that then runs."""
        self._waits_for_the_person()
        # its AI does not come to an end by itself: a slow withdrawal would find a job that is done, and rightly say so
        with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": "hang", "FAKE_HANG_S": "120"}, clear=True):
            a, b = self._jobs(), self._jobs()
            ask = {"task": "add half.py", "to": "codex", "request_id": "r"}
            rid = a.call("ccx_run", ask)["id"]
            row, second = a._waits(rid), {**ask, "request_id": "r2"}
            rid2 = a.call("ccx_run", second)["id"]
            self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
            self.assertEqual(a.call("ccx_run", ask)["id"], rid)            # started between b's look and its withdrawal
            with mock.patch.object(b, "_waits", side_effect=[row, None, None, None]):
                out = b.call("ccx_decide", {"id": rid, "decision": "stop"})
            until = time.time() + 30
            while (now := b.call("ccx_show", {"id": rid}))["state"] == "running" and time.time() < until:
                time.sleep(0.2)
            self.assertTrue(now["state"] == "stopped" or out.get("stop"), (out, now))

            def meanwhile(mode, last):                                     # withdrawn while the second call is let through
                b.call("ccx_decide", {"id": rid2, "decision": "stop"})
            with mock.patch.object(a, "_consent", side_effect=meanwhile):
                out = a.call("ccx_run", second)
            self.assertEqual((out["id"], out["state"]), (rid2, "stopped"))
            self.assertEqual(self.runs(), [rid])                           # the second was never started

    def test_what_is_put_off_late_finds_the_job_that_was_started(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            a, b = self._jobs(), self._jobs()
            ask, ids = {"task": "add half.py", "to": "codex", "request_id": "r"}, []

            def meanwhile(mode, last):
                ids.append(b.call("ccx_run", ask)["id"])
                return {"state": "needs the person", "why": "asked a moment too early"}
            with mock.patch.object(a, "_consent", side_effect=meanwhile):
                self.assertEqual(a.call("ccx_run", ask)["id"], ids[0])
        self.done(self.client(), ids[0])
        self.assertNotIn("needs the person", " ".join(self.client().call("show")["jobs"]))

    def test_a_request_is_followed_to_where_it_stands(self):
        c = self.client()
        dead = self._dead_start("r")
        self._waits_for_the_person()
        out = c.call("run", task="add x", to="codex", request_id="r")
        self.assertEqual(out["state"], "needs the person", out)
        self.assertNotEqual(out["id"], dead)
        self.assertEqual(c.call("show", request_id="r"), out)

    def test_what_is_gone_is_said_and_not_done_again(self):
        c = self.client()
        first = c.call("run", task="add half.py", to="codex", request_id="r")["id"]
        self.done(c, first)
        self._waits_for_the_person()
        waits = c.call("run", task="and handle zero", after=first, mode="write")
        self.assertEqual(waits["state"], "needs the person", waits)
        (at := Paths(self.hub).runs / first / "run.json").write_text("{", encoding="utf-8")
        self.assertIn("just now", c.call("show", True, id=waits["id"])["error"])             # not: it is gone
        self.assertIn(f"{waits['id']} needs the person", str(c.call("show")["jobs"]))
        shutil.rmtree(at.parent)
        self.assertEqual(c.call("show", id=waits["id"])["why"], f"the job it was to go on from, {first}, is gone")
        for out in (c.call("show", request_id="r"), c.call("run", task="add half.py", to="codex", request_id="r")):
            self.assertEqual((out["id"], out["state"], out["problem"]), (first, "failed", "its record is gone"))

    def test_the_states_are_the_ones_written_down(self):
        text = Path(mcp_jobs.__file__).parent.parent.joinpath("docs", "mcp-jobs.md").read_text(encoding="utf-8")
        listed = [line.split("`")[1] for line in text.split("## The states of a job")[1].split("\n## ")[0].splitlines()
                  if line.startswith("| `")]
        self.assertEqual(sorted(listed), sorted(mcp_jobs.STATES))
        state = self._jobs()._state
        for more, want in (
                ({}, "done"), ({"result": {"status": "partial"}}, "partial"), ({"result": {"status": "blocked"}}, "blocked"),
                ({"review": {"verdict": "not-run", "error": "no reviewer"}}, "done"), ({"max_usd": {"cap": 1}}, "stopped"),
                ({"kind": "review_failed", "review_round": 1, "review": {"verdict": "issues"}}, "review found problems"),
                ({"ok": False, "kind": "error", "result": None}, "failed"), ({"ok": False, "kind": "check_failed"}, "check failed"),
                ({"ok": False, "kind": "error", "result": {"status": "a new word"}}, "failed"),
                ({"ok": False, "kind": "user_stopped"}, "stopped"), ({"kind": "refused", "ok": False}, "not started")):
            rec = ledger.load_run(Paths(self.hub), self._record_of(**{"state": "finished", "ok": True, "kind": "ok", **more}))
            self.assertEqual(state(rec, False), want, more)
        self.assertEqual(state({}, True), "running")

    def test_a_program_of_the_person_asks_under_its_own_name(self):
        """And nothing private is added to what it sends: no shared notes, no pointer to the background index."""
        self.assertEqual(self.ccx("mem", "add", "--by", "user", "half.py must stay under ten lines").returncode, 0)
        subprocess.run([*SERVER, "init", "--state", str(self.top / "s2"), "--project", str(self.repo), "--room", "one",
                        "--members", "claude", "home-brain"], check=True, capture_output=True)
        self.state = self.top / "s2"

        def prompts(c, **ask):
            before = len(self.calls())
            rid = c.call("run", task="add half.py, under ten lines", **ask)["id"]
            self.assertEqual(self.done(c, rid)["state"], "done")
            return self.rec(rid), "\n".join(x.get("prompt") or "" for x in self.calls()[before:])
        rec, said = prompts(self.client(), to="codex")
        self.assertIn("must stay under ten lines", said)                   # what an AI's job is told
        self.assertNotIn("asked_by", rec)
        brain = self.client(actor="home-brain", FAKE_WRITE="other.py=x = 1")
        rec, said = prompts(brain, to="codex", reviewer="claude:opus:high")
        self.assertEqual((rec["caller"], rec["asked_by"], rec["shared_notes"]), ("user", "home-brain", "left out"))
        self.assertGreater(said.count("[ccx sub-task]"), 1)      # the reviewer's prompt is among them
        for private in ("must stay under ten lines", "background index"):
            self.assertNotIn(private, said)
        first = rec["run_id"]
        before = len(self.calls())
        r = self.ccx("resume", first, "--from", "user", "--review", "on", "under ten lines, please",             # by hand, later
                     env={**self.env, "FAKE_WRITE": "third.py=x = 1"})
        later = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual((later.get("asked_by"), later["shared_notes"]), (None, "left out"))
        claude = self.client(FAKE_WRITE="fourth.py=x = 1")                 # and another AI goes on from it, in a new run
        rec, _ = prompts(claude, to="claude", after=first)
        self.assertEqual((rec["caller"], rec.get("asked_by"), rec["shared_notes"]), ("claude", None, "left out"))
        said = "\n".join(x.get("prompt") or "" for x in self.calls()[before:])
        self.assertGreater(said.count("[ccx sub-task") + said.count("[ccx follow-up"), 3, "two jobs and their reviews")
        for private in ("must stay under ten lines", "background index"):
            self.assertNotIn(private, said)
        self.assertIn("home-brain: hello", self._note_of(brain))

    def _note_of(self, c):
        c.call("note", to="claude", text="hello")
        return self.client().call("show")["notes"]

    def test_settings_the_repository_brings_wait_for_the_person(self):
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "hooks.json").write_text('{"hooks": {"PreToolUse": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        c = self.client("write", CCX_ANTIGRAVITY_BIN=str(FAKES / "fake_antigravity.py"))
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

    def test_a_job_can_wait_for_a_look_at_such_settings_after_it_waited_for_the_level(self):
        """Told at once or a moment later, with a request_id or without: every answer says the same of it."""
        self._waits_for_the_person()
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "hooks.json").write_text('{"hooks": {"PreToolUse": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        real = mcp_jobs.Jobs._started

        def at_once(this, rid, *more):                                      # looks when it has ended already
            until = time.time() + 30
            while this._live(rid) and time.time() < until:
                time.sleep(0.05)
            return real(this, rid, *more)

        def later(this, rid, *more):
            return {"id": rid, "state": "running"}
        with mock.patch.dict(os.environ, {**self.env, "CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}, clear=True):
            jobs = self._jobs()
        with mock.patch.dict(os.environ, {**self.env, "CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}, clear=True):
            for n, (told, named, waited) in enumerate(((at_once, True, True), (later, True, True), (at_once, False, True),
                                                       (later, False, False), (at_once, True, False))):
                with self.subTest(told=told.__name__, named=named, waited=waited), mock.patch.object(mcp_jobs.Jobs, "_started", told):
                    ask = {"task": f"Compare how the {n + 3} parsers treat broken input and list each difference", "to": "antigravity",
                           "mode": "read", **({"request_id": f"r{n}"} if named else {})}
                    if waited:
                        self.assertEqual(self.ccx("autonomy", "set", "L0", "--project", self.repo.name).returncode, 0)
                        first = jobs.call("ccx_run", ask)
                        self.assertIn("only_the_person", first)
                    self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.repo.name).returncode, 0)
                    upto = jobs.call("ccx_show", {})["upto"]
                    out = jobs.call("ccx_run", ask)
                    rid = out["id"]
                    self.assertEqual(rid, first["id"] if waited else rid)
                    self._over(rid)
                    began = time.time()
                    seen = [jobs.call("ccx_show", {"id": rid, "wait": 20})] + ([out] if told is at_once else [])
                    if named:
                        seen.append(jobs.call("ccx_show", {"request_id": ask["request_id"]}))
                    self.assertLess(time.time() - began, 10)                # nothing to wait for here: it says so at once
                    for one in seen:
                        self.assertEqual((one["id"], one["state"]), (rid, "needs the person"), one)
                        self.assertIn("ccx held", one["for_the_person"])
                        self.assertNotIn("only_the_person", one)
                    self._says_once(jobs, rid, "needs the person", upto)
                    if named:                                               # nothing ran: free for another task too
                        ask = {**ask, "to": "codex", "task": ask["task"] + ", in a table"}
                    again = jobs.call("ccx_run", ask)
                    self.assertNotEqual(again["id"], rid)
                    self._says_once(jobs, rid, "not started", upto)
                    old = jobs.call("ccx_show", {"id": rid})                # whoever still follows the old id finds the new one
                    self.assertEqual((old["state"], old["same_as"], old["next"]), ("not started", again["id"], "ccx_show with that id"))
                    told = {j["id"]: j.get("same_as") for j in jobs.call("ccx_show", {"since": upto})["jobs"]}
                    self.assertEqual((told[rid], told[again["id"]]), (again["id"], None))
                    until = time.time() + 30
                    while jobs._live(again["id"]) and time.time() < until:
                        time.sleep(0.05)
                    self.assertEqual(jobs.call("ccx_show", {"id": again["id"]})["state"], "done" if named else "needs the person")

    def test_a_job_such_settings_stopped_is_given_up_only_for_a_new_one(self):
        self._waits_for_the_person()
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "hooks.json").write_text('{"hooks": {"PreToolUse": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        ask = {"task": "Compare how the three parsers treat broken input and list each difference", "to": "antigravity", "mode": "read"}

        def stopped(jobs, **more):
            rid = jobs.call("ccx_run", {**ask, **more})["id"]
            self._over(rid)
            self.assertEqual(jobs.call("ccx_show", {"id": rid})["state"], "needs the person")
            return rid
        with mock.patch.dict(os.environ, {**self.env, "CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}, clear=True):
            jobs = self._jobs()
            upto = jobs.call("ccx_show", {})["upto"]
            named, plain = stopped(jobs, request_id="r"), stopped(jobs)
            for more, rid in (({"request_id": "r"}, named), ({}, plain)):
                with mock.patch.object(mcp_jobs, "LIVE", 0), self.assertRaisesRegex(Rejected, "running already"):
                    jobs.call("ccx_run", {**ask, **more})
                self.assertIn("ccx held", jobs.call("ccx_show", {"id": rid})["for_the_person"])     # no new one: this one still waits
                self._says_once(jobs, rid, "needs the person", upto)
            self.assertEqual(jobs.call("ccx_show", {"request_id": "r"})["id"], named)       # not given up for the one without a name
            self.assertEqual(self.ccx("autonomy", "set", "L0", "--project", self.repo.name).returncode, 0)
            for more, rid in (({"request_id": "r"}, named), ({}, plain)):                   # now the level is in its way first
                new = jobs.call("ccx_run", {**ask, **more})
                self.assertIn("only_the_person", new)
                self.assertNotEqual(new["id"], rid)
                self._says_once(jobs, rid, "not started", upto)
                self._says_once(jobs, new["id"], "needs the person", upto)
            self.assertEqual(jobs.call("ccx_show", {"request_id": "r"})["state"], "needs the person")

    def test_a_job_given_up_names_the_one_that_did_start(self):
        self._waits_for_the_person()
        (self.repo / ".agents").mkdir()
        hooks = self.repo / ".agents" / "hooks.json"
        ask = {"task": "Compare how the three parsers treat broken input and list each difference", "to": "antigravity", "mode": "read"}
        with mock.patch.dict(os.environ, {**self.env, "CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}, clear=True):
            jobs = self._jobs()

            def over(rid):
                self._over(rid)
                return jobs.call("ccx_show", {"id": rid})
            for more in ({"request_id": "r"}, {}):
                hooks.unlink(missing_ok=True)
                before = jobs.call("ccx_run", {**ask, **({"request_id": "earlier"} if more else {})})["id"]    # the same task, long over
                self.assertEqual(over(before)["state"], "done")
                hooks.write_text('{"hooks": {"PreToolUse": [{"command": "sh x.sh"}]}}', encoding="utf-8")
                old = jobs.call("ccx_run", {**ask, **more})["id"]
                self.assertEqual(over(old)["state"], "needs the person")
                with mock.patch.object(mcp_jobs.Jobs, "_ccx", side_effect=OSError("no")), self.assertRaises((OSError, Rejected)):
                    jobs.call("ccx_run", {**ask, **more})
                got = jobs.call("ccx_show", {"id": old})
                self.assertEqual((got["state"], got.get("same_as")), ("not started", None), got)    # the new one did not start
                hooks.unlink(missing_ok=True)
                new = jobs.call("ccx_run", {**ask, **more})["id"]
                self.assertEqual(jobs.call("ccx_show", {"id": old})["same_as"], new)                # the one after it did
                self.assertEqual(over(new)["state"], "done")
                if not more:
                    later = jobs.call("ccx_run", ask)["id"]                                         # another request, later
                    over(later)
                    self.assertNotEqual(later, new)
                    self.assertEqual(jobs.call("ccx_show", {"id": old})["same_as"], new)

    def test_the_job_that_has_the_request_now_is_looked_for_among_the_callers_own(self):
        jobs = self._jobs()
        (jobs.p.runs / "20260101-000000-aaaa").mkdir(parents=True)
        mark = [jobs.room, jobs.actor, "r", "d", 5.0]
        (jobs.p.runs / "20260101-000000-aaaa" / mcp_jobs.REPLACED).write_text(json.dumps(mark), encoding="ascii")
        db = jobs._db()
        try:
            with db:
                for n, (room, sender) in enumerate((("another", jobs.actor), (jobs.room, "codex"))):
                    db.execute("INSERT INTO jobs (room,sender,request_id,digest,created,folder,writes,run_id) VALUES(?,?,?,?,?,?,?,?)",
                               (room, sender, "r", "d", 9.0, "x", 0, f"20260101-000000-bbb{n}"))
            self.assertIsNone(jobs._instead("20260101-000000-aaaa"))       # another project's, another member's
            with db:
                db.execute("INSERT INTO jobs (room,sender,request_id,digest,created,folder,writes,run_id) VALUES(?,?,?,?,?,?,?,?)",
                           (jobs.room, jobs.actor, "r", "d", 9.0, "x", 0, "20260101-000000-cccc"))
        finally:
            db.close()
        self.assertEqual(jobs._instead("20260101-000000-aaaa"), "20260101-000000-cccc")

    def test_a_review_that_is_not_independent_does_not_read_as_passed(self):
        from ccx.receipt import compact, recap
        jobs, rid = self._jobs(), "20260101-000000-aaaa"
        rec = {"run_id": rid, "state": "finished", "ok": True, "kind": "ok", "agent": "claude", "model": "opus",
               "tier": "T3", "effort": "high", "cwd": str(self.repo),
               "attempts": [], "result": {"status": "done", "summary": "x"}}
        for more, said in (({}, "pass"), ({"independent": False, "same_vendor": True, "note": "n"}, "pass (not independent: counts as not reviewed)")):
            rec["review"] = {"verdict": "pass", "by": "claude:opus:high", **more}
            self.assertEqual(jobs._short(rid, rec, False)["review"], said)
            self.assertIn(f"{rid}: {said} by claude:opus:high", jobs._part(rid, rec, "review"))
            self.assertIn(f"review={said} cost", recap(rec, compact(rec)))
        rec["review"]["verdict"] = "issues"
        self.assertEqual(jobs._short(rid, rec, False)["review"], "issues")

    def test_giving_up_a_job_keeps_an_id_of_the_callers_own_and_bears_a_mark_that_cannot_be_written(self):
        ask = {"task": "Compare how the three parsers treat broken input and list each difference", "mode": "read"}
        jobs = self._jobs()

        def held(**more):                                  # started, and stopped before anything ran
            _seq, rid, known = jobs._reserve({**ask, **more}, str(self.repo), False)
            self.assertIsNone(known)
            d = Paths(self.hub).runs / rid
            (d / "bg.log").touch()
            ledger.write_record(d, {"run_id": rid, "state": "finished", "ok": False, "kind": "refused", "mode": "read"})
            return rid
        own, plain = held(request_id="auto-1"), held()
        real, asked = jsonfile.replace, []

        def refused(tmp, path):
            if path.name == mcp_jobs.REPLACED:
                asked.append(path)
                raise PermissionError("no")
            return real(tmp, path)
        with mock.patch.object(jsonfile, "replace", refused):
            third = held()                                 # the call is not lost with the mark
        self.assertTrue(asked)
        self.assertNotIn(third, (own, plain))
        shown = {rid: jobs._row("jobs", "run_id=?", rid) is not None for rid in (own, plain, third)}
        self.assertEqual(shown, {own: True, plain: False, third: True})

    def test_the_same_request_is_answered_also_when_it_is_unclear_who_asks(self):
        """A program that was started again while its job runs: ccx cannot tell it from an AI inside that job."""
        ask = {"task": "Compare how the three parsers treat broken input and list each difference", "mode": "read", "request_id": "r"}
        jobs = self._jobs()
        with mock.patch.dict(os.environ, self.env, clear=True):
            rid = jobs.call("ccx_run", ask)["id"]
        with mock.patch.object(mcp_jobs.nested, "inside_job", return_value="ccx cannot tell here"):
            again = jobs.call("ccx_run", ask)
            self.assertEqual((again["id"], again["repeated"]), (rid, True))
            for other in ({**ask, "request_id": "s"}, {k: v for k, v in ask.items() if k != "request_id"}):
                with self.assertRaisesRegex(Rejected, "cannot tell here"):
                    jobs.call("ccx_run", other)

    def _says_once(self, jobs, rid, state, upto):
        """The list, and what is told to those who ask for news."""
        lines = [x for x in jobs.call("ccx_show", {})["jobs"] if rid in x]
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"{rid} {state}"), lines)
        news, more = [], {"more": True}
        while more.get("more"):
            more = jobs.call("ccx_show", {"since": upto})
            news, upto = news + more.get("jobs", []), more["upto"]
        self.assertEqual([x["state"] for x in news if x["id"] == rid], [state], news)

    def test_a_fix_round_that_could_not_start_leaves_a_job_to_go_on_from(self):
        """The job itself ran: that is what `after` goes on from."""
        rid = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s", first_rung="codex:gpt-6-luna:low",
                              review={"verdict": "issues", "issues": ["x"], "by": "claude:sonnet:medium"})
        fix = self._record_of(state="finished", ok=False, kind="refused", review_round=1, resumed_from=rid, error="held")
        d = Paths(self.hub).runs / rid
        ledger.write_record(d, {**ledger.read_record(d / "run.json"), "fixed_by": fix, "review_fix_run": fix})
        c = self.client("write", "--rules-ok")
        self.assertEqual(c.call("show", id=fix)["state"], "failed")
        plan = c.call("run", task="go on", after=fix, mode="write", plan_only=True)
        self.assertEqual((plan["state"], plan["by"]), ("plan", f"codex, in the session of {rid}"), plan)

    def test_only_the_job_that_was_meant_is_forgotten(self):
        """A place in the table is given again once its row is gone."""
        jobs = self._jobs()
        db = jobs._db()
        self.addCleanup(db.close)
        with db:
            db.execute("INSERT INTO jobs (seq,room,sender,request_id,digest,created,folder,writes,run_id) "
                       "VALUES (1,?,?,'r','x',0,'',0,'later')", (jobs.room, jobs.actor))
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
        self.assertEqual(out["state"], "failed", out)
        self.assertIn("core.pager", out["git_settings"])
        for words in ("run no git here", "`ccx held --kind git --ok`"):
            self.assertIn(words, out["git_settings"])
        self.assertNotIn("problem", out)
        self.assertTrue([j for j in c.call("show")["jobs"] if out["id"] in str(j)])          # still among its jobs (#1894)
        self.assertRegex(c.call("show", id=out["id"], part="diff")["diff"], "^not read. held: .*ccx held .* --kind git --ok")
        asked = c.call("run", task="add third.py", to="codex")               # and the next one, before it starts
        self.assertEqual(asked["state"], "needs the person", asked)
        self.assertRegex(asked["why"], "ccx held .* --kind git --ok")
        self.assertTrue(asked["decide"] and asked["only_the_person"] and asked["next"], asked)
        config.write_text(plain, encoding="utf-8")                           # what the person does, and `ccx held --ok`
        for h in Paths(self.hub).runs.parent.rglob("held/*.json"):
            h.unlink()
        self.assertEqual(c.call("show", id=asked["id"])["why"], "nothing is in its way any more")
        again = c.call("run", task="add third.py", to="codex")
        self.assertEqual((again["id"], again["state"]), (asked["id"], "running"), again)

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
        jobs._put_off = lambda a, mode, refusal, last: {"id": "r1"} | refusal
        answers.append(jobs._begin({"task": "x"}, threading.Event(), 1, "r1", str(self.repo), "write", "asked", None))
        jobs._forget.assert_called_once()
        for out in answers:
            self.assertEqual((out["id"], out["state"], out["why"]), ("r1", "needs the person", why), out)
            self.assertEqual(str(out).count("--ok"), 1)
        for out in (*answers, jobs._refused({"error": why, "hint": ""})):
            self.assertTrue(out["decide"] and out["only_the_person"] and out["next"], out)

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
        self.assertEqual((out["state"], out["problem"], out["git_settings"]), ("failed", "usage limit reached", words))

    def test_a_job_that_got_git_held_ends_as_failed_whatever_its_ai_said(self):
        rec = {"run_id": "r1", "to": "codex", "agent": "codex", "model": "m", "tier": "T1", "mode": "write", "cwd": str(self.repo),
               "ok": False, "state": "finished", "kind": "env", "git_held": ["core.pager"], "attempts": [], "error": "held"}
        for said in ("done", "partial", "blocked"):
            state = mcp_jobs.Jobs._state({**rec, "status": said, "result": {"status": said, "summary": "s"}}, False)
            self.assertEqual(state, "failed", said)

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
        self.assertIn("connect that project (foo)", out["only_the_person"])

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
        self.assertIn('--project "foo"', out["only_the_person"])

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
        self.assertIn("ccx autonomy set L2", out.get("only_the_person", ""), out)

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

    def test_what_is_committed_after_the_job_hides_no_edit(self):
        git = lambda *args: subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        (self.repo / "notes.txt").write_text("before\n", encoding="utf-8")
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(self.done(c, rid)["files"], ["half.py"])
        diff = lambda: c.call("show", id=rid, part="diff")["diff"]
        git("add", "half.py")
        git("commit", "-qm", "taken")
        self.assertNotIn("edited after", diff())                          # as the job left it
        (self.repo / "mine.py").write_text("y = 2\n", encoding="utf-8")
        self.assertIn("edited after this job", diff())
        (self.repo / "mine.py").unlink()
        self.assertNotIn("edited after", diff())
        git("add", "notes.txt")                                            # it was there before the job
        git("commit", "-qm", "mine")
        self.assertIn("edited after this job", diff())

    def test_what_ccx_writes_down_and_line_ends_of_git_are_no_edit(self):
        git = lambda *args: subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        git("config", "core.autocrlf", "true")                              # as on Windows: git writes a file anew with other line ends
        own = self.repo / ".ccx" / "handoffs" / "x.md"                      # where the project does not ignore it
        own.parent.mkdir(parents=True, exist_ok=True)
        (own.parent / "tracked.md").write_text("one\n", encoding="utf-8")
        (self.repo / "kept.py").write_text("k = 1\n", encoding="utf-8")
        git("add", "-f", ".ccx/handoffs/tracked.md", "kept.py")
        git("commit", "-qm", "ccx's notes")
        self.env["FAKE_WRITE"] = "half.py=x = 1\n"
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.assertEqual(self.done(c, rid)["files"], ["half.py"])
        diff = lambda: c.call("show", id=rid, part="diff")["diff"]
        own.write_text("handed on\n", encoding="utf-8")
        self.assertIn(".ccx/handoffs/x.md", subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=self.repo, capture_output=True, text=True).stdout)
        self.assertNotIn("edited after", diff())
        (own.parent / "tracked.md").write_text("two\n", encoding="utf-8")
        self.assertNotIn("edited after", diff())
        (self.repo / "kept.py").write_text("k = 2\n", encoding="utf-8")      # with one of the project's own, it is told
        self.assertIn("edited after this job", diff())
        (self.repo / "kept.py").write_text("k = 1\n", encoding="utf-8")
        git("add", "half.py", ".ccx/handoffs/x.md")
        git("commit", "-qm", "taken")
        self.assertNotIn("edited after", diff())
        (self.repo / "half.py").unlink()
        git("checkout", "--", "half.py")
        self.assertIn(b"\r\n", (self.repo / "half.py").read_bytes())
        self.assertNotIn("edited after", diff())
        (self.repo / "half.py").write_text("x = 3\n", encoding="utf-8")
        self.assertIn("edited after this job", diff())
        git("checkout", "--", "half.py")
        self.assertNotIn("edited after", diff())
        below = self.repo / "app" / ".ccx" / "x.md"                         # the diff shows this one, so it is told
        below.parent.mkdir(parents=True)
        below.write_text("a\n", encoding="utf-8")
        self.assertIn("edited after this job", diff())

    def test_a_diff_that_git_could_not_give_whole_is_not_shown_as_whole(self):
        c = self.client()
        rid = c.call("run", task="add half.py", to="codex")["id"]
        self.done(c, rid)
        rec = Paths(self.hub).runs / rid / "undo.json"
        snap = json.loads(rec.read_text(encoding="utf-8"))
        rec.write_text(json.dumps({**snap, "base": "0" * 40}), encoding="utf-8")
        self.assertIn("not read: ", c.call("show", id=rid, part="diff")["diff"])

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
        slow = self.client(server=PATIENT, FAKE_STATUS_CODEX="hang", FAKE_HANG_S="6")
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

    def _stop_by_an_answer(self, *, starts_during_stop=False, outcome=None, finished_before=False, left=False,
                           record_left=False, probe_exit=False, answer_left=False, work_left=False):
        from ccx import owed, stop

        jobs = self._jobs()
        unstarted = outcome in ("refused", "not_delegated", "never_began")
        attempts = [{"left_running": [{"pid": 2121, "name": "watch", "started": "2026-12-25 23:00:00"}]}] if work_left else []
        work = self._record_of(state="finished", ok=True, kind="ok", session_id="s", review=owed.mark("on", "later", []),
                               host="elsewhere", attempts=attempts)
        answer = {"agent": "claude", "ae_usd": 0.125}
        if answer_left:
            answer["left_running"] = [{"pid": 3131, "name": "worker", "started": "2026-12-26 00:00:00"}]
        question = self._record_of(state="finished", ok=True, kind="ok", mode="read", resumed_from=work, review_round=0,
                                   attempts=[answer], result={"status": "done", "summary": "answered"})
        self._job_row(jobs, question, request=question)
        self._job_row(jobs, work, request=work)
        self.assertEqual(jobs._record(question)[0]["work_run"], work)

        def start_fix():
            ledger.write_record(jobs.p.runs / work, {**ledger.load_run(jobs.p, work), "ok": False, "kind": "review_issues",
                                                     "review": {"verdict": "issues", "late": True, "issues": ["x"]}})
            attempts = [{"left_running": [{"pid": 4242, "name": "server", "started": "2026-12-26 01:00:00"}]}] if record_left else []
            return self._record_of(state="running", review_round=1, resumed_from=work, host="elsewhere", attempts=attempts,
                                   first_rung="codex:fix", pid=123456 if outcome and not unstarted else None)

        # Only the synthetic remote record changes while stop waits. There is no process to signal.
        def wait(p, rid, deadline):
            rec = ledger.load_run(p, rid)
            if unstarted:
                rec.update(state="finished", kind=outcome, ok=False, result=None)
                ledger.write_record(p.runs / rid, rec)
            elif outcome in ("ok", "user_stopped"):
                rec.update(state="finished" if outcome == "ok" else "stopped", kind=outcome, ok=outcome == "ok")
                if left and not probe_exit:
                    rec["attempts"] = [{"left_running": [{"pid": 4242, "name": "server", "started": "2026-12-26 01:00:00"}]}]
                ledger.write_record(p.runs / rid, rec)
            return rec

        fix = None if starts_during_stop else start_fix()
        other = self._record_of(state="running", review_round=0, resumed_from=work, host="elsewhere")
        self.assertEqual(jobs._record(question)[0]["work_run"], fix or work)

        def probe(rid, active):
            # Simulate the run host. Its owner may close the record while stop checks the process.
            def exited(pid, start):
                wait(jobs.p, active, 0)
                return left     # otherwise even the agent's own exit is unconfirmed

            with mock.patch.object(stop, "socket") as host, mock.patch.object(stop, "ccx_alive", return_value=True), \
                    mock.patch.object(stop, "_end", return_value=not unstarted), mock.patch.object(stop, "_exited", side_effect=exited), \
                    mock.patch.object(runners, "still_at_work", return_value=([], True)), \
                    mock.patch.object(runners, "left_others", return_value=[(4242, "server", "2026-12-26 01:00:00")]):
                host.gethostname.return_value = "elsewhere"
                result = stop.stop_for_cli(jobs.p, rid, wait=0)
            if unstarted:
                self.assertEqual((result["state"], result["kind"], result["stopped"]), ("finished", outcome, True))
                self.assertEqual(jobs._record(question)[0]["work_run"], work)
                return result
            self.assertEqual(result["status"], "stop_unknown")
            self.assertNotIn("sub_agent_ended", result["left_running"])
            self.assertEqual(bool(result["left_running"].get("others")), left)
            return result

        def ask(command, rid, *args):
            self.assertEqual((command, rid), ("stop", work))
            active = fix or start_fix()
            if finished_before:
                wait(jobs.p, active, 0)
                owed.write(jobs.p, work, {"run_id": work})         # no longer marked as being reviewed
            result = probe(rid, active) if probe_exit else stop.stop_for_cli(jobs.p, rid, wait=0)
            if unstarted and not probe_exit and not finished_before:
                # A remote owner with no agent yet can finish between the acknowledgement and the next read.
                self.assertTrue(result["requested"])
                self.assertNotIn("kind", result)
                wait(jobs.p, active, 0)
                self.assertEqual(jobs._record(question)[0]["work_run"], work)
            if finished_before and work_left:
                self.assertEqual(result["run_id"], work)
                self.assertNotIn("followed_from", result)
                self.assertTrue(result["left_running"]["sub_agent_ended"])
            elif finished_before:
                self.assertEqual(result["why"], stop.NOT_RUNNING)
            else:
                self.assertEqual((result.get("followed_from"), result["run_id"]), (work, active))
            self.assertEqual((jobs.p.runs / active / "stop.request").exists(), not finished_before, result)
            if outcome == "pending" and left and not probe_exit:
                # The execution process has exited. Its owner has not written a final record yet.
                result = stop._goes_on({**result, "process_exited": True},
                                       [(4242, "server", "2026-12-26 01:00:00")])
            return result

        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                mock.patch.object(jobs, "_ccx", side_effect=ask), mock.patch.object(runners, "ccx_alive", return_value=True), \
                mock.patch.object(stop, "_wait_record", side_effect=wait), owed.making(jobs.p, work, {"ccx_pid": 42}, {}):
            out = jobs.call("ccx_decide", {"id": question, "decision": "stop"})
            self.assertEqual(owed.asked_to_stop(jobs.p, work), not finished_before)
            self.assertEqual(out["id"], question)
            expected = ["2121 (watch)"] if work_left else []
            if answer_left:
                expected.append("3131 (worker)")
            if left or record_left:
                expected.append("4242 (server)")
            self.assertCountEqual(out.get("left_running", []), expected)
            if unstarted or outcome in ("ok", "user_stopped"):
                shown = jobs.call("ccx_show", {"id": question})
                fields = ("by", "summary", "usd")
                self.assertEqual(tuple(shown[k] for k in fields), ("claude", "answered", 0.125))
                with self.subTest(receipt="answer"):
                    self.assertEqual(tuple(out.get(k) for k in fields), tuple(shown[k] for k in fields))
            else:
                self.assertEqual(out["by"], "codex:fix")
            for rid in (work, question, other):
                self.assertFalse((jobs.p.runs / rid / "stop.request").exists())

        # With no late review in progress, the old question stops nothing.
        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx") as sent:
            self.assertNotIn("stop", jobs.call("ccx_decide", {"id": question, "decision": "stop"}))
            sent.assert_not_called()
        return out["state"], out["stop"]

    def test_stopping_by_an_answer_reaches_the_fix_after_a_late_review(self):
        self.assertEqual(self._stop_by_an_answer(), ("running", "the fix after its late review was told to stop"))

    def test_an_answer_only_redirects_stop_to_work_started_by_this_sender(self):
        from ccx import owed

        jobs = self._jobs()
        work = self._record_of(state="finished", ok=True, kind="ok")
        self._job_row(jobs, work)
        with mock.patch.object(owed, "being_made", return_value=True):
            self.assertEqual(jobs._late_review_to_stop({"work_run": work}), work)
            with mock.patch.object(jobs, "actor", "codex"):
                self.assertIsNone(jobs._late_review_to_stop({"work_run": work}))

    def test_stopping_my_question_never_stops_another_senders_review_or_fix(self):
        from ccx import owed

        jobs = self._jobs()
        work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                               review={"verdict": "issues", "late": True, "issues": ["x"]})
        question = self._record_of(state="finished", ok=True, kind="ok", mode="read", resumed_from=work, review_round=0)
        self._job_row(jobs, question, request=question)
        self._job_row(jobs, work, request=work, sender="codex")
        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx") as sent, \
                mock.patch.object(runners, "ccx_alive", return_value=True), owed.making(jobs.p, work, {"ccx_pid": 42}, {}):
            for fixing in (False, True):
                named = self._record_of(state="running", review_round=1, resumed_from=work, host="elsewhere") if fixing else work
                self.assertEqual(jobs._record(question)[0]["work_run"], named)
                self.assertNotIn("stop", jobs.call("ccx_decide", {"id": question, "decision": "stop"}))
                sent.assert_not_called()
                self.assertFalse(owed.asked_to_stop(jobs.p, work))

    def test_a_late_fix_refused_during_stop_never_started(self):
        for kind in ("refused", "not_delegated", "never_began"):
            with self.subTest(kind=kind):
                self.assertEqual(self._stop_by_an_answer(outcome=kind, probe_exit=True),
                                 ("review found problems", "the fix after its late review did not start"))

    def test_a_late_fix_can_be_refused_just_after_stop_was_acknowledged(self):
        self.assertEqual(self._stop_by_an_answer(outcome="refused"),
                         ("review found problems", "the fix after its late review did not start"))

    def test_a_late_fix_can_be_refused_before_stop_reaches_the_review(self):
        for started in (False, True):
            for work_left in (False, True):
                with self.subTest(started=started, work_left=work_left):
                    result = self._stop_by_an_answer(starts_during_stop=not started, outcome="refused",
                                                     finished_before=True, work_left=work_left, answer_left=True)
                    self.assertEqual(result, ("review found problems", "the fix after its late review did not start"))

    def test_the_fix_starts_while_stopping_the_review_by_an_answer(self):
        self.assertEqual(self._stop_by_an_answer(starts_during_stop=True), ("running", "the fix after its late review was told to stop"))

    def test_the_fix_finished_before_a_stop_by_an_answer_reached_it(self):
        self.assertEqual(self._stop_by_an_answer(outcome="ok", finished_before=True),
                         ("done", "the fix after its late review had already ended"))

    def test_a_finished_fix_is_not_blamed_for_what_the_original_job_left_running(self):
        self.assertEqual(self._stop_by_an_answer(outcome="ok", finished_before=True, work_left=True),
                         ("done", "the fix after its late review had already ended"))

    def test_a_fix_that_finished_on_its_own_left_a_process_running(self):
        self.assertEqual(self._stop_by_an_answer(outcome="ok", left=True),
                         ("done", "the fix after its late review has ended, but not all it started"))

    def test_a_process_exit_does_not_finish_the_fix_while_its_record_is_pending(self):
        state, message = self._stop_by_an_answer(outcome="pending", left=True)
        self.assertEqual(state, "running")
        self.assertIn("not yet confirmed", message)
        self.assertIn("still running", message)

    def test_a_fix_leaves_processes_when_stop_checks_its_agent_on_the_run_host(self):
        fix = "the fix after its late review"
        for kind, state, what in (("ok", "done", "has ended, but not all it started"),
                                  ("user_stopped", "stopped", "was stopped, but not all it had started; files may be half changed"),
                                  ("pending", "running", "is not yet confirmed to have ended; its agent exited but other processes are still running")):
            with self.subTest(kind=kind):
                self.assertEqual(self._stop_by_an_answer(outcome=kind, left=True, probe_exit=True), (state, f"{fix} {what}"))

    def test_a_pid_alone_keeps_the_stop_unknown_even_if_the_fix_record_closed(self):
        self.assertEqual(self._stop_by_an_answer(outcome="user_stopped", record_left=True, probe_exit=True),
                         ("stopped", "the fix after its late review is not known to have stopped"))

    def test_a_fix_starts_while_stopping_the_late_review_by_the_original_job(self):
        self._stop_by_original_job(fix_due=False)

    def test_stopping_the_original_job_after_late_findings_before_the_fix_has_a_record(self):
        self._stop_by_original_job(fix_due=True)

    def test_a_fix_due_after_an_ordinary_review_can_still_be_too_early_to_stop(self):
        from ccx import stop

        jobs = self._jobs()
        work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                               review={"verdict": "issues", "issues": ["x"]})
        self._job_row(jobs, work)
        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                mock.patch.object(stop, "ccx_alive", return_value=True), \
                mock.patch.object(jobs, "_ccx", side_effect=lambda cmd, rid, *args: stop.stop_for_cli(jobs.p, rid, wait=0)):
            out = jobs.call("ccx_decide", {"id": work, "decision": "stop"})
        self.assertEqual((out["state"], out["stop"], out["next"]), ("running", "not stopped yet", "stop it again in a moment"))

    def test_a_late_review_that_ended_before_the_stop_reached_it(self):
        """#2343: `ccx stop` says that nothing ran; that is no doubt about its end."""
        from ccx import owed, stop

        jobs = self._jobs()
        work = self._record_of(state="finished", ok=True, kind="ok", review=owed.mark("on", "later", []))
        self._job_row(jobs, work)

        def ask(command, rid, *args):
            owed.write(jobs.p, work, {"run_id": work})                       # done just before
            out = stop.stop_for_cli(jobs.p, rid, wait=0)
            self.assertEqual(out["why"], stop.NOT_RUNNING)
            return out
        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx", side_effect=ask), \
                mock.patch.object(runners, "ccx_alive", return_value=True), owed.making(jobs.p, work, {"ccx_pid": 42}, {}):
            self.assertEqual(jobs.call("ccx_decide", {"id": work, "decision": "stop"})["stop"], "its late review had already ended")

    def test_a_fix_let_through_just_before_the_stop_may_still_start(self):
        """#2343: it asks for the last time before it starts, and its first record comes later than `ccx stop` waits."""
        from ccx import owed, stop

        jobs = self._jobs()
        for more, said, then in (({}, "its late review found problems, and a fix may still start", "stop it again in a moment"),
                                 ({"fix_round_not_started": "it was stopped (`ccx stop`)"}, "its late review was told to stop", None)):
            work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                                   review={"verdict": "issues", "late": True, "issues": ["x"]}, **more)
            self._job_row(jobs, work, request=work)
            got = []
            with self.subTest(more), mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                    mock.patch.object(jobs, "_ccx", side_effect=lambda cmd, rid, *a: got.append(stop.stop_for_cli(jobs.p, rid, wait=0)) or got[0]), \
                    mock.patch.object(runners, "ccx_alive", return_value=True), owed.making(jobs.p, work, {"ccx_pid": 42}, {}):
                out = jobs.decide({"id": work, "decision": "stop"}, None)
                self.assertTrue(owed.asked_to_stop(jobs.p, work))
            self.assertEqual((out["stop"], out.get("next")), (said, then), out)
            self.assertEqual((got[0]["stopped"], bool(got[0].get("requested")), "stop again in a moment" in got[0]["why"]),
                             (False, not then, bool(then)), got)

    def test_a_stop_by_an_answer_says_that_it_reached_no_fix_on_another_computer(self):
        """#2343: only the job itself is told to stop from here, and the reply just said `running`."""
        jobs = self._jobs()
        for sender, then in ((jobs.actor, "decision stop with id {}"), ("codex", "whoever started that, or the person, can stop it")):
            work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                                   review={"verdict": "issues", "late": True, "issues": ["x"]})
            question = self._record_of(state="finished", ok=True, kind="ok", mode="read", resumed_from=work, review_round=0)
            self._job_row(jobs, question, request=question)
            self._job_row(jobs, work, request=work, sender=sender)
            self._record_of(state="running", review_round=1, resumed_from=work, host="elsewhere")
            with self.subTest(sender), mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                    mock.patch.object(jobs, "_ccx") as sent:
                out = jobs.decide({"id": question, "decision": "stop"}, None)
                sent.assert_not_called()
                self.assertNotIn("stop", out)
                self.assertEqual(out["state"] == "running", sender == jobs.actor, out)          # else the answer's own, as in ccx_show
                self.assertTrue(out["why"].startswith(f"no stop was sent: what still runs is the work it names, {work}"), out)
                self.assertTrue(out["why"].endswith("on another computer"), out)
                self.assertIn(then.format(work), out["next"])

    def test_the_fix_is_already_active_when_stopping_the_original_job(self):
        self._stop_by_original_job(fix_due=True, active=True)

    def _stop_by_original_job(self, *, fix_due, active=False):
        from ccx import owed, stop

        jobs = self._jobs()
        before = [{"left_running": [{"pid": 2121, "name": "watch", "started": "2026-12-25 23:00:00"}]}]
        issues = {"ok": False, "kind": "review_issues", "review": {"verdict": "issues", "late": True, "issues": ["x"]}}
        initial = issues if fix_due else {"ok": True, "kind": "ok", "review": owed.mark("on", "later", [])}

        def finish(p, rid, deadline):
            rec = ledger.load_run(p, rid)
            if kind == "unknown":
                return rec
            rec.update(state="finished" if kind == "ok" else "stopped", kind=kind, ok=kind == "ok")
            ledger.write_record(p.runs / rid, rec)       # not yet tagged with review_of or work_left
            return rec

        def ask(command, rid, *args):
            self.assertEqual((command, rid), ("stop", started if active else work))
            if not fix_due:
                ledger.write_record(jobs.p.runs / work, {**ledger.load_run(jobs.p, work), **issues})
            fix = started or begin()
            out = stop.stop_for_cli(jobs.p, rid, wait=0)
            self.assertEqual((out.get("followed_from"), out["run_id"], out["requested"]), (None if active else work, fix, True))
            if kind == "unknown":
                self.assertEqual(out["status"], "stop_unknown")
            elif kind:
                self.assertEqual((out["stopped"], out["kind"]), (True, kind))
            self.assertTrue((jobs.p.runs / fix / "stop.request").exists())
            self.assertFalse((jobs.p.runs / work / "stop.request").exists())
            return out

        def begin():
            return self._record_of(state="running", review_round=1, resumed_from=work, host="elsewhere", pid=123456 if kind else None)

        for kind, state, what in (("ok", "done", "had already ended"),
                                  ("user_stopped", "stopped", "was stopped; files may be half changed"),
                                  ("unknown", "running", "is not known to have stopped"),
                                  (None, "running", "was told to stop")):
            work = self._record_of(state="finished", session_id="s", host="elsewhere", attempts=before, **initial)
            self._job_row(jobs, work, request=work)
            started = begin() if active else None
            with self.subTest(kind=kind), mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                    mock.patch.object(jobs, "_ccx", side_effect=ask) as sent, \
                    mock.patch.object(runners, "ccx_alive", return_value=not active), \
                    mock.patch.object(stop, "socket") as host, mock.patch.object(stop, "_wait_record", side_effect=finish), \
                    owed.making(jobs.p, work, {"ccx_pid": 42, "host": "elsewhere"}, {}):
                host.gethostname.return_value = "here"
                self.assertEqual(jobs.call("ccx_show", {"id": work})["state"], "running" if fix_due else "not reviewed yet")
                out = jobs.call("ccx_decide", {"id": work, "decision": "stop"})
                sent.assert_called_once()
                self.assertEqual((out["id"], out["state"], out["stop"]), (work, state, f"the fix after its late review {what}"))
                self.assertEqual(out.get("left_running"), ["2121 (watch)"])
                if active and state == "running":
                    self.assertEqual(out["next"], "ccx_show")
                    self.assertIn("another machine", out["why"])

    def test_a_fix_whose_ccx_was_gone_when_the_original_job_is_stopped(self):
        """Closed by the sweep or by --abandon, before the stop or during it: the record does not say whether its agent ended."""
        from ccx import stop

        jobs = self._jobs()
        here = socket.gethostname()
        exited = {"stopped": True, "killed": True, "note": "said once", "why": "its sub-agent (process 4242) was still running and has now exited"}
        unsure = {"stopped": False, "status": "stop_unknown", "why": "process 4242 may be its sub-agent"}
        others = {**unsure, "left_running": {"sub_agent_ended": True, "others": [{"pid": 4343, "name": "server"}]}}
        gone, me = 999_999_999, os.getpid()
        unknown = "is not known to have stopped"
        closed_early = "its record was closed before it was seen to end; it may still be at work"
        cases = ((None, here, None, gone, "had already ended", None), (None, here, None, me, unknown, closed_early),
                 (None, "elsewhere", 4242, 1, unknown, closed_early), (None, "elsewhere", None, 1, unknown, closed_early),
                 (exited, here, None, gone, "was stopped; files may be half changed", None), (unsure, here, None, gone, unknown, unsure["why"]),
                 (others, here, None, gone, "has ended, but not all it started", others["why"]),
                 (others, here, None, me, "is not yet confirmed to have ended; its agent exited but other processes are still running",
                  others["why"]))
        for closed, state in (("interrupted", "interrupted"), ("abandoned", "failed")):
            for during in (False, True):
                for said, host, pid, ccx_pid, what, why in cases:
                    work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                                           review={"verdict": "issues", "late": True, "issues": ["x"]})
                    self._job_row(jobs, work, request=work)
                    fix = self._record_of(state="running" if during else closed, ok=False, kind=None if during else closed,
                                          review_round=1, resumed_from=work, host=host, pid=pid, ccx_pid=ccx_pid)

                    def close(*_):
                        rec = {**ledger.load_run(jobs.p, fix), "state": closed, "kind": closed}
                        ledger.write_record(jobs.p.runs / fix, rec)
                        return rec

                    def ask(command, rid, *args):
                        self.assertEqual((command, rid), ("stop", fix))
                        if during and not said and ccx_pid == me:          # closed while the stop waits for the fix's own ccx
                            with mock.patch.object(stop, "_wait_record", close):
                                return stop.stop_for_cli(jobs.p, fix, wait=0)
                        close()
                        return {"run_id": fix, "state": closed, "kind": closed, **said} if said else stop.stop_for_cli(jobs.p, fix, wait=0)

                    with self.subTest(closed=closed, during=during, said=said, host=host, ccx_pid=ccx_pid), \
                            mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                            mock.patch.object(jobs, "_ccx", side_effect=ask) as sent:
                        out = jobs.call("ccx_decide", {"id": work, "decision": "stop"})
                        sent.assert_called_once()
                        self.assertEqual((out["state"], out["stop"]), (state, f"the fix after its late review {what}"), out)
                        self.assertEqual(out.get("note"), said and said.get("note"))
                        self.assertEqual((out.get("why"), out.get("next")), (why, why and "ccx_show"))

    def test_the_fix_finishes_between_reading_the_answer_and_checking_the_work(self):
        from ccx import owed

        jobs = self._jobs()
        work = self._record_of(state="finished", ok=False, kind="review_issues", session_id="s",
                               review={"verdict": "issues", "late": True, "issues": ["x"]},
                               attempts=[{"left_running": [{"pid": 2121, "name": "watch", "started": "2026-12-25 23:00:00"}]}])
        question = self._record_of(state="finished", ok=True, kind="ok", mode="read", resumed_from=work, review_round=0,
                                   attempts=[{"left_running": [{"pid": 3131, "name": "worker", "started": "2026-12-26 00:00:00"}]}])
        self._job_row(jobs, question, request=question)
        self._job_row(jobs, work, request=work)
        fix = self._record_of(state="running", ok=False, result=None, review_round=1, resumed_from=work, host="elsewhere")
        read = jobs._record

        def finish_after_reading(rid):
            before = read(rid)
            current = ledger.load_run(jobs.p, fix)
            if rid == question and current["state"] == "running":
                self.assertEqual(before[0]["work_run"], fix)
                current.update(state="finished", kind="ok", ok=True, result={"status": "done", "summary": "fixed"})
                ledger.write_record(jobs.p.runs / fix, current)
            return before

        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), \
                mock.patch.object(jobs, "_ccx") as sent, mock.patch.object(jobs, "_record", side_effect=finish_after_reading), \
                mock.patch.object(runners, "ccx_alive", return_value=True), owed.making(jobs.p, work, {"ccx_pid": 42}, {}):
            out = jobs.call("ccx_decide", {"id": question, "decision": "stop"})
            sent.assert_not_called()
            self.assertNotIn("stop", out)
            self.assertEqual((out["id"], out["state"]), (question, "done"))
            self.assertCountEqual(out.get("left_running", []), ["2121 (watch)", "3131 (worker)"])

    def test_the_fix_and_the_answer_keep_processes_of_the_original_job(self):
        for starts in (True, False):
            with self.subTest(starts_during_stop=starts):
                result = self._stop_by_an_answer(starts_during_stop=starts, work_left=True,
                                                 answer_left=True, record_left=True)
                self.assertEqual(result, ("running", "the fix after its late review was told to stop"))

    def test_a_fix_already_named_a_process_missing_from_the_stop_receipt(self):
        self.assertEqual(self._stop_by_an_answer(record_left=True), ("running", "the fix after its late review was told to stop"))

    def test_the_same_process_in_a_fix_and_its_stop_receipt_is_named_once(self):
        self._stop_by_an_answer(outcome="pending", left=True, record_left=True)

    def test_stopping_a_fix_keeps_what_the_answer_itself_left_running(self):
        self._stop_by_an_answer(starts_during_stop=True, outcome="pending", left=True, answer_left=True)
        self._stop_by_an_answer(record_left=True, answer_left=True)

    def test_how_the_fix_ended_while_stopping_by_an_answer(self):
        fix = "the fix after its late review"
        for kind, state, what in (("ok", "done", "had already ended"),
                                  ("user_stopped", "stopped", "was stopped; files may be half changed"),
                                  ("unknown", "running", "is not known to have stopped")):
            with self.subTest(kind=kind):
                self.assertEqual(self._stop_by_an_answer(outcome=kind), (state, f"{fix} {what}"))

    def test_a_question_that_ends_during_stop_did_not_stop_with_its_work(self):
        jobs = self._jobs()
        work = self._record_of(state="stopped", ok=False, kind="user_stopped")
        question = self._record_of(state="running", mode="read", resumed_from=work, review_round=0)
        self._job_row(jobs, question)
        self._job_row(jobs, work, request="work")

        def ended(command, rid, *args):
            self.assertEqual((command, rid), ("stop", question))
            ledger.write_record(jobs.p.runs / rid, {**ledger.load_run(jobs.p, rid), "state": "finished", "ok": True, "kind": "ok"})
            return {"stopped": True, "state": "finished", "kind": "ok"}

        with mock.patch.object(jobs, "_sweep"), mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx", side_effect=ended):
            out = jobs.call("ccx_decide", {"id": question, "decision": "stop"})
        self.assertEqual((out["state"], out.get("stop")), ("stopped", "the question had already ended"), out)

    def test_a_remote_stop_lists_the_fix_processes_before_its_record_arrives(self):
        jobs = self._jobs()
        watch = {"pid": 2121, "name": "watch", "started": "2026-12-25 23:00:00"}
        server = {"pid": 4242, "name": "server", "started": "2026-12-25 23:02:00"}
        original = {"run_id": "r", "attempts": [{"left_running": [watch]}]}
        stop = {"followed_from": "r", "run_id": "f", "state": "finished", "kind": "ok", "stopped": True,
                "left_running": {"others": [server, watch]}}
        with mock.patch.object(jobs, "_record", return_value=(original, False)), \
                mock.patch.object(jobs, "_short", return_value={"id": "r", "left_running": ["2121 (watch)"]}):
            reply = jobs._late_stop_reply("r", "r", stop)
        self.assertEqual(reply["stop"], "the fix after its late review has ended, but not all it started")
        self.assertCountEqual(reply["left_running"], ["2121 (watch)", "4242 (server)"])

    def test_what_a_stop_says_is_passed_on_as_it_is(self):
        jobs = self._jobs()
        nothing, soon = "not running: nothing to stop", "not running: nothing to stop yet. Its review fix round may start"
        goes_on = {"stopped": False, "status": "stop_unknown", "why": "node (7)", "left_running": {"sub_agent_ended": True}}
        for said, now, state in (({"why": nothing}, "done", "it had already ended"),
                                 ({"why": f"a had already ended; the stop went to b: {nothing} yet. Its fix round"}, "running", "not stopped yet"),
                                 ({"why": f"a had already ended; the stop went to b: {nothing}"}, "done", "it had already ended"),
                                 ({"why": nothing}, "running", "nothing to stop right now; look again in a moment"),
                                 ({"why": soon}, "", "not stopped yet"),
                                 ({"why": nothing, "status": "stop_unknown"}, "", "not known to have stopped"),
                                 ({"stopped": True, "status": "stop_unknown"}, "", "not known to have stopped"),
                                 (goes_on, "stopped", "the AI has ended, but not all it started"), (goes_on, "running", "not known to have stopped"),
                                 ({"stopped": True}, "stopped", "stopped"), ({"stopped": True}, "running", "stopping"),
                                 ({"stopped": True}, "done", "it had already ended")):
            with mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx", return_value=said), \
                    mock.patch.object(jobs, "_record", return_value=({"run_id": "r"}, True)), \
                    mock.patch.object(jobs, "_short", return_value={"id": "r", "state": now}), \
                    mock.patch.object(jobs, "_started_here", return_value=True):
                out = jobs.decide({"id": "r", "decision": "stop"}, None)
                self.assertEqual(out.get("stop") or out["state"], state, said)
                self.assertIn(out["state"], mcp_jobs.STATES)
        review, fix = "its late review", "the fix after its late review"
        for said, state in (({"stopped": True}, f"{review} was stopped"), ({"requested": True}, f"{review} was told to stop"),
                            ({"stopped": True, "followed_from": "r"}, f"{fix} was stopped; files may be half changed"),
                            ({"stopped": True, "followed_from": "r", "run_id": "f", "state": "finished", "kind": "ok"},
                             f"{fix} had already ended"),
                            ({"stopped": True, "followed_from": "r", "run_id": "f", "state": "running", "process_exited": True},
                             f"{fix} was told to stop"),
                            ({"stopped": False, "fix_run": "f"}, f"{fix} had already ended"),
                            ({"stopped": True, "had_ended": True}, f"{review} had already ended"),
                            ({"requested": True, "had_ended": True}, f"{review} was told to stop"),
                            ({**goes_on, "followed_from": "r"}, f"{fix} was stopped, but not all it had started; files may be half changed"),
                            ({"stopped": False, "status": "stop_unknown"}, f"{review} is not known to have stopped")):
            with mock.patch.object(jobs, "_may_start"), mock.patch.object(jobs, "_ccx", return_value=said), \
                    mock.patch.object(jobs, "_record", return_value=({"run_id": "r"}, False)), \
                    mock.patch.object(jobs, "_short", return_value={"id": "r", "state": "not reviewed yet"}), \
                    mock.patch.object(mcp_jobs.owed, "being_made", return_value=True), \
                    mock.patch.object(jobs, "_started_here", return_value=True):
                self.assertEqual(jobs.decide({"id": "r", "decision": "stop"}, None)["stop"], state)

    def _jobs(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return mcp_jobs.Jobs(self.state, "one", "claude", "write")

    def test_a_stop_before_the_job_has_a_record_is_heeded(self):
        jobs, real = self._jobs(), mcp_jobs.Jobs._ccx

        def slow(this, *argv, rid=None):                                   # the stop comes while `ccx run --bg` starts
            if rid:
                self.assertIn(jobs.decide({"id": rid, "decision": "stop"}, None)["state"], ("running", "stopped"))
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
        self.assertIn("ask again in a few minutes", c.call("run", True, task="add half.py", to="codex")["error"])
        jobs = self._jobs()
        self.assertTrue(jobs._live(rid))
        with self.assertRaisesRegex(Rejected, rid):             # it may be changing files in the folder
            jobs._apart_from(1, str(self.repo), False)
        for f in d.iterdir():
            os.utime(f, (time.time() - nested.QUIET - 60,) * 2)
        self.assertFalse(jobs._live(rid))
        self.assertEqual(self.done(c, c.call("run", task="add half.py", to="codex")["id"])["state"], "done")

    def test_a_job_that_died_in_another_container_does_not_hold_a_new_server_back(self):
        rid = self._record_of(state="running", pid=123, pid_start="linux:boot:11:7:500", host="box")
        with mock.patch.object(nested.runners, "proc_start", return_value="linux:boot:22:7:900"):
            self.assertEqual(self._jobs().level, "look")
            old = time.time() - nested.QUIET - 60
            os.utime(Paths(self.hub).runs / rid / "run.json", (old, old))
            self.assertEqual(self._jobs().level, "write")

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
        start = runners.proc_start(gone.pid)               # Windows gives the number to another process soon after
        gone.wait()
        p = Paths(self.hub)
        rid = ledger.new_run_id(p)
        if start:
            (p.runs / rid / "bg.start").write_text(start, encoding="ascii")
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
        c = self.client(server=PATIENT)
        ids = [self._dead_start(f"r{i}") for i in range(mcp_jobs.LIVE)]
        out = c.call("show", id=ids[0])
        self.assertEqual((out["state"], out["why"]), ("not started", "it ended before it began: ccx: error: the disk is full"))
        (Paths(self.hub).runs / ids[1] / "bg.log").write_text(
            '{"a": "note"}\n' + json.dumps({"ok": False, "error": "no model for it"}, indent=2) + "\nmore\n", encoding="utf-8")
        self.assertEqual(c.call("show", id=ids[1])["why"], "it ended before it began: no model for it")
        self.assertEqual(c.call("show", id=ids[0], part="diff")["diff"], "none")
        self.assertIn("never began", c.call("run", True, task="go on", after=ids[0])["error"])
        again = c.call("run", task="add x", to="codex", request_id="r0")
        self.assertEqual(again["state"], "running", again)
        self.assertNotIn("own_copy", again)
        self.done(c, again["id"])
        other = c.call("run", task="add y instead", to="codex", request_id="r1")      # nothing ran: free for another task too
        self.assertEqual(other["state"], "running", other)
        self.done(c, other["id"])

    def test_a_dead_start_whose_number_another_process_took_is_not_running(self):
        if not runners.proc_start(os.getpid()):
            self.skipTest("the start of a process cannot be read here")
        c = self.client()
        rid = self._dead_start("r0")
        d = Paths(self.hub).runs / rid
        other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        try:
            (d / "bg.pid").write_text(str(other.pid), encoding="ascii")
            said = []
            for start in (runners.proc_start(other.pid), runners.proc_start(os.getpid()), None):
                (d / "bg.start").unlink(missing_ok=True)
                if start:
                    (d / "bg.start").write_text(start, encoding="ascii")
                said.append(c.call("show", id=rid)["state"])
        finally:
            other.communicate()
        # its own process; someone else's; not known whose: as before
        self.assertEqual(said, ["running", "not started", "running"])

    def test_a_started_job_notes_whose_number_it_is(self):
        c = self.client()
        out = c.call("run", task="add x", to="codex")
        d = Paths(self.hub).runs / out["id"]
        self.assertEqual((d / "bg.start").exists(), bool(runners.proc_start(os.getpid())))
        self.assertTrue((d / "bg.pid").exists())
        self.done(c, out["id"])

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
        c = self.client(server=PATIENT, FAKE_STATUS_CODEX="hang", FAKE_HANG_S="60")        # both are stopped below
        two = [c.call("run", task=f"add part {i}", to="codex") for i in range(2)]
        self.assertIn("own_copy", two[1])
        for x in two:
            self.assertIn(c.call("decide", id=x["id"], decision="stop")["state"], ("stopped", "running"))

    def test_a_cancelled_start_leaves_no_job_behind(self):
        c = self.client(FAKE_STATUS_CODEX="hang", FAKE_HANG_S="60")
        gone = c.begin("run", task="add half.py", to="codex", request_id="r")
        time.sleep(0.3)
        c.send(method="notifications/cancelled", params={"requestId": gone})
        until, again = time.time() + 90, {}
        while time.time() < until and (not again.get("id") or again.get("same_as")):      # it still ends, and holds its task
            time.sleep(0.3)
            reply = c.answer(c.begin("run", task="add half.py", to="codex", request_id="r"))["result"]
            again = json.loads(reply["content"][0]["text"])
            if reply["isError"]:
                self.assertIn("being stopped", again["error"])
                self.assertEqual(again["started"], "unknown")
        self.assertEqual(again["state"], "running", again)
        while time.time() < until and not (at := [r["run_id"] for r in nested.look(Paths(self.hub))[0]]):
            time.sleep(0.3)                                                # it may answer before it has a record
        self.assertEqual(at, [again["id"]])                                # the new one alone
        c.call("decide", id=again["id"], decision="stop")

    def test_a_start_given_up_while_its_request_comes_again_is_no_unknown_job(self):
        """Its row and its folder go at any moment of the second call, which then finds its request free, for another task too."""
        first = {"task": "add half.py", "to": "codex", "mode": "read", "request_id": "r"}
        for at in ("_nothing_ran", "_cancelled", "_waits", "_started_here", "_follow"):
            for after in (False, True):                                    # before that look, or right after it
                for task in (first["task"], "add other.py") if at == "_nothing_ran" else (first["task"],):
                    jobs, real = self._jobs(), getattr(mcp_jobs.Jobs, at)
                    a, given_up = first | {"request_id": f"{at}{after}{task}"}, []
                    seq, rid, _ = jobs._reserve(a, str(self.repo), False)

                    def look(this, *args, **kw):
                        def forget():
                            if not given_up:
                                given_up.append(rid)
                                jobs._forget(seq, rid)
                        if not after:
                            forget()
                        try:
                            return real(this, *args, **kw)
                        finally:
                            forget()
                    with self.subTest(at=at, after=after, task=task), mock.patch.object(mcp_jobs.Jobs, at, look):
                        self.assertIsNone(jobs._known(a | {"task": task}))
                        self.assertEqual(given_up, [rid])
                        self.assertFalse((jobs.p.runs / rid).exists())
                        self.assertEqual(jobs.may_run(a), "no")

    def test_a_start_given_up_while_its_request_comes_again_is_begun_once(self):
        jobs, real, given_up = self._jobs(), mcp_jobs.Jobs._started_here, []
        a = {"task": "say hello", "to": "codex", "mode": "read", "request_id": "r"}         # a change would be reviewed: a second run
        seq, rid, _ = jobs._reserve(a, str(self.repo), False)

        def look(this, *args, **kw):
            if not given_up:
                given_up.append(rid)
                jobs._forget(seq, rid)
            return real(this, *args, **kw)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(mcp_jobs.Jobs, "_started_here", look):
            out = jobs.call("ccx_run", a)
            self.assertEqual((given_up, out["id"] != rid, "repeated" in out), ([rid], True, False), out)
            self.assertEqual(jobs.call("ccx_run", a)["id"], out["id"])
        self._over(out["id"])
        self.assertEqual([d.name for d in jobs.p.runs.iterdir() if d.is_dir()], [out["id"]])

    def test_a_start_given_up_while_somebody_looks_at_it_was_not_started(self):
        """Before the first look, between two looks inside it, while it is waited for, and the same with one the person had to agree to."""
        for i, at in enumerate(("_started_here", "_follow", "wait", "held")):
            jobs, real, given_up = self._jobs(), getattr(mcp_jobs.Jobs, at, lambda: None), []
            a = {"task": "add half.py", "to": "codex", "request_id": f"r{i}"}
            if at == "held":
                jobs._put_off(a, "write", {"state": "needs the person", "why": "x"})
            seq, rid, _ = jobs._reserve(a, str(self.repo), True)
            follow = mcp_jobs.Jobs._follow

            def look(*args, **kw):
                if not given_up:
                    given_up.append(rid)
                    jobs._forget(seq, rid)
                return real(*args, **kw)

            def second(this, one):                                         # gone at the second look
                looks.append(one)
                if len(looks) == 2:
                    look()
                return follow(this, one)
            looks, name = [], at if at.startswith("_") else "_follow"
            with self.subTest(at=at), mock.patch.object(mcp_jobs.Jobs, name, look if name == at else second):
                out = jobs.show({"id": rid, "wait": 5}, threading.Event())
                self.assertEqual("next" in out, at == "held", out)         # that one may be sent again under its id
                self.assertEqual((given_up, out["id"], out["state"]), ([rid], rid, "not started"), out)

    def test_a_cancelled_start_is_known_as_such_as_soon_as_its_row_is(self):
        jobs, gone, seen, real = self._jobs(), threading.Event(), [], mcp_jobs.Jobs._saw
        a = {"task": "add half.py", "to": "codex", "mode": "read", "request_id": "r"}

        def saw(this, db, rid, state, *more):                              # in the transaction that writes the row
            if state == "running":
                seen.append(jobs.starting.get(rid))
            return real(this, db, rid, state, *more)
        gone.set()
        with mock.patch.object(mcp_jobs.Jobs, "_saw", saw), mock.patch.dict(os.environ, self.env, clear=True), \
                self.assertRaisesRegex(mcp_jobs.Rejected, "cancelled before it started"):
            jobs.run(a, gone)
        self.assertEqual((seen, jobs.starting), ([gone], {}))

    def test_a_hub_that_goes_away_while_a_job_is_waited_for_is_said(self):
        jobs, looks, follow = self._jobs(), [], mcp_jobs.Jobs._follow
        _, rid, _ = jobs._reserve({"task": "add half.py", "to": "codex", "request_id": "r"}, str(self.repo), True)

        def hub(_):
            if len(looks) > 1:
                raise mcp_jobs.Rejected("that folder is not there")

        def look(this, one):
            looks.append(one)
            this._has_its_hub()
            return follow(this, one)
        with mock.patch.object(mcp_jobs.Jobs, "_has_its_hub", hub), mock.patch.object(mcp_jobs.Jobs, "_follow", look), \
                self.assertRaisesRegex(mcp_jobs.Rejected, "that folder is not there"):
            jobs.show({"id": rid, "wait": 5}, threading.Event())

    def test_a_job_that_got_the_same_id_again_is_told_from_the_one_before_it(self):
        """One that waited for the person keeps its id: given up and begun by another call while this one looks."""
        jobs, real, done = self._jobs(), mcp_jobs.Jobs._cancelled, []
        a = {"task": "add half.py", "to": "codex", "mode": "write", "request_id": "r"}
        jobs._put_off(a, "write", {"state": "needs the person", "why": "x"})
        seq, rid, _ = jobs._reserve(a, str(self.repo), True)

        def look(this, one):
            if not done:
                done.append(one)
                jobs._forget(seq, rid)
                before = time.time()
                while time.time() == before:                               # a tick of the clock is 16 ms on Windows
                    time.sleep(0.005)
                self.assertEqual(jobs._reserve(a, str(self.repo), True)[1], rid)
                raise mcp_jobs.Unsure("said of the one before")
            return real(this, one)
        with mock.patch.object(mcp_jobs.Jobs, "_cancelled", look):
            out = jobs._known(a)
        self.assertEqual((done, out["id"], out["state"], out["repeated"]), ([rid], rid, "running", True))

    def test_a_start_that_gets_no_place_leaves_no_mark(self):
        jobs, seen = self._jobs(), []

        def broken(this, db, rid, *more):
            seen.append(rid in jobs.starting)
            raise sqlite3.OperationalError("disk I/O error")
        with mock.patch.object(mcp_jobs.Jobs, "_saw", broken), mock.patch.dict(os.environ, self.env, clear=True), \
                self.assertRaises(sqlite3.OperationalError):
            jobs.run({"task": "say hello", "to": "codex", "mode": "read"}, threading.Event())
        self.assertEqual((seen, jobs.starting), ([True], {}))

    def test_a_job_whose_folder_was_removed_is_still_not_begun_again(self):
        jobs, a = self._jobs(), {"task": "add half.py", "to": "codex", "mode": "read", "request_id": "r"}
        _, rid, _ = jobs._reserve(a, str(self.repo), False)
        (jobs.p.runs / rid).rmdir()
        out = jobs._known(a)
        self.assertEqual((out["id"], out["repeated"]), (rid, True))

    def test_a_start_is_either_answered_or_stopped(self):
        """Also when the cancel comes after the start looked for it for the last time. Once answered, its job goes on."""
        with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": "hang", "FAKE_HANG_S": "60"}, clear=True):
            jobs, sent = self._jobs(), []
            api = mcp_handoff.Endpoint(None, jobs)
            api.legacy, api.ready = mcp_handoff.LEGACY[0], True
            calls, handle = mcp_handoff.Calls(api, sent.append), api.handle

            def cancel(n):
                calls.take({"method": "notifications/cancelled", "params": {"requestId": n}})

            def late(msg, event):
                out = handle(msg, event)
                cancel(msg["id"])
                return out

            def start(n, name):
                calls.take({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "ccx_run", "arguments": {
                    "task": f"add {name}.py", "to": "codex", "mode": "read", "request_id": name}}})
                until = time.monotonic() + 60
                while calls.open:
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.05)
                return jobs.call("ccx_show", {"request_id": name})["id"]
            with mock.patch.object(api, "handle", late):
                rid = start(1, "one")
            self._over(rid)
            self.assertTrue((jobs.p.runs / rid / mcp_jobs.CANCELLED).exists())
            self.assertEqual(sent, [])
            rid = start(2, "two")
            cancel(2)                                                       # its answer is out
            with mock.patch.object(api, "handle", late):
                self.assertEqual(start(3, "two"), rid)                      # this call only asked for it again
            self.assertEqual(([x["id"] for x in sent], rid in self._going()), ([2], True))
            self.assertFalse((jobs.p.runs / rid / mcp_jobs.CANCELLED).exists())
            jobs.call("ccx_decide", {"id": rid, "decision": "stop"})
            self._over(rid)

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
                self._over(rid)
                with self.assertRaisesRegex(Rejected, "used for another call"):       # it did run: not free for another task
                    jobs.run({**a, "task": "something else"}, threading.Event())
                again = jobs.run(a, threading.Event())
                if ends == "hang":
                    self.assertEqual(again["state"], "running", again)
                    self.assertNotEqual(again["id"], rid)
                    real(jobs, "stop", again["id"], "--wait", "10")
                    self._over(again["id"])
                else:                                                      # its work is there: not done a second time
                    self.assertEqual((again["id"], again["state"], again["repeated"]), (rid, "done", True))

    def test_a_cancelled_job_gives_its_request_to_the_one_that_waits_for_the_person(self):
        jobs, ask = self._jobs(), {"task": "add half.py", "to": "codex", "request_id": "r"}
        rid = self._record_of(state="stopped", ok=False, kind="user_stopped")
        self._job_row(jobs, rid, "r")
        (jobs.p.runs / rid / mcp_jobs.CANCELLED).touch()
        held = jobs._put_off(ask, "write", {})["id"]                       # the project asks for the person again
        self.assertNotEqual(held, rid)
        self.assertEqual(self._in_env(jobs.call, "ccx_show", {"request_id": "r"})["id"], held)

    def test_a_cancelled_job_whose_ai_is_still_at_work_is_not_begun_again(self):
        jobs, rid = self._jobs(), self._record_of(state="finished", ok=False, kind="interrupted")
        (jobs.p.runs / rid / mcp_jobs.CANCELLED).touch()
        for left, free in ((recover.Left(1234, True), False), (None, True)):
            with mock.patch.object(recover, "left_running", return_value=left):
                self.assertEqual(jobs._cancelled(rid), free)

    def test_no_copy_of_the_task_stays_when_the_person_has_to_agree(self):
        jobs, before = self._jobs(), self._record_of(state="finished", ok=True, kind="ok", session_id="s")
        with mock.patch.object(mcp_jobs.Jobs, "_consent", return_value={"state": "needs the person", "why": "w"}):
            for more in ({}, {"after": before}):                           # a new job, and one that goes on in a session
                said = self._in_env(jobs.call, "ccx_run", {"task": "add half.py", "to": "codex", **more})
                self.assertEqual(said["state"], "needs the person", said)
        self.assertEqual(list((self.state / "tasks").glob("*")), [])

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
        self.assertTrue(out["repeated"], out)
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
    (p.runs / "notes" / "run.json").write_text("{", encoding="utf-8")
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
        (d := p.runs / ledger.new_run_id(p)).joinpath("run.json").write_text("{", encoding="utf-8")
        old = time.time() - nested.QUIET - 60
        os.utime(d / "run.json", (old, old))
        assert nested.inside_job(p) is None
        scan = os.scandir

        def no_scan(at="."):
            if at == d:
                raise PermissionError(13, "no")
            return scan(at)
        with mock.patch.object(nested.os, "scandir", no_scan):
            assert d.name in nested.inside_job(p)          # whether it still writes there cannot be told


def test_a_job_in_another_container_cannot_be_told_apart(tmp_path):
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    clean = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
    starts = {123: "linux:boot:11:7:500"}
    with mock.patch.dict(os.environ, clean, clear=True), \
            mock.patch.object(nested.runners, "proc_start", lambda pid: starts.get(pid, "linux:boot:22:7:900")):
        ledger.write_record(p.runs / rid, {"run_id": rid, "state": "running", "pid": 123, "pid_start": starts[123], "host": "box"})
        assert "cannot tell" in nested.inside_job(p)


def test_nobody_connects_under_the_name_of_the_person(tmp_path):
    for name in mcp_jobs.OURS:
        with pytest.raises(Rejected, match="stands for the person"):
            mcp_jobs.Jobs(tmp_path, "one", name)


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
