"""`--tasks`: a long wait of `ccx_show` as a task of MCP's Tasks extension (ccx/mcp_tasks.py), over real stdio with the
pretend AIs that ship with ccx."""
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ccx import mcp_handoff, mcp_tasks
from ccx.handoff_store import Rejected
from ccx.mcp_jobs import Unreadable
from test_mcp_jobs import SERVER, Client

NAME = "io.modelcontextprotocol/tasks"
CAN = {"extensions": {NAME: {}}}


class Modern(Client):
    """A client that speaks 2026-07-28: no handshake, and with each request what it can do."""
    def __init__(self, argv, env, able=CAN):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.got, self.num, self.waiting, self.able = queue.Queue(), 0, {}, able
        threading.Thread(target=self._read, daemon=True).start()

    def start(self, method, **params):
        pre = "io.modelcontextprotocol/"
        return super().start(method, **params, _meta={pre + "protocolVersion": "2026-07-28", pre + "clientCapabilities": self.able})

    def ask(self, name, **args):
        """The result as it is: an ordinary one or a task."""
        return self.answer(self.begin(name, **args))["result"]

    def follow(self, task, timeout=90):
        until, seen = time.time() + timeout, []
        while time.time() < until:
            seen.append(self.rpc("tasks/get", taskId=task["taskId"])["result"])
            if seen[-1]["status"] != "working":
                return seen
            time.sleep(0.3)
        raise AssertionError(seen[-1])


def data(result):
    return json.loads(result["content"][0]["text"])


class TestTasks(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp())
        self.folder, self.clients = self.top / "practice", []
        self.env = {**os.environ, "CCX_HUB": str(self.top / "own-hub")}

    def tearDown(self):
        for c in self.clients:
            c.close()
        for _ in range(40):                                # Windows: a job that has just ended still holds its folder
            shutil.rmtree(self.top, ignore_errors=True)
            if not self.top.exists():
                break
            time.sleep(0.25)

    def client(self, *flags, kind=Modern, **more):
        c = kind([*SERVER, "practice", "--folder", str(self.folder), "--actor", "home-brain", *flags], self.env, **more)
        self.clients.append(c)
        return c

    def slow(self, c, seconds):
        return c.call("run", task=f"look at it. practice: slow {seconds}", to="codex", mode="read")["id"]

    def test_the_client_waits_and_its_ai_gets_one_answer(self):
        c = self.client("--tasks")
        offer = c.rpc("server/discover")["result"]
        self.assertEqual(offer["capabilities"], {"tools": {}, **CAN})
        rid = self.slow(c, 12)
        began = time.time()
        task = c.ask("show", id=rid, wait=600)
        self.assertLess(time.time() - began, 5)                            # at once: nothing waits in the server
        self.assertEqual((task["resultType"], task["status"], task["ttlMs"], task["pollIntervalMs"]), ("task", "working", None, 2000))
        self.assertNotIn("content", task)
        self.assertRegex(task["taskId"], r"^[!-~]{1,128}$")
        self.assertRegex(task["createdAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIn(rid, task["statusMessage"])
        seen = c.follow(task)
        self.assertGreater(len(seen), 1)
        self.assertEqual({(x["resultType"], x["taskId"], x["createdAt"]) for x in seen}, {("complete", task["taskId"], task["createdAt"])})
        self.assertNotIn("result", seen[0])
        end = seen[-1]
        self.assertEqual((end["status"], end["result"]["isError"]), ("completed", False))
        self.assertEqual(data(end["result"]), c.call("show", id=rid))      # the same words as from an ordinary look
        self.assertEqual(data(end["result"])["state"], "done")
        # asked again, also by a new connection after a restart of the client: the same answer
        self.assertEqual(self.client("--tasks").rpc("tasks/get", taskId=task["taskId"])["result"]["result"], end["result"])
        counted = [json.loads(x) for x in (self.folder / "hub" / "ccx" / "mcp-calls.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sum(x["tool"] == "ccx_show" for x in counted), 4, counted)          # not one for every look of the program

    def test_who_cannot_follow_a_task_never_gets_one(self):
        c = self.client("--tasks", able={})
        rid = self.slow(c, 4)
        out = c.ask("show", id=rid, wait=50)
        self.assertEqual((out["resultType"], data(out)["state"]), ("complete", "done"))      # it was waited for, as ever
        for method in ("tasks/get", "tasks/update", "tasks/cancel"):
            got = c.rpc(method, taskId="x")["error"]
            self.assertEqual((got["code"], got["data"]), (-32021, {"requiredCapabilities": CAN}))
        old = self.client("--tasks", kind=Client)                          # the handshake of before says nothing with each request
        out = old.begin("show", id=self.slow(old, 4), wait=50)
        self.assertEqual(old.end(out)["state"], "done")
        self.assertEqual(old.rpc("tasks/get", taskId="x")["error"]["code"], -32601)

    def test_without_the_option_nothing_is_different(self):
        c = self.client()
        self.assertEqual(c.rpc("server/discover")["result"]["capabilities"], {"tools": {}})
        out = c.ask("show", id=self.slow(c, 4), wait=50)
        self.assertEqual((out["resultType"], data(out)["state"]), ("complete", "done"))
        self.assertEqual(c.rpc("tasks/get", taskId="x")["error"]["code"], -32601)
        with_it = self.client("--tasks").rpc("tools/list")["result"]["tools"]
        differ = [(a, b) for a, b in zip(c.rpc("tools/list")["result"]["tools"], with_it) if a != b]
        self.assertEqual([a["name"] for a, _ in differ], ["ccx_show"])     # half a sentence on `wait`
        self.assertNotIn("take over", json.dumps(differ[0][0]))

    def test_what_is_answered_at_once_stays_so(self):
        c = self.client("--tasks")
        rid = self.slow(c, 20)
        for args, state in (({"id": rid}, "running"), ({"id": rid, "wait": 2}, "running")):
            out = c.ask("show", **args)
            self.assertEqual((out["resultType"], data(out)["state"]), ("complete", state))
        self.assertIn("no job", data(c.ask("show", id="20200101-000000-abcd", wait=600))["error"])
        self.assertTrue(c.ask("show", id=rid, wait=6000)["isError"])
        self.assertTrue(c.ask("show", id=rid, wait=True)["isError"])
        self.assertEqual(c.ask("run", task="look at it. practice: slow 1", to="codex", mode="read")["resultType"], "complete")

    def test_to_wait_no_longer_does_not_stop_the_job(self):
        c = self.client("--tasks")
        rid = self.slow(c, 12)
        task = c.ask("show", id=rid, wait=600)
        for method in ("tasks/cancel", "tasks/update"):
            got = c.rpc(method, taskId=task["taskId"])["result"]
            self.assertEqual({k: v for k, v in got.items() if k != "_meta"}, {"resultType": "complete"})
        self.assertEqual(data(c.follow(task)[-1]["result"])["state"], "done")
        rid = self.slow(c, 60)
        task = c.ask("show", id=rid, wait=600)
        c.call("decide", id=rid, decision="stop")                          # this does, and the task says so
        self.assertEqual(data(c.follow(task)[-1]["result"])["state"], "stopped")

    def test_news_and_parts(self):
        c = self.client("--tasks")
        upto = c.call("show")["upto"]
        task = c.ask("show", since=upto, wait=600)
        self.assertEqual((task["resultType"], task["status"]), ("task", "working"))
        self.assertEqual(c.rpc("tasks/get", taskId=task["taskId"])["result"]["status"], "working")
        rid = self.slow(c, 15)
        got = data(c.follow(task)[-1]["result"])
        self.assertEqual(got["jobs"][0]["id"], rid)
        self.assertEqual(c.ask("show", since=upto, wait=600)["resultType"], "complete")      # there is some already
        task = c.ask("show", id=rid, part="answer", wait=600)
        self.assertEqual(task["resultType"], "task")
        self.assertEqual(data(c.follow(task)[-1]["result"]), c.call("show", id=rid, part="answer"))

    def test_an_id_that_is_none(self):
        c = self.client("--tasks")
        now = int(time.time())
        for bad in ("x", "", None, 7, f"job:20200101-000000-abcd:{now}", "job:../../etc:1234567890", f"list::{now}"):
            for method in ("tasks/get", "tasks/update", "tasks/cancel"):
                self.assertEqual(c.rpc(method, taskId=bad)["error"]["code"], -32602, (method, bad))
        self.assertEqual(c.rpc("tasks/get")["error"]["code"], -32602)
        self.assertEqual(c.rpc("tasks/list")["error"]["code"], -32601)

    def test_the_entry_that_is_printed_keeps_the_option(self):
        state, project = self.top / "state", self.top / "p"
        project.mkdir()
        subprocess.run([*SERVER, "init", "--state", str(state), "--project", str(project), "--room", "one", "--members", "claude", "codex"],
                       check=True, capture_output=True, env=self.env)
        for more in ([], ["--tasks"]):
            r = subprocess.run([*SERVER, "config", "--state", str(state), "--room", "one", "--actor", "claude", "--jobs", "read", *more],
                               check=True, capture_output=True, env=self.env)
            self.assertEqual("--tasks" in json.loads(r.stdout)["mcpServers"]["ccx"]["args"], bool(more))


class TestWithoutAProcess(unittest.TestCase):
    """What a real job does not do on demand."""
    RID = "20261231-120000-abcd"

    def setUp(self):
        self.jobs = mock.Mock(wait_limit=600, instructions="", specs={
            "ccx_show": {"inputSchema": {"properties": {"wait": {"description": "Seconds."}}}}})
        self.tasks = mcp_tasks.Tasks(self.jobs)

    def look(self, age=0, kind="job", about=None):
        return self.tasks.answer("tasks/get", {"taskId": f"{kind}:{about or self.RID}:{int(time.time()) - age}"}, CAN, mcp_handoff.Endpoint.told)

    def test_the_client_is_told_to_ask_less_often_later(self):
        self.jobs.call.return_value = {"id": self.RID, "state": "running", "step": "codex is doing the task"}
        self.assertEqual([self.look(age)["pollIntervalMs"] for age in (0, 50, 70, 9000)], [2000, 2000, 10000, 10000])
        self.assertEqual(self.look()["statusMessage"], f"{self.RID} running: codex is doing the task")

    def test_what_may_pass_is_not_called_unknown(self):
        for exc, away, code in ((Unreadable("being written"), None, -32603), (Rejected("no job"), None, -32602),
                                (Rejected("nothing was done"), "the hub is gone", -32603), (KeyError("x"), None, -32603)):
            self.jobs.call.side_effect = exc
            with self.subTest(exc), mock.patch.object(mcp_tasks.config, "hub_away", return_value=away), \
                    self.assertRaises(mcp_tasks.Fault) as got:
                self.look()
            self.assertEqual(got.exception.code, code)

    def test_no_news_for_an_hour_is_an_end(self):
        self.jobs.call.return_value = {"upto": "5.6"}
        self.assertEqual(self.look(3500, "news", "5.6")["status"], "working")
        end = self.look(3700, "news", "5.6")
        self.assertEqual((end["status"], data(end["result"])), ("completed", {"upto": "5.6"}))

    def test_a_short_limit_of_the_entry_makes_every_wait_as_long_a_task(self):
        self.jobs.wait_limit = 20
        self.jobs.call.return_value = {"id": self.RID, "state": "running"}
        tasks = mcp_tasks.Tasks(self.jobs)
        self.assertIsNone(tasks.instead("ccx_show", {"id": self.RID, "wait": 19}, CAN))
        self.assertTrue(re.fullmatch(rf"job:{self.RID}:\d{{10}}", tasks.instead("ccx_show", {"id": self.RID, "wait": 20}, CAN)["taskId"]))
        for able in ({}, {"extensions": []}, {"extensions": {NAME: True}}):
            self.assertIsNone(tasks.instead("ccx_show", {"id": self.RID, "wait": 20}, able))


if __name__ == "__main__":
    unittest.main()
