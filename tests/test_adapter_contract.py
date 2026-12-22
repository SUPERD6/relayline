"""One set of questions for every way ccx drives an agent. An implementation that passes them can replace another one
without anything above ccx/agents noticing. Today: Antigravity on its own headless flags, and over ACP. Fake CLIs only.

To add a way: one more `Way` in WAYS, with a fake that knows the same FAKE_STATUS words."""
import os
import signal
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from test_ccx import FAKES

from ccx import runners
from ccx.agents import acp

PLAN, WRITE = ["--mode", "plan", "--sandbox"], ["--mode", "auto"]


@dataclass(frozen=True)
class Way:
    name: str
    agent: str
    fake: str
    over_acp: bool


WAYS = (Way("headless", "antigravity", "fake_antigravity.py", False),
        Way("acp", "antigravity", "fake_antigravity.py", True))


def gone(pid: int) -> bool:
    if not runners.pid_alive(pid):
        return True
    try:        # a killed orphan nobody has collected yet (a container without an init) is not running
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[0] == "Z"
    except OSError:
        return os.name != "nt" and not runners.pid_alive(pid)


class Contract:
    way: Way

    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)       # last: cleanups run in reverse
        self.root = Path(d.name)
        self.cwd, self.state = self.root / "work", self.root / "state"
        self.cwd.mkdir()
        self.state.mkdir()
        self.pids = self.state / "pids"
        self.addCleanup(self.end_leftovers)

    def end_leftovers(self):
        """The fake's own child after a run that crashed: started by this test, so ended by it, by pid."""
        for pid in map(int, self.pids.read_text(encoding="utf-8").split() if self.pids.exists() else ()):
            if not gone(pid):
                os.kill(pid, signal.SIGTERM)

    def go(self, status, perm=WRITE, model="gemini-4-hydrogen-medium", resume=None, timeout=60, stop=None, seen=None,
           prompt="do the task"):
        env = {**os.environ, f"CCX_{self.way.agent.upper()}_BIN": str(FAKES / self.way.fake),
               f"FAKE_STATUS_{self.way.agent.upper()}": status, "FAKE_PIDS": str(self.pids),
               "FAKE_LOG": str(self.state / "log")}
        with mock.patch.dict(os.environ, env), mock.patch.object(acp, "enabled", return_value=self.way.over_acp):
            inv = runners.BUILDERS[self.way.agent](model=model, effort="medium", perm=list(perm), cwd=self.cwd,
                                                   prompt=prompt, run_dir=self.state, resume_id=resume)
            return runners.execute(self.way.agent, inv, timeout, env, stop_file=stop,
                                   on_session=seen.append if seen is not None else None)[0]

    def files(self):
        return sorted(f.name for f in self.cwd.iterdir())

    def test_1_finished_gives_the_result(self):
        seen = []
        oc = self.go("done", seen=seen)
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual((oc.kind, oc.result["status"], self.files()), ("ok", "done", ["agy.txt"]))
        self.assertEqual(seen, [oc.session_id])
        self.assertEqual([oc.usage[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens")],
                         [3000, 6000, 300])

    def test_2_read_only_changes_no_file_even_when_it_tries(self):
        oc = self.go("tries_write", perm=PLAN)
        self.assertEqual(self.files(), [])
        self.assertEqual(oc.permission_denials, 1)

    def test_3_died_midway_is_not_finished(self):
        oc = self.go("dies", perm=PLAN)
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None))
        self.assertTrue(oc.session_id)                       # what is needed to go on with it, and what it had used
        self.assertEqual(oc.usage["output_tokens"], 300)
        self.assertIn("made-up crash", oc.error)

    def test_4_stop_leaves_nothing_running(self):
        stop = self.state / "stop"

        def press():
            for _ in range(300):
                if self.pids.exists() and self.pids.read_text(encoding="utf-8"):
                    break
                time.sleep(0.05)
            stop.write_text("", encoding="utf-8")
        threading.Thread(target=press, daemon=True).start()
        oc = self.go("timeout", stop=stop)
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "user_stopped", None))
        self.all_gone()

    def test_4b_timeout_leaves_nothing_running(self):
        oc = self.go("timeout", timeout=5)
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "timeout", None))
        self.assertTrue(oc.session_id)
        self.all_gone()

    def all_gone(self):
        pids = [int(x) for x in self.pids.read_text(encoding="utf-8").split()]
        self.assertEqual(len(pids), 2)                       # the agent and a process it started
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(map(gone, pids)):
            time.sleep(0.05)
        self.assertEqual([p for p in pids if not gone(p)], [])

    def test_5_out_of_quota_is_recognised(self):
        oc = self.go("quota")
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "quota", None))

    def test_6_not_logged_in_is_recognised(self):
        oc = self.go("no_login")
        self.assertEqual((oc.ok, oc.kind, oc.auth_problem, oc.result), (False, "auth", True, None))

    def test_7_what_it_cannot_do_is_said(self):
        oc = self.go("bad_model")
        self.assertEqual((oc.ok, oc.kind), (False, "model"))
        oc = self.go("done", model="does-not-exist-model")
        self.assertEqual((oc.ok, oc.kind), (False, "model"))
        self.assertIn("does-not-exist-model", oc.error)
        oc = self.go("done", resume="no-such-session")       # never a new conversation in place of the one asked for
        self.assertEqual((oc.ok, oc.result), (False, None))
        self.assertIn("not found", oc.error)
        self.assertEqual(self.files(), [])

    def test_8_an_answer_that_is_not_the_result(self):
        oc = self.go("bad_schema")
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None))

    def test_9_no_model_given_runs_on_the_accounts_own(self):
        oc = self.go("done", model=acp.ACCOUNT_MODEL)
        self.assertTrue(oc.ok, oc.error)
        self.assertNotIn('"--model"', (self.state / "log").read_text(encoding="utf-8"))

    def test_10_refused_and_silent_is_not_done_whatever_the_status_says(self):
        """agy 1.6.1 for real: status SUCCESS, exit code 0, an empty response and denied_actions."""
        for perm in (PLAN, WRITE):
            oc = self.go("always_asks", perm=perm)
            self.assertEqual((oc.ok, oc.kind, oc.result, self.files()), (False, "error", None, []))
            self.assertGreaterEqual(oc.permission_denials, 1)
            self.assertIn("no result: ended after a request", oc.error)


class TestHeadless(Contract, unittest.TestCase):
    way = WAYS[0]


class TestAcp(Contract, unittest.TestCase):
    way = WAYS[1]


if __name__ == "__main__":
    unittest.main()
