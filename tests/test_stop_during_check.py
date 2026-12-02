"""#828: `ccx stop` while ccx runs the acceptance check or the review. The check is not interrupted and its result
stays; nothing more starts (no fix round, no later review); the run ends as user_stopped. Fake CLIs and a real shell
only; the check and the reviewer wait on files, not on long sleeps."""
import json
import os
import subprocess
import sys
import time
from unittest import mock

from test_stop import StopEnv, wait_for

from ccx import autonomy, ledger, stop as stop_mod
from ccx.config import Paths
from ccx.runners import pid_alive

GATE_SCRIPT = (
    "import os, sys, time\n"
    "open(sys.argv[1] + '.started', 'w').close()\n"
    "end = time.time() + 20\n"
    "while not os.path.exists(sys.argv[1]) and time.time() < end:\n"
    "    time.sleep(0.05)\n")


class TestStopDuringCheck(StopEnv):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.work / "chk.py").write_text(GATE_SCRIPT, encoding="utf-8")
        subprocess.run([*g, "add", "a.py", "chk.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        self.gate = self.work.parent / "gate-828"
        self.review_gate = self.work.parent / "review-gate-828"

    def start(self, check, review_seq="issues,pass", final=False, **env):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": review_seq, **env}
        r = self.ccx("run", "--to", "codex", *(("--model", "gpt-6.2-astra", "--effort", "high") if final else
                                           ("--model", "gpt-6-luna", "--effort", "low")), "--mode", "write",
                     "--no-fallback", "--no-ab", "--review", "on", *(("--check", check) if check else ()), "--bg",
                     "change x to 2 in a.py", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]
        self._bg = [*getattr(self, "_bg", []), run_id]
        return run_id

    def gate_check(self):
        return f'"{sys.executable}" chk.py "{self.gate}"'

    def finished(self, run_id, timeout=30):
        return wait_for(lambda: (r := self.record(run_id)).get("state") not in (None, "running") and r, timeout)

    def runs(self):
        return sorted(p.name for p in (self.hub / "ccx" / "runs").iterdir() if p.is_dir())

    def reviews(self):
        return [c for c in self.calls() if c["agent"] == "claude" and "[ccx review" in c["prompt"]]

    def codex_calls(self):
        return [c for c in self.calls() if c["agent"] == "codex"]

    def test_stop_during_the_in_loop_check_keeps_the_result_and_starts_nothing(self):
        run_id = self.start(self.gate_check())
        self.assertTrue(wait_for(lambda: (self.work.parent / "gate-828.started").exists()), "the check never started")
        t0 = time.time()
        r = self.ccx("stop", run_id)
        self.assertLess(time.time() - t0, 10, "stop blocked for the whole check")
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout)              # the request is in: not a failure
        self.assertEqual((out["stopped"], out["requested"], out["state"]), (False, True, "running"))
        self.assertIn("past the sub-agent", out["why"])
        self.assertNotIn("within a second", out["why"])
        self.assertEqual(self.record(run_id)["state"], "running")  # honest: the check is still going
        self.gate.write_text("go", encoding="utf-8")             # the check ends, and passes
        rec = self.finished(run_id)
        self.assertTrue(rec, "the run never ended")
        self.assertEqual((rec["state"], rec["kind"], rec["ok"], rec["stop_requested"]),
                         ("stopped", "user_stopped", False, True))
        self.assertTrue(rec["check"]["passed"])                  # the check ran to the end and is kept
        self.assertEqual(rec["check"]["exit"], 0)
        self.assertNotIn("review", rec)                          # a review beside the check is dropped, none later
        self.assertEqual(len(self.reviews()), 1)                 # only the one that started with the check
        self.assertEqual(len(self.codex_calls()), 1)             # no fix round
        self.assertEqual(len(self.runs()) - len(self.reviews()), 1)   # one run (plus that review's own)
        self.assertIsNone(rec["resumed_from"])
        rows = self.ledger_rows(run_id)
        self.assertEqual([x["kind"] for x in rows], ["user_stopped"])
        self.assertEqual(rec.get("pid"), None)
        shown = json.loads(self.ccx("show", run_id).stdout)      # #848: stopped, not failed; the hint says what passed
        self.assertEqual((shown["headline"], shown["ok"], shown["kind"]), ("STOPPED", False, "user_stopped"))
        self.assertIn("acceptance check passed, but not independent evidence", shown["hint"])   # a non-pytest check
        self.assertIn("what it covers is unknown", shown["hint"])                             # said as the headline reads it
        self.assertNotIn("ccx resume", shown["hint"])

    def test_stop_during_the_final_check_of_the_last_rung(self):
        # the one rung is the top of its ladder: the check runs after the attempt loop (the final path in delegate.run);
        # the other tests use a first rung with another above it, whose check runs inside the loop
        run_id = self.start(self.gate_check(), final=True)
        self.assertTrue(wait_for(lambda: (self.work.parent / "gate-828.started").exists()), "the check never started")
        self.assertEqual(json.loads(self.ccx("stop", run_id).stdout)["requested"], True)
        self.gate.write_text("go", encoding="utf-8")
        rec = self.finished(run_id)
        self.assertTrue(rec, "the run never ended")
        self.assertEqual((rec["state"], rec["kind"], rec["stop_requested"]), ("stopped", "user_stopped", True))
        self.assertTrue(rec["check"]["passed"])
        self.assertNotIn("review", rec)
        self.assertEqual(len(self.codex_calls()), 1)
        self.assertEqual(len(self.reviews()), 1)

    def test_without_a_stop_the_review_and_fix_round_run_as_before(self):
        self.gate.write_text("go", encoding="utf-8")
        run_id = self.start(self.gate_check())
        rec = self.finished(run_id, 60)
        self.assertTrue(rec)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("finished", "review_issues", True))
        self.assertNotIn("stop_requested", rec)
        self.assertTrue(rec["check"]["passed"])
        self.assertIsNone(rec["pid"])
        self.assertTrue(wait_for(lambda: len(self.codex_calls()) == 2, 30), "the fix round never started")
        self.assertTrue(wait_for(lambda: len(self.reviews()) == 2, 30))

    def stop_in_review(self, review_seq, check="python -c pass"):
        """A stop while the review runs (it waits on a file). Returns the finished record."""
        run_id = self.start(check, review_seq=review_seq, FAKE_REVIEW_GATE=str(self.review_gate))
        self.assertTrue(wait_for(lambda: (self.work.parent / "review-gate-828.started").exists()), "no review began")
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 0, r.stdout)
        out = json.loads(r.stdout)
        self.assertEqual((out["stopped"], out["requested"]), (False, True))
        self.review_gate.write_text("go", encoding="utf-8")
        rec = self.finished(run_id)
        self.assertTrue(rec, "the run never ended")
        # wait for the background ccx to exit: only then is "no fix round" settled
        ccx_pid = rec["ccx_pid"]
        self.assertTrue(wait_for(lambda: not pid_alive(ccx_pid), 20), "the run's ccx did not exit")
        return run_id, self.record(run_id)

    def check_stopped_in_review(self, run_id, rec, verdict):
        # #828: the review is its own nested run, so it is not interrupted and its verdict stays in the record, but
        # the run ends as stopped (not ok, so no auto-merge) and no fix round starts
        self.assertEqual((rec["state"], rec["kind"], rec["ok"], rec["stop_requested"]),
                         ("stopped", "user_stopped", False, True))
        self.assertEqual(rec["review"]["verdict"], verdict)
        self.assertEqual(len(self.codex_calls()), 1, "a fix round started after the stop")
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual([x["kind"] for x in self.ledger_rows(run_id)], ["user_stopped"])
        m = autonomy.merge(Paths(self.hub), run_id, {"level": "L2", "auto_merge": True}, {})
        self.assertFalse(m["can_merge"])
        self.assertTrue(any("stop was requested" in w for w in m["why_not"]), m["why_not"])

    def test_stop_during_the_review_pass_ends_stopped_and_not_ok(self):
        run_id, rec = self.stop_in_review("pass")
        self.check_stopped_in_review(run_id, rec, "pass")

    def test_stop_during_the_review_issues_ends_stopped_and_no_fix_round(self):
        run_id, rec = self.stop_in_review("issues,pass")
        self.check_stopped_in_review(run_id, rec, "issues")

    def test_stop_during_the_review_of_a_run_without_a_check(self):
        run_id, rec = self.stop_in_review("pass", check=None)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("stopped", "user_stopped", False))
        self.assertEqual(rec["review"]["verdict"], "pass")
        self.assertNotIn("check", rec)

    def test_a_stop_during_git_pending_is_in_the_record_and_the_ledger_write_849(self):
        # #849: the stop lands while ccx looks at git, after the last stop check used to be made and before the record
        # and the ledger row are written. The ledger row never carries stop_requested (its field list is fixed); the
        # record the row is built from, and run.json, both do. No fix round starts.
        from ccx import delegate, git_pending
        real, seen, at_append = git_pending.finish, {}, []

        def finish(*a, **k):
            out = real(*a, **k)
            runs = self.hub / "ccx" / "runs"
            live = [d for d in runs.iterdir() if (d / "run.json").exists()
                    and ledger.read_record(d / "run.json").get("state") == "running"]
            if len(live) == 1 and not seen:       # the top run's own finish: the review's run has ended by now
                seen["run_id"] = live[0].name
                (live[0] / "stop.request").write_text("{}", encoding="utf-8")
            return out

        real_append = ledger.append

        def append(p, record):
            at_append.append((record.get("run_id"), record.get("kind"), record.get("stop_requested")))
            return real_append(p, record)
        env = {**self.env, "FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,pass",
               "FAKE_LOG": str(self.log)}
        with (mock.patch.dict(os.environ, env),
              mock.patch.object(git_pending, "finish", finish),
              mock.patch.object(ledger, "append", append)):
            rec = delegate.run(delegate.Request(to="codex", caller="claude", brief="change x to 2 in a.py",
                                                cwd=self.work, tier="T1", mode="write", review="on", fallback=False,
                                                escalate=False, check="python -c pass"), Paths(self.hub))
        run_id = seen["run_id"]
        self.assertEqual((rec["run_id"], rec["kind"], rec["stop_requested"]), (run_id, "review_issues", True))
        self.assertIn((run_id, "review_issues", True), at_append)         # the ledger row is written from a record that has it
        stored = self.record(run_id)
        self.assertEqual((stored["state"], stored["kind"], stored["ok"], stored["stop_requested"]),
                         ("finished", "review_issues", True, True))       # unchanged: no new kind, ok as before
        self.assertEqual([x["kind"] for x in self.ledger_rows(run_id)], ["review_issues"])
        self.assertNotIn("stop_requested", self.ledger_rows(run_id)[0])   # the row's fields are as they always were
        self.assertEqual(len(self.codex_calls()), 1)                      # no fix round
        m = autonomy.merge(Paths(self.hub), run_id, {"level": "L2", "auto_merge": True}, {})
        self.assertFalse(m["can_merge"])


class TestStopPastTheSubAgent(StopEnv):
    def test_no_pid_means_nothing_to_kill_and_a_short_wait(self):
        run_id = "20261202-000000-828a"
        d = self.run_dir(run_id)
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "running", "attempts": [], "pid": None,
                                "ccx_pid": os.getpid(), "child": "codex", "ts": time.time()})
        with mock.patch.object(stop_mod, "kill_tree") as kt:
            t0 = time.time()
            out = stop_mod.stop(Paths(self.hub), run_id, wait=15)
        kt.assert_not_called()                                   # a pid the OS may have reused is never killed
        self.assertLess(time.time() - t0, 6)
        self.assertEqual((out["stopped"], out["requested"], out["killed"]), (False, True, False))
        self.assertTrue((d / "stop.request").exists())

    def test_with_a_pid_it_is_killed_as_before(self):
        run_id = "20261202-000000-828b"
        d = self.run_dir(run_id)
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "running", "attempts": [], "pid": 424242,
                                "ccx_pid": os.getpid(), "child": "codex", "ts": time.time()})
        with mock.patch.object(stop_mod, "kill_tree", return_value=True) as kt:
            out = stop_mod.stop(Paths(self.hub), run_id, wait=1)
        kt.assert_called_once_with(424242)
        self.assertEqual((out["stopped"], out["killed"]), (False, True))
        self.assertNotIn("requested", out)                       # unchanged: still the old answer
        self.assertIn("within a second", out["why"])


class TestStopFileAndNoReview(StopEnv):
    def test_merge_refuses_on_the_stop_file_alone(self):
        # the stop can land after the record was written: the file is looked at too
        run_id = "20261202-000000-828c"
        d = self.run_dir(run_id)
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "finished", "kind": "ok", "ok": True,
                                "attempts": [], "check": {"passed": True}, "review": {"verdict": "pass"},
                                "ts": time.time()})
        info = {"level": "L2", "auto_merge": True}
        before = autonomy.merge(Paths(self.hub), run_id, info, {})
        self.assertFalse(any("stop was requested" in w for w in before["why_not"]), before["why_not"])
        (d / "stop.request").write_text("{}", encoding="utf-8")
        after = autonomy.merge(Paths(self.hub), run_id, info, {})
        self.assertFalse(after["can_merge"])
        self.assertTrue(any("stop was requested" in w for w in after["why_not"]), after["why_not"])

    def test_stop_at_the_end_with_review_off_is_the_same_class_as_review_not_begun(self):
        # no review record at all (the review was never going to run): finished/ok plus stop_requested, exit 0
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                     "--review", "off", "x", env={"FAKE_STOP_AT_END": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = self.record(json.loads(r.stdout)["run_id"])
        self.assertEqual((rec["state"], rec["kind"], rec["stop_requested"]), ("finished", "ok", True))
        self.assertNotIn("review", rec)
