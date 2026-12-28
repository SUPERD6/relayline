"""A piece that goes on in its conversation keeps it when a start fails before an AI was asked (#2145). Fake AI only."""
import contextlib
import subprocess
import sys
import threading
from unittest import mock

from _own_procs import end_own
from test_ccx import ROOT
from test_nod import DONE, NodEnv
from test_stop import wait_for

from ccx import ledger, nod, oslock, queue as wq
from ccx.commands import workqueue
from ccx.config import load_config, paths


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
    def held(self, file, piece=None):
        """By somebody else, until a start of `piece` failed; without one all the time."""
        f, over = oslock.take(file, 5, lambda: AssertionError("not free")), threading.Event()

        def let_go():
            try:
                while not over.wait(0.05) and not (piece and self.item(piece).get("tries")):
                    pass
            finally:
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
        with self.held(file, slow):
            self.run_list()
        self.ends(slow, [False, True], 1)
        self.assertEqual(len({x["sid"] for x in self.asked("slow")}), 1)

    def test_one_that_cannot_go_on_begins_anew(self):
        slow, file = self.cut_off()
        with self.held(file):
            self.run_list()
        self.ends(slow, [False, False], 2)
        self.assertEqual(self.item(slow)["again_of"], file.parent.name)

    def test_publication_errors_are_not_a_parent_lock_refusal(self):
        p = paths()
        parent, child = ledger.new_run_id(p), ledger.new_run_id(p)
        error = ValueError("after taking the lock")
        publish = mock.Mock(side_effect=error)
        with self.assertRaises(ValueError) as raised:
            wq.note_resume(p, parent, child, publish=publish)
        self.assertIs(raised.exception, error)
        publish.assert_called_once_with()

    def test_named_again_after_it_was_given_up_and_nothing_begins(self):
        """#2146: it is given up again, not left as at work."""
        self.answers(one=[DONE])
        one = self.add("one")
        wq.update(self.work, one, status="failed", failures=3)
        it = {**self.item(one), "_retry_reason": "again"}
        with mock.patch.object(workqueue, "run", side_effect=OSError("refused")):
            workqueue._one(it, self.work, "claude", paths(), load_config(paths()))
        now = self.item(one)
        self.assertEqual((now["status"], now["live"], now["failures"]), ("failed", None, 4), now)

    def test_without_a_yes_too(self):
        slow, file = self.cut_off(yes=False)
        with self.held(file):
            self.ccx("q", "resume", "--from", "claude")
        it = self.item(slow)
        self.assertEqual((it["status"], it["failures"], bool(it["resume"])), ("todo", 1, True), it)
        self.run_list()
        self.ends(slow, [False, True], 1)


    def test_a_record_that_cannot_be_read_is_no_sign_that_nobody_was_asked(self):
        """Then the piece names that run, and nobody is asked twice in one conversation."""
        slow, _ = self.cut_off()
        wq.update(self.work, slow, status="todo", live=None, run=self.item(slow)["live"], resume=True)

        def broke(req, p):
            (p.runs / req.run_id / "run.json").write_text("{ half", encoding="utf-8")
            raise OSError("refused")
        with mock.patch.object(workqueue, "run", broke):
            it = self.item(slow)
            workqueue._one(it, self.work, "claude", paths(), load_config(paths()))
        now = self.item(slow)
        self.assertEqual((now["resume"], now["run"] != it["run"], now["failures"]), (False, True, 1), now)


def test_only_the_first_failure_and_while_a_try_is_left_to_begin_anew():
    it, cfg = {"id": "q1", "run": "r1", "resume": "answer"}, {}
    first = nod.not_begun(None, it, {}, cfg, "ValueError: x")
    assert (first["resume"], first["status"], first["failures"]) == ("answer", "todo", 1)
    assert nod.not_begun(None, {**it, **first}, {}, cfg, "ValueError: x") is None
    assert nod.not_begun(None, {**it, **first, "failures": 0}, {}, cfg, "ValueError: x")["resume"]      # it worked in between
    assert nod.not_begun(None, it, {}, {"defaults": {"queue_failure_limit": 2}}, "x") is None
    assert nod.not_begun(None, {"id": "q1", "run": "r1"}, {}, cfg, "x") is None                         # it had none
