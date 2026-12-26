"""A piece that goes on in its conversation keeps it when a start fails before an AI was asked (#2145). Fake AI only."""
import contextlib
import subprocess
import sys
import threading
import time

from _own_procs import end_own
from test_ccx import ROOT
from test_nod import DONE, NodEnv
from test_stop import wait_for

from ccx import ledger, nod, oslock
from ccx.config import paths


class TestAStartThatFailed(NodEnv):
    def cut_off(self, yes=True):
        """A piece whose `ccx q run` and AI were ended while it was at work; the lock its next start needs."""
        self.answers(slow=[{**DONE, "hang": 120}, DONE])
        slow = self.add("slow")
        if yes:
            self.q("nod")
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude"], cwd=self.work, env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

        def begun():
            rec = ledger.look_record(paths().runs / str(self.item(slow).get("live")) / "run.json")[0] or {}
            return self.asked("slow") and rec.get("session_id") and rec.get("pid") and rec
        rec = wait_for(begun, 60)
        run.kill()
        run.wait(timeout=30)
        self.assertTrue(rec, "it never got to work")
        end_own(rec["pid"], rec.get("pid_start"))
        return slow, paths().runs / rec["run_id"] / "verdict.lock"

    @contextlib.contextmanager
    def held(self, file, seconds=None):
        """By somebody else; for so long after the next start began, or all the time."""
        f, over, before = oslock.take(file, 5, lambda: AssertionError("not free")), threading.Event(), set(paths().runs.iterdir())

        def let_go():
            if seconds is not None and wait_for(lambda: over.is_set() or set(paths().runs.iterdir()) - before, 60):
                over.wait(seconds)
            else:
                over.wait()
            oslock.let_go(f)
        t = threading.Thread(target=let_go)
        t.start()
        try:
            yield
        finally:
            over.set()
            t.join(30)

    def ends(self, slow, resuming, failed):
        it = self.item(slow)
        self.assertEqual((it["status"], [x["resuming"] for x in self.asked("slow")]), ("done", resuming), it.get("tries"))
        self.assertEqual(len(it["tries"]), failed, it["tries"])
        self.assertIn("could not lock", it["tries"][0]["why"])

    def test_it_goes_on_in_its_conversation(self):
        slow, file = self.cut_off()
        with self.held(file, 3):
            self.run_list()
        self.ends(slow, [False, True], 1)
        self.assertEqual(len({x["sid"] for x in self.asked("slow")}), 1)

    def test_one_that_cannot_go_on_begins_anew(self):
        slow, file = self.cut_off()
        with self.held(file):
            self.run_list()
        self.ends(slow, [False, False], 2)

    def test_without_a_yes_too(self):
        slow, file = self.cut_off(yes=False)
        with self.held(file):
            self.ccx("q", "resume", "--from", "claude")
        it = self.item(slow)
        self.assertEqual((it["status"], it["failures"], bool(it["resume"])), ("todo", 1, True), it)
        self.run_list()
        self.ends(slow, [False, True], 1)


def test_only_once_in_a_row_and_never_beyond_the_last_try():
    it, cfg = {"id": "q1", "run": "r1", "resume": "answer"}, {}
    first = nod.not_begun(None, it, {}, cfg, "ValueError: x")
    assert (first["resume"], first["status"], first["failures"]) == ("answer", "todo", 1)
    assert nod.not_begun(None, {**it, **first}, {}, cfg, "ValueError: x") is None
    assert nod.not_begun(None, {**it, **first, "failures": 0}, {}, cfg, "ValueError: x")["resume"]      # it worked in between
    assert "resume" not in nod.not_begun(None, {**it, "failures": 2, "tries": [{}]}, {}, cfg, "ValueError: x")
    assert nod.not_begun(None, {"id": "q1", "run": "r1"}, {}, cfg, "x") is None                         # it had none
