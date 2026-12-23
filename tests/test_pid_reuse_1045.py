"""#1045: a run record's `ccx_pid` / `pid` taken over by an unrelated process after the run's own process ended.
`ccx stop`, the sweep, `_busy` and `_fix_round_pending` ask `runners.ccx_alive` (the number is alive AND is still the
process that was recorded as `ccx_start`); `ccx stop` ends `pid` only if it is still the recorded `pid_start`. Only
"readable and different" counts as reused: everything unreadable is "still there". Fake records and plain Python
processes started here (and ended here, by pid); no real CLI."""
import contextlib
import ctypes  # noqa: F401 — loaded before a test says this is another system
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

from test_stop import StopEnv, wait_for

from ccx import delegate, ledger, recover, runners
from ccx import stop as stop_mod
from ccx.config import Paths
from ccx.runners import group_flags

NIX = sys.platform.startswith("linux")
WIN = os.name == "nt"
MAC = sys.platform == "darwin"
SLEEP = [sys.executable, "-c", "import time; time.sleep(120)"]


def other(token: str) -> str:
    """A token of the same kind that is not `token` (the last number moved)."""
    head, _, last = token.rpartition(":")
    if head == "mac":
        sec, _, usec = last.partition(".")
        return f"mac:{int(sec) + 1}.{usec}"
    return f"{head}:{int(last) + 1}"


class TestProcStart(unittest.TestCase):
    @unittest.skipUnless(WIN or NIX or MAC, "no reader for this platform")
    def test_real_values_own_twice_equal_and_a_child_differs(self):
        mine = runners.proc_start(os.getpid())
        self.assertTrue(mine)
        self.assertEqual(mine, runners.proc_start(os.getpid()))
        child = subprocess.Popen(SLEEP)
        try:
            theirs = runners.proc_start(child.pid)
            self.assertTrue(theirs)
            self.assertNotEqual(mine, theirs)
            self.assertTrue(runners.same_process(child.pid, theirs))
            self.assertFalse(runners.same_process(child.pid, mine))        # that number is not the process `mine` is
        finally:
            child.kill()
            child.wait()
        self.assertFalse(runners.pid_alive(child.pid))     # (Windows still reads a start through the Popen handle)

    @unittest.skipUnless(MAC, "needs macOS's libproc")
    def test_mac_token_is_the_moment_the_process_started(self):
        before = time.time()
        child = subprocess.Popen(SLEEP)
        try:
            tok = runners.proc_start(child.pid)
            after = time.time()
            self.assertRegex(tok or "", r"^mac:\d+\.\d{6}$")
            # the offsets read the start and not some other field: it lies between the moments around Popen
            self.assertTrue(before - 1 <= float(tok[4:]) <= after + 1, (before, tok, after))
            self.assertEqual(recover._start_matches(tok, runners.proc_start(child.pid)), True)
            self.assertEqual(recover._start_matches(runners.proc_start(os.getpid()), tok), False)
        finally:
            child.kill()
            child.wait()
        self.assertIsNone(runners.proc_start(child.pid))

    @unittest.skipUnless(MAC or NIX, "a Windows process cannot turn into another program")
    def test_a_process_that_turns_into_another_program_keeps_its_start(self):
        """A sub-agent often starts as `env` or a shell that then becomes node: its start is read at once, and has to
        be the same later, or ccx would take its own sub-agent for someone else's process."""
        after = "import sys; print('b', flush=True); sys.stdin.readline()"
        code = ("import os, sys; print('a', flush=True); os.read(0, 1); "
                f"os.execv(sys.executable, [sys.executable, '-c', {after!r}])")
        child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            self.assertEqual(child.stdout.readline().strip(), b"a")
            tok = runners.proc_start(child.pid)
            if not tok and NIX:
                self.skipTest("/proc is not this process's own here")
            self.assertTrue(tok)
            child.stdin.write(b"x")
            child.stdin.flush()
            self.assertEqual(child.stdout.readline().strip(), b"b")       # the other program runs now
            self.assertEqual(runners.proc_start(child.pid), tok)
        finally:
            child.kill()
            child.communicate()

    def mac(self, pid=42, size=136, says=None, sec=1797122287, usec=1234):
        """runners.proc_start(pid) on a macOS whose libproc answers with this record."""
        import struct
        record = bytearray(136)
        struct.pack_into("=I", record, 12, pid if says is None else says)
        struct.pack_into("=QQ", record, 120, sec, usec)

        def info(number, flavor, arg, buf, length):
            self.assertEqual((number, flavor, arg, length), (pid, 3, 0, 136))
            buf[:size] = bytes(record[:size])
            return size
        lib = mock.Mock(proc_pidinfo=mock.Mock(side_effect=info))
        with mock.patch.object(runners.os, "name", "posix"), mock.patch.object(runners.sys, "platform", "darwin"), \
                mock.patch("ctypes.CDLL", return_value=lib):
            return runners.proc_start(pid)

    def test_mac_reading_from_a_fake_libproc(self):
        self.assertEqual(self.mac(), "mac:1797122287.001234")
        for odd in ({"size": 0}, {"size": 64}, {"says": 43}, {"sec": 0}, {"usec": 1_000_000}):
            self.assertIsNone(self.mac(**odd), odd)           # gone, cut short, another process, no time in it
        with mock.patch.object(runners.os, "name", "posix"), mock.patch.object(runners.sys, "platform", "darwin"), \
                mock.patch("ctypes.CDLL", side_effect=OSError("no libproc")):
            self.assertIsNone(runners.proc_start(42))

    def test_mac_tokens_are_compared_whole_and_only_with_each_other(self):
        tok = "mac:1797122287.001234"
        for now, same, sure in ((tok, True, True), ("mac:1797122287.001235", False, False), ("linux:b:1:7:9", True, None),
                                ("nt:5", True, None), (None, True, None)):
            with mock.patch.object(runners, "proc_start", return_value=now):
                self.assertIs(runners.same_process(7, tok), same, now)
            self.assertIs(recover._start_matches(tok, now), sure, now)

    @unittest.skipUnless(NIX, "needs a real /proc")
    def test_linux_token_has_boot_namespaces_and_ticks(self):
        tok = runners.proc_start(os.getpid())
        if tok is None:
            self.skipTest(f"/proc is not this process's own here: {runners._proc_scan_unavailable()}")
        parts = tok.split(":")
        self.assertEqual((parts[0], len(parts)), ("linux", 5))
        self.assertTrue(parts[4].isdigit())

    def test_linux_reading_from_fake_proc_files(self):
        links = {"/proc/self/ns/pid": "pid:[4026531836]", "/proc/self/ns/time": "time:[4026531834]"}
        with mock.patch("builtins.open", mock.mock_open(read_data="boot-1\n")), \
                mock.patch.object(runners, "_proc_scan_unavailable", return_value=""), \
                mock.patch.object(runners.os, "readlink", side_effect=lambda f: links[str(f).replace(chr(92), "/")]), \
                mock.patch.object(runners, "_start_of", return_value=777):
            self.assertEqual(runners._linux_start(42), "linux:boot-1:4026531836:4026531834:777")

        def no_time_file(f):
            if "time" in str(f):
                raise OSError("no time namespaces here")
            return "pid:[1]"
        with mock.patch("builtins.open", mock.mock_open(read_data="boot-1\n")), \
                mock.patch.object(runners, "_proc_scan_unavailable", return_value=""), \
                mock.patch.object(runners.os, "readlink", side_effect=no_time_file), \
                mock.patch.object(runners, "_start_of", return_value=5):
            self.assertEqual(runners._linux_start(42), "linux:boot-1:1:-:5")      # no time namespace file: "-"
        with mock.patch("builtins.open", mock.mock_open(read_data="boot-1\n")), \
                mock.patch.object(runners, "_proc_scan_unavailable", return_value=""), \
                mock.patch.object(runners.os, "readlink", return_value="pid:[1]"), \
                mock.patch.object(runners, "_start_of", return_value=None):
            self.assertIsNone(runners._linux_start(42))

    def test_a_proc_that_is_not_this_processes_own_reads_nothing(self):
        # a /proc mounted from another pid namespace answers about other processes: no token, so "still there"
        with mock.patch.object(runners, "_proc_scan_unavailable", return_value="/proc/self is 9, not this process"), \
                mock.patch.object(runners, "_start_of") as read:
            self.assertIsNone(runners._linux_start(os.getpid()))
        read.assert_not_called()
        # pid_alive is replaced: with os.name posix it would os.kill(pid, 0), which on Windows is a console Ctrl event.
        # The number is not this process's, or ccx_alive would not look at the start at all
        with mock.patch.object(runners.os, "name", "posix"), mock.patch.object(runners.sys, "platform", "linux"), \
                mock.patch.object(runners, "pid_alive", return_value=True), \
                mock.patch.object(runners, "_proc_scan_unavailable", return_value="NSpid has two levels"):
            self.assertIsNone(runners.proc_start(os.getpid() + 1))
            self.assertTrue(runners.same_process(os.getpid() + 1, "linux:b:1:2:3"))
            self.assertTrue(runners.ccx_alive({"ccx_pid": os.getpid() + 1, "ccx_start": "linux:b:1:2:3",
                                               "host": socket.gethostname()}))

    @unittest.skipUnless(NIX, "needs a real /proc")
    def test_the_probe_refuses_a_proc_of_another_namespace(self):
        me = os.getpid()
        for fake in ((str(me + 1), f"NSpid:\t{me + 1}\n"), (str(me), f"NSpid:\t{me}\t1\n")):
            with mock.patch.object(runners, "_PROC_SCAN", None), \
                    mock.patch.object(runners, "_proc_self", return_value=fake):
                self.assertTrue(runners._proc_scan_unavailable(), fake)

    def test_same_process_only_says_no_when_it_can_prove_it(self):
        def now(token):
            return mock.patch.object(runners, "proc_start", return_value=token)
        rec = "linux:b1:1:7:100"                         # boot, pid namespace, time namespace, ticks
        with now("linux:b1:1:7:100"):
            self.assertTrue(runners.same_process(5, rec))
        with now("linux:b1:1:7:101"):
            self.assertFalse(runners.same_process(5, rec))                 # same boot and namespaces, another start
        with now("linux:b2:1:7:100"):
            self.assertFalse(runners.same_process(5, rec))                 # rebooted since
        with now("linux:b1:2:7:999"):
            self.assertTrue(runners.same_process(5, rec))                  # another pid namespace: cannot tell
        with now("linux:b1:1:8:999"):
            self.assertTrue(runners.same_process(5, rec))                  # another time namespace: cannot tell
        with now("linux:b1:1:-:101"):
            self.assertTrue(runners.same_process(5, rec))                  # time namespace unreadable now: not proof
            self.assertFalse(runners.same_process(5, "linux:b1:1:-:100"))  # ...but both unreadable: ticks decide
        for fresh in ("linux:b1:1:7:100", "linux:b1:1:7:101", "linux:b2:1:7:100"):
            with now(fresh):
                self.assertTrue(runners.same_process(5, "linux:b1:1:100"))   # a 4-part token (never released): cannot tell
        with now(None):
            self.assertTrue(runners.same_process(5, rec))                  # unreadable
        with now("nt:5"):
            self.assertTrue(runners.same_process(5, rec))                  # recorded elsewhere
        with now("nt:6"):
            self.assertFalse(runners.same_process(5, "nt:5"))
            self.assertTrue(runners.same_process(5, "nt:6"))
        with now("linux:b1:1:7:101"):
            self.assertTrue(runners.same_process(5, None))                 # an old record
            self.assertTrue(runners.same_process(5, ""))
            self.assertTrue(runners.same_process(5, "garbage"))

    def test_ccx_alive_leaves_another_machines_record_to_its_number(self):
        with mock.patch.object(runners, "pid_alive", return_value=True), \
                mock.patch.object(runners, "proc_start", return_value="nt:2"):
            rec = {"ccx_pid": 5, "ccx_start": "nt:1"}
            self.assertTrue(runners.ccx_alive({**rec, "host": "some-other-machine"}))   # a start proves nothing there
            self.assertTrue(runners.ccx_alive(rec))                                     # no host: as an old record
            self.assertFalse(runners.ccx_alive({**rec, "host": socket.gethostname()}))

    def test_a_system_without_a_reader_never_says_reused(self):
        with mock.patch.object(runners.os, "name", "posix"), mock.patch.object(runners.sys, "platform", "freebsd14"):
            self.assertIsNone(runners.proc_start(os.getpid()))
            self.assertTrue(runners.same_process(os.getpid(), "linux:b:1:7:5"))


class ReuseEnv(StopEnv):
    def sleeper(self, **kw):
        proc = subprocess.Popen(SLEEP, **kw)
        self.addCleanup(lambda: (proc.kill(), proc.wait()) if proc.poll() is None else None)
        return proc

    def need_reader(self, pid):
        tok = runners.proc_start(pid)
        if not tok:
            self.skipTest("a process start cannot be read here")
        return tok

    def dead_pid(self):
        d = subprocess.Popen([sys.executable, "-c", "pass"])
        d.wait()
        return d.pid

    def put(self, run_id, **fields):
        d = self.run_dir(run_id)
        d.mkdir(parents=True, exist_ok=True)
        ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "running", "attempts": [],
                                "session_id": "thread-x", "ts": time.time(), "host": socket.gethostname(), **fields})
        return d

    def rid(self, tag):
        return time.strftime("%Y%m%d-%H%M%S-") + tag


class TestStopWithAReusedCcxPid(ReuseEnv):
    def test_an_unrelated_live_process_on_ccx_pid_does_not_keep_the_run_running(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        rid = self.rid("1045a")
        self.put(rid, ccx_pid=stranger.pid, ccx_start=other(tok), pid=None, child="python")
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["stopped"], out["state"], out["kind"]), (True, "stopped", "user_stopped"))
        self.assertIn("gone", out["closed_by"])
        self.assertIsNone(stranger.poll())                                  # nothing was done to it
        self.assertEqual((self.record(rid)["state"], len(self.ledger_rows(rid))), ("stopped", 1))

    def test_the_real_ccx_process_is_still_taken_for_alive(self):
        me = self.need_reader(os.getpid())
        rid = self.rid("1045b")
        self.put(rid, ccx_pid=os.getpid(), ccx_start=me, pid=None, child="python")
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["stopped"], out["state"], out["closed_by"]), (False, "running", "its own ccx process"))
        self.assertEqual(len(self.ledger_rows(rid)), 0)
        # a process other than this one, with its own true start: same answer
        other_proc = self.sleeper()
        rid2 = self.rid("1045c")
        self.put(rid2, ccx_pid=other_proc.pid, ccx_start=self.need_reader(other_proc.pid), pid=None, child="python")
        out = stop_mod.stop(Paths(self.hub), rid2, wait=1)
        self.assertEqual((out["state"], out["closed_by"]), ("running", "its own ccx process"))

    def test_a_start_that_cannot_be_read_now_counts_as_alive(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        rid = self.rid("1045d")
        self.put(rid, ccx_pid=stranger.pid, ccx_start=other(tok), pid=None, child="python")
        with mock.patch.object(runners, "proc_start", return_value=None):
            out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["state"], out["closed_by"]), ("running", "its own ccx process"))
        self.assertEqual(len(self.ledger_rows(rid)), 0)

    def test_an_old_record_without_ccx_start_keeps_today_s_answer(self):
        stranger = self.sleeper()
        rid = self.rid("1045e")
        self.put(rid, ccx_pid=stranger.pid, pid=None, child="python")
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["state"], out["closed_by"]), ("running", "its own ccx process"))


class TestStopDoesNotEndAReusedChildPid(ReuseEnv):
    def test_a_pid_that_is_no_longer_the_recorded_sub_agent_is_not_killed(self):
        stranger = self.sleeper(**group_flags())
        tok = self.need_reader(stranger.pid)
        rid = self.rid("1045f")
        self.put(rid, ccx_pid=self.dead_pid(), pid=stranger.pid, pid_start=other(tok),
                 child="python.exe" if WIN else "python")
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["stopped"], out["killed"], out["state"]), (True, False, "stopped"))
        self.assertIsNone(stranger.poll())
        self.assertTrue(runners.pid_alive(stranger.pid))

    def test_with_ccx_alive_a_pid_start_mismatch_is_not_killed_either(self):
        rid = self.rid("1045g")
        self.put(rid, ccx_pid=os.getpid(), pid=424242, pid_start="nt:1" if WIN else "linux:b:1:7:1", child="x")
        with mock.patch.object(stop_mod, "kill_tree") as kt, \
                mock.patch.object(runners, "proc_start", return_value="nt:2" if WIN else "linux:b:1:7:2"):
            out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        kt.assert_not_called()
        self.assertFalse(out["killed"])

    def test_the_recorded_sub_agent_is_killed_as_before(self):
        child = self.sleeper(**group_flags())
        tok = self.need_reader(child.pid)
        rid = self.rid("1045h")
        self.put(rid, ccx_pid=self.dead_pid(), pid=child.pid, pid_start=tok, child="python.exe" if WIN else "python")
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertEqual((out["stopped"], out["killed"]), (True, True))
        self.assertTrue(wait_for(lambda: child.poll() is not None, 10))

    def test_unreadable_or_old_records_keep_killing_as_before(self):
        # Changed by #1233 (the name is kept so the history reads): with its ccx gone and no pid_start, nothing proves
        # the number is still the sub-agent (macOS records never have one; the number may be reused), so it is named
        # with what the person needs to handle it, not ended, and the stop is not reported as done (exit 2)
        child = self.sleeper(**group_flags())
        rid = self.rid("1045i")                                             # an old record: no pid_start
        name = "python.exe" if WIN else "python"
        self.put(rid, ccx_pid=self.dead_pid(), pid=child.pid, child=name)
        out = stop_mod.stop(Paths(self.hub), rid, wait=1)
        self.assertFalse(out["killed"])
        self.assertFalse(out["stopped"])
        self.assertNotIn("resume", out)
        self.assertEqual(out["left_running"], {"pid": child.pid, "recorded_command": name, "ended": False})
        for said in (str(child.pid), "ends nothing", "ps -", "tasklist", f"kill -- -{child.pid}", "taskkill"):
            self.assertIn(said, out["why"])
        self.assertIsNone(child.poll())
        r = self.ccx("stop", rid, "--wait", "1")                          # the command: not success
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIsNone(child.poll())

    def test_with_ccx_alive_a_record_without_pid_start_is_still_stopped(self):
        # #1233 keeps this: its own ccx is there and holds the child, so the number is its sub-agent, also where no
        # start time is written or read (macOS: neither)
        for reader in (True, False):
            with self.subTest(start_reader=reader):
                child = self.sleeper(**group_flags())
                rid = self.rid("1045n" + str(reader))
                self.put(rid, ccx_pid=os.getpid(), pid=child.pid, child="python.exe" if WIN else "python")
                with (contextlib.nullcontext() if reader else mock.patch.object(runners, "proc_start", return_value=None)):
                    out = stop_mod.stop(Paths(self.hub), rid, wait=1)
                self.assertTrue(out["killed"])
                self.assertNotIn("left_running", out)
                self.assertTrue(wait_for(lambda: child.poll() is not None, 10))


class TestSweepAndSessionBusy(ReuseEnv):
    def test_sweep_closes_a_run_whose_ccx_pid_was_reused_but_not_a_live_one(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        reused, live = self.rid("1045j"), self.rid("1045k")
        self.put(reused, ccx_pid=stranger.pid, ccx_start=other(tok), pid=None)
        self.put(live, ccx_pid=stranger.pid, ccx_start=tok, pid=None)
        closed = recover.sweep(Paths(self.hub))
        self.assertEqual(closed, [reused])
        self.assertEqual((self.record(reused)["state"], self.record(reused)["kind"]), ("interrupted", "interrupted"))
        self.assertEqual(self.record(live)["state"], "running")

    def test_busy_ignores_a_reused_ccx_pid_and_keeps_a_live_one(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        gone, live = self.rid("1045l"), self.rid("1045m")
        self.put(gone, ccx_pid=stranger.pid, ccx_start=other(tok), session_id="s-busy")
        prev = {"run_id": "20200101-000000-prev", "session_id": "s-busy"}
        self.assertIsNone(delegate._busy(Paths(self.hub), prev))
        self.put(live, ccx_pid=stranger.pid, ccx_start=tok, session_id="s-busy")
        self.assertEqual(delegate._busy(Paths(self.hub), prev), live)

    def test_a_record_from_another_machine_still_counts_as_busy(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        rid = self.rid("1045p")
        self.put(rid, ccx_pid=stranger.pid, ccx_start=other(tok), session_id="s-busy2", host="some-other-machine")
        prev = {"run_id": "20200101-000000-prev", "session_id": "s-busy2"}
        self.assertEqual(delegate._busy(Paths(self.hub), prev), rid)
        done = self.rid("1045q")
        self.put(done, ccx_pid=stranger.pid, ccx_start=other(tok), host="some-other-machine", state="finished",
                 kind="review_issues", ok=True, session_id="s1", pid=None)
        p = Paths(self.hub)
        self.assertTrue(stop_mod._fix_round_pending(p, ledger.load_run(p, done)))

    def test_a_claimants_leftover_record_with_a_reused_number_is_not_its_record(self):
        from ccx import sessionguard
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        p = Paths(self.hub)
        self.put(self.rid("1045r"), ccx_pid=stranger.pid, ccx_start=other(tok), pid=None)
        self.assertFalse(sessionguard._record_of_pid(p, stranger.pid))      # not that process: its claim still counts
        self.put(self.rid("1045s"), ccx_pid=stranger.pid, ccx_start=tok, pid=None)
        self.assertTrue(sessionguard._record_of_pid(p, stranger.pid))
        self.put(self.rid("1045t"), ccx_pid=os.getpid(), pid=None)    # an old record (no start): by number, as before
        self.assertTrue(sessionguard._record_of_pid(p, os.getpid()))

    def test_fix_round_pending_ignores_a_reused_ccx_pid(self):
        stranger = self.sleeper()
        tok = self.need_reader(stranger.pid)
        fields = dict(state="finished", kind="review_issues", ok=True, session_id="s1", pid=None)
        a, b = self.rid("1045n"), self.rid("1045o")
        self.put(a, ccx_pid=stranger.pid, ccx_start=other(tok), **fields)
        self.put(b, ccx_pid=stranger.pid, ccx_start=tok, **fields)
        p = Paths(self.hub)
        self.assertFalse(stop_mod._fix_round_pending(p, ledger.load_run(p, a)))
        self.assertTrue(stop_mod._fix_round_pending(p, ledger.load_run(p, b)))


class TestRecordedAtStart(ReuseEnv):
    def test_a_real_run_records_both_starts(self):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = self.record(json.loads(r.stdout)["run_id"])
        if runners.proc_start(os.getpid()) is None:
            self.assertNotIn("ccx_start", rec)                              # no reader: nothing recorded, nothing broken
        else:
            self.assertTrue(rec.get("ccx_start", "").split(":")[0] in ("nt", "linux", "mac"), rec.get("ccx_start"))


if __name__ == "__main__":
    unittest.main()
