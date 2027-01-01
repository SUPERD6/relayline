"""`ccx stop`: the whole process tree goes, the run's own ccx records the stop, `ccx resume` goes on. Fake CLIs only."""
import json
import subprocess
import sys
import time

from _own_procs import began_before, end_own, still_runs, written
from test_ccx import FAKES, Env, held_for_a_moment

from ccx import ledger
from ccx.config import Paths
from ccx.cliparts import Invocation
from ccx.runners import execute, group_flags, kill_tree, pid_alive, proc_start
from ccx.stop import stop


def wait_for(pred, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.1)
    return pred()


class StopEnv(Env):
    def run_dir(self, run_id):
        return self.hub / "ccx" / "runs" / run_id

    def record(self, run_id):
        f = self.run_dir(run_id) / "run.json"
        return ledger.read_record(f) if f.exists() else {}

    def ledger_rows(self, run_id):
        return [r for r in ledger.rows(Paths(self.hub)) if r.get("run_id") == run_id and not r.get("type")]

    def wait_ccx_exit(self, rec):
        """A background run's ccx writes the final run.json first and the ledger row after, and `ccx stop` returns on the
        first (#950): the ledger is only settled once that process has exited. Waiting for the exit, not for a row,
        keeps "exactly one row" a real check: no second one can arrive later."""
        pid = rec.get("ccx_pid")
        self.assertTrue(pid, "the record has no ccx_pid: nothing to wait for")    # pid_alive(None) is just False
        self.assertTrue(wait_for(lambda: not still_runs(pid, rec.get("ccx_start")), 20), "the run's ccx did not exit")

    def start_bg(self, **env):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                     "--no-ab", "--bg", "--again", "implement x", env=env)     # some tests want several of it
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]
        self._bg = [*getattr(self, "_bg", []), run_id]
        return run_id

    def tearDown(self):
        for run_id in getattr(self, "_bg", []):    # before the temp folder goes (cleanups run after it)
            self.reap(run_id)
        for i in range(20):
            try:
                super().tearDown()
                return
            except OSError as exc:       # Windows lets go of a dead process's cwd a moment later
                if i == 19 or not held_for_a_moment(exc):
                    raise
                time.sleep(0.25)

    def reap(self, run_id):
        """Let the background ccx finish before the temp folder goes (Windows can't delete a process's cwd)."""
        rec = self.record(run_id)
        if not wait_for(lambda: not still_runs(rec.get("ccx_pid"), rec.get("ccx_start")), 15):
            end_own(rec.get("ccx_pid"), rec.get("ccx_start"))
        end_own(rec.get("pid"), rec.get("pid_start"))     # it may have ended, and its number be someone else's
        wait_for(lambda: not still_runs(rec.get("ccx_pid"), rec.get("ccx_start")) and
                 not still_runs(rec.get("pid"), rec.get("pid_start")), 10)


class TestStop(StopEnv):
    def test_stop_kills_the_tree_and_the_run_records_it_then_resume(self):
        gc = self.work.parent / "grandchild.pid"
        run_id = self.start_bg(FAKE_STATUS="hang", FAKE_HANG_S="90", FAKE_GRANDCHILD=str(gc))
        rec = wait_for(lambda: (r := self.record(run_id)).get("pid") and r.get("session_id") and written(gc) and r)
        self.assertTrue(rec, "the run never started")
        self.assertTrue(pid_alive(rec["ccx_pid"]))
        gpid = int(written(gc))
        self.assertTrue(pid_alive(gpid))
        began = proc_start(gpid)
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["state"], out["kind"], out["closed_by"]), ("stopped", "user_stopped", "its own ccx process"))
        self.assertEqual(out["resume"], f"ccx resume {run_id}")
        self.assertTrue(wait_for(lambda: not still_runs(gpid, began), 10), "the grandchild survived")
        self.assertTrue(wait_for(lambda: not still_runs(rec["pid"], rec.get("pid_start")), 10))
        rec = self.record(run_id)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("stopped", "user_stopped", False))
        self.assertEqual([a["kind"] for a in rec["attempts"]], ["user_stopped"])
        self.wait_ccx_exit(rec)
        rows = self.ledger_rows(run_id)
        self.assertEqual([x["kind"] for x in rows], ["user_stopped"])          # one row, written by the run itself
        # nothing to learn from a stop
        self.assertFalse((self.hub / "ccx" / "routing-state.json").exists() and
                         "gpt-6-luna" in (self.hub / "ccx" / "routing-state.json").read_text(encoding="utf-8"))
        r = self.ccx("resume", run_id, "go on", env={"FAKE_STATUS": "done"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[:3], ["exec", "resume", rec["session_id"]])

    def test_stop_twice_and_on_a_finished_run_does_nothing(self):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "x")
        run_id = json.loads(r.stdout)["run_id"]
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 2)
        out = json.loads(r.stdout)
        self.assertEqual((out["stopped"], out["state"]), (False, "finished"))
        self.assertFalse((self.run_dir(run_id) / "stop.request").exists())

    def _parent_gone_stop(self, readable):
        """A run whose ccx is gone and whose sub-agent still runs, then `ccx stop` (#1240, #1272). readable: the start of
        the process is readable and matches the record (ended with its tree); else it cannot be read (macOS, which has no
        reader, or a failed read: runners.proc_start is None): the number is only named, nothing is ended. Both run
        on every system: the readers are patched in this process (a ccx started as a process could not be told to)."""
        import socket
        from unittest import mock
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], **group_flags())
        try:
            run_id = "20261025-000000-dead"
            d = self.run_dir(run_id)
            d.mkdir(parents=True)
            start = "nt:fake-start" if readable else None   # `nt:` is compared as text on any system (_start_matches)
            ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "running", "attempts": [],
                                    "session_id": "thread-x", "pid": child.pid, "ccx_pid": dead.pid,
                                    "host": socket.gethostname(), **({"pid_start": start} if start else {}),
                                    "child": "python.exe" if sys.platform == "win32" else "python", "ts": time.time()})
            with mock.patch("ccx.runners.proc_start", lambda pid: start):
                out = stop(Paths(self.hub), run_id, wait=1)
                self.assertEqual((out["kind"], out["killed"]), ("user_stopped", readable), out)
                self.assertIn("gone", out["closed_by"])
                rec = self.record(run_id)
                self.assertEqual((rec["state"], rec["kind"]), ("stopped", "user_stopped"))   # closed either way
                if readable:
                    self.assertTrue(out["stopped"])
                    self.assertEqual(out["resume"], f"ccx resume {run_id}")
                    self.assertNotIn("left_running", out)
                    self.assertTrue(wait_for(lambda: child.poll() is not None, 10))
                else:
                    self.assertFalse(out["stopped"])         # a process that may be the sub-agent was left running
                    self.assertNotIn("resume", out)
                    self.assertEqual(out["left_running"],
                                     {"pid": child.pid, "recorded_command": rec["child"], "ended": False})
                    self.assertIn(f"process {child.pid} was still running", out["why"])
                    self.assertIn("ends nothing", out["why"])
                    self.assertIsNone(child.poll(), "ccx ended a process it could not identify")
                self.assertEqual(len(self.ledger_rows(run_id)), 1)
                out = stop(Paths(self.hub), run_id, wait=1)             # again: nothing more happens
                self.assertFalse(out["stopped"])
                self.assertEqual(len(self.ledger_rows(run_id)), 1)
        finally:
            if child.poll() is None:
                kill_tree(child.pid)
                child.kill()
                child.wait()

    def test_parent_gone_stop_closes_the_record_itself(self):
        self._parent_gone_stop(readable=True)

    def test_parent_gone_stop_with_unreadable_start_closes_the_record_and_ends_nothing(self):
        self._parent_gone_stop(readable=False)

    def test_stop_as_it_finishes_keeps_the_result(self):
        # the stop request lands just as the sub-agent finished: its finished work is kept, nothing is lost
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "x",
                     env={"FAKE_STOP_AT_END": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["status"], "done", out)
        rec = self.record(out["run_id"])
        self.assertEqual((rec["state"], rec["kind"], rec["stop_requested"]), ("finished", "ok", True))
        # #828: no check and no review yet: the run stands as it was, but no review starts and auto-merge refuses
        self.assertNotIn("review", rec)
        self.assertIn("stop", rec["review_skip"]["stopped"])
        self.assertEqual([c for c in self.calls() if c["agent"] == "claude"], [])
        from ccx import automerge
        m = automerge.merge(Paths(self.hub), out["run_id"], {"level": "L2", "auto_merge": True}, {})
        self.assertTrue(any("stop was requested" in w for w in m["why_not"]), m["why_not"])
        self.assertEqual(len(self.ledger_rows(out["run_id"])), 1)

    def test_stop_and_the_run_closing_at_once_write_one_ledger_row(self):
        # `ccx stop` took the final lock first (it thought the run's ccx was gone): the run writes no second row
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "x",
                     env={"FAKE_STOP_AT_END": "lock"})
        run_id = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.ledger_rows(run_id), [])
        d = self.run_dir(run_id)
        self.assertFalse(ledger.claim_final(d, "again"))
        d2 = self.run_dir("other")
        d2.mkdir(parents=True)
        self.assertTrue(ledger.claim_final(d2, "first"))
        self.assertFalse(ledger.claim_final(d2, "second"))


class TestTreeKill(StopEnv):
    def test_timeout_kills_the_grandchild_too_and_does_not_hang(self):
        gc = self.work.parent / "gc.pid"
        inv = Invocation(argv=[sys.executable, str(FAKES / "fake_codex.py"), "exec"], stdin="x", cwd=self.work)
        env = {**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "60", "FAKE_GRANDCHILD": str(gc)}
        t0 = time.time()
        oc, _, _ = execute("codex", inv, 3, env)
        self.assertLess(time.time() - t0, 30)             # the grandchild holds stdout open: without the tree kill
        self.assertEqual(oc.kind, "timeout")              # this waited its whole 120 s
        gpid, when = int(written(gc)), gc.stat().st_mtime
        self.assertTrue(wait_for(lambda: not (pid_alive(gpid) and began_before(gpid, when)), 10))

    def test_stop_file_stops_a_run_without_ccx_stop(self):
        # e.g. `ccx stop` ran on another machine sharing the hub: the run's own ccx sees the request
        sf = self.work.parent / "stop.request"
        inv = Invocation(argv=[sys.executable, str(FAKES / "fake_codex.py"), "exec"], stdin="x", cwd=self.work)
        env = {**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "60"}
        pids = []
        import threading
        threading.Timer(1.5, lambda: sf.write_text("{}")).start()
        t0 = time.time()
        oc, so, _ = execute("codex", inv, 120, env, on_start=pids.append, stop_file=sf)
        self.assertLess(time.time() - t0, 30)
        self.assertEqual(oc.kind, "user_stopped")
        self.assertIn("thread.started", so)
        self.assertEqual(len(pids), 1)
