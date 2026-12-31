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
from _own_procs import written
from ccx import learn, ledger, stop
from ccx.recover import left_running
from ccx.runners import _proc_scan_unavailable, _win_table, pid_alive, proc_start, unreaped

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


@pytest.mark.serial
class TestWhatTheSubAgentLeftOnWindows(t13.Base):
    """Windows has no process group to ask for: what is left is found through the processes that name the sub-agent as
    their parent (and theirs). The number can be reused, so it is only ever named, never ended (#1236)."""
    NT = os.name == "nt"

    def setUp(self):
        if not self.NT:
            self.skipTest("Windows only")
        super().setUp()

    def leader(self, script=GROUP):
        """A leader as ccx starts a sub-agent (its own process group) with a child that stays: (Popen, child pid)."""
        proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        self.procs.append(proc)
        first = proc.stdout.readline().split()
        self.keep(*[int(x) for x in first])
        return proc, [int(x) for x in first]

    def closed(self, pid, **kw):
        return t13.TestLeftRunningRules.closed(self, t13.TestLeftRunningRules.rec(self, pid, **kw), "sweep")

    def end(self, proc):
        proc.kill()                                     # the leader only: its child is left, as when a sub-agent ends
        proc.wait(timeout=20)
        self.assertFalse(pid_alive(proc.pid))
        # An ended process can stay in the system's list for a moment. This process started the leader, so while it is
        # listed its child counts as this process's own (win_left never names those). A ccx that asks did not start it.
        self.assertTrue(wait_for(lambda: proc.pid not in _win_table()), "the ended leader stays in the process list")

    def test_a_leader_gone_with_its_child_running_is_named_with_the_child_not_ended(self):
        proc, (child,) = self.leader()
        start = proc_start(proc.pid)
        self.assertTrue(start)
        d = self.closed(proc.pid, pid_start=start)
        self.end(proc)
        self.assertTrue(pid_alive(child))
        left = left_running(self.record(d.name), d)
        self.assertEqual(left, (proc.pid, False))       # before #1236: None, and the resume went ahead
        self.assertEqual([o[0] for o in left.others], [child])
        out = stop.stop(self.p, d.name, 1)
        self.assertEqual((out["killed"], out["stopped"]), (False, False), out)
        self.assertIn(f"--not-agent {proc.pid}", out["why"])
        self.assertIn(str(child), out["why"])
        self.assertEqual([o["pid"] for o in out["left_running"]["others"]], [child])
        self.assertTrue(pid_alive(child), "a process ccx cannot tell for sure was ended")

    def test_resume_is_refused_naming_them_and_goes_on_once_the_person_has_looked(self):
        from ccx import delegate
        proc, (child,) = self.leader()
        d = self.closed(proc.pid, pid_start=proc_start(proc.pid))
        self.end(proc)
        asked = {"run_id": "20261217-000000-mine", "session_id": "s1"}
        with self.assertRaises(delegate.SessionBusy) as cm:
            delegate.refuse_if_busy(self.p, asked)
        said = str(cm.exception)
        self.assertIn(str(child), said)
        self.assertIn(f"--not-agent {proc.pid}", said)
        self.assertIn("ccx resume 20261217-000000-mine", said)
        delegate.refuse_if_busy(self.p, asked, not_agent=(proc.pid,))        # the way out stays

    def test_what_a_live_child_started_is_found_too(self):
        mid = ("import subprocess, sys, time\n"
               "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
               "print(g.pid, flush=True)\n"
               "time.sleep(60)\n")
        top = ("import subprocess, sys, time\n"
               f"m = subprocess.Popen([sys.executable, '-c', {mid!r}], stdout=subprocess.PIPE, text=True)\n"
               "print(m.pid, m.stdout.readline().strip(), flush=True)\n"
               "time.sleep(60)\n")
        proc, (middle, grand) = self.leader(top)
        d = self.closed(proc.pid, pid_start=proc_start(proc.pid))
        self.end(proc)
        left = left_running(self.record(d.name), d)
        self.assertEqual(sorted(o[0] for o in left.others), sorted([middle, grand]))

    def test_nothing_started_by_it_running_is_as_before(self):
        proc, (child,) = self.leader()
        d = self.closed(proc.pid, pid_start=proc_start(proc.pid))
        self.end(proc)
        kill_child = subprocess.run(["taskkill", "/PID", str(child), "/F"], capture_output=True)   # our own child
        self.assertEqual(kill_child.returncode, 0)
        self.assertTrue(wait_for(lambda: not pid_alive(child)))
        self.assertIsNone(left_running(self.record(d.name), d))

    def test_a_process_older_than_the_recorded_start_is_not_taken_for_its_child(self):
        """A number reused by another process: what names that number as its parent but started before the recorded
        sub-agent did cannot be its child."""
        proc, (child,) = self.leader()
        later = "nt:" + str(int(proc_start(child).split(":")[1]) + 10 ** 7 * 60)    # a minute after the child began
        d = self.closed(proc.pid, pid_start=later)
        self.end(proc)
        self.assertIsNone(left_running(self.record(d.name), d))

    def test_a_number_now_held_by_another_process_loses_what_started_after_it_began(self):
        proc, (child,) = self.leader()
        earlier = "nt:" + str(int(proc_start(proc.pid).split(":")[1]) - 10 ** 7 * 60)   # recorded start differs: another
        d = self.closed(proc.pid, pid_start=earlier)                                     # process holds the number now
        self.assertIsNone(left_running(self.record(d.name), d))                          # the child began after it

    def test_a_number_held_by_another_process_still_names_what_began_before_that_process(self):
        """The sub-agent's number now belongs to a running process (the recorded start is another one's): what began
        before that process did may still be the sub-agent's (win_left's rule, here given as found), so it is named."""
        proc, _ = self.leader()
        other = "nt:" + str(int(proc_start(proc.pid).split(":")[1]) - 10 ** 7 * 60)
        d = self.closed(proc.pid, pid_start=other)
        with mock.patch("ccx.runners.left_others", return_value=[(4242, "x.exe", "")]):
            left = left_running(self.record(d.name), d)
        self.assertEqual(left, (proc.pid, False))
        self.assertEqual([o[0] for o in left.others], [4242])

    def test_without_a_recorded_start_nothing_is_judged(self):
        proc, _ = self.leader()
        d = self.closed(proc.pid)
        self.end(proc)
        self.assertIsNone(left_running(self.record(d.name), d))

    def test_this_process_and_its_ancestors_are_never_counted(self):
        """ccx run by a tool of the sub-agent itself: that process (here the child, taken for this process) is not left."""
        from ccx import runners
        proc, (child,) = self.leader()
        start = proc_start(proc.pid)
        self.end(proc)
        self.assertEqual([o[0] for o in runners.win_left(proc.pid, start)], [child])
        with mock.patch("os.getpid", return_value=child):
            self.assertEqual(runners.win_left(proc.pid, start), [])


class TestWinLeftRules(t13.Base):
    """win_left's rules on a made-up process table, on any platform (the real processes are TestWhatTheSubAgentLeft
    OnWindows). Numbers: 100 the recorded sub-agent, begun at T0."""
    T0 = 134_000_000_000_000_000
    S = 10_000_000                  # a second

    def left(self, table, starts, alive=None, me=9000, recorded=None, then=()):
        """`then`: what a second look at the process list gives, when it is not the same."""
        from ccx import runners
        with mock.patch.object(runners, "_win_table", side_effect=[table, *(then or [table])]), \
                mock.patch.object(runners, "_win_start_int", side_effect=lambda p: starts.get(p)), \
                mock.patch.object(runners, "pid_alive", side_effect=lambda p: p in (alive if alive is not None else starts)), \
                mock.patch("os.getpid", return_value=me):
            return [x[0] for x in runners.win_left(100, recorded or f"nt:{self.T0}")]

    def test_a_number_held_by_another_process_counts_only_what_began_before_it(self):
        table = {100: (4, "other.exe"), 200: (100, "a.exe"), 300: (100, "b.exe"), 400: (200, "c.exe"),
                 500: (100, "d.exe"), 9000: (4, "ccx")}
        starts = {100: self.T0 + 5000, 200: self.T0 + 1000, 300: self.T0 + 6000, 400: self.T0 + 7000,
                  500: self.T0 + 5000, 9000: self.T0}
        # 200 began before the holder did: the sub-agent's. 300 and 500 began after it (500: at the same moment): the
        # holder's. 400 is under 200, which is still running, so it follows 200
        self.assertEqual(self.left(table, starts), [200, 400])

    def test_the_sub_agent_itself_still_running_leaves_nothing(self):
        table = {100: (4, "agent.exe"), 200: (100, "a.exe"), 9000: (4, "ccx")}
        self.assertEqual(self.left(table, {100: self.T0, 200: self.T0 + 10, 9000: self.T0}), [])

    def test_an_ended_sub_agent_still_listed_because_a_handle_is_open_has_its_children_found(self):
        table = {100: (4, "agent.exe"), 200: (100, "a.exe"), 9000: (4, "ccx")}
        starts = {100: self.T0, 200: self.T0 + 10, 9000: self.T0}
        self.assertEqual(self.left(table, starts, alive=(200, 9000)), [200])

    def test_our_ended_launcher_is_not_a_branch_of_runner_helpers(self):
        table = {9000: (4, "ccx.exe"), 100: (9000, "agent.exe"), 200: (100, "child.exe"),
                 300: (9000, "helper.exe"), 400: (200, "nested.exe"), 500: (100, "unreadable.exe")}
        starts = {9000: self.T0 - 1, 100: self.T0, 200: self.T0 + 1, 300: self.T0 + 1, 400: self.T0 + 2}
        self.assertEqual(self.left(table, starts, alive=(9000, 200, 300, 400, 500)), [200, 400])
        self.assertEqual(self.left(table, starts), [])  # still running
        # If the runner started a new program with the same number, its children are not reported.
        starts[100] = self.T0 + 1
        self.assertEqual(self.left(table, starts), [])

    def test_a_number_that_left_the_system_after_the_snapshot_has_its_children_found(self):
        """#1636: listed, then gone when its start is read, as if it had never been listed."""
        table = {100: (4, "agent.exe"), 200: (100, "a.exe"), 9000: (4, "ccx")}
        starts = {200: self.T0 + 10, 9000: self.T0}
        without = {p: x for p, x in table.items() if p != 100}
        self.assertEqual(self.left(table, starts, then=[without]), [200])

    def test_a_number_held_by_a_process_that_cannot_be_read_judges_nothing(self):
        table = {100: (4, "locked.exe"), 200: (100, "a.exe"), 9000: (4, "ccx")}
        starts = {200: self.T0 + 10, 9000: self.T0}              # Windows: pid_alive(100) says no, access is refused
        self.assertEqual(self.left(table, starts), [])
        self.assertEqual(self.left(table, starts, then=[None]), [])     # no second list: nothing is known of it

    def test_older_than_its_parent_ended_or_unreadable_are_not_counted(self):
        table = {200: (100, "old.exe"), 300: (100, "ended.exe"), 400: (100, "locked.exe"),
                 500: (100, "new.exe"), 9000: (4, "ccx")}
        starts = {200: self.T0 - 1, 300: self.T0 + 5, 500: self.T0 + 5, 9000: self.T0}     # 400: not readable
        self.assertEqual(self.left(table, starts, alive=(200, 400, 500, 9000)), [500])

    def test_this_process_its_ancestors_and_what_it_started_are_never_counted(self):
        table = {200: (100, "tool.exe"), 300: (200, "ccx.exe"), 400: (300, "mine.exe"), 500: (100, "other.exe")}
        starts = {p: self.T0 + p for p in (200, 300, 400, 500)}
        self.assertEqual(self.left(table, starts, me=300), [500])      # 200 is its parent, 400 its child
        self.assertEqual(self.left(table, starts, me=9000), [200, 300, 400, 500])

    def test_a_program_that_got_the_number_of_our_ended_ancestor_is_still_named(self):
        """#2365: a parent's number is kept after it ended, and Windows gives it to a new process."""
        table = {9000: (700, "ccx.exe"), 700: (716, "shell.exe"), 716: (100, "left.exe"), 717: (716, "below.exe")}
        starts = {9000: self.T0 - 10 * self.S, 700: self.T0 - 20 * self.S, 716: self.T0 + 5, 717: self.T0 + 6}
        self.assertEqual(self.left(table, starts), [716, 717])
        # A parent in between that cannot be read: the nearest start below it that is known tells.
        self.assertEqual(self.left(table, {**starts, 700: None}, alive=set(table)), [716, 717])

    def test_a_real_ancestor_below_the_sub_agent_stays_ours(self):
        table = {200: (100, "shell.exe"), 250: (200, "py.exe"), 300: (250, "ccx.exe"), 500: (100, "other.exe")}
        starts = {200: self.T0 + self.S, 250: self.T0 + 2 * self.S, 300: self.T0 + 3 * self.S, 500: self.T0 + self.S}
        for seen in ({}, {250: None}, {250: starts[300]}, {200: starts[250] + self.S}):     # as it is; not readable; the same moment; the clock was set back a second
            self.assertEqual(self.left(table, {**starts, **seen}, me=300, alive=set(table)), [500], seen)

    def test_our_helper_that_got_the_number_of_an_ended_parent_does_not_hide_what_that_left(self):
        table = {9000: (4, "ccx.exe"), 100: (9000, "helper.exe"), 200: (100, "left.exe"), 300: (100, "of-the-helper.exe")}
        starts = {9000: self.T0 - 10, 100: self.T0 + 50, 200: self.T0 + 5, 300: self.T0 + 60}
        self.assertEqual(self.left(table, starts), [200])

    def test_without_a_usable_recorded_start_or_a_snapshot_nothing_is_judged(self):
        from ccx import runners
        table = {200: (100, "a.exe")}
        starts = {200: self.T0 + 10}
        self.assertEqual(self.left(table, starts, recorded="linux:a:b:c:1"), [])
        self.assertEqual(self.left(table, starts, recorded="nt:not-a-number"), [])
        with mock.patch.object(runners, "_win_table", return_value=None):
            self.assertEqual(runners.win_left(100, f"nt:{self.T0}"), [])
        with mock.patch.object(runners, "_win_table", side_effect=OSError("no snapshot")):
            self.assertEqual(runners.win_left(100, f"nt:{self.T0}"), [])

    def test_more_than_ten_are_counted_and_the_rest_are_pointed_to(self):
        from ccx.recover import Left, may_be_left
        many = [(1000 + i, "p.exe", "2026-12-17T00:00:00Z") for i in range(12)]
        said = may_be_left(Left(100, False, many), "RUN")
        self.assertIn("12 process(es)", said)
        self.assertIn("(+2 more", said)
        self.assertIn("left_running.others", said)
        self.assertNotIn("1011", said)


class TestMacOSGroupReading(t13.Base):
    """The libproc side of #1236 on any platform: a stand-in for the library hands out the bytes macOS's headers
    describe (struct proc_bsdinfo, 136 bytes), so what is kept and what is dropped is checked without a Mac."""
    @staticmethod
    def info(pid, pgid, status=1, comm=b"sleep", sec=1_800_000_000):
        import struct
        raw = bytearray(136)
        struct.pack_into("=I", raw, 4, status)
        struct.pack_into("=I", raw, 12, pid)
        raw[48:48 + len(comm)] = comm
        struct.pack_into("=I", raw, 100, pgid)
        struct.pack_into("=Q", raw, 120, sec)
        return bytes(raw)

    def lib(self, members):
        import ctypes
        infos = {pid: self.info(pid, *rest) for pid, rest in members.items()}

        class Lib:
            def proc_listpids(self, kind, pgid, buf, size):
                assert (kind, pgid) == (2, 500)             # PROC_PGRP_ONLY, the group asked for
                for i, pid in enumerate(infos):
                    buf[i] = pid
                return len(infos) * 4

            def proc_pidinfo(self, pid, flavor, arg, raw, size):
                if pid not in infos:
                    return 0
                ctypes.memmove(raw, infos[pid], 136)
                return 136
        return Lib()

    def test_the_members_still_running_are_kept_and_the_rest_dropped(self):
        from ccx import runners
        lib = self.lib({500: (500,), 501: (500,), 502: (500, 5), 503: (999,), 504: (500, 1, b"node")})
        with mock.patch.object(runners, "_mac_lib", return_value=lib):
            got = runners._mac_group(500)
            self.assertEqual([(p, name) for p, name, _ in got], [(501, "sleep"), (504, "node")])   # not 500 itself, a
            self.assertEqual(got[0][2], "2027-01-15T08:00:00Z")                  # zombie (502) or another group's (503)

    def test_group_left_asks_the_same_on_macOS_and_names_numbers_only(self):
        from ccx import runners
        lib = self.lib({500: (500,), 501: (500,)})
        with mock.patch.object(runners, "_mac_lib", return_value=lib), mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(runners.group_left(500), [501])
            self.assertEqual(runners.group_left(None), [])

    def test_a_library_that_cannot_be_read_gives_the_old_answer(self):
        from ccx import runners
        with mock.patch.object(runners, "_mac_lib", side_effect=OSError("no libproc")), \
                mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(runners.group_left(500), [])


@pytest.mark.skipif(sys.platform != "darwin", reason="a process group's members are read through macOS's libproc")
class TestWhatTheSubAgentLeftOnMacOS(t13.Base):
    """The same as Linux's: the group the sub-agent's number names (start_new_session) outlives its leader. Written
    without a Mac to run it on (#1236): CI on main is the first place it runs."""
    def leader(self):
        proc = subprocess.Popen([sys.executable, "-c", GROUP], stdout=subprocess.PIPE, text=True,
                                start_new_session=True)
        self.procs.append(proc)
        child = int(proc.stdout.readline())
        self.keep(child)
        return proc, child

    def test_a_leader_gone_with_its_child_running_is_named_not_ended(self):
        from ccx import delegate, runners
        proc, child = self.leader()
        d = t13.TestLeftRunningRules.closed(
            self, t13.TestLeftRunningRules.rec(self, proc.pid, pid_start=proc_start(proc.pid)), "sweep")
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)
        self.assertEqual(runners.group_left(proc.pid), [child])
        self.assertEqual(left_running(self.record(d.name), d), (proc.pid, False))
        out = stop.stop(self.p, d.name, 1)
        self.assertFalse(out["killed"], out)
        self.assertIn(f"--not-agent {proc.pid}", out["why"])
        self.assertTrue(pid_alive(child))
        with self.assertRaises(delegate.SessionBusy):
            delegate.refuse_if_busy(self.p, {"run_id": "20261217-000000-mine", "session_id": "s1"})

    def test_a_group_with_nothing_left_running_is_ended(self):
        from ccx import runners
        proc, child = self.leader()
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)
        os.kill(child, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not pid_alive(child) or not runners.group_left(proc.pid)))
        self.assertEqual(runners.group_left(proc.pid), [])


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
        self.keep(child)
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


@pytest.mark.skipif(not (LINUX or os.name == "nt"), reason="what a sub-agent left is looked for on Linux and Windows")
class TestResumeAfterTheSubAgentItselfEnded(t13.Base):
    def setUp(self):
        super().setUp()
        why = _proc_scan_unavailable() if LINUX else ""
        if why:
            pytest.skip(f"/proc cannot be read as ours here: {why}")

    def test_resume_and_stop_after_the_sub_agent_itself_ended(self):
        """End to end: ccx killed, then the sub-agent's own process; the tool process it started keeps running."""
        kill = getattr(signal, "SIGKILL", signal.SIGTERM)          # Windows: TerminateProcess, the one process only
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
            return rec.get("pid") and rec.get("session_id") and written(gc_file) and rec
        rec = wait_for(started)
        self.assertTrue(rec, "the background run never started its sub-agent")
        gc = int(gc_file.read_text())
        self.keep(rec["ccx_pid"], rec["pid"], gc)
        os.kill(rec["ccx_pid"], kill)
        self.assertTrue(wait_for(lambda: not pid_alive(rec["ccx_pid"]) or unreaped(rec["ccx_pid"])))
        os.kill(rec["pid"], kill)                                 # the sub-agent's own process, not its group
        self.assertTrue(wait_for(lambda: not pid_alive(rec["pid"]) or unreaped(rec["pid"])))
        self.assertTrue(pid_alive(gc), "the process the sub-agent started ended with it")
        if os.name == "nt":              # a shim or the CLI itself between it and the tool: ours too, ended in tearDown
            from ccx import runners
            self.keep(*[o[0] for o in runners.win_left(rec["pid"], rec.get("pid_start"))])
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)    # before #1236: resumed beside the process
        self.assertEqual(len(self.agent_calls()), 1)
        out = json.loads(self.ccx("stop", run_id).stdout)
        if out["killed"]:                                       # its leader was never reaped and its start matched
            self.assertTrue(wait_for(lambda: not pid_alive(gc) or unreaped(gc)))
        else:
            self.assertIn(f"--not-agent {rec['pid']}", out["why"])
            self.assertTrue(pid_alive(gc))
