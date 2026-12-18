"""#1340: a signal is not proof of exit. Exercise the CLI from a temporary working directory."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from test_ccx import FAKES, ROOT
from test_stop import StopEnv, wait_for

from ccx import ledger, runners


class TestStopProof(StopEnv):
    def test_agent_survives_stop(self):
        # Even a reported success from the OS can leave the agent alive. Simulate that
        # boundary in the CLI subprocess (a real SIGKILL cannot be ignored).
        self.check_unknown("ccx.stop.kill_tree = lambda pid: True")

    def test_unreadable_process_state(self):
        self.check_unknown("ccx.stop.kill_tree = lambda pid: False\n"
                           "def denied(pid, start): raise PermissionError\n"
                           "ccx.stop._exited = denied")

    def test_unidentified_process_is_not_closed_by_cli(self):
        self.check_unknown("ccx.runners.proc_start = lambda pid: None")

    def check_unknown(self, simulate):
        child = subprocess.Popen([sys.executable, str(FAKES / "fake_codex.py"), "exec"],
                                 cwd=self.work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 env={**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "90"},
                                 **runners.group_flags())
        try:
            rid = "20261218-000000-1340"
            folder = self.run_dir(rid)
            folder.mkdir(parents=True)
            ledger.write_record(folder, dict(run_id=rid, to="codex", state="running", attempts=[],
                                             pid=child.pid, pid_start=runners.proc_start(child.pid),
                                             child=Path(sys.executable).name, host=socket.gethostname(), ts=time.time()))
            self.ccx_entrypoint = self.work / "stop_cli.py"
            self.ccx_entrypoint.write_text(
                f"import sys, runpy\nsys.path.insert(0, {str(ROOT)!r})\n"
                f"import ccx.stop\n{simulate}\n"
                f"runpy.run_path({str(ROOT / 'ccx.py')!r}, run_name='__main__')\n", encoding="utf-8", newline="")
            result = self.ccx("stop", rid, "--wait", "0.3")
            out = json.loads(result.stdout)
            self.assertIsNone(child.poll())
            self.assertEqual(out.get("status"), "stop_unknown", out)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(out["stopped"])
            self.assertIn(f"ccx show {rid}", out["hint"])
            self.assertEqual(self.record(rid)["state"], "running")
            self.assertFalse((folder / "final.lock").exists())
            self.assertEqual(self.ledger_rows(rid), [])
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)

    def start_agent(self):
        rid = self.start_bg(FAKE_STATUS="hang", FAKE_HANG_S="8")
        rec = wait_for(lambda: (r := self.record(rid)).get("pid") and r.get("session_id") and r)
        self.assertTrue(rec)
        return rid, rec

    def test_normal_stop(self):
        rid, rec = self.start_agent()
        result = self.ccx("stop", rid)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["stopped"])
        self.assertFalse(runners.pid_alive(rec["pid"]))
        self.assertEqual(self.record(rid)["state"], "stopped")

    def test_abandon_leaves_agent_alive_and_keeps_the_final_record(self):
        rid, rec = self.start_agent()
        try:
            result = self.ccx("stop", rid, "--abandon")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            out = json.loads(result.stdout)
            self.assertEqual(out["status"], "abandoned")
            self.assertFalse(out["stopped"] or out["killed"])
            self.assertFalse((self.run_dir(rid) / "stop.request").exists())
            self.assertTrue(runners.pid_alive(rec["pid"]))
            self.assertEqual(self.record(rid)["state"], "abandoned")
            again = self.ccx("stop", rid, "--abandon")
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            self.assertTrue(runners.pid_alive(rec["pid"]))
        finally:
            # Let the fake finish naturally so its owner tries to publish the result.
            # StopEnv.reap also cleans up the recorded PIDs if the run gets stuck.
            self.wait_ccx_exit(rec)
        self.assertEqual(self.record(rid)["state"], "abandoned")
        self.assertEqual([r["kind"] for r in self.ledger_rows(rid)], ["abandoned"])
