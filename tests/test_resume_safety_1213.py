"""`ccx resume` when the earlier run was cut off: a sub-agent its killed ccx left running (#1213), a run that never had
a session (#1215), two windows resuming at once (#1216), another branch checked out since (#1217). Fake CLIs and a
throwaway hub only; only processes these tests started are ever ended, by their recorded number."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_adapters import AdapterEnv
from test_ccx import FAKES

from ccx import delegate, ledger, sessionguard
from ccx.config import Paths
from ccx.recover import left_running
from ccx.runners import kill_tree, pid_alive, proc_start

ROOT = Path(__file__).resolve().parents[1]
CODEX = ["run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--no-ab"]


def wait_for(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while True:
        got = cond()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.02)


HOLDER = ("import sys, time\n"
          "sys.path.insert(0, sys.argv[1])\n"
          "from pathlib import Path\n"
          "from ccx.config import Paths\n"
          "from ccx import sessionguard\n"
          "sessionguard.hold_session(Paths(Path(sys.argv[2])), sys.argv[3], 'a test holder')\n"
          "print('held', flush=True)\n"
          "time.sleep(60)\n")


class Base(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.pids, self.procs = [], []

    def tearDown(self):
        for pid in self.pids:
            if pid_alive(pid):
                kill_tree(pid)
        for proc in self.procs:
            if proc.poll() is None:
                kill_tree(proc.pid)
            try:
                proc.communicate(timeout=20)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                pass
        wait_for(lambda: not any(pid_alive(x) for x in self.pids), 10)
        super().tearDown()

    def agent_calls(self):
        return [c for c in self.calls() if c.get("agent") and c.get("prompt")]

    def record(self, run_id):
        return ledger.read_record(self.p.runs / run_id / "run.json")

    def holder(self, key):
        """Another process that holds `key` (sessionguard.hold_session) until it is ended."""
        proc = subprocess.Popen([sys.executable, "-c", HOLDER, str(ROOT), str(self.hub), key], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", env=self.env)
        self.procs.append(proc)
        line = proc.stdout.readline().strip()
        self.assertEqual(line, "held", "" if line else proc.communicate(timeout=20)[1])
        return proc


# ------------------------------------------------------------------ #1213
class TestLeftRunning(Base):
    def background(self):
        """A --bg write run whose sub-agent hangs: (run id, its record once the sub-agent and its session are known)."""
        pid_file = self.work.parent / "agent-1213.pid"
        r = self.ccx(*CODEX, "--mode", "write", "--review", "off", "x", "--bg",
                     env={"FAKE_STATUS": "hang", "FAKE_HANG_S": "45", "FAKE_PID": str(pid_file)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]

        def started():
            f = self.p.runs / run_id / "run.json"
            rec = ledger.read_record(f) if f.exists() else {}
            return rec.get("pid") and rec.get("session_id") and pid_file.exists() and rec
        rec = wait_for(started)
        self.assertTrue(rec, "the background run never started its sub-agent")
        self.pids += [rec["ccx_pid"], rec["pid"]]
        os.kill(rec["ccx_pid"], signal.SIGTERM if os.name == "nt" else signal.SIGKILL)    # ccx only, not its tree
        self.assertTrue(wait_for(lambda: not pid_alive(rec["ccx_pid"])))
        self.pids.remove(rec["ccx_pid"])
        self.assertTrue(pid_alive(rec["pid"]), "the sub-agent ended with its ccx")
        return run_id, rec

    def test_resume_refuses_says_how_and_stop_ends_only_that_process(self):
        run_id, rec = self.background()
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        said = r.stdout + r.stderr
        self.assertEqual(r.returncode, 3, said)
        self.assertIn(f"ccx stop {run_id}", said)
        self.assertIn(str(rec["pid"]), said)
        self.assertEqual(len(self.agent_calls()), 1)                     # nothing started beside it
        closed = self.record(run_id)                                   # the sweep closed it, and said so
        self.assertEqual(closed["state"], "interrupted")
        self.assertIn(f"process {rec['pid']}) was still running", closed["error"])
        self.assertIn(f"ccx stop {run_id}", closed["error"])
        self.assertEqual(len(list(self.p.runs.iterdir())), 1)          # the refusal made no run of its own
        out = self.j("stop", run_id)
        self.assertEqual((out["stopped"], out["killed"]), (True, True), out)
        self.assertTrue(wait_for(lambda: not pid_alive(rec["pid"])))
        self.assertEqual(self.record(run_id)["state"], "interrupted")  # stop changed nothing in the closed record
        again = self.j("resume", run_id, "go on", "--review", "off")
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", rec["session_id"]])

    def test_stop_on_a_closed_run_with_nothing_left_running_is_as_before(self):
        run_id = self.j(*CODEX, "x")["run_id"]
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout)["why"], "not running: nothing to stop")


class TestLeftRunningRules(Base):
    """recover.left_running on records made by hand, the live process being one this test started."""
    def live(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.procs.append(proc)
        return proc.pid

    def closed(self, rec, by):
        d = self.p.runs / rec["run_id"]
        d.mkdir(parents=True)
        ledger.write_record(d, rec)
        if by:
            self.assertTrue(ledger.claim_final(d, by))
        return d

    def rec(self, pid, **kw):
        import socket
        return {"run_id": "20261216-000000-aaaa", "state": "interrupted", "pid": pid, "host": socket.gethostname(),
                "ccx_pid": 2 ** 30, "child": Path(sys.executable).name, "session_id": "s1", **kw}

    def test_the_recorded_process_closed_by_the_sweep_counts(self):
        pid = self.live()
        start = proc_start(pid)
        d = self.closed(self.rec(pid, **({"pid_start": start} if start else {})), "sweep")
        self.assertEqual(left_running(self.record(d.name), d), pid)

    def test_a_number_now_held_by_another_process_does_not(self):
        pid = self.live()
        other = proc_start(os.getpid())
        if not proc_start(pid) or not other:
            pytest.skip("no process start reader on this platform")
        d = self.closed(self.rec(pid, pid_start=other), "sweep")    # recorded: someone else's start
        self.assertIsNone(left_running(self.record(d.name), d))

    def test_a_run_its_own_ccx_closed_or_another_machine_does_not(self):
        pid = self.live()
        d = self.closed(self.rec(pid, state="finished"), "run")
        self.assertIsNone(left_running(self.record(d.name), d))
        self.assertIsNone(left_running({**self.rec(pid), "host": "another-machine"}, d))
        self.assertIsNone(left_running({**self.rec(pid), "state": "running", "ccx_pid": os.getpid()}, d))

    def test_a_process_that_ended_does_not(self):
        pid = self.live()
        d = self.closed(self.rec(pid), "sweep")
        kill_tree(pid)
        self.assertTrue(wait_for(lambda: not pid_alive(pid)))
        self.assertIsNone(left_running(self.record(d.name), d))


# ------------------------------------------------------------------ #1215
class TestNoSessionToContinue(Base):
    def without_session(self, keep_brief=True):
        run_id = self.j(*CODEX, "--mode", "write", "--review", "off", "BUILD-THE-PARSER")["run_id"]
        d = self.p.runs / run_id
        rec = self.record(run_id)
        rec.update(session_id=None, state="interrupted", kind="interrupted")       # as if cut off before it began
        ledger.write_record(d, rec)
        if not keep_brief:
            (d / "brief.md").unlink()
        return run_id

    def test_a_new_session_gets_the_task_and_the_receipt_says_so(self):
        run_id = self.without_session()
        out = self.j("resume", run_id, "AND-ITS-TESTS", "--review", "off")
        argv, prompt = self.agent_calls()[-1]["argv"], self.agent_calls()[-1]["prompt"]
        self.assertNotIn("resume", argv[:2])                                      # a new session, not a resumed one
        self.assertIn("BUILD-THE-PARSER", prompt)
        self.assertIn("AND-ITS-TESTS", prompt)
        self.assertIn(run_id, out["fresh_session"])
        self.assertIn("new session", out["recap"])
        new = self.record(out["run_id"])
        self.assertEqual((new["resumed_from"], new["resume_chain"]), (run_id, 1))
        # cut off again before its session: the next resume still finds the task, in this run's own brief.md
        new.update(session_id=None, state="interrupted")
        ledger.write_record(self.p.runs / out["run_id"], new)
        self.j("resume", out["run_id"], "THIRD", "--review", "off")
        self.assertIn("BUILD-THE-PARSER", self.agent_calls()[-1]["prompt"])

    def test_without_the_task_text_it_refuses_and_says_how_to_start_again(self):
        run_id = self.without_session(keep_brief=False)
        before = sorted(x.name for x in self.p.runs.iterdir())
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("ccx run --to codex --mode write", r.stdout)
        self.assertEqual(len(self.agent_calls()), 1)
        self.assertEqual(sorted(x.name for x in self.p.runs.iterdir()), before)      # no run folder made

    def test_words_that_already_hold_the_task_are_not_doubled(self):
        task = "BUILD-THE-PARSER"
        d = self.p.runs / "r1"
        d.mkdir(parents=True)
        (d / "brief.md").write_text(task, encoding="utf-8")
        text = delegate._restart_brief(self.p, {"run_id": "r1"}, "Resume the piece.\n\n" + task)
        self.assertEqual(text.count(task), 1)
        self.assertIn(delegate.RESTART_NOTE.format(run_id="r1"), text)


# ------------------------------------------------------------------ #1216
class TestOneAtATime(Base):
    def test_a_hold_ends_with_its_process(self):
        holder = self.holder("s-1216")
        self.assertIn("another ccx (process", sessionguard.held_elsewhere(self.p, "s-1216"))
        with pytest.raises(sessionguard.SessionHeld):
            sessionguard.hold_session(self.p, "s-1216", "test")
        holder.kill()                                         # as a crash: no clean-up runs
        holder.communicate(timeout=20)
        self.assertIsNone(sessionguard.held_elsewhere(self.p, "s-1216"))
        release = sessionguard.hold_session(self.p, "s-1216", "test")
        again = sessionguard.hold_session(self.p, "s-1216", "test")     # the same process: held once
        again()
        release()
        release()                                                       # letting go twice is harmless
        self.assertIsNone(sessionguard.held_elsewhere(self.p, "s-1216"))

    def test_resume_and_bg_resume_refuse_while_another_process_holds_it_and_auto_continue_starts_anew(self):
        lead = {"CCX_LEAD_SESSION": "lead-1216", "CCX_NO_AUTO_ARCHIVE": "1"}
        first = self.j(*CODEX, "x", env=lead)["run_id"]
        holder = self.holder(self.record(first)["session_id"])
        for extra in ([], ["--bg"]):
            r = self.ccx("resume", first, "go on", "--review", "off", *extra)
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn("starting or running a run in that session", r.stdout)
        auto = self.j(*CODEX, "y", env=lead)                         # an automatic continue takes a new session
        self.assertNotIn("continued_from", auto)
        self.assertEqual([w["code"] for w in auto.get("brief_warnings", [])], ["continue_skipped_session_busy"])
        self.assertEqual(len(self.agent_calls()), 2)
        holder.kill()
        holder.communicate(timeout=20)
        self.assertTrue(self.j("resume", first, "go on", "--review", "off")["ok"])     # free again: as before
        self.assertIsNone(sessionguard.held_elsewhere(self.p, self.record(first)["session_id"]))   # let go after


# ------------------------------------------------------------------ #1217
class TestBranch(Base):
    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.work,
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_branch_recorded_and_said_only_when_it_changed(self):
        self.git("init", "-q", "-b", "feature")
        (self.work / "a.py").write_text("base\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        first = self.j(*CODEX, "--mode", "read", "x")
        self.assertEqual(self.record(first["run_id"])["branch"], "feature")
        same = self.j("resume", first["run_id"], "go on", "--review", "off")
        self.assertNotIn("branch_note", same)
        self.git("checkout", "-q", "--detach")
        moved = self.j("resume", same["run_id"], "go on", "--review", "off")
        self.assertEqual(moved["branch_note"], delegate.BRANCH_NOTE.format(was="feature", now="(detached HEAD)"))
        self.assertIn("branch: ", moved["recap"])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "HEAD")      # nothing switched

    def test_outside_git_nothing_is_recorded(self):
        self.assertIsNone(delegate._branch(self.work))
        run_id = self.j(*CODEX, "x")["run_id"]
        self.assertNotIn("branch", self.record(run_id))
