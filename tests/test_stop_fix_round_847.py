"""#847: `ccx stop <run_id>` on a run that ended because its review found problems, while ccx runs the fix round (a run
of its own, new id): the stop goes to that fix round and says so. Only the run's own fix round is followed. Fake CLIs
and a real shell only; the fix round's check waits on a file, not on a long sleep."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest
from test_stop import StopEnv, wait_for

from ccx import automerge, ledger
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
        self.assertEqual(out["followed_from"], run_id)                    # machine-readable: the id that was given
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
        for rid in (run_id, fix["run_id"]):                               # no auto-merge of either after the stop
            m = automerge.merge(Paths(self.hub), rid, {"level": "L2", "auto_merge": True}, {})
            self.assertFalse(m["can_merge"], (rid, m["why_not"]))
        # once the whole chain is over, the first id answers exactly as before
        r = self.ccx("stop", run_id)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout), {"run_id": run_id, "stopped": False, "state": "finished",
                                                "kind": "review_issues", "why": "not running: nothing to stop"})

    def test_the_fix_round_that_appears_a_moment_later_is_found_and_stopped(self):
        # the first run is on disk, its fix round's run.json is written a second later (it can take up to
        # fixrounds.FIX_ROUND_GRACE): ccx stop looks for it while it waits
        rid, fix = "20261202-000000-847k", "20261202-000001-847l"
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1", ccx_pid=os.getpid())
        timer = threading.Timer(1.0, write_run, (self, fix), dict(
            state="running", resumed_from=rid, review_round=1, ccx_pid=os.getpid(), pid=None, child="codex"))
        timer.start()
        try:
            t0 = time.time()
            out = stop(Paths(self.hub), rid, wait=15)
        finally:
            timer.join()
        self.assertLess(time.time() - t0, 10)
        self.assertGreaterEqual(time.time() - t0, 0.9)                    # it did wait for it
        self.assertEqual((out["run_id"], out["followed_from"], out["requested"]), (fix, rid, True))
        self.assertTrue((self.run_dir(fix) / "stop.request").exists())
        self.assertFalse((self.run_dir(rid) / "stop.request").exists())

    def test_a_fix_round_that_takes_longer_to_end_is_answered_as_by_its_own_id(self):
        # #1864: on a slow machine its check had not ended when ccx stop answered. The request is in, so exit 0 on
        # either id (docs/features.md); an active run the fix round started is still named, and is what makes it a 2
        rid, fix, inner = "20261202-000000-847p", "20261202-000001-847q", "20261202-000002-847r"
        alive = {"state": "running", "ccx_pid": os.getpid(), "pid": None, "child": "codex"}
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1", ccx_pid=os.getpid())
        write_run(self, fix, resumed_from=rid, review_round=1, **alive)
        for given in (fix, rid):
            r = self.ccx("stop", given, "--wait", "0.2")
            out = json.loads(r.stdout)
            self.assertEqual((r.returncode, out["run_id"], out["requested"], out["stopped"], out["state"]),
                             (0, fix, True, False, "running"), r.stdout)
            self.assertFalse({"status", "children"} & out.keys(), r.stdout)
        write_run(self, inner, parent_run=fix, **alive)
        r = self.ccx("stop", rid, "--wait", "0.2")
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["status"], [c["run_id"] for c in out["children"]]),
                         (2, "stop_unknown", [inner]), r.stdout)
        self.assertTrue((self.run_dir(inner) / "stop.request").exists())

    def test_no_fix_round_shows_up_while_it_may_still_start_says_so_and_exits_2(self):
        rid = "20261202-000000-847m"
        write_run(self, rid, state="finished", kind="review_issues", ok=True, session_id="s1", ccx_pid=os.getpid())
        t0 = time.time()
        r = self.ccx("stop", rid, "--wait", "1")
        self.assertGreaterEqual(time.time() - t0, 0.9)
        self.assertEqual(r.returncode, 2, r.stdout)                       # the exit code is what it was
        out = json.loads(r.stdout)
        self.assertEqual((out["run_id"], out["stopped"], out["state"], out["kind"]),
                         (rid, False, "finished", "review_issues"))
        self.assertNotIn("followed_from", out)
        self.assertIn("may start any moment", out["why"])
        self.assertIn(f"ccx show {rid} --wait", out["why"])
        self.assertFalse((self.run_dir(rid) / "stop.request").exists())

    @pytest.mark.serial
    def test_no_waiting_when_no_fix_round_is_due(self):
        plain = {"state": "finished", "kind": "review_issues", "ok": True, "session_id": "s1"}
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        cases = {
            "847n": dict(plain, ccx_pid=dead.pid),                         # its ccx is gone: nothing can start it
            "847o": dict(plain, ccx_pid=os.getpid(), stop_requested=True),  # a stop was requested: none will start
            "847p": dict(plain, ccx_pid=os.getpid(), max_usd={"cap": 1}),   # --max-usd kept it back
            "847q": dict(plain, ccx_pid=os.getpid(), verdict={"ok": True}),  # the lead already gave a verdict
            "847r": dict(plain, ccx_pid=os.getpid(), session_id=None),      # no session to fix in
        }
        for tag, fields in cases.items():
            rid = f"20261202-000000-{tag}"
            write_run(self, rid, **fields)
            t0 = time.time()
            out = stop(Paths(self.hub), rid, wait=15)
            self.assertLess(time.time() - t0, 3, tag)
            self.assertEqual(out["why"], "not running: nothing to stop", tag)
        old = "20261202-000000-847s"                                       # ended longer ago than the grace
        d = write_run(self, old, **dict(plain, ccx_pid=os.getpid()))
        past = time.time() - 120
        os.utime(d / "run.json", (past, past))
        t0 = time.time()
        self.assertEqual(stop(Paths(self.hub), old, wait=15)["why"], "not running: nothing to stop")
        self.assertLess(time.time() - t0, 3)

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
