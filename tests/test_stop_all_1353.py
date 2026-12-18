"""#1353: hub-wide dispatch pause and explicit stop of a delegation tree. Fake CLIs only."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from test_ccx import FAKES, ROOT
from test_stop import StopEnv, wait_for

from ccx import ledger, runners
from ccx.config import Paths


class TestStopAll(StopEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("CCX_PARENT_RUN", None)

    def agent(self, **env):
        rid = self.start_bg(FAKE_STATUS="hang", FAKE_HANG_S="60", **env)
        rec = wait_for(lambda: (r := self.record(rid)).get("pid") and r.get("session_id") and r)
        self.assertTrue(rec, rid)
        self.assertTrue(runners.pid_alive(rec["pid"]))
        return rid, rec["pid"]

    def stop_ok(self, *args):
        result = self.ccx("stop", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def dispatch(self):
        return self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "implement x")

    def assert_blocked(self):
        calls = self.calls()
        result = self.dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ccx stop --lift", result.stderr + result.stdout)
        self.assertEqual(self.calls(), calls)

    def test_stop_both(self):
        agents = dict([self.agent(), self.agent()])
        out = self.stop_ok("--all")
        self.assertEqual(out["stop_unknown"], [])
        self.assertEqual(len(out["unreachable"]), 3)
        self.assertCountEqual([r["run_id"] for r in out["stopped"]], agents)
        for row in out["stopped"]:
            self.assertTrue(row["stopped"] and row["closed_by"], row)
            self.assertFalse(runners.pid_alive(agents[row["run_id"]]))
        rid = next(iter(agents))
        self.assertEqual(self.ccx("show", rid).returncode, 0)
        result = self.ccx("resume", rid, "continue")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ccx stop --lift", result.stdout + result.stderr)

    def test_unconfirmed_stays_blocked(self):
        # As in #1340, the OS reports success but leaves this real fake process alive.
        child = subprocess.Popen([sys.executable, str(FAKES / "fake_codex.py"), "exec"],
                                 cwd=self.work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 env={**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "60"},
                                 **runners.group_flags())
        try:
            rid = "20261218-000000-1353"
            folder = self.run_dir(rid)
            folder.mkdir(parents=True)
            ledger.write_record(folder, dict(run_id=rid, to="codex", state="running", attempts=[],
                                             pid=child.pid, pid_start=runners.proc_start(child.pid),
                                             child=Path(sys.executable).name, host=socket.gethostname(), ts=time.time()))
            self.ccx_entrypoint = self.work / "stop_cli.py"
            self.ccx_entrypoint.write_text(
                f"import sys, runpy\nsys.path.insert(0, {str(ROOT)!r})\nimport ccx.stop\nfrom ccx.config import paths\n"
                "def fail(pid):\n"
                "    assert ccx.stop.dispatch_mark(paths()).exists()\n    return True\n"
                "ccx.stop.kill_tree = fail\n"
                f"runpy.run_path({str(ROOT / 'ccx.py')!r}, run_name='__main__')\n", encoding="utf-8", newline="")
            result = self.ccx("stop", "--all", "--wait", "0.2")
            self.assertNotEqual(result.returncode, 0)
            out = json.loads(result.stdout)
            self.assertEqual(out["stopped"], [])
            row, = out["stop_unknown"]
            self.assertEqual((row["run_id"], row["status"]), (rid, "stop_unknown"))
            self.assertIn(f"ccx show {rid}", row["hint"])
            self.assertIsNone(child.poll())
            self.assert_blocked()
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)

    def test_refuses_in_new_process_until_lift(self):
        self.stop_ok("--all")
        self.assert_blocked()
        rid = self.start_bg()
        rec = wait_for(lambda: (r := self.record(rid)).get("state") == "finished" and r)
        self.assertTrue(rec)
        self.assertEqual(rec["kind"], "refused")
        self.assertIn("ccx stop --lift", rec["error"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.ccx("q", "ls").returncode, 0)
        self.assertNotEqual(self.ccx("stop", "--lift", stdin="yes\n").returncode, 0)
        self.assertNotEqual(self.ccx("stop", "--lift", "--yes", env={"CCX_DEPTH": "1"}).returncode, 0)
        self.assert_blocked()
        self.stop_ok("--lift", "--yes")
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.calls())

    def test_parent_stops_only_its_children(self):
        tiers = Paths(self.hub).user_tiers
        tiers.parent.mkdir(parents=True, exist_ok=True)
        tiers.write_text("[defaults]\nmax_depth = 2\n", encoding="utf-8", newline="")
        parent, pid = self.agent()
        child, child_pid = self.agent(CCX_DEPTH="1", CCX_PARENT_RUN=parent)
        other, other_pid = self.agent()
        try:
            out = self.stop_ok(parent)
            self.assertTrue(out["stopped"])
            self.assertFalse(runners.pid_alive(pid))
            row, = out["children"]
            self.assertEqual(row["run_id"], child)
            self.assertTrue(row["stopped"] and row["closed_by"], row)
            self.assertFalse(runners.pid_alive(child_pid))
            self.assertTrue(runners.pid_alive(other_pid))
        finally:
            self.ccx("stop", child)
            self.ccx("stop", other)

    def test_mixed_results_and_repeat_stop(self):
        rid, pid = self.agent()
        remote = "20261218-000001-1353"
        folder = self.run_dir(remote)
        folder.mkdir()
        ledger.write_record(folder, dict(run_id=remote, state="running", host="other-machine", pid=12345))
        result = self.ccx("stop", "--all", "--wait", "1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual([r["run_id"] for r in out["stopped"]], [rid])
        self.assertFalse(runners.pid_alive(pid))
        self.assertEqual([r["run_id"] for r in out["stop_unknown"]], [remote])
        self.assertIn("12345", out["stop_unknown"][0]["hint"])
        self.assertTrue((folder / "stop.request").exists())
        again = self.ccx("stop", "--all", "--wait", "0")
        self.assertEqual(again.returncode, 2)
        self.assertEqual(json.loads(again.stdout)["stopped"], [])
        self.assert_blocked()

    def test_remote_request_without_pid_is_not_proof(self):
        rid = "20261218-000002-1353"
        folder = self.run_dir(rid)
        folder.mkdir(parents=True)
        ledger.write_record(folder, dict(run_id=rid, state="running", host="other-machine"))
        result = self.ccx("stop", "--all", "--wait", "0")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        row, = json.loads(result.stdout)["stop_unknown"]
        self.assertTrue(row["requested"])
        self.assertFalse(row["stopped"])
        self.assertIn(f"ccx show {rid}", row["hint"])

    def test_queue_stop_skips_pending_piece(self):
        self.check_queue_stop(all_runs=False)

    def test_all_stops_queue_and_its_piece(self):
        self.check_queue_stop(all_runs=True)

    def check_queue_stop(self, all_runs):
        for title in ("first", "second"):
            r = self.ccx("q", "add", title, "--minutes", "5", "--to", "codex")
            self.assertEqual(r.returncode, 0, r.stderr)
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "run", "--max", "1",
                                 "--from", "claude"], cwd=self.work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "60"},
                                **runners.group_flags())
        try:
            def running():
                q = json.loads(self.ccx("q", "ls", "--long").stdout)
                live = q["items"][0].get("live")
                return live and self.record(live).get("pid") and q

            q = wait_for(running)
            self.assertTrue(q)
            rid = q["items"][0]["live"]
            pid = self.record(rid)["pid"]
            qid = q["runner"]["run_id"]
            if all_runs:
                out = self.stop_ok("--all")
                self.assertCountEqual([r["run_id"] for r in out["stopped"]], [rid, qid])
            else:
                out = self.stop_ok(qid)
                self.assertTrue(out["stopped"], out)
                row, = out["children"]
                self.assertEqual((row["run_id"], row["stopped"]), (rid, True))
            self.assertFalse(runners.pid_alive(pid))
            proc.communicate(timeout=10)
            self.assertEqual(len(self.calls()), 1)
            if all_runs:
                result = self.ccx("q", "run", "--from", "claude")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ccx stop --lift", result.stdout + result.stderr)
                self.assertEqual(len(self.calls()), 1)
            self.assertEqual(json.loads(self.ccx("q", "ls", "--long").stdout)["items"][1]["status"], "todo")
        finally:
            if proc.poll() is None:
                runners.kill_tree(proc.pid)
            proc.communicate(timeout=10)
