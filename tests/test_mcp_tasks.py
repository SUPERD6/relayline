"""`--tasks`: a long wait of `ccx_show` as a task of MCP's Tasks extension (ccx/mcp_tasks.py), over real stdio with the
pretend AIs that ship with ccx."""
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ccx import ledger, mcp_handoff, mcp_jobs, mcp_tasks
from ccx.config import Paths
from ccx.handoff_store import Rejected
from ccx.mcp_jobs import Unreadable
from test_mcp_jobs import SERVER, Client, JobsEnv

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
        rid = self.slow(c, 20)
        task = c.ask("show", id=rid, wait=600)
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

    def test_a_job_that_needs_the_person_is_told_at_once(self):
        c = self.client("--tasks", "--ask")
        rid = c.call("run", task="add a file", to="codex", mode="write")["id"]
        began, said = time.monotonic(), c.ask("show", id=rid, wait=600)
        self.assertEqual((said["resultType"], data(said)["state"]), ("complete", "needs the person"))
        self.assertLess(time.monotonic() - began, 20)
        end = c.rpc("tasks/get", taskId=f"job:{rid}:{int(time.time())}")["result"]      # and so to one who waited as it came to that
        self.assertEqual((end["status"], end["result"]), ("completed", {k: said[k] for k in ("content", "isError")}))

    def test_to_wait_no_longer_does_not_stop_the_job(self):
        c = self.client("--tasks")
        rid = self.slow(c, 20)
        task = c.ask("show", id=rid, wait=600)
        for method in ("tasks/cancel", "tasks/update"):
            got = c.rpc(method, taskId=task["taskId"])["result"]
            self.assertEqual({k: v for k, v in got.items() if k != "_meta"}, {"resultType": "complete"})
        self.assertEqual(data(c.follow(task)[-1]["result"])["state"], "done")
        rid = self.slow(c, 60)
        task = c.ask("show", id=rid, wait=600)
        c.call("decide", id=rid, decision="stop")                          # this does, and the task says so
        self.assertEqual(data(c.follow(task)[-1]["result"])["state"], "stopped")

    def test_the_wait_goes_on_when_another_takes_over_and_when_a_review_is_answered(self):
        c = self.client("--tasks")
        for word, key, value in (("no-quota", "moved", "codex -> claude"), ("issues", "review", "pass")):
            rid = c.call("run", task=f"add a file. practice: {word} practice: slow 3", to="codex", mode="write")["id"]
            task = c.ask("show", id=rid, wait=600)
            self.assertEqual(task["resultType"], "task")
            end = data(c.follow(task)[-1]["result"])
            self.assertEqual((end["id"], end["state"]), (rid, "done"))
            self.assertTrue(end[key].startswith(value), end)

    def test_news_and_parts(self):
        c = self.client("--tasks")
        upto = c.call("show")["upto"]
        task = c.ask("show", since=upto, wait=600)
        self.assertEqual((task["resultType"], task["status"]), ("task", "working"))
        self.assertEqual(c.rpc("tasks/get", taskId=task["taskId"])["result"]["status"], "working")
        rid = self.slow(c, 90)
        got = data(c.follow(task)[-1]["result"])
        self.assertEqual(got["jobs"][0]["id"], rid)
        self.assertEqual(c.ask("show", since=upto, wait=600)["resultType"], "complete")      # there is some already
        task = c.ask("show", id=rid, part="answer", wait=600)
        self.assertEqual(task["resultType"], "task")
        c.call("decide", id=rid, decision="stop")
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


class TestRecords(JobsEnv):
    """Real records of jobs, one of them no longer what it was."""
    def record(self, cwd=None, **more):
        p = Paths(self.hub)
        rid = ledger.new_run_id(p)
        ledger.write_record(p.runs / rid, {"run_id": rid, "cwd": str(cwd or self.repo), "to": "codex", "agent": "codex", "mode": "write",
                                           "tier": "T2", "state": "running", "result": {}, "attempts": [], "ts": time.time() - 90, **more})
        return rid

    def tasks(self):
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.jobs = mcp_jobs.Jobs(self.state, "one", "claude", "write", wait_limit=600)
        return mcp_tasks.Tasks(self.jobs)

    def test_a_job_whose_record_is_lost_is_not_waited_for_for_ever(self):
        tasks = self.tasks()
        def get(task):
            return tasks.answer("tasks/get", {"taskId": task}, CAN, mcp_handoff.Endpoint.told)
        for spoil in (lambda d: shutil.rmtree(d), lambda d: (d / "run.json").write_text("{", encoding="utf-8")):
            rid = self.record(ccx_pid=os.getpid(), host=socket.gethostname())
            self.jobs.call("ccx_show", {})                                 # its state is noted: running
            task = tasks.instead("ccx_show", {"id": rid, "wait": 600}, CAN)["taskId"]
            self.assertEqual(get(task)["status"], "working")
            spoil(Paths(self.hub).runs / rid)
            self.assertEqual((get(task)["status"], list(tasks.unread)), ("working", [task]))         # it may come back
            with mock.patch.object(mcp_tasks, "PASSES", 0):
                end = get(task)
            self.assertEqual(end["status"], "completed", end)
            self.assertIn("gone or cannot be read", data(end["result"])["why"])
            self.assertIsNone(tasks.instead("ccx_show", {"id": rid, "wait": 600}, CAN))
            tasks.unread.clear()

    def test_what_comes_back_is_waited_for_on(self):
        tasks, runs, hub = self.tasks(), Paths(self.hub).runs, Path(self.hub)

        def move(a, b):
            for left in range(40, -1, -1):                 # Windows: another program may look at a new file for a moment
                try:
                    return a.rename(b)
                except PermissionError:
                    if not left:
                        raise
                    time.sleep(0.25)
        for part in ("job", "diff"):
            rid = self.record(ccx_pid=os.getpid(), host=socket.gethostname())
            task, record = f"{part}:{rid}:{int(time.time())}", runs / rid / "run.json"
            kept, away = record.read_bytes(), hub.with_name(hub.name + "-away")
            for gone, back in ((lambda: record.write_bytes(b"{"), lambda: record.write_bytes(kept)),
                               (lambda: move(hub, away), lambda: move(away, hub))):
                for do, unread in ((gone, 1), (back, 0)):
                    do()
                    now = tasks.answer("tasks/get", {"taskId": task}, CAN, mcp_handoff.Endpoint.told)
                    self.assertEqual((now["status"], len(tasks.unread)), ("working", unread), now)
                    self.assertEqual("running" in now["statusMessage"], not unread, now)
        upto = self.jobs.call("ccx_show", {})["upto"]
        for do in (lambda: move(hub, away), lambda: move(away, hub)):      # and no job is noted as failed meanwhile
            do()
            now = tasks.answer("tasks/get", {"taskId": f"news:{upto}:{int(time.time())}"}, CAN, mcp_handoff.Endpoint.told)
            self.assertEqual(now["status"], "working", now)
        self.assertEqual(self.jobs.call("ccx_show", {"since": upto}), {"upto": upto})

    def test_a_job_whose_ccx_dies_ends_the_wait(self):
        tasks, alive = self.tasks(), subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        rid = self.record(ccx_pid=alive.pid, host=socket.gethostname())
        task = tasks.instead("ccx_show", {"id": rid, "wait": 600}, CAN)["taskId"]
        alive.communicate(b"\n")
        end = tasks.answer("tasks/get", {"taskId": task}, CAN, mcp_handoff.Endpoint.told)
        self.assertEqual(data(end["result"])["state"], "interrupted", end)

    def test_a_job_of_another_project_is_none(self):
        tasks, other = self.tasks(), self.top / "other"
        other.mkdir()
        rid = self.record(cwd=other)
        self.assertIsNone(tasks.instead("ccx_show", {"id": rid, "wait": 600}, CAN))
        for method in tasks.methods:
            with self.assertRaises(mcp_tasks.Fault) as got:
                tasks.answer(method, {"taskId": f"job:{rid}:{int(time.time())}"}, CAN, mcp_handoff.Endpoint.told)
            self.assertEqual(got.exception.code, -32602)


class TestWithoutAProcess(unittest.TestCase):
    """What a real job does not do on demand."""
    RID = "20261231-120000-abcd"

    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.jobs = mock.Mock(wait_limit=600, instructions="", p=mock.Mock(hub=Path(top.name), runs=Path(top.name) / "runs"), specs={
            "ccx_show": {"inputSchema": {"properties": {"wait": {"description": "Seconds."}}}}})
        self.tasks = mcp_tasks.Tasks(self.jobs)

    def look(self, age=0, kind="job", about=None):
        task = f"{kind}:{about or self.RID}:{int(time.time()) - age}"
        return self.tasks.answer("tasks/get", {"taskId": task}, CAN, mcp_handoff.Endpoint.told)

    def test_the_client_is_told_to_ask_less_often_later(self):
        self.jobs.call.return_value = {"id": self.RID, "state": "running", "step": "codex is doing the task"}
        self.assertEqual([self.look(age)["pollIntervalMs"] for age in (0, 50, 70, 9000)], [2000, 2000, 10000, 10000])
        self.assertEqual(self.look()["statusMessage"], f"{self.RID} running: codex is doing the task")

    def test_what_may_pass_is_waited_for_and_then_told(self):
        here = self.jobs.p.hub
        for exc, hub, words in ((Unreadable("being written"), here, "being written"), (KeyError("x"), here, "KeyError"),
                                (None, here / "away", "not there now"), (None, here / ("x" * 5000), "not there now")):
            tasks = self.tasks = mcp_tasks.Tasks(self.jobs)
            with self.subTest(exc), mock.patch.object(self.jobs.p, "hub", hub), \
                    mock.patch.object(mcp_tasks.time, "monotonic", return_value=1000.0) as clock:
                self.jobs.call.side_effect, task = exc, f"job:{self.RID}:{int(time.time())}"

                def look():
                    return tasks.answer("tasks/get", {"taskId": task}, CAN, mcp_handoff.Endpoint.told)
                self.assertEqual(look()["status"], "working")
                clock.return_value += 299
                self.assertIn(words, look()["statusMessage"])
                self.jobs.call.side_effect, self.jobs.call.return_value = None, {"id": self.RID, "state": "running"}
                self.jobs.p.hub = here
                self.assertEqual(look()["status"], "working")              # it is back: counted anew from the next time
                self.jobs.call.side_effect, self.jobs.p.hub = exc, hub
                clock.return_value += 200
                self.assertEqual(look()["status"], "working")
                clock.return_value += 300
                end = look()
                self.assertEqual((end["status"], end["result"]["isError"]), ("completed", True))
                self.assertIn(words, data(end["result"])["error"])
        self.jobs.call.side_effect = Rejected("no job")
        with self.assertRaises(mcp_tasks.Fault) as got:
            self.look()
        self.assertEqual(got.exception.code, -32602)

    def test_whatever_is_not_running_ends_the_wait(self):
        for state in mcp_jobs.STATES[1:]:
            self.jobs.call.return_value = {"id": self.RID, "state": state}
            end = self.look()
            self.assertEqual((end["status"], data(end["result"])["state"]), ("completed", state))

    def test_no_news_for_an_hour_is_an_end(self):
        self.jobs.call.return_value = {"upto": "5.6"}
        self.assertEqual(self.look(3500, "news", "5.6")["status"], "working")
        self.assertEqual(self.look(0, "news", "5.6")["pollIntervalMs"], 10000)           # to look at all jobs takes longer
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
