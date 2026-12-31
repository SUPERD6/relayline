"""A piece that goes on in its conversation keeps it when a start fails before an AI was asked (#2145). Fake AI only."""
import contextlib
import os
import shutil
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


class TestARunThatNeverBegan(NodEnv):
    """A start can fail before its record is written (no key, say). Its folder holds the words only: that is no damaged record,
    and says nothing of the job's limits (#1179)."""
    LIMITS = {"not_these": ["codex"]}

    def refused(self, req, p):
        (p.runs / req.run_id / "brief.md").write_text(req.brief, encoding="utf-8")
        raise ValueError("it needs the environment variable SOME_KEY")

    def start(self, piece, run, **more):
        with mock.patch.object(workqueue, "run", run), mock.patch.dict(os.environ, self.env):
            return workqueue._one({**self.item(piece), **more}, self.work, "claude", paths(), load_config(paths()))

    def test_it_starts_once_what_was_missing_is_there(self):
        self.answers(one=[DONE])
        one = self.add("one")
        for failures in (1, 2):
            row = self.start(one, self.refused)
            self.assertIn("SOME_KEY", row.get("error", ""), row)
            self.assertEqual((self.item(one)["failures"], self.item(one)["run"]), (failures, row["run"]))
        row = self.start(one, workqueue.run, _retry_reason="the key is there now")
        self.assertEqual((row.get("status"), len(self.asked("one"))), ("done", 1), row)

    def test_the_limits_of_the_run_before_it_still_hold(self):
        self.answers(one=[DONE])
        one, p = self.add("one"), paths()
        before = ledger.new_run_id(p)
        ledger.write_record(p.runs / before, {"run_id": before, "to": "claude", "ok": False, "state": "finished", "kind": "error",
                                              "attempts": [{"kind": "error"}], "job_limits": self.LIMITS})
        wq.update(self.work, one, run=before)
        for _ in range(2):
            self.start(one, self.refused)
        self.assertEqual(self.item(one)["again_of"], before)
        self.start(one, workqueue.run)
        rec = ledger.load_run(p, self.item(one)["run"])
        self.assertEqual((rec["job_limits"], rec["route"]["again_of"]), (self.LIMITS, before))

    def test_a_part_added_to_it_by_hand_starts_and_keeps_those_limits(self):
        self.answers(part=[DONE])
        one, p = self.add("one"), paths()
        self.start(one, self.refused)
        part = wq.add(self.work, "part", "part", to="claude", mode="read", parent=one)["id"]
        before = ledger.new_run_id(p)
        ledger.write_record(p.runs / before, {"run_id": before, "to": "claude", "ok": False, "state": "finished", "kind": "error",
                                              "attempts": [{"kind": "error"}], "job_limits": self.LIMITS})
        for had, limits in ((None, None), (before, self.LIMITS)):
            wq.update(self.work, one, again_of=had)
            wq.update(self.work, part, status="todo", run=None, again_of=None, verdict=None)
            row = self.start(part, workqueue.run)
            self.assertEqual((row.get("status"), ledger.load_run(p, row["run"]).get("job_limits")), ("done", limits), row)

    def test_one_of_an_older_ccx_that_did_not_note_it_starts_too(self):
        """Nothing of it is on record anywhere: no run.json, no line of its start, no row in the ledger."""
        self.answers(one=[DONE])
        one, p = self.add("one"), paths()
        self.start(one, self.refused)
        wq.update(self.work, one, no_start=None)
        self.assertNotIn("missing", workqueue._go_on({**self.item(one), "status": "blocked", "why": wq.STOPPED}))
        self.assertEqual(self.start(one, workqueue.run).get("status"), "done")

    def test_a_trace_of_its_beginning_is_a_lost_record(self):
        one, p = self.add("one"), paths()
        for trace in ("start", "damaged start", "beat", "words", "bad row", "row", "folder"):
            self.start(one, self.refused, _retry_reason="again")
            wq.update(self.work, one, no_start=None, status="todo", failures=0)
            run = self.item(one)["run"]
            rec = {"run_id": run, "to": "claude", "ts": 1, "started_by": {"who": "line"}}
            if trace == "start":
                ledger.write_record(p.runs / run, rec)
                (p.runs / run / "run.json").unlink()
            elif trace in ("damaged start", "beat", "words"):         # an AI may have been at work
                (p.runs / run / {"beat": "beat", "words": "events.1.log"}.get(trace, "events.jsonl")).write_text("{ half", encoding="utf-8")
            elif trace == "bad row":
                p.ledger.parent.mkdir(parents=True, exist_ok=True)
                p.ledger.write_text("{ half\n", encoding="utf-8")
            elif trace == "row":
                p.ledger.unlink()
                ledger.append(p, rec)
            else:
                shutil.rmtree(p.runs / run)
            row = self.start(one, workqueue.run)
            self.assertIn("job limits cannot be checked", row.get("skipped", ""), (trace, row))
            wq.update(self.work, one, run=None, again_of=None)
        self.assertEqual(self.asked("one"), [])

    def test_a_damaged_record_after_it_still_stops_the_piece(self):
        self.answers(one=[DONE])
        one = self.add("one")
        self.start(one, self.refused)

        def broke(req, p):
            (p.runs / req.run_id / "run.json").write_text("{ half", encoding="utf-8")
            raise OSError("refused")
        self.start(one, broke)
        row = self.start(one, workqueue.run)
        self.assertIn("job limits cannot be checked", row.get("skipped", ""), row)
        self.assertEqual(self.asked("one"), [])

    def test_a_fix_with_unknown_tries_is_still_known_after_it(self):
        """By hand, each time: the start that failed does not hide which fix run the piece goes on from."""
        self.answers(one=[DONE])
        one, p = self.add("one"), paths()
        fix = ledger.new_run_id(p)
        ledger.write_record(p.runs / fix, {"run_id": fix, "to": "claude", "ok": False, "state": "finished", "kind": "error",
                                           "review_round": 1, "resumed_from": ["7"], "attempts": [{"kind": "error"}], "job_limits": self.LIMITS})
        wq.update(self.work, one, run=fix, status="failed", failures=1, tries_incomplete=True, tries=[{"run": fix, "why": "x"}])
        self.assertIn("SOME_KEY", self.start(one, self.refused, _retry_reason="again").get("error", ""))
        row = self.start(one, workqueue.run, _retry_reason="again")
        self.assertEqual(row.get("status"), "done", row)
        self.assertEqual(ledger.load_run(p, row["run"])["job_limits"], self.LIMITS)


def test_only_the_first_failure_and_while_a_try_is_left_to_begin_anew():
    it, cfg = {"id": "q1", "run": "r1", "resume": "answer"}, {}
    first = nod.not_begun(None, it, {}, cfg, "ValueError: x")
    assert (first["resume"], first["status"], first["failures"]) == ("answer", "todo", 1)
    assert nod.not_begun(None, {**it, **first}, {}, cfg, "ValueError: x") is None
    assert nod.not_begun(None, {**it, **first, "failures": 0}, {}, cfg, "ValueError: x")["resume"]      # it worked in between
    assert nod.not_begun(None, it, {}, {"defaults": {"queue_failure_limit": 2}}, "x") is None
    assert nod.not_begun(None, {"id": "q1", "run": "r1"}, {}, cfg, "x") is None                         # it had none
