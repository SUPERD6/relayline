"""`ccx resume` when the earlier run was cut off: a sub-agent its killed ccx left running (#1213), a run that never had
a session (#1215), two windows resuming at once (#1216), another branch checked out since (#1217). Fake CLIs and a
throwaway hub only; only processes these tests started are ever ended, by their recorded number."""
import errno
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from _own_procs import end_own
from test_adapters import AdapterEnv
from test_ccx import FAKES

from ccx import delegate, ledger, sessionguard
from ccx.config import Paths
from ccx.recover import left_running
from ccx.runners import kill_tree, pid_alive, proc_start

ROOT = Path(__file__).resolve().parents[1]
CODEX = ["run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--no-ab"]


@pytest.mark.parametrize("damaged", ["{", '["7"]', "7", '"text"'])
def test_unreadable_record_cannot_hide_a_busy_session(tmp_path, monkeypatch, damaged):
    p = Paths(tmp_path / "hub")
    # _in_session scans in reverse name order, so it meets the damaged record first.
    (p.runs / "z").mkdir(parents=True)
    (p.runs / "z" / "run.json").write_text(damaged, encoding="utf-8")
    prev = {"run_id": "prev", "session_id": "same"}
    delegate.refuse_if_busy(p, prev)
    (p.runs / "active").mkdir()
    active = {"run_id": "active", "session_id": "same", "state": "running"}
    (p.runs / "active" / "run.json").write_text(json.dumps(active), encoding="utf-8")
    monkeypatch.setattr("ccx.runners.ccx_alive", lambda rec: rec == active)
    with pytest.raises(delegate.SessionBusy, match="run active"):
        delegate.refuse_if_busy(p, prev)


def wait_for(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while True:
        got = cond()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.02)


BARE = ("import sys, time\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "from ccx.config import Paths\n"
        "from ccx import sessionguard\n"
        "f = sessionguard._take(Paths(Path(sys.argv[2])), sys.argv[3], 0)\n"
        "print('held', flush=True)\n"
        "time.sleep(float(sys.argv[4]))\n")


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
        self.pids, self.procs, self.starts = [], [], {}

    def keep(self, *pids):
        """Note processes this test started, with the start each had when noted: tearDown ends one only while it is still
        that process (a number freed meanwhile and taken by someone else is left alone)."""
        for pid in pids:
            self.pids.append(pid)
            self.starts[pid] = proc_start(pid)

    def tearDown(self):
        for pid in self.pids:
            if pid_alive(pid):
                end_own(pid, self.starts.get(pid))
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

    def holder(self, key, script=None, *extra):
        """Another process that holds `key` (sessionguard.hold_session; BARE: the lock alone, for `extra` seconds)
        until it is ended."""
        proc = subprocess.Popen([sys.executable, "-c", script or HOLDER, str(ROOT), str(self.hub), key, *extra],
                                stdout=subprocess.PIPE,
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
        self.keep(rec["ccx_pid"], rec["pid"])
        os.kill(rec["ccx_pid"], signal.SIGTERM if os.name == "nt" else signal.SIGKILL)    # ccx only, not its tree
        self.assertTrue(wait_for(lambda: not pid_alive(rec["ccx_pid"])))
        self.pids.remove(rec["ccx_pid"])
        self.assertTrue(pid_alive(rec["pid"]), "the sub-agent ended with its ccx")
        return run_id, rec

    def test_resume_refuses_says_how_and_stop_ends_only_that_process(self):
        run_id, rec = self.background()
        if not rec.get("pid_start"):
            pytest.skip("no process start reader on this platform: the sub-agent cannot be confirmed")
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

    def test_a_number_that_cannot_be_checked_is_only_named_and_the_person_can_go_on(self):
        run_id, rec = self.background()
        self.ccx("show", run_id)                                       # the sweep closes it
        closed = self.record(run_id)
        closed.pop("pid_start", None)                                  # as a record without it (or macOS) has
        ledger.write_record(self.p.runs / run_id, closed)
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        said = r.stdout + r.stderr
        self.assertEqual(r.returncode, 3, said)
        self.assertIn(f"--not-agent {rec['pid']}", said)
        self.assertIn(f"process {rec['pid']} was still running", said)
        stop = self.ccx("stop", run_id)                                # not sure: ends nothing
        self.assertEqual(stop.returncode, 2, stop.stdout)
        self.assertEqual(json.loads(stop.stdout)["killed"], False)
        self.assertTrue(pid_alive(rec["pid"]))
        self.assertEqual(self.ccx("resume", run_id, "go on", "--review", "off", "--not-agent", "1").returncode, 3)
        out = self.j("resume", run_id, "go on", "--review", "off", "--not-agent", "1", "--not-agent", str(rec["pid"]))
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", rec["session_id"]])

    def test_stop_on_a_closed_run_with_nothing_left_running_is_as_before(self):
        run_id = self.j(*CODEX, "x")["run_id"]
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout)["why"], "not running: nothing to stop")


class TestLeftRunningRules(Base):
    """recover.left_running on records made by hand, the live process being one this test started (on POSIX the
    leader of its own process group, as ccx starts a sub-agent)."""
    def live(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                **({} if os.name == "nt" else {"start_new_session": True}))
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
                "ccx_pid": 2 ** 30, "child": Path(sys.executable).name, "session_id": "s1", "ts": time.time(), **kw}

    def test_the_recorded_process_with_its_start_is_sure(self):
        pid = self.live()
        start = proc_start(pid)
        if not start:
            pytest.skip("no process start reader on this platform")
        d = self.closed(self.rec(pid, pid_start=start), "sweep")
        self.assertEqual(left_running(self.record(d.name), d), (pid, True))

    def test_without_a_start_to_compare_it_is_a_guess_only(self):
        pid = self.live()
        start = proc_start(pid)
        d = self.closed(self.rec(pid, **({"pid_start": start} if start else {})), "sweep")
        with mock.patch("ccx.runners.proc_start", return_value=None):            # as on macOS
            self.assertEqual(left_running(self.record(d.name), d), (pid, False))
        d2 = self.closed(self.rec(pid, run_id="20261216-000000-bbbb"), "sweep")   # a record that kept no start
        self.assertEqual(left_running(self.record(d2.name), d2), (pid, False))

    def test_a_guess_is_never_process_1_this_process_its_parent_or_an_old_record(self):
        d = self.closed(self.rec(os.getpid()), "sweep")
        with mock.patch("ccx.runners.proc_start", return_value=None):
            for pid in (1, os.getpid(), os.getppid()):
                self.assertIsNone(left_running({**self.record(d.name), "pid": pid}, d), pid)
            old = {**self.record(d.name), "pid": self.live(), "ts": time.time() - 15 * 86400}
            self.assertIsNone(left_running(old, d))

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

    def test_resume_names_the_run_asked_for_and_two_numbers_can_be_set_aside(self):
        """Two runs in the session each left a number that cannot be checked; the person resumes a third run of it.
        The hint names that third run (not the one that left the process) and keeps what was already set aside."""
        first, second = self.live(), self.live()
        self.closed(self.rec(first, run_id="20261216-000001-aaaa"), "sweep")
        self.closed(self.rec(second, run_id="20261216-000002-bbbb"), "sweep")
        asked = {"run_id": "20261216-000000-mine", "session_id": "s1"}
        with mock.patch("ccx.runners.proc_start", return_value=None):
            said = []
            for skip in ((), (second,), (second, first)):
                try:
                    delegate.refuse_if_busy(self.p, asked, claims=True, not_agent=skip)
                    said.append(None)
                except delegate.SessionBusy as e:
                    said.append(str(e))
        self.assertIn(f"ccx resume 20261216-000000-mine --not-agent {second}`", said[0])     # newest first
        self.assertIn(f"ccx resume 20261216-000000-mine --not-agent {second} --not-agent {first}`", said[1])
        self.assertNotIn("ccx resume 20261216-000002-bbbb", said[0])
        self.assertIsNone(said[2])                                        # both set aside: nothing left to refuse
        from ccx.cli import build_parser
        a = build_parser().parse_args(["resume", "R", "x", "--not-agent", "5", "--not-agent", "7"])
        self.assertEqual(a.not_agent, [5, 7])

    def test_a_process_that_ended_does_not(self):
        pid = self.live()
        d = self.closed(self.rec(pid), "sweep")
        kill_tree(pid)
        self.procs[-1].wait(timeout=20)          # reaped: on POSIX an unwaited child stays a zombie, still "alive"
        self.assertTrue(wait_for(lambda: not pid_alive(pid)))
        self.assertIsNone(left_running(self.record(d.name), d))

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="zombies are read from Linux's /proc")
    def test_a_sub_agent_that_ended_but_was_never_reaped_does_not(self):
        """As in a container whose process 1 never waits for orphans: the sub-agent ended, its number stays a zombie,
        which os.kill(pid, 0) still answers. Neither the sure nor the guessed kind may keep refusing on it."""
        from ccx.runners import unreaped
        pid = self.live()
        start = proc_start(pid)
        sure = self.closed(self.rec(pid, **({"pid_start": start} if start else {})), "sweep")
        guess = self.closed(self.rec(pid, run_id="20261216-000000-bbbb"), "sweep")
        with mock.patch("ccx.runners.proc_start", return_value=None):
            self.assertEqual(left_running(self.record(guess.name), guess), (pid, False))     # running: refused
        from ccx.runners import _proc_scan_unavailable
        why = _proc_scan_unavailable()
        if why:                       # #1236: skipped only for a reason ccx itself gives, never for unreaped() saying no
            pytest.skip(f"/proc cannot be read as ours here: {why}")
        kill_tree(pid)                                                    # ended, not waited for
        self.assertTrue(wait_for(lambda: unreaped(pid)), "a process ended and not waited for is not seen as a zombie")
        self.assertTrue(pid_alive(pid))                                   # what kept refusing before
        self.assertIsNone(left_running(self.record(sure.name), sure))
        with mock.patch("ccx.runners.proc_start", return_value=None):
            self.assertIsNone(left_running(self.record(guess.name), guess))
        self.procs[-1].wait(timeout=20)
        self.assertFalse(unreaped(pid))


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
        third = self.j("resume", out["run_id"], "THIRD", "--review", "off")
        new = self.record(third["run_id"])
        new.update(session_id=None, state="interrupted")
        ledger.write_record(self.p.runs / third["run_id"], new)
        self.j("resume", third["run_id"], "THIRD", "--review", "off")            # the same words once more
        for words in ("BUILD-THE-PARSER", "AND-ITS-TESTS", "THIRD"):
            self.assertEqual(self.agent_calls()[-1]["prompt"].count(words), 1, words)

    def test_without_the_task_text_it_refuses_and_says_how_to_start_again(self):
        run_id = self.without_session(keep_brief=False)
        before = sorted(x.name for x in self.p.runs.iterdir())
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("ccx run --to codex --mode write", r.stdout)
        self.assertEqual(len(self.agent_calls()), 1)
        self.assertEqual(sorted(x.name for x in self.p.runs.iterdir()), before)      # no run folder made

    def test_a_run_already_started_anew_points_to_that_one(self):
        run_id = self.without_session()
        again = self.j("resume", run_id, "go on", "--review", "off")["run_id"]
        calls = len(self.agent_calls())
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn(f"ccx resume {again}", r.stdout)
        self.assertEqual(len(self.agent_calls()), calls)

    def test_bg_refuses_before_it_detaches_and_its_detached_half_leaves_a_record(self):
        run_id = self.without_session(keep_brief=False)
        before = sorted(x.name for x in self.p.runs.iterdir())
        r = self.ccx("resume", run_id, "go on", "--review", "off", "--bg")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("cannot be read", r.stdout)
        self.assertEqual(sorted(x.name for x in self.p.runs.iterdir()), before)          # nothing detached
        # the detached half, as `--bg` starts it (CCX_RUN_ID, bg.log), meeting the same refusal: a refused record, so
        # `ccx show ID --wait` ends at once
        child = self.p.runs / "20261216-000001-bgbg"
        child.mkdir()
        (child / "bg.log").write_text("", encoding="utf-8")
        r = self.ccx("resume", run_id, "go on", "--review", "off", env={"CCX_RUN_ID": child.name})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        rec = self.record(child.name)
        self.assertEqual((rec["state"], rec["kind"]), ("finished", "refused"))
        self.assertIn("cannot be read", rec["error"])
        self.assertEqual(len(self.agent_calls()), 1)

    def test_words_that_already_hold_the_task_are_not_doubled(self):
        task = "BUILD-THE-PARSER"
        d = self.p.runs / "r1"
        d.mkdir(parents=True)
        (d / "brief.md").write_text(task, encoding="utf-8")
        text = delegate._restart_brief(self.p, {"run_id": "r1"}, "Resume the piece.\n\n" + task)
        self.assertEqual(text.count(task), 1)
        self.assertIn(delegate.RESTART_NOTE.format(run_id="r1"), text)
        (d / "follow-up.md").write_text("AND-DOCS" + "x" * 5000 + "TO-THE-END", encoding="utf-8")
        text = delegate._restart_brief(self.p, {"run_id": "r1"}, f"Resume the piece.\n\n{task}\n\nNOW")
        self.assertEqual([text.count(x) for x in (task, "AND-DOCS", "TO-THE-END")], [1, 1, 1])
        self.assertLess(text.index("AND-DOCS"), text.index("NOW"), "in the order they were asked")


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


    def test_a_short_look_by_another_process_is_waited_out(self):
        holder = self.holder("s-short", BARE, "0.2")             # holds it 0.2 s, as a look does, then ends
        release = sessionguard.hold_session(self.p, "s-short", "test")       # waits up to LOCK_WAIT_S
        release()
        holder.communicate(timeout=20)

    def test_a_holder_that_is_gone_is_not_named(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.communicate(timeout=20)
        key = "s-who"
        holder = self.holder(key, BARE, "60")                    # holds the lock, writes no note of its own
        who = self.p.state / (sessionguard._session_name(key) + ".who")
        who.write_text(json.dumps({"pid": gone.pid, "since": time.time(), "what": "an old run"}), encoding="utf-8")
        said = sessionguard.held_elsewhere(self.p, key)
        self.assertIn("starting or running a run in that session", said)
        self.assertNotIn(str(gone.pid), said)
        self.assertNotIn("an old run", said)
        holder.kill()
        holder.communicate(timeout=20)

    def test_a_file_system_without_locks_is_not_taken_for_a_held_session(self):
        (self.p.state / "session-locks").mkdir(parents=True, exist_ok=True)
        (self.p.state / sessionguard._session_name("s-nolock")).write_bytes(b"0")
        with mock.patch("ccx.oslock.lock_step", side_effect=OSError(errno.ENOLCK, "no locks available")):
            release = sessionguard.hold_session(self.p, "s-nolock", "test")
            self.assertIn("no locks available", release.not_held)
            self.assertIsNone(sessionguard.held_elsewhere(self.p, "s-nolock"))
            release()
        first = self.j(*CODEX, "x")["run_id"]
        support = self.work.parent / "nolock-support"
        support.mkdir()
        (support / "sitecustomize.py").write_text(
            "import errno, sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from ccx import oslock\n"
            "def refuse(f):\n"
            "    raise OSError(errno.ENOLCK, 'no locks available')\n"
            "oslock.lock_step = refuse\n", encoding="utf-8")
        out = self.j("resume", first, "go on", "--review", "off", env={"PYTHONPATH": str(support)})
        self.assertTrue(out["ok"], out)                                        # runs as before this guard
        self.assertIn("no locks available", out["session_not_held"])
        self.assertIn("session not held", out["recap"])

    def test_a_lock_file_that_cannot_be_written_is_not_taken_for_a_held_session(self):
        """A full disk (or a read-only share) while the lock file gets its first byte: nothing is held, the run goes
        on and says so, as on a file system without locks."""
        first = self.j(*CODEX, "x")["run_id"]
        support = self.work.parent / "full-support"
        support.mkdir()
        (support / "sitecustomize.py").write_text(
            "import builtins, errno, sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from ccx import oslock\n"
            "class Full:\n"
            "    def __init__(self, f):\n"
            "        self.f = f\n"
            "    def write(self, b):\n"
            "        raise OSError(errno.ENOSPC, 'no space left on device')\n"
            "    def __getattr__(self, name):\n"
            "        return getattr(self.f, name)\n"
            "    def __enter__(self):\n"                   # a real file works in `with` (oslock.wait_lock, #1527)
            "        return self\n"
            "    def __exit__(self, *exc):\n"
            "        return self.f.__exit__(*exc)\n"
            "def full_open(*a, **k):\n"
            "    return Full(builtins.open(*a, **k))\n"
            "oslock.open = full_open\n", encoding="utf-8")
        out = self.j("resume", first, "go on", "--review", "off", env={"PYTHONPATH": str(support)})
        self.assertTrue(out["ok"], out)                                        # runs as before this guard
        self.assertIn("no space left on device", out["session_not_held"])
        self.assertIn("session not held", out["recap"])
        real = open

        class Full:
            def __init__(self, f):
                self.f = f

            def write(self, b):
                raise OSError(errno.ENOSPC, "no space left on device")

            def __getattr__(self, name):
                return getattr(self.f, name)

            def __enter__(self):                    # like a real file: `with open(...)` works (#1527)
                return self

            def __exit__(self, *exc):
                return self.f.__exit__(*exc)
        with mock.patch("ccx.oslock.open", lambda *a, **k: Full(real(*a, **k)), create=True):
            release = sessionguard.hold_session(self.p, "s-full", "test")
        self.assertIn("no space left on device", release.not_held)
        release()
        self.assertEqual(sessionguard._sessions, {})

    def test_threads_of_one_process_do_not_hold_each_other_out_and_let_go(self):
        """Queue lanes run pieces in threads of one process (ccx ui starts each run as a process of its own)."""
        import threading
        barrier, errors = threading.Barrier(6), []

        def work(key):
            try:
                barrier.wait(10)
                release = sessionguard.hold_session(self.p, key, "a lane")
                time.sleep(0.05)
                release()
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=work, args=(k,)) for k in ("s-a", "s-a", "s-a", "s-b", "s-b", "s-c")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(sessionguard._sessions, {})
        for key in ("s-a", "s-b", "s-c"):                       # free for another process now
            holder = self.holder(key)
            holder.kill()
            holder.communicate(timeout=20)

    def test_queue_lanes_continue_one_session_piece_after_piece(self):
        ids = [self.j("q", "add", f"piece {i}", "--brief", f"PIECE-{i}", "--to", "codex", "--mode", "read")["id"]
               for i in range(3)]
        self.j("q", "run", "--from", "claude", "--lanes", "1")
        from ccx import queue as wq
        items = wq.load(self.work)["items"]
        self.assertEqual([items[i]["status"] for i in ids], ["done"] * 3)
        sessions = {self.record(items[i]["run"])["session_id"] for i in ids}
        self.assertEqual(len(sessions), 1)                        # the lane kept one session: never held out by itself
        for sid in sessions:
            self.assertIsNone(sessionguard.held_elsewhere(self.p, sid))

    def test_a_quota_stop_inside_a_continued_session_hands_over_and_lets_go(self):
        """The session's hold is taken before the first attempt and kept across the handover to another vendor
        (it is the same run), then let go: the run that takes over is never held out by its own hold."""
        args = ["run", "--from", "codex", "--to", "codex", "--tier", "T2", "--mode", "read", "--no-ab",
                "--review", "off"]
        lead = {"CCX_LEAD_SESSION": "lead-1213", "CCX_NO_AUTO_ARCHIVE": "1"}
        first = self.j(*args, "x", env=lead)
        sid = self.record(first["run_id"])["session_id"]
        out = self.j(*args, "y", env={**lead, "FAKE_STATUS_CODEX": "quota"})       # continues first's session
        rec = self.record(out["run_id"])
        self.assertEqual(out.get("continued_from"), first["run_id"])
        self.assertEqual([(a["agent"], a["kind"]) for a in rec["attempts"]], [("codex", "quota"), ("claude", "ok")])
        self.assertTrue(out["ok"], out)
        self.assertIsNone(sessionguard.held_elsewhere(self.p, sid))           # let go after the run
        # a resume that may not hand over lets go of the session as well
        r = self.ccx("resume", first["run_id"], "z", "--no-fallback", "--review", "off", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIsNone(sessionguard.held_elsewhere(self.p, sid))
        self.assertEqual(self.j("resume", first["run_id"], "z", "--review", "off")["ok"], True)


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
