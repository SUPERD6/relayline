"""#1340: a signal is not proof of exit. Exercise the CLI from a temporary working directory."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, ROOT
from test_stop import StopEnv, wait_for

from ccx import delegate, ledger, oslock, recover, runners
from ccx.config import Paths


class TestStopProof(StopEnv):
    def test_abandon_during_final_check_cancels_background_review(self):
        self.check_abandon_review("gpt-6.2-astra", "high")

    def test_abandon_during_in_loop_check_cancels_background_review(self):
        self.check_abandon_review("gpt-6-luna", "low")

    def check_abandon_review(self, model, effort):
        from test_stop_during_check import GATE_SCRIPT

        # Hold both workers open. Release only the check so a normal review exit
        # cannot be mistaken for cancellation by the owner.
        check = self.work.parent / "check"
        review = self.work.parent / "review"
        (self.work / "check.py").write_text(GATE_SCRIPT, encoding="utf-8", newline="")
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        result = self.ccx("run", "--to", "codex", "--model", model, "--effort", effort,
                          "--mode", "write", "--no-fallback", "--no-ab", "--review", "on",
                          "--check", f'"{sys.executable}" check.py "{check}"', "--bg", "write a.py",
                          env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW_GATE": str(review)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rid = json.loads(result.stdout)["run_id"]
        self._bg = [rid]
        reviewer = None
        try:
            self.assertTrue(wait_for(check.with_suffix(".started").exists), "check never started")
            self.assertTrue(wait_for(review.with_suffix(".started").exists), "review never started")
            reviewer = next(r for d in Paths(self.hub).runs.iterdir()
                            if (r := self.record(d.name)).get("label") == f"review:{rid}")
            self.assertTrue(runners.pid_alive(reviewer["pid"]))
            result = self.ccx("stop", rid, "--abandon")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(runners.pid_alive(reviewer["pid"]))
            check.touch()
            self.wait_ccx_exit(reviewer)
            self.assertEqual(self.record(rid)["state"], "abandoned")
            self.assertEqual(self.record(reviewer["run_id"])["state"], "stopped")
            self.assertTrue((self.run_dir(reviewer["run_id"]) / "stop.request").exists())
            self.assertFalse(runners.pid_alive(reviewer["pid"]))
        finally:
            check.touch()
            review.touch()
            if reviewer:
                self.assertTrue(wait_for(lambda: not runners.pid_alive(reviewer["pid"])))

    def test_agent_survives_stop(self):
        # Even a reported success from the OS can leave the agent alive. Simulate that
        # boundary in the CLI subprocess (a real SIGKILL cannot be ignored).
        self.check_unknown("ccx.stop.kill_tree = ccx.stop.end_tree = lambda pid: True")

    def test_unreadable_process_state(self):
        self.check_unknown("ccx.stop.kill_tree = ccx.stop.end_tree = lambda pid: False\n"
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

    def test_abandon_then_stop_the_live_agent(self):
        rid, rec = self.start_agent()
        self.assertEqual(self.ccx("stop", rid, "--abandon").returncode, 0)
        self.assertTrue(runners.pid_alive(rec["pid"]))
        result = self.ccx("stop", rid, "--wait", "4")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["stopped"])
        self.assertFalse(runners.pid_alive(rec["pid"]))
        self.wait_ccx_exit(rec)
        self.assertEqual(self.record(rid)["state"], "abandoned")
        self.assertEqual([r["kind"] for r in self.ledger_rows(rid)], ["abandoned"])


class TestStopRace(StopEnv):
    rid = "20261218-000000-1341"

    def put(self, **fields):
        folder = self.run_dir(self.rid)
        folder.mkdir(parents=True, exist_ok=True)
        ledger.write_record(folder, dict(run_id=self.rid, to="codex", state="running", attempts=[],
                                         ts=time.time(), **fields))
        return folder

    def simulate(self, code):
        self.ccx_entrypoint = self.work / "stop_cli.py"
        self.ccx_entrypoint.write_text(
            f"import sys, runpy\nsys.path.insert(0, {str(ROOT)!r})\n"
            f"import ccx.stop\n{code}\n"
            f"runpy.run_path({str(ROOT / 'ccx.py')!r}, run_name='__main__')\n", encoding="utf-8", newline="")

    def stop_during(self, folder, **update):
        def publish():
            if wait_for((folder / "stop.request").exists, 8):
                ledger.write_record(folder, {**self.record(self.rid), **update})
        writer = threading.Thread(target=publish)
        writer.start()
        try:
            return self.ccx("stop", self.rid, "--wait", "2")
        finally:
            writer.join()

    def test_remote_exit_proved_by_shared_record(self):
        folder = self.put(host="other-machine", pid=123456)
        result = self.stop_during(folder, state="stopped", kind="user_stopped", pid=None)
        self.assertEqual(result.returncode, 0, result.stdout)
        out = json.loads(result.stdout)
        self.assertTrue(out["requested"] and out["stopped"])
        self.assertEqual(out["state"], "stopped")

    def test_remote_timeout_keeps_request(self):
        self.put(host="other-machine", pid=123456)
        result = self.ccx("stop", self.rid, "--wait", "0")
        self.assertEqual(result.returncode, 2)
        out = json.loads(result.stdout)
        self.assertEqual(out["status"], "stop_unknown")
        self.assertTrue(out["requested"])
        self.assertFalse(out["stopped"])
        self.assertIn("123456", out["hint"])
        self.assertIn("ps -p", out["hint"])
        self.assertIn("tasklist", out["hint"])

    def test_pid_appears_while_preparing(self):
        folder = self.put()
        result = self.stop_during(folder, pid=123456, ccx_pid=os.getpid(), host=socket.gethostname())
        self.assertEqual(result.returncode, 0, result.stdout)
        out = json.loads(result.stdout)
        self.assertTrue(out["requested"])
        self.assertFalse(out["stopped"])
        self.assertNotEqual(out.get("status"), "stop_unknown")

    def live_owner(self, probe, others="[]"):
        self.put(ccx_pid=os.getpid(), host=socket.gethostname(), pid=123456)
        self.simulate("ccx.stop.kill_tree = lambda pid: True\n"
                      f"ccx.stop._exited = lambda pid, start: {probe}\n"
                      f"ccx.runners.left_others = lambda pid, start: {others}")
        result = self.ccx("stop", self.rid, "--wait", "0.1")
        return result.returncode, json.loads(result.stdout)

    def test_live_owner_unconfirmed_exit(self):
        code, out = self.live_owner(False)
        self.assertEqual((code, out["status"], out["stopped"]), (2, "stop_unknown", False))
        self.assertEqual(self.record(self.rid)["state"], "running")

    def test_exited_before_owner_finishes_record(self):
        code, out = self.live_owner(True)
        self.assertEqual((code, out["stopped"]), (0, True))
        self.assertEqual(self.record(self.rid)["state"], "running")
        self.assertNotEqual(out.get("status"), "stop_unknown")

    def test_surviving_descendants_are_named(self):
        code, out = self.live_owner(True, "[(234567, 'helper', '2026-12-01')]")
        self.assertEqual((code, out["status"]), (2, "stop_unknown"))
        self.assertEqual(out["left_running"]["others"][0]["pid"], 234567)
        self.assertIn("234567", out["why"])
        self.assertIn("234567", out["hint"])

    def test_pipeline_propagates_unidentified_process_with_or_without_owner(self):
        wid = "w-" + self.rid
        self.put(pipeline={"id": wid}, pid=123456)
        folder = Paths(self.hub).state / "ways" / wid
        folder.mkdir(parents=True)
        progress = dict(task="fake", seats={}, done=[], runs={"build": self.rid}, costs={}, unsettled={},
                        recheck=[], docs={"runs": []}, lead="claude", running={"stage": "build", "run_id": self.rid})
        (folder / "pipeline.json").write_text(json.dumps({"progress": progress, "stages": []}), encoding="utf-8")
        self.simulate("ccx.stop.recover.unjudged_left = lambda rec: rec['pid']")
        for owner in (False, True):
            with self.subTest(owner=owner):
                lock = oslock.take(folder / "run.lock", 0, AssertionError) if owner else None
                try:
                    result = self.ccx("stop", wid, "--wait", "0")
                finally:
                    if lock:
                        oslock.let_go(lock)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                out = json.loads(result.stdout)
                self.assertEqual(out["status"], "stop_unknown")
                self.assertEqual(out["hint"], out["run"]["hint"])
                self.assertFalse(out["stopped"])
                self.assertNotIn("resume", out)
                self.assertEqual(self.record(self.rid)["state"], "running")

    def test_busy_record_lock_does_not_crash_owner(self):
        folder = self.put()

        def busy(path, wait, held):
            raise held()

        with mock.patch.object(oslock, "take", side_effect=busy):
            rec = self.record(self.rid)
            delegate._write_record(folder, {**rec, "session_id": "first"})
            self.assertEqual(self.record(self.rid)["session_id"], "first")
            self.assertTrue(ledger.claim_final(folder, "ccx abandon"))
            delegate._write_record(folder, {**rec, "session_id": "late"})
            self.assertEqual(self.record(self.rid)["session_id"], "first")

    def test_abandon_releases_record_lock_before_accounting(self):
        from ccx.stop import stop
        folder = self.put(current={"agent": "codex", "model": "fake", "rung": "fake", "t0": time.time()})

        def partial(*args, **kw):
            self.assertTrue((folder / "final.lock").exists())
            lock = oslock.take(folder / "record.lock", 0, lambda: AssertionError("still locked"))
            oslock.let_go(lock)
            delegate._write_record(folder, {**self.record(self.rid), "session_id": "late"})
            return {}, None, []

        with mock.patch.object(recover, "_partial", side_effect=partial):
            out = stop(Paths(self.hub), self.rid, abandon=True)
        self.assertEqual(out["state"], "abandoned")
        self.assertNotIn("session_id", self.record(self.rid))

    def test_abandon_in_the_moment_the_agent_starts_leaves_none_that_nobody_can_find(self):
        """Closed after the last look and before the agent's number was written down; one that is on the record already works on."""
        from ccx.stop import stop
        real, began = delegate.execute, []

        def execute(*a, on_start, **kw):
            def started(pid):
                began.append(pid)
                known = on_start(pid) if after else None
                rid = next(d.name for d in Paths(self.hub).runs.iterdir() if d.name not in done)
                self.assertEqual(stop(Paths(self.hub), rid, abandon=True)["state"], "abandoned")
                return known if after else on_start(pid)
            return real(*a, on_start=started, **kw)

        req = delegate.Request(to="codex", caller="claude", brief="change x", cwd=self.work,
                               tier="T1", mode="write", review="off", fallback=False, escalate=False)
        done = set()
        for after in (False, True):
            with self.subTest(after), mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "3" if after else "90"}), \
                    mock.patch.object(delegate, "execute", execute):
                at = time.monotonic()
                rec = delegate.run(req, Paths(self.hub))
                took = time.monotonic() - at
                self.assertFalse(runners.pid_alive(began[-1]))
                self.assertEqual((rec["state"], rec.get("pid")), ("abandoned", began[-1] if after else None))
                self.assertTrue(took >= 3 if after else took < 60, took)
                done.add(rec["run_id"])

    def test_abandon_during_final_checks_skips_learning_and_snapshot(self):
        def abandon(req, p, cfg, record, cwd):
            result = self.ccx("stop", record["run_id"], "--abandon")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        req = delegate.Request(to="codex", caller="claude", brief="change x", cwd=self.work,
                               tier="T1", mode="write", review="off", fallback=False, escalate=False)
        with (mock.patch.dict(os.environ, self.env), mock.patch.object(delegate, "_namecheck", abandon),
              mock.patch.object(delegate.learn, "record_outcomes") as learn,
              mock.patch.object(delegate, "mark_run_end") as mark):
            rec = delegate.run(req, Paths(self.hub))
        self.assertEqual(rec["state"], "abandoned")
        learn.assert_not_called()
        mark.assert_not_called()
