"""#1132: a closer that died after it claimed final.lock and before it wrote the final record left the record `running`
for good: nobody could close it. The sweep and `ccx stop` now take a dead holder's claim over (final.lock.<n>), at most
ledger.TAKEOVER_MAX times per record; after that the record stays `running` and `ccx show` / `ccx stop` say so.
Hand-made records on a throwaway hub; the processes started here are plain Python, never a real agent CLI."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from test_recover_final_lock_1132 import HOST, SWEEP, FinalLockEnv, _py

from ccx import delegate, ledger, recover, runners, stop


def lock_names(d: Path) -> list[str]:
    return sorted(f.name for f in d.iterdir() if f.name.startswith("final.lock"))


class TestDeadHolderOfARunningRecord(FinalLockEnv):
    def test_run_died_after_claiming(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        self.assertEqual(recover.sweep(self.p), [rid])
        rec = ledger.load_run(self.p, rid)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("interrupted", "interrupted", False))
        self.assertEqual(len(self.rows(rid)), 1)
        self.assertEqual(lock_names(d), ["final.lock", "final.lock.1"])      # taken over beside it, nothing moved
        self.assertEqual(json.loads((d / "final.lock").read_text(encoding="utf-8"))["pid"], dead)
        self.assertEqual(recover.sweep(self.p), [])                          # again: nothing more
        self.assertEqual(len(self.rows(rid)), 1)

    def test_ccx_stop_closes_it(self):
        dead = self.dead_pid()
        rid, _ = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual((out["stopped"], out["kind"], out["state"]), (True, "user_stopped", "stopped"), out)
        self.assertEqual(out["closed_by"], "ccx stop (its ccx process was gone)")
        self.assertEqual(len(self.rows(rid)), 1)

    def test_an_older_claim_without_host_written_by_the_run(self):
        # before #1132 a claim had no host: the record's own ccx_pid / host say whether that process is gone
        dead = self.dead_pid()
        rid, _ = self.run_dir("running", dead, {"by": "run", "pid": dead})
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_an_older_claim_of_a_live_run_is_left_alone(self):
        rid, d = self.run_dir("running", os.getpid(), {"by": "run", "pid": os.getpid()})
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d)), ("running", ["final.lock"]))

    def test_an_older_claim_with_an_impossible_process_number_is_judged_by_its_age(self):
        # the same range check as for a claim with a host: a number no system call takes is not asked about
        for pid in ([1], "x", True, -1, 1.5, float("inf"), 10 ** 30):
            rid, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": pid})
            self.assertEqual(recover.sweep(self.p), [], pid)                 # fresh: nobody can tell yet
            self.assertEqual(ledger.load_run(self.p, rid)["state"], "running", pid)
            old = time.time() - recover.STALE_SEC - 5
            os.utime(d / "final.lock", (old, old))
            self.assertEqual(recover.sweep(self.p), [rid], pid)
            self.assertEqual(len(self.rows(rid)), 1, pid)

    def test_an_older_claim_is_checked_against_the_record_only_for_a_possible_number(self):
        # the record names the same impossible number: asking whether it is alive would raise, so the claim's age says
        for pid in (10 ** 30, -5):
            rid, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": pid})
            rec = {**ledger.load_run(self.p, rid), "ccx_pid": pid}
            held = ledger.final_holder(d)
            self.assertFalse(recover._holder_gone(d, *held, time.time(), rec), pid)
            self.assertTrue(recover._holder_gone(d, *held, time.time() + recover.STALE_SEC + 5, rec), pid)

    def test_a_claim_of_another_process_waits_until_it_is_stale(self):
        # an older claim by a process that can't be asked (a sweep's, no host): only untouched for STALE_SEC is gone
        rid, d = self.run_dir("running", self.dead_pid(), {"by": "sweep", "pid": self.dead_pid()})
        self.assertEqual(recover.sweep(self.p), [])
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "running")
        old = time.time() - recover.STALE_SEC - 5
        os.utime(d / "final.lock", (old, old))
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_another_machines_closer_that_still_beats_is_not_taken_over(self):
        # its closing step is slow, but its run's heartbeat goes on until the row is written
        rid, d = self.run_dir("running", 4242, {"by": "run", "pid": 4242, "host": "another-machine"},
                              lock_age=recover.STALE_SEC + 60, host="another-machine")
        (d / "beat").write_text(str(time.time()), encoding="utf-8")
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d)), ("running", ["final.lock"]))
        old = time.time() - recover.STALE_SEC - 5
        os.utime(d / "beat", (old, old))
        self.assertIsNotNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual(len(self.rows(rid)), 1)

    def test_another_machines_claim_is_judged_by_its_time(self):
        rid, d = self.run_dir("running", 4242, {"by": "sweep", "pid": 77, "host": "another-machine"},
                              host="another-machine")
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))     # fresh
        old = time.time() - recover.STALE_SEC - 5
        os.utime(d / "final.lock", (old, old))
        (d / "beat").write_text(str(time.time()), encoding="utf-8")       # the run's beat is not the sweep's
        self.assertIsNotNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))

    def test_a_reused_process_number_is_not_the_holder(self):
        me = runners.proc_start(os.getpid())
        if not me:
            self.skipTest("no process start reader on this platform")
        other = me.rsplit(":", 1)[0] + ":1"                    # this number, but a process that started at another time
        rid, _ = self.run_dir("running", self.dead_pid(), {"by": "sweep", "pid": os.getpid(), "host": HOST,
                                                        "start": other})
        self.assertEqual(recover.sweep(self.p), [rid])

    def test_a_live_holder_keeps_its_claim(self):
        rid, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": os.getpid(), "host": HOST,
                                                        "start": runners.proc_start(os.getpid())})
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d)), ("running", ["final.lock"]))

    def test_a_damaged_claim_is_judged_by_its_age(self):
        # empty (its writer died between creating and writing it) or not an object: nobody can be asked
        for text in ("", "[1]"):
            rid, d = self.run_dir("running", self.dead_pid())
            (d / "final.lock").write_text(text, encoding="utf-8")
            self.assertEqual(recover.sweep(self.p), [], text)
            old = time.time() - recover.STALE_SEC - 5
            os.utime(d / "final.lock", (old, old))
            self.assertEqual(recover.sweep(self.p), [rid], text)

    def test_a_takeover_never_makes_a_second_row(self):
        # the holder taken for gone had written the row after all (another machine, a slow finish): still one row
        dead = self.dead_pid()
        rid, _ = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        ledger.append(self.p, ledger.load_run(self.p, rid))
        self.assertIsNotNone(recover.close_dead(self.p, rid, "interrupted", "interrupted", "x", "sweep"))
        self.assertEqual(len(self.rows(rid)), 1)


class TestAFinalRecordIsLeftAlone(FinalLockEnv):
    def test_a_record_closed_meanwhile_is_not_taken_over(self):
        # the dead holder wrote the final record (its row is the sweep's to write, see _row_owed): close_dead leaves it
        dead = self.dead_pid()
        rid, d = self.run_dir("finished", dead, {"by": "run", "pid": dead, "host": HOST})
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d), self.rows(rid)),
                         ("finished", ["final.lock"], []))

    def test_a_record_closed_while_the_claim_was_taken_over_is_left_alone(self):
        # the dead holder's final record lands between the look at the record and the takeover: close_dead reads again
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        real = ledger.take_over_final

        def take(run_dir, held, by):
            won = real(run_dir, held, by)
            rec = ledger.load_run(self.p, rid)
            ledger.write_record(d, {**rec, "state": "finished", "ok": True, "kind": "ok"})
            return won
        with mock.patch.object(ledger, "take_over_final", take):
            self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], self.rows(rid)), ("finished", []))
        self.assertTrue((d / "final.lock.1").exists())


class TestGenerations(FinalLockEnv):
    def test_the_newest_claim_is_the_holder(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        self.assertEqual(ledger.final_holder(d)[0].name, "final.lock")
        (d / "final.lock.1").write_text(json.dumps({"by": "sweep", "pid": 5, "host": HOST}), encoding="utf-8")
        held = ledger.final_holder(d)
        self.assertEqual((held[0].name, held[1]["by"]), ("final.lock.1", "sweep"))
        (d / "final.lock.2").write_text(json.dumps({"by": "ccx stop", "pid": 6, "host": HOST}), encoding="utf-8")
        held = ledger.final_holder(d)
        self.assertEqual((held[0].name, held[1]["by"]), ("final.lock.2", "ccx stop"))

    def test_a_damaged_newest_claim_reads_as_empty(self):
        # the same exceptions as final.lock: unreadable text, not an object, nested too deeply
        _, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": 1, "host": HOST})
        for text in ("", '"x"', "[" * 100000 + "]" * 100000):
            (d / "final.lock.1").write_text(text, encoding="utf-8")
            self.assertEqual(ledger.final_holder(d), (d / "final.lock.1", {}), text[:5])

    def test_nobody_claimed(self):
        _, d = self.run_dir("running", self.dead_pid())
        self.assertIsNone(ledger.final_holder(d))
        (d / "final.lock.1").write_text("{}", encoding="utf-8")        # a takeover without the claim it took over
        self.assertIsNone(ledger.final_holder(d))

    def test_one_taker_wins_and_the_cap_holds(self):
        _, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": self.dead_pid(), "host": HOST})
        held = ledger.final_holder(d)
        self.assertEqual([ledger.take_over_final(d, held[0], w) for w in ("a", "b")], [True, False])
        self.assertEqual(ledger.final_holder(d)[0].name, "final.lock.1")
        self.assertFalse(ledger.takeovers_used_up(d))
        self.assertTrue(ledger.take_over_final(d, d / "final.lock.1", "c"))
        self.assertTrue(ledger.takeovers_used_up(d))
        self.assertFalse(ledger.take_over_final(d, d / f"final.lock.{ledger.TAKEOVER_MAX}", "d"))
        self.assertEqual(lock_names(d), ["final.lock", "final.lock.1", "final.lock.2"])

    def test_a_taker_that_died_too_is_taken_over(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        # a real taker: it takes the claim over and its process ends before it closes anything
        r = subprocess.run(_py("from pathlib import Path; from ccx import ledger\n"
                               f"d = Path({str(d)!r})\n"
                               "print(ledger.take_over_final(d, ledger.final_holder(d)[0], 'sweep'))"),
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "True"), r.stderr)
        self.assertEqual(lock_names(d), ["final.lock", "final.lock.1"])
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(lock_names(d), ["final.lock", "final.lock.1", "final.lock.2"])
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "interrupted")
        self.assertEqual(len(self.rows(rid)), 1)

    def test_a_taker_that_is_alive_keeps_its_claim(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        (d / "final.lock.1").write_text(json.dumps({"by": "sweep", "pid": os.getpid(), "host": HOST,
                                                    "start": runners.proc_start(os.getpid())}), encoding="utf-8")
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertIsNone(recover.close_dead(self.p, rid, "user_stopped", "stopped", "x", "ccx stop"))
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d)),
                         ("running", ["final.lock", "final.lock.1"]))

    def test_a_run_that_finds_the_newest_claim_names_it(self):
        # the run's own ccx lost final.lock to a takeover: `error` says whose claim it ran into, not the oldest one
        dead = self.dead_pid()
        rid, d = self.run_dir("running", os.getpid(), {"by": "run", "pid": dead, "host": HOST})
        (d / "final.lock.1").write_text(json.dumps({"by": "sweep", "pid": 5, "host": HOST}), encoding="utf-8")
        with mock.patch.object(delegate, "board_run"):
            closed = delegate._closed_by_another(self.p, rid, d)
        self.assertEqual(closed["ok"], False)
        self.assertTrue(closed["error"].startswith("final.lock.1 was already taken by "), closed["error"])
        self.assertIn('"by": "sweep"', closed["error"])


class TestOtherProcesses(FinalLockEnv):
    def test_takers_at_once_one_closes(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        go = Path(self.tmp.name) / "go"
        code = (f"import time; from pathlib import Path; from ccx import recover\nfrom ccx.config import Paths, hub_dir\n"
                f"while not Path({str(go)!r}).exists(): time.sleep(0.005)\n"
                f"r = recover.close_dead(Paths(hub_dir()), {rid!r}, 'interrupted', 'interrupted', 'x', 'sweep')\n"
                "print('closed' if r else 'left')")
        ps = [subprocess.Popen(_py(code), stdout=subprocess.PIPE, text=True) for _ in range(4)]
        time.sleep(1.0)                   # all four are waiting at the gate (a late one is only slower, not wrong)
        go.write_text("go", encoding="utf-8")
        outs = [pr.communicate(timeout=90)[0].strip() for pr in ps]
        self.assertEqual(sorted(outs), ["closed", "left", "left", "left"], outs)
        # a loser that read the old state and was suspended may still make a later claim; what must not change is
        # the outcome: one closer, one state, one row
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "interrupted")
        self.assertEqual(len(self.rows(rid)), 1)

    def test_a_live_holder_in_another_process_keeps_its_claim(self):
        holder = subprocess.Popen(_py("import time; time.sleep(60)"))
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait()))
        rid, d = self.run_dir("running", self.dead_pid(), {"by": "sweep", "pid": holder.pid, "host": HOST,
                                                        "start": runners.proc_start(holder.pid)})
        self.assertEqual(recover.sweep(self.p, now=time.time() + recover.STALE_SEC + 60), [])
        self.assertEqual((ledger.load_run(self.p, rid)["state"], lock_names(d)), ("running", ["final.lock"]))
        holder.kill()
        holder.wait()
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(len(self.rows(rid)), 1)

    def test_a_record_that_cannot_be_closed_is_tried_a_bounded_number_of_times(self):
        # closing it raises every time (current.n of the wrong shape). Fresh processes sweep: no command fails, the
        # takeovers stop at TAKEOVER_MAX, and `ccx show` / `ccx stop` say nobody will close it
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST},
                              current={"n": None, "agent": "codex", "cli": "codex", "model": "m", "t0": time.time()})
        self.assertFalse(recover.closing_stuck(self.p, rid))            # nothing was tried yet
        for _ in range(ledger.TAKEOVER_MAX + 2):
            r = subprocess.run(_py(SWEEP), capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "[]"), r.stderr)
        self.assertEqual(lock_names(d), ["final.lock"] + [f"final.lock.{n}" for n in range(1, ledger.TAKEOVER_MAX + 1)])
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "running")
        self.assertTrue(recover.closing_stuck(self.p, rid))
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual(out["closed_by"], "its own ccx process")       # a string, as before (fields are only added)
        self.assertIn("no longer retries", out.get("closing_failed", ""))
        self.assertIn(f"final.lock.{ledger.TAKEOVER_MAX}", out["closing_failed"])
        shown = self.ccx("show", rid)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("no longer retries", json.loads(shown.stdout).get("closing_failed", ""))
        self.assertEqual(self.ccx("stats").returncode, 0)
        self.assertEqual(lock_names(d), ["final.lock"] + [f"final.lock.{n}" for n in range(1, ledger.TAKEOVER_MAX + 1)])
        # the way out the note gives: fix the field, delete the last takeover's claim; the next sweep tries once more
        rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
        rec["current"]["n"] = 0
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (d / f"final.lock.{ledger.TAKEOVER_MAX}").unlink()
        self.assertEqual(recover.sweep(self.p), [rid])
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "interrupted")
        self.assertEqual(len(self.rows(rid)), 1)
        self.assertNotIn("closing_failed", json.loads(self.ccx("show", rid).stdout))

    def test_nothing_is_said_while_a_taker_is_alive_or_the_record_is_closed(self):
        holder = subprocess.Popen(_py("import time; time.sleep(60)"))
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait()))
        rid, d = self.run_dir("running", self.dead_pid(), {"by": "run", "pid": self.dead_pid(), "host": HOST})
        for n in range(1, ledger.TAKEOVER_MAX):
            (d / f"final.lock.{n}").write_text(json.dumps({"by": "sweep", "pid": 5, "host": HOST}), encoding="utf-8")
        (d / f"final.lock.{ledger.TAKEOVER_MAX}").write_text(
            json.dumps({"by": "sweep", "pid": holder.pid, "host": HOST, "start": runners.proc_start(holder.pid)}),
            encoding="utf-8")                                            # the last taker is another live process
        self.assertFalse(recover.closing_stuck(self.p, rid))
        self.assertNotIn("closing_failed", stop.stop(self.p, rid, wait=0.5))
        self.assertNotIn("closing_failed", json.loads(self.ccx("show", rid).stdout))
        rid2, d2 = self.run_dir("finished", self.dead_pid(), {"by": "run", "pid": self.dead_pid(), "host": HOST})
        for n in range(1, ledger.TAKEOVER_MAX + 1):          # every taker gone, as in a stuck record; but it is closed
            (d2 / f"final.lock.{n}").write_text(json.dumps({"by": "sweep", "pid": self.dead_pid(), "host": HOST}),
                                                encoding="utf-8")
        self.assertTrue(recover._holder_gone(d2, *ledger.final_holder(d2), time.time()))
        self.assertFalse(recover.closing_stuck(self.p, rid2))

    def test_a_close_that_raises_skips_that_run_and_not_the_others(self):
        ids = []
        for _ in range(2):
            dead = self.dead_pid()
            ids.append(self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})[0])
        real = recover.close_dead

        def close(p, run_id, *a, **kw):
            if run_id == min(ids):
                raise TypeError("bad record")
            return real(p, run_id, *a, **kw)
        with mock.patch.object(recover, "close_dead", close):
            self.assertEqual(recover.sweep(self.p), [max(ids)])


BAD_CURRENT = {"n": None, "agent": "codex", "cli": "codex", "model": "m", "t0": 1.0}     # closing it raises every time


class TestStopOnARecordThatCannotBeClosed(FinalLockEnv):
    """Review of #1165: `ccx stop` ran close_dead unguarded; on main this answered {stopped: false} with exit 2."""

    def stops(self, rid, times):
        outs = []
        for _ in range(times):
            r = self.ccx("stop", rid)
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)          # as main: stopped false, exit 2
            out = json.loads(r.stdout)
            self.assertEqual((out["stopped"], out["state"], out["closed_by"]), (False, "running", "its own ccx process"))
            outs.append(out)
        return outs

    def test_a_dead_holder_then_two_stops_to_the_cap(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST}, current=BAD_CURRENT)
        first, second = self.stops(rid, 2)
        self.assertIn("tries again", first["closing_failed"])          # not at the cap yet: not the "no longer" text
        self.assertNotIn("no longer retries", first["closing_failed"])
        self.assertIn("TypeError", first["closing_failed"])             # the type of the error, never the record's text
        self.assertIn("no longer retries", second["closing_failed"])    # the last takeover was this stop's own
        self.assertIn(f"final.lock.{ledger.TAKEOVER_MAX}", second["closing_failed"])
        third, = self.stops(rid, 1)
        self.assertIn("no longer retries", third["closing_failed"])
        self.assertEqual(self.rows(rid), [])

    def test_no_claim_yet_so_the_stop_claims_first(self):
        # the claim is ccx stop's own (not a takeover): the same bad record raises on main too; here it is answered
        rid, d = self.run_dir("running", self.dead_pid(), current=BAD_CURRENT)
        outs = self.stops(rid, 3)
        self.assertEqual(["tries again" in o["closing_failed"] for o in outs], [True, True, False])
        self.assertIn("no longer retries", outs[2]["closing_failed"])
        self.assertEqual(self.rows(rid), [])

    def test_the_way_out_works_after_a_stop(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST}, current=BAD_CURRENT)
        self.stops(rid, 2)
        rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
        rec["current"]["n"] = 0
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (d / f"final.lock.{ledger.TAKEOVER_MAX}").unlink()
        r = self.ccx("stop", rid)
        self.assertEqual((r.returncode, json.loads(r.stdout)["kind"]), (0, "user_stopped"), r.stderr)
        self.assertEqual(len(self.rows(rid)), 1)

    def test_show_that_uses_the_last_chance_says_so_at_once(self):
        # the sweep inside `ccx show` takes the last takeover and fails: its own claim is alive, but it is done trying
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST}, current=BAD_CURRENT)
        (d / "final.lock.1").write_text(json.dumps({"by": "sweep", "pid": self.dead_pid(), "host": HOST}),
                                        encoding="utf-8")
        shown = self.ccx("show", rid)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("no longer retries", json.loads(shown.stdout).get("closing_failed", ""))

    def test_a_takeover_row_is_not_doubled_when_final_lock_was_deleted_by_hand(self):
        # its earlier closer wrote the row; final.lock was deleted, final.lock.1 stayed: the claim is a fresh one
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead)
        (d / "final.lock.1").write_text(json.dumps({"by": "sweep", "pid": dead, "host": HOST}), encoding="utf-8")
        ledger.append(self.p, ledger.load_run(self.p, rid))
        self.assertIsNotNone(recover.close_dead(self.p, rid, "interrupted", "interrupted", "x", "sweep"))
        self.assertEqual(len(self.rows(rid)), 1)


BOOM = ("def boom(*a, **k):\n    raise OSError(28, 'No space left on device')\n")


class TestStopWhenTheLedgerOrTheRecordFails(FinalLockEnv):
    """Second review of #1165: what `ccx stop` says depends on how far closing got before it failed."""

    def stop_with(self, rid, patch_lines):
        code = f"from ccx import cli, ledger\n{BOOM}{patch_lines}\nraise SystemExit(cli.main(['stop', {rid!r}]))"
        r = subprocess.run(_py(code), cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8",
                           timeout=120)
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, json.loads(r.stdout)

    def test_the_record_was_written_and_only_the_row_failed(self):
        for dead_holder in (True, False):          # a takeover (append_once), and ccx stop's own first claim (append)
            dead = self.dead_pid()
            rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST} if dead_holder else None)
            rc, out = self.stop_with(rid, "ledger.append = boom\nledger.append_once = boom")
            self.assertEqual(rc, 0, out)
            self.assertEqual((out["stopped"], out["state"], out["kind"], out["closed_by"]),
                             (True, "stopped", "user_stopped", "ccx stop (its ccx process was gone)"), out)
            self.assertNotIn("closing_failed", out)
            self.assertIn("next sweep", out["ledger_row_missing"])
            self.assertIn(str(recover.SWEEP_DAYS), out["ledger_row_missing"])
            self.assertEqual((ledger.load_run(self.p, rid)["state"], self.rows(rid)), ("stopped", []))
            self.assertEqual(recover.sweep(self.p), [rid])                  # the row comes with the next sweep
            self.assertEqual(len(self.rows(rid)), 1)
            self.assertNotIn("ledger_row_missing", json.loads(self.ccx("show", rid).stdout))

    def test_the_record_could_not_be_written_and_it_is_not_a_field_shape_problem(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})
        rc, out = self.stop_with(rid, "ledger.write_record = boom")
        self.assertEqual((rc, out["stopped"], out["state"], out["closed_by"]), (2, False, "running",
                                                                              "its own ccx process"), out)
        self.assertIn("OSError", out["closing_failed"])
        self.assertIn("tries again", out["closing_failed"])
        self.assertNotIn("field", out["closing_failed"])
        self.assertNotIn("ledger_row_missing", out)

    def test_somebody_else_closed_it_meanwhile(self):
        dead = self.dead_pid()
        rid, d = self.run_dir("running", dead, {"by": "run", "pid": dead, "host": HOST})

        def other_closer(p, run_id, *a, **kw):                   # another process writes the final record, then we fail
            ledger.write_record(d, {**ledger.load_run(p, run_id), "state": "finished", "ok": True, "kind": "ok"})
            raise OSError("late")
        with mock.patch.object(recover, "close_dead", other_closer):
            out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual((out["stopped"], out["state"], out["closed_by"]), (True, "finished", "its own ccx process"))
        self.assertNotIn("closing_failed", out)
        self.assertNotIn("ledger_row_missing", out)


if __name__ == "__main__":
    import unittest
    unittest.main()
