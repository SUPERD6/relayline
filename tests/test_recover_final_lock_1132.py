"""#1132: a run whose closer died after the final record and before its ledger row never got that row, so stats and the
spending caps left it out. The sweep writes it, once. Also: the run's heartbeat now lasts until the row is written.
Hand-made records on a throwaway hub; the two tests that run a delegation use the fake CLI."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from test_beat_while_preparing_1050 import Beat1050, aged, wait_for
from test_ccx import ROOT, Env

from ccx import ability, delegate, git_pending, ledger, oslock, recover, runners  # noqa: F401 — delegate: Beat1050 runs it
from ccx.config import Paths, load_config
from ccx.memory import open_append

HOST = socket.gethostname()


def _py(code: str) -> list[str]:
    """argv running `code` in a new Python with ccx importable (the hub comes from the inherited CCX_HUB)."""
    return [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n{code}"]


SWEEP = "from ccx import recover; from ccx.config import Paths, hub_dir\nprint(recover.sweep(Paths(hub_dir())))"


class FinalLockEnv(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.n = 0
        self.dead = []

    def dead_pid(self) -> int:
        """The number of a process that has ended. Its Popen is kept until the test ends: on Windows the open handle
        keeps the number from being given to another process."""
        pr = subprocess.Popen([sys.executable, "-c", "pass"])
        pr.wait()
        self.dead.append(pr)
        return pr.pid

    def run_dir(self, state, ccx_pid, lock=None, lock_age=0.0, **extra):
        """A run record in `state` owned by `ccx_pid` on this machine; `lock` (a dict) written as its final.lock."""
        self.n += 1
        rid = time.strftime("%Y%m%d-%H%M%S-") + f"t{self.n:03d}"
        d = self.p.runs / rid
        d.mkdir(parents=True)
        ledger.write_record(d, {
            "run_id": rid, "to": "codex", "caller": "claude", "tier": "T1", "start_tier": "T1", "mode": "read",
            "state": state, "ok": state == "finished", "kind": "ok" if state == "finished" else None,
            "ts": time.time(), "ccx_pid": ccx_pid, "host": HOST, "session_id": "s-" + rid, "cwd": str(self.work),
            "attempts": [{"agent": "codex", "rung": "codex:m:low", "model": "m", "ok": True, "kind": "ok",
                          "seconds": 1.0, "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5,
                                                    "cache_write_tokens": 0, "cache_write_1h_tokens": 0},
                          "ae_usd": 0.001, "cost_usd": None, "session_id": "s-" + rid}], **extra})
        if lock is not None:
            f = d / "final.lock"
            f.write_text(json.dumps({"ts": time.time() - lock_age, **lock}), encoding="utf-8")
            if lock_age:
                os.utime(f, (time.time() - lock_age, time.time() - lock_age))
        return rid, d

    def rows(self, rid):
        return [r for r in ledger._read_rows(self.p) if r.get("run_id") == rid and not r.get("type")]


class TestRowNeverWritten(FinalLockEnv):
    def test_row_is_written_once(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})
        self.assertEqual(self.rows(rid), [])
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)
        self.assertEqual(self.rows(rid)[0]["ok"], True)
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "finished")     # the record itself is left as it was
        self.assertTrue((d / "final.row").exists())
        self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_a_row_taken_out_by_hand_does_not_come_back(self):
        # its closer wrote the row (and final.row); the row was later removed from the ledger, or the ledger replaced
        dead = self.dead_pid()
        rid, d = self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})
        ledger.append(self.p, ledger.load_run(self.p, rid))
        self.assertTrue((d / "final.row").exists())
        self.p.ledger.write_text("", encoding="utf-8")
        self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(self.rows(rid), [])

    def test_a_claim_from_before_this_version_gets_no_row(self):
        dead = self.dead_pid()
        # no host: an older ccx. Aged, so that nothing but the missing `host` keeps it out
        rid, _ = self.run_dir("finished", dead, {"by": "run", "pid": dead}, lock_age=recover.STALE_SEC + 60)
        self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(self.rows(rid), [])

    def test_a_damaged_claim_is_left_alone(self):
        # empty (died mid-write), not an object, or a process number that is not one: no row, and no command fails
        for text in ("", '"host"', json.dumps({"by": "run", "pid": "x", "host": HOST})):
            rid, d = self.run_dir("finished", self.dead_pid())
            (d / "final.lock").write_text(text, encoding="utf-8")
            self.assertEqual(recover.sweep(self.p), [], text)
            self.assertEqual(self.rows(rid), [], text)
            self.assertEqual(self.ccx("show", rid).returncode, 0, text)

    def test_a_claim_with_an_impossible_process_number_is_judged_by_its_age(self):
        # #1160 review: int() of a list or Infinity, or a number no system call takes, raised out of `ccx stats`
        for pid in ([1], {"a": 1}, "x", True, -1, 1.5, float("inf"), 10 ** 30):
            rid, d = self.run_dir("finished", self.dead_pid(), {"by": "run", "pid": pid, "host": HOST})
            self.assertEqual(recover.sweep(self.p), [], pid)                     # fresh: nobody can tell yet
            old = time.time() - recover.STALE_SEC - 5
            os.utime(d / "final.lock", (old, old))
            self.assertEqual(recover.sweep(self.p), [rid], pid)
            self.assertEqual(len(self.rows(rid)), 1, pid)

    def test_a_claim_nested_too_deeply_fails_no_command(self):
        rid, d = self.run_dir("finished", self.dead_pid())
        (d / "final.lock").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(self.ccx("stats").returncode, 0)
        self.assertEqual(self.ccx("show", rid).returncode, 0)

    def test_a_start_that_is_not_text_counts_as_unknown(self):
        self.run_dir("finished", self.dead_pid(), {"by": "run", "pid": os.getpid(), "host": HOST, "start": [["x"]]})
        with mock.patch.object(recover, "same_process", return_value=True) as same:
            self.assertEqual(recover.sweep(self.p), [])
        same.assert_called_once_with(os.getpid(), None)

    def test_a_busy_ledger_is_waited_for_once_a_sweep(self):
        ids = []
        for _ in range(3):
            dead = self.dead_pid()
            ids.append(self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})[0])
        with mock.patch.object(oslock, "wait_lock", side_effect=TimeoutError("busy")) as lock:
            self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(lock.call_count, 1)
        self.assertEqual(sorted(recover.sweep(self.p)), sorted(ids))             # the next sweep writes them all

    def test_a_row_that_fails_does_not_stop_the_others(self):
        for _ in range(2):
            dead = self.dead_pid()
            self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})
        with mock.patch.object(ledger, "append_once", side_effect=[RuntimeError("bad record"), True]) as write:
            self.assertEqual(len(recover.sweep(self.p)), 1)
        self.assertEqual(write.call_count, 2)

    def test_append_once_twice(self):
        rid, _ = self.run_dir("finished", self.dead_pid())
        rec = ledger.load_run(self.p, rid)
        self.assertTrue(ledger.append_once(self.p, rec))
        self.assertFalse(ledger.append_once(self.p, rec))
        self.assertEqual(len(self.rows(rid)), 1)

    def test_append_once_looks_and_writes_inside_the_ledger_lock(self):
        # another sweep holds ledger.lock and writes the row: append_once must wait, then see it
        rid, _ = self.run_dir("finished", self.dead_pid())
        rec = ledger.load_run(self.p, rid)
        got = []
        t = threading.Thread(target=lambda: got.append(ledger.append_once(self.p, rec)))
        with ability._lock(self.p, name="ledger.lock"):
            t.start()
            t.join(0.5)
            self.assertEqual((t.is_alive(), self.rows(rid)), (True, []), "append_once did not wait for ledger.lock")
            with open_append(self.p.ledger) as f:
                f.write(json.dumps(ledger._slim(rec, load_config(self.p))) + "\n")
        t.join(30)
        self.assertEqual((got, len(self.rows(rid))), ([False], 1))

    def test_a_busy_ledger_lock_writes_nothing(self):
        # unlike `append`: the next sweep tries again, so there is no row to force in without the lock
        rid, d = self.run_dir("finished", self.dead_pid())
        with mock.patch.object(oslock, "wait_lock", side_effect=TimeoutError("busy")):
            self.assertFalse(ledger.append_once(self.p, ledger.load_run(self.p, rid)))
        self.assertEqual((self.rows(rid), (d / "final.row").exists()), ([], False))

    def test_a_real_run_that_died_before_its_row(self):
        # a real `ccx run` (fake codex) whose process ends at ledger.append, after the final record; then `ccx stats`
        code = ("import os\nfrom ccx import cli, ledger\nledger.append = lambda p, record: os._exit(7)\n"
                "cli.main(['run', '--from', 'claude', '--to', 'codex', '--model', 'gpt-6-luna', '--effort', 'low',"
                " '--no-ab', '--no-fallback', 'x'])")
        r = subprocess.run(_py(code), cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8",
                           timeout=180)
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        (d,) = [d for d in self.p.runs.iterdir() if (d / "run.json").exists()]
        rec = ledger.load_run(self.p, d.name)
        self.assertEqual((rec["state"], self.rows(d.name), (d / "final.row").exists()), ("finished", [], False))
        for _ in range(2):
            self.assertEqual(self.ccx("stats").returncode, 0)
        (row,) = self.rows(d.name)
        want = ledger._slim(rec, load_config(self.p))
        keys = ("ok", "kind", "rungs", "sessions", "usage4", "ae_usd", "seconds")
        self.assertEqual({k: row[k] for k in keys}, {k: want[k] for k in keys})
        self.assertTrue(row["usage4"].get("output_tokens"), row)


class TestWhoIsGone(FinalLockEnv):
    def test_reused_pid_is_not_the_holder(self):
        me = runners.proc_start(os.getpid())
        if not me:
            self.skipTest("no process start reader on this platform")
        other = me.rsplit(":", 1)[0] + ":1"                    # this pid, but a process that started at another time
        rid, _ = self.run_dir("finished", self.dead_pid(), {"by": "sweep", "pid": os.getpid(), "host": HOST,
                                                        "start": other})
        self.assertEqual(recover.sweep(self.p), [rid])

    def test_another_machines_closer_that_still_beats_is_not_taken_for_gone(self):
        # its closing step is slow, but its run's heartbeat goes on until the row is written
        rid, d = self.run_dir("finished", 4242, {"by": "run", "pid": 4242, "host": "another-machine"},
                              lock_age=recover.STALE_SEC + 60, host="another-machine")
        (d / "beat").write_text(str(time.time()), encoding="utf-8")
        self.assertEqual(recover.sweep(self.p), [])
        old = time.time() - recover.STALE_SEC - 5
        os.utime(d / "beat", (old, old))
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_another_machines_sweep_is_judged_by_its_claim_only(self):
        # the run's heartbeat is not the sweep's: a fresh beat does not keep a stale sweep claim alive
        rid, d = self.run_dir("finished", 4242, {"by": "sweep", "pid": 77, "host": "another-machine"},
                              lock_age=recover.STALE_SEC + 60, host="another-machine")
        (d / "beat").write_text(str(time.time()), encoding="utf-8")
        self.assertEqual(recover.sweep(self.p), [rid])


class TestUnchanged(FinalLockEnv):
    """Controls: a live closer is left to write its own row; a final record nobody claimed gets none."""

    def test_live_holder_of_a_final_record(self):
        # between _write_record and ledger.append of a live run: its own append comes next
        rid, _ = self.run_dir("finished", os.getpid(), {"by": "run", "pid": os.getpid(), "host": HOST,
                                                        "start": runners.proc_start(os.getpid())})
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertEqual(self.rows(rid), [])

    def test_live_holder_of_a_running_record(self):
        rid, _ = self.run_dir("running", os.getpid(), {"by": "run", "pid": os.getpid(), "host": HOST})
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "running")

    def test_final_record_nobody_claimed(self):
        # e.g. the credential-guard error before any attempt: a final record that never gets a row
        rid, _ = self.run_dir("finished", self.dead_pid())
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertEqual(self.rows(rid), [])

    def test_claim_final_first_wins_and_says_who(self):
        _, d = self.run_dir("running", os.getpid())
        self.assertTrue(ledger.claim_final(d, "run"))
        self.assertFalse(ledger.claim_final(d, "sweep"))
        lock = json.loads((d / "final.lock").read_text(encoding="utf-8"))
        self.assertEqual({k: lock[k] for k in ("by", "pid", "host", "start")},
                         {"by": "run", "pid": os.getpid(), "host": HOST, "start": runners.proc_start(os.getpid())})
        self.assertIn("ts", lock)

    def test_the_claim_is_worked_out_before_the_file_exists(self):
        _, d = self.run_dir("running", os.getpid())
        seen = []

        def start(pid):
            seen.append((d / "final.lock").exists())
            return None
        with mock.patch.object(runners, "proc_start", start):
            self.assertTrue(ledger.claim_final(d, "run"))
        self.assertEqual(seen, [False])


class TestOtherProcesses(FinalLockEnv):
    def test_a_live_holder_in_another_process_is_left_alone(self):
        holder = subprocess.Popen(_py("import time; time.sleep(60)"))
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait()))
        rid, _ = self.run_dir("finished", self.dead_pid(), {"by": "sweep", "pid": holder.pid, "host": HOST,
                                                        "start": runners.proc_start(holder.pid)})
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        holder.kill()
        holder.wait()
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_a_row_that_cannot_be_written_is_skipped_and_shown(self):
        # writing the row raises every time (a field of the wrong shape): every sweep skips it, no command fails, and
        # `ccx show` says the row is missing
        dead = self.dead_pid()
        rid, d = self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST}, subagent_switches="x")
        for _ in range(2):
            r = subprocess.run(_py(SWEEP), capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "[]"), r.stderr)
        self.assertEqual(self.rows(rid), [])
        self.assertEqual(self.ccx("stats").returncode, 0)
        shown = self.ccx("show", rid)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("ledger row could not be written", json.loads(shown.stdout).get("ledger_row_missing", ""))
        rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
        del rec["subagent_switches"]
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)
        self.assertNotIn("ledger_row_missing", json.loads(self.ccx("show", rid).stdout))

    def test_a_row_that_is_there_is_not_called_missing(self):
        # the closer died between its row and final.row
        dead = self.dead_pid()
        rid, d = self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})
        ledger.append_once(self.p, ledger.load_run(self.p, rid))
        (d / "final.row").unlink()
        shown = self.ccx("show", rid)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertNotIn("ledger_row_missing", json.loads(shown.stdout))
        self.assertEqual(len(self.rows(rid)), 1)

    def test_errors_outside_the_row_write_still_reach_the_caller(self):
        # the catch-all is only around append_once; a bug in judging whether to write is not swallowed
        for state, name in (("running", "_gone"), ("finished", "_row_owed")):
            rid, d = self.run_dir(state, self.dead_pid())
            with mock.patch.object(recover, name, side_effect=RuntimeError("bug")):
                with self.assertRaises(RuntimeError, msg=name):
                    recover.sweep(self.p)
            (d / "run.json").unlink()                              # out of the next round's way

    def test_an_os_error_while_judging_skips_that_run_only(self):
        self.run_dir("finished", self.dead_pid())
        with mock.patch.object(recover, "_row_owed", side_effect=OSError("denied")):
            self.assertEqual(recover.sweep(self.p), [])


class TestHeartbeatUntilTheRow(Beat1050):
    def test_the_beat_goes_on_through_closing_and_ends_after_the_row(self):
        finish, append = git_pending.finish, ledger.append
        seen = {}

        def still_beats(where):
            f = self.run_dir(self.run_ids()[0]) / "beat"
            aged(f, 700)
            seen[where] = wait_for(lambda: time.time() - f.stat().st_mtime < 30, 3)

        def slow_finish(*a, **kw):             # the slow closing step, after final.lock is taken
            still_beats("finish")
            return finish(*a, **kw)

        def slow_append(p, record):            # the row itself (ledger.lock may be waited for)
            still_beats("append")
            return append(p, record)
        with self.patched(), mock.patch.object(git_pending, "finish", slow_finish), \
                mock.patch.object(ledger, "append", slow_append):
            rec = delegate.run(self.request(), Paths(self.hub))
            self.assertEqual(rec["state"], "finished")
            self.assertEqual(seen, {"finish": True, "append": True})
            self.assertEqual(len(self.rows(rec["run_id"])), 1)
            self.assert_heartbeat_ended(rec["run_id"])


if __name__ == "__main__":
    import unittest
    unittest.main()
