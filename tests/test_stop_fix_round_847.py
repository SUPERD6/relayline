"""#847: `ccx stop <run_id>` on a run that ended because its review found problems, while ccx runs the fix round (a run
of its own, new id): the stop goes to that fix round and says so. Only the run's own fix round is followed. Fake CLIs
and a real shell only; the fix round's check waits on a file, not on a long sleep."""
import json
import os
import subprocess
import sys
import time

from test_stop import StopEnv, wait_for

from ccx import ledger
from ccx.config import Paths
from ccx.runners import pid_alive
from ccx.stop import stop

# the first call (the first run's check) passes at once; the second (the fix round's) waits for a file
COUNT_CHECK = (
    "import os, sys, time\n"
    "c = sys.argv[1]\n"
    "if not os.path.exists(c):\n"
    "    open(c, 'w').close(); sys.exit(0)\n"
    "open(c + '.started', 'w').close()\n"
    "end = time.time() + 25\n"
    "while not os.path.exists(c + '.go') and time.time() < end:\n"
    "    time.sleep(0.05)\n")


def write_run(env, run_id, **fields):
    d = env.run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    ledger.write_record(d, {"run_id": run_id, "to": "codex", "attempts": [], "ts": time.time(), **fields})
    return d


class TestStopFollowsTheFixRound(StopEnv):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.work / "cnt.py").write_text(COUNT_CHECK, encoding="utf-8")
        subprocess.run([*g, "add", "a.py", "cnt.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        self.cnt = self.work.parent / "cnt"

    def codex_calls(self):
        return [c for c in self.calls() if c["agent"] == "codex"]

    def start_chain(self):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--no-ab", "--review", "on", "--check", f'"{sys.executable}" cnt.py "{self.cnt}"',
                     "--bg", "change x to 2 in a.py",
                     env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,pass"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]
        self._bg = [*getattr(self, "_bg", []), run_id]
        return run_id

    def fix_round(self, run_id):
        runs = self.hub / "ccx" / "runs"
        for d in sorted(runs.iterdir()):
            r = self.record(d.name)
            if r.get("resumed_from") == run_id and r.get("review_round") == 1:
                return r
        return {}

    def test_stop_on_the_first_id_stops_the_running_fix_round_and_names_it(self):
        run_id = self.start_chain()
        self.assertTrue(wait_for(lambda: (self.work.parent / "cnt.started").exists(), 40), "no fix round check began")
        fix = self.fix_round(run_id)
        self.assertEqual(fix.get("state"), "running")
        first = self.record(run_id)
        self.assertEqual((first["state"], first["kind"]), ("finished", "review_issues"))
        calls = len(self.codex_calls())
        r = self.ccx("stop", run_id)
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout)                       # the stop was taken: not "nothing to stop"
        self.assertEqual(out["run_id"], fix["run_id"])                    # what was stopped is the fix round
        self.assertNotEqual(out["run_id"], run_id)
        self.assertIn(run_id, out["why"])                                 # and the person is told which is which
        self.assertIn(fix["run_id"], out["why"])
        self.assertTrue((self.run_dir(fix["run_id"]) / "stop.request").exists())
        self.assertFalse((self.run_dir(run_id) / "stop.request").exists())  # nothing written into the first run
        (self.work.parent / "cnt.go").write_text("go", encoding="utf-8")
        self.assertTrue(wait_for(lambda: not pid_alive(first["ccx_pid"]), 40), "the run's ccx did not exit")
        fix = self.record(fix["run_id"])
        self.assertEqual((fix["state"], fix["kind"], fix["stop_requested"]), ("stopped", "user_stopped", True))
        self.assertEqual(len(self.codex_calls()), calls)                  # nothing was started after the stop
        first = self.record(run_id)
        self.assertEqual((first["state"], first["kind"], first["ok"]), ("finished", "review_issues", True))  # as it was
        # once the whole chain is over, the first id answers exactly as before
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout), {"run_id": run_id, "stopped": False, "state": "finished",
                                                "kind": "review_issues", "why": "not running: nothing to stop"})

    def test_only_this_runs_own_fix_round_is_followed(self):
        rid, other = "20261202-000000-847a", "20261202-000001-847b"
        d = write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1")
        # a `ccx resume` the person started later: resumed_from points back, but it is not a fix round (review_round 0)
        write_run(self, other, state="running", resumed_from=rid, review_round=0, ccx_pid=os.getpid(), pid=None)
        out = stop(Paths(self.hub), rid, wait=0)
        self.assertEqual(out, {"run_id": rid, "stopped": False, "state": "finished", "kind": "review_issues",
                               "why": "not running: nothing to stop"})
        self.assertFalse((d / "stop.request").exists())
        self.assertFalse((self.run_dir(other) / "stop.request").exists())

    def test_a_fix_round_of_another_run_is_not_followed(self):
        rid, mine, theirs = "20261202-000000-847c", "20261202-000001-847d", "20261202-000002-847e"
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1")
        write_run(self, mine, state="finished", kind="review_issues", ok=True, session_id="s2")
        write_run(self, theirs, state="running", resumed_from=mine, review_round=1, ccx_pid=os.getpid(), pid=None)
        out = stop(Paths(self.hub), rid, wait=0)
        self.assertEqual((out["run_id"], out["stopped"], out["why"]), (rid, False, "not running: nothing to stop"))
        self.assertFalse((self.run_dir(theirs) / "stop.request").exists())

    def test_a_finished_fix_round_or_a_run_without_one_answers_as_before(self):
        rid, fix = "20261202-000000-847f", "20261202-000001-847g"
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1")
        write_run(self, fix, state="finished", kind="ok", ok=True, resumed_from=rid, review_round=1, review_of=rid)
        out = stop(Paths(self.hub), rid, wait=0)
        self.assertEqual(out, {"run_id": rid, "stopped": False, "state": "finished", "kind": "review_issues",
                               "why": "not running: nothing to stop"})
        plain = "20261202-000002-847h"
        write_run(self, plain, state="finished", kind="ok", ok=True, session_id="s3")
        self.assertEqual(stop(Paths(self.hub), plain, wait=0)["why"], "not running: nothing to stop")

    def test_a_running_fix_round_with_no_pid_gets_the_request(self):
        rid, fix = "20261202-000000-847i", "20261202-000001-847j"
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1")
        write_run(self, fix, state="running", resumed_from=rid, review_round=1, ccx_pid=os.getpid(), pid=None,
                  child="codex")
        t0 = time.time()
        out = stop(Paths(self.hub), rid, wait=15)
        self.assertLess(time.time() - t0, 6)
        self.assertEqual((out["run_id"], out["requested"], out["stopped"]), (fix, True, False))
        self.assertIn(rid, out["why"])
        self.assertTrue((self.run_dir(fix) / "stop.request").exists())
        self.assertFalse((self.run_dir(rid) / "stop.request").exists())
