"""Runs cut off part way: `ccx stop` on a record still `running` whose ccx process is gone (#1233), what a sub-agent
that disappeared spent (#1214; a stopped Claude run's transcript is #818's, in test_recover), and the processes a
sub-agent left in its process group when it ended itself (#1236). Fake CLIs and a throwaway hub only; only processes
these tests started are ever ended, by their recorded number."""
import json
import os
import signal
import subprocess
import sys
from unittest import mock

import pytest

import test_resume_safety_1213 as t13
from ccx import learn, ledger, stop
from ccx.recover import left_running
from ccx.runners import _proc_scan_unavailable, pid_alive, proc_start, unreaped

CLAUDE = ["run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low", "--no-ab"]
LINUX = sys.platform.startswith("linux")
wait_for = t13.wait_for


# ------------------------------------------------------------------ #1233
class TestStopWhileRecordSaysRunning(t13.Base):
    """The run's ccx process was killed and nothing has closed its record yet (no sweep ran): it still says `running`."""
    def ccx_gone(self):
        run_id, rec = t13.TestLeftRunning.background(self)
        self.assertEqual(self.record(run_id)["state"], "running")
        return run_id, rec

    def test_a_number_whose_start_cannot_be_checked_is_named_not_ended(self):
        run_id, rec = self.ccx_gone()
        with mock.patch("ccx.runners.proc_start", return_value=None):      # unreadable, or a record that kept no start
            out = stop.stop(self.p, run_id, 1)
        self.assertFalse(out["killed"], out)
        self.assertTrue(pid_alive(rec["pid"]), "a number ccx could not check was ended")
        self.assertEqual((out["state"], out["kind"]), ("stopped", "user_stopped"))   # the record is closed as before
        self.assertIn(f"--not-agent {rec['pid']}", out["why"])
        self.assertIn(f"process {rec['pid']} was still running", out["why"])
        # #1240 review: not called stopped (exit 2) and no `resume` that would be refused, the same as a second stop
        self.assertFalse(out["stopped"])
        self.assertNotIn("resume", out)
        with mock.patch("ccx.runners.proc_start", return_value=None):
            again = stop.stop(self.p, run_id, 1)
        self.assertEqual((again["stopped"], again["killed"], "resume" in again), (False, False, False), again)
        self.assertIn(f"--not-agent {rec['pid']}", again["why"])
        self.assertTrue(pid_alive(rec["pid"]))

    def test_the_recorded_process_with_its_start_is_ended_as_before(self):
        run_id, rec = self.ccx_gone()
        if not rec.get("pid_start"):
            pytest.skip("no process start reader on this platform")
        out = stop.stop(self.p, run_id, 1)
        self.assertEqual((out["killed"], out["state"]), (True, "stopped"), out)
        self.assertTrue(wait_for(lambda: not pid_alive(rec["pid"]) or unreaped(rec["pid"])))


class TestStopOnARecordItDoesNotJudge(t13.Base):
    """#1240 review: a `running` record with its ccx gone that left_running does not judge (no `host`: an older
    version's; older than 14 days): its number still runs, so `ccx stop` names it and ends nothing."""
    def live(self):
        return t13.TestLeftRunningRules.live(self)

    def stop_it(self, **kw):
        pid = self.live()
        rec = t13.TestLeftRunningRules.rec(self, pid, state="running", **kw)
        d = t13.TestLeftRunningRules.closed(self, rec, None)
        out = stop.stop(self.p, d.name, 1)
        self.assertFalse(out["killed"], out)
        self.assertFalse(out["stopped"])
        self.assertIn(f"process {pid} still runs and may be its sub-agent", out["why"])
        self.assertTrue(pid_alive(pid))

    def test_a_record_without_host(self):
        self.stop_it(host=None)

    def test_a_record_older_than_14_days(self):
        import time
        self.stop_it(ts=time.time() - 15 * 86400)


# ------------------------------------------------------------------ #1214
class TestWhatALostSubAgentSpent(t13.Base):
    def row(self, run_id):
        return next(r for r in ledger.rows(self.p) if r.get("run_id") == run_id and not r.get("type"))

    def test_nothing_read_back_is_unknown_not_free_and_stats_list_it(self):
        r = self.ccx(*t13.CODEX, "--mode", "write", "--review", "off", "--no-escalate", "--no-fallback", "x",
                     env={"FAKE_STATUS": "vanish"})
        run_id = json.loads(r.stdout)["run_id"]
        a = self.record(run_id)["attempts"][0]
        self.assertEqual(a["kind"], "error", a)
        self.assertIsNone(a["ae_usd"], f"recorded as free: {a}")
        self.assertTrue(learn.cost_unknown(a))
        self.assertEqual(self.row(run_id).get("ae_unknown"), 1)
        mine = next(s for s in ledger.stats(self.p) if s["agent"] == "codex")
        self.assertEqual(mine["cost_unknown_runs"], 1)
        table = self.ccx("stats").stdout
        self.assertIn("cost_unknown_runs", table)
        summary = json.loads(self.ccx("stats", "--summary").stdout)
        self.assertEqual(summary["spend"]["runs_cost_unknown"], 1)

    def test_claude_that_disappeared_counts_its_transcript_not_the_stream(self):
        r = self.ccx(*CLAUDE, "--review", "off", "--no-escalate", "--no-fallback", "x",
                     env={"FAKE_STATUS": "vanish", "FAKE_TRANSCRIPT_OUT": "1380"})
        a = self.record(json.loads(r.stdout)["run_id"])["attempts"][0]
        self.assertEqual((a["kind"], a["usage"].get("output_tokens")), ("error", 1380), a)
        self.assertIsNotNone(a["ae_usd"])

    def test_claude_that_disappeared_without_a_transcript_is_unknown_above_what_its_stream_shows(self):
        r = self.ccx(*CLAUDE, "--review", "off", "--no-escalate", "--no-fallback", "x", env={"FAKE_STATUS": "vanish"})
        a = self.record(json.loads(r.stdout)["run_id"])["attempts"][0]
        self.assertEqual(a["kind"], "error", a)
        # input and cache as the stream has them; its output (300) is a placeholder, so 0: a known lower bound
        self.assertEqual(a["usage"], {"input_tokens": 10, "cache_write_tokens": 2000, "cache_write_1h_tokens": 0,
                                      "cached_input_tokens": 5000, "output_tokens": 0})
        self.assertGreater(a["ae_usd"], 0)
        self.assertTrue(a["usage_partial"])
        self.assertTrue(learn.cost_unknown(a))

    def test_an_error_the_cli_itself_explained_is_not_unknown(self):
        r = self.ccx(*t13.CODEX, "--review", "off", "--no-escalate", "--no-fallback", "x",
                     env={"FAKE_STATUS": "api_error"})
        a = self.record(json.loads(r.stdout)["run_id"])["attempts"][0]
        self.assertEqual((a["kind"], a["ae_usd"]), ("error", 0.0), a)        # an API 400 at once: nothing spent
        self.assertFalse(learn.cost_unknown(a))


# ------------------------------------------------------------------ #1236
GROUP = ("import subprocess, sys, time\n"
         "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
         "print(c.pid, flush=True)\n"
         "time.sleep(60)\n")


@pytest.mark.skipif(not LINUX, reason="a process group's members are read from Linux's /proc")
class TestWhatTheSubAgentLeftInItsGroup(t13.Base):
    def setUp(self):
        super().setUp()
        why = _proc_scan_unavailable()
        if why:
            pytest.skip(f"/proc cannot be read as ours here: {why}")

    def leader(self):
        """A process group as ccx starts a sub-agent's (start_new_session), whose leader started a child that stays in
        it: (the leader's Popen, the child's pid)."""
        proc = subprocess.Popen([sys.executable, "-c", GROUP], stdout=subprocess.PIPE, text=True,
                                start_new_session=True)
        self.procs.append(proc)
        child = int(proc.stdout.readline())
        self.pids.append(child)
        return proc, child

    def closed(self, pid, **kw):
        return t13.TestLeftRunningRules.closed(self, t13.TestLeftRunningRules.rec(self, pid, **kw), "sweep")

    def test_a_leader_ended_but_not_reaped_with_its_child_running_is_sure_and_stop_ends_the_child(self):
        proc, child = self.leader()
        start = proc_start(proc.pid)
        self.assertTrue(start)
        d = self.closed(proc.pid, pid_start=start)
        os.kill(proc.pid, signal.SIGKILL)               # the leader only, not its group; not waited for: a zombie
        self.assertTrue(wait_for(lambda: unreaped(proc.pid)))
        self.assertTrue(pid_alive(child))
        self.assertEqual(left_running(self.record(d.name), d), (proc.pid, True))
        out = stop.stop(self.p, d.name, 1)
        self.assertTrue(out["killed"], out)
        self.assertTrue(wait_for(lambda: not pid_alive(child) or unreaped(child)))

    def test_a_leader_gone_with_its_child_running_is_named_not_ended(self):
        proc, child = self.leader()
        d = self.closed(proc.pid, pid_start=proc_start(proc.pid))
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)                           # reaped: its number now only names the group
        self.assertFalse(pid_alive(proc.pid))
        self.assertTrue(pid_alive(child))
        self.assertEqual(left_running(self.record(d.name), d), (proc.pid, False))
        out = stop.stop(self.p, d.name, 1)
        self.assertFalse(out["killed"], out)
        self.assertIn(f"--not-agent {proc.pid}", out["why"])
        self.assertTrue(pid_alive(child))

    def test_a_running_record_whose_ccx_is_gone_is_judged_the_same(self):
        proc, child = self.leader()
        start = proc_start(proc.pid)
        d = t13.TestLeftRunningRules.closed(
            self, t13.TestLeftRunningRules.rec(self, proc.pid, state="running", pid_start=start), None)
        os.kill(proc.pid, signal.SIGKILL)               # a zombie: its start can still be read
        self.assertTrue(wait_for(lambda: unreaped(proc.pid)))
        out = stop.stop(self.p, d.name, 1)
        self.assertEqual((out["killed"], out["stopped"]), (True, True), out)
        self.assertTrue(wait_for(lambda: not pid_alive(child) or unreaped(child)))

    def test_a_group_with_nothing_left_running_is_ended(self):
        proc, child = self.leader()
        d = self.closed(proc.pid, pid_start=proc_start(proc.pid))
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)
        os.kill(child, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not pid_alive(child) or unreaped(child)))
        self.assertIsNone(left_running(self.record(d.name), d))

    def test_resume_and_stop_after_the_sub_agent_itself_ended(self):
        """End to end: ccx killed, then the sub-agent's own process; the tool process it started keeps running."""
        gc_file = self.work.parent / "grandchild-1236.pid"
        pid_file = self.work.parent / "agent-1236.pid"
        r = self.ccx(*t13.CODEX, "--mode", "write", "--review", "off", "x", "--bg",
                     env={"FAKE_STATUS": "hang", "FAKE_HANG_S": "45", "FAKE_PID": str(pid_file),
                          "FAKE_GRANDCHILD": str(gc_file)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]

        def started():
            f = self.p.runs / run_id / "run.json"
            rec = ledger.read_record(f) if f.exists() else {}
            return rec.get("pid") and rec.get("session_id") and gc_file.exists() and gc_file.read_text() and rec
        rec = wait_for(started)
        self.assertTrue(rec, "the background run never started its sub-agent")
        gc = int(gc_file.read_text())
        self.pids += [rec["ccx_pid"], rec["pid"], gc]
        os.kill(rec["ccx_pid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not pid_alive(rec["ccx_pid"]) or unreaped(rec["ccx_pid"])))
        os.kill(rec["pid"], signal.SIGKILL)                       # the sub-agent's own process, not its group
        self.assertTrue(wait_for(lambda: not pid_alive(rec["pid"]) or unreaped(rec["pid"])))
        self.assertTrue(pid_alive(gc), "the process the sub-agent started ended with it")
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)    # before #1236: resumed beside the process
        self.assertEqual(len(self.agent_calls()), 1)
        out = json.loads(self.ccx("stop", run_id).stdout)
        if out["killed"]:                                       # its leader was never reaped and its start matched
            self.assertTrue(wait_for(lambda: not pid_alive(gc) or unreaped(gc)))
        else:
            self.assertIn(f"--not-agent {rec['pid']}", out["why"])
            self.assertTrue(pid_alive(gc))
