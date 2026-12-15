"""#1136: `ccx stop` on a run whose own ccx process is gone, while another live process (a sweep, another `ccx stop`)
holds the closing claim (final.lock), used to answer `closed_by: "its own ccx process"` as if the run's own process were
about to close it. It now says what is true: the run's process is gone, who holds the claim, and what to do.
The holder is a plain Python process started here and ended here (its PID recorded); never a real agent CLI."""
import json
import subprocess

from test_recover_final_lock_1132 import HOST, FinalLockEnv, _py

from ccx import ledger, recover, runners, stop

OLD = "its own ccx process"


class TestStopWhileAnotherProcessHoldsTheClaim(FinalLockEnv):
    def live_holder(self):
        holder = subprocess.Popen(_py("import time; time.sleep(60)"))
        self.addCleanup(lambda: (holder.poll() is None and holder.kill(), holder.wait()))
        return holder

    def held_run(self, by="sweep"):
        holder = self.live_holder()
        rid, d = self.run_dir("running", self.dead_pid(), {"by": by, "pid": holder.pid, "host": HOST,
                                                          "start": runners.proc_start(holder.pid)})
        return holder, rid, d

    def test_it_says_who_holds_the_claim_and_that_the_runs_own_process_is_gone(self):
        holder, rid, d = self.held_run()
        out = stop.stop(self.p, rid, wait=0.5)
        # the fields that already existed keep their meaning
        self.assertEqual((out["stopped"], out["state"], out["kind"], out["killed"]), (False, "running", None, False))
        # what was wrong: it no longer claims the run's own process is closing the record
        self.assertNotEqual(out["closed_by"], OLD)
        self.assertIsInstance(out["closed_by"], str)
        self.assertNotIn(OLD, out["why"])
        self.assertEqual({k: out["closing_held_by"][k] for k in ("by", "pid", "host")},
                         {"by": "sweep", "pid": holder.pid, "host": HOST})
        self.assertIn(str(holder.pid), out["why"])
        self.assertIn("sweep", out["why"])
        self.assertIn(f"ccx stop {rid}", out["why"])          # what to do: look again in a moment
        self.assertNotIn("closing_failed", out)               # nothing failed: it is somebody else's turn
        # nothing was touched: the live holder keeps its claim, the record stays as it was
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "running")
        self.assertEqual(sorted(f.name for f in d.iterdir() if f.name.startswith("final.lock")), ["final.lock"])

    def test_the_command_exits_as_before(self):
        _, rid, _ = self.held_run()
        r = self.ccx("stop", rid)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)        # stopped is false: exit 2, as before
        out = json.loads(r.stdout)
        self.assertEqual((out["stopped"], out["state"]), (False, "running"))
        self.assertNotEqual(out["closed_by"], OLD)
        self.assertEqual(out["closing_held_by"]["by"], "sweep")

    def test_once_the_holder_has_ended_ccx_stop_takes_the_claim_over(self):
        holder, rid, d = self.held_run()
        self.assertEqual(stop.stop(self.p, rid, wait=0.5)["closing_held_by"]["pid"], holder.pid)
        holder.kill()
        holder.wait()
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual((out["stopped"], out["state"], out["closed_by"]), (True, "stopped",
                                                                           "ccx stop (its ccx process was gone)"))
        self.assertNotIn("closing_held_by", out)

    def test_a_claim_nobody_could_read_yet_is_still_said_not_made_up(self):
        # a closer between creating final.lock and writing it: no by, no pid to name
        rid, d = self.run_dir("running", self.dead_pid(), None)
        (d / "final.lock").write_text("", encoding="utf-8")
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual((out["stopped"], out["state"]), (False, "running"))
        self.assertNotEqual(out["closed_by"], OLD)
        self.assertEqual(out["closing_held_by"], {})
        self.assertNotIn("None", out["why"])

    def test_a_damaged_claim_is_not_copied_into_the_answer(self):
        # a hand-edited claim: a long text, a pid that is not a number; neither is printed
        holder = self.live_holder()
        rid, d = self.run_dir("running", self.dead_pid(), None)
        (d / "final.lock").write_text(json.dumps({"by": "x" * 500 + "\n$(boom)", "pid": "7; rm", "host": HOST}),
                                      encoding="utf-8")
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertNotEqual(out["closed_by"], OLD)
        self.assertNotIn("boom", json.dumps(out))
        self.assertNotIn("7; rm", json.dumps(out))
        self.assertNotIn("pid", out["closing_held_by"])
        self.assertTrue(holder.poll() is None)

    def test_a_claim_made_on_another_machine_does_not_send_you_to_look_here(self):
        # a shared hub folder: the number is that machine's, and only the claim's age tells whether it is gone
        rid, d = self.run_dir("running", self.dead_pid(), {"by": "sweep", "pid": 4242, "host": "other-box.lan"})
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual((out["stopped"], out["state"]), (False, "running"))
        self.assertNotEqual(out["closed_by"], OLD)
        self.assertEqual(out["closing_held_by"], {"by": "sweep", "pid": 4242, "host": "other-box.lan"})
        self.assertIn("another machine", out["why"])
        self.assertIn("other-box.lan", out["why"])
        self.assertIn("4242", out["why"])
        self.assertNotIn("tasklist", out["why"])
        self.assertNotIn("ps -p", out["why"])
        self.assertIn(f"{recover.STALE_SEC // 60} minutes", out["why"])       # not "as soon as it has ended"
        self.assertNotIn("Once that process has ended", out["why"])
        self.assertEqual(ledger.load_run(self.p, rid)["state"], "running")

    def test_a_claim_of_this_machine_keeps_the_local_advice(self):
        holder, rid, _ = self.held_run()
        why = stop.stop(self.p, rid, wait=0.5)["why"]
        self.assertIn("tasklist", why)
        self.assertIn(f"ps -p {holder.pid}", why)
        self.assertIn("Once that process has ended", why)
        self.assertNotIn("another machine", why)

    def test_a_host_that_is_not_a_machine_name_is_not_copied(self):
        # free text in the claim's host: not in the answer, and the advice is the one for a claim from elsewhere
        for text in ("a b\n$(boom)", "x" * 300, "h‮x", "café"):
            rid, _ = self.run_dir("running", self.dead_pid(), {"by": "sweep", "pid": 4242, "host": text})
            out = stop.stop(self.p, rid, wait=0.5)
            self.assertNotIn("host", out["closing_held_by"], text)
            self.assertNotIn("boom", json.dumps(out), text)
            self.assertNotIn(text[:20], out["why"], text)
            self.assertNotIn("tasklist", out["why"], text)

    def test_the_other_ways_a_claim_can_stand_still_say_what_they_said(self):
        # the claim is this very process's (closing just failed, closing_failed says so): closed_by is unchanged
        rid, d = self.run_dir("running", self.dead_pid(), None)
        ledger.claim_final(d, "ccx stop")
        out = stop.stop(self.p, rid, wait=0.5)
        self.assertEqual(out["closed_by"], OLD)
        self.assertNotIn("closing_held_by", out)
