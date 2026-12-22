"""#1623: a verdict on a queue piece is two writes, the run's record and the queue. Whatever command gives it,
a stop between the two (power loss, a killed window) must never leave a queue that says accepted over a run nobody
judged: that piece would release what waits on it with nothing to show why, and a used grant could not repair it.
The other way round is fine: the queue still asks, and giving the verdict again completes it."""
import contextlib
import io
import json
from unittest import mock

from ccx import cli, ledger, verdicts
from ccx import queue as wq
from test_grants_actions_1358 import GrantEnv


class Cut(BaseException):
    """The process is gone: nothing in ccx may catch it."""


class VerdictEnv(GrantEnv):
    def both(self, i):
        """What the queue and the run's record say about piece `i`."""
        it = wq.load(self.work)["items"][i]
        return it.get("verdict"), (ledger.load_run(self.p, it["run"]).get("verdict") or {}).get("ok")


class TestCutBetweenTheTwoWrites(VerdictEnv):
    def command(self, name, ids):
        here = ("--cwd", str(self.work))
        run = wq.load(self.work)["items"][ids[0]]["run"]
        note = [x for i in ids for x in ("--note", f"{i}: read it")] if len(ids) > 1 else ["--note", "read it"]
        return {"verify": ["verify", run, "--ok", "1", *note],
                "done": ["q", "done", *ids, "--ok", "1", *note, *here],
                "accept": ["q", "accept", *ids, *here]}[name]

    def cut_before(self, argv, n):
        """Run the command; the process dies right before its write number `n` (records and queue together).
        False: it had fewer writes and finished."""
        left, record, append = [n], verdicts._write_record, wq._append_many

        def count(real):
            def write(*a, **k):
                left[0] -= 1
                if left[0] == 0:
                    raise Cut
                return real(*a, **k)
            return write
        with mock.patch.object(verdicts, "_write_record", count(record)), \
                mock.patch.object(wq, "_append_many", count(append)), contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.main(argv)
            except Cut:
                return True
        return False

    def every_cut(self, name, pieces=1, grant=False, status="done", ok=True):
        """Each place the command could die, on fresh pieces, until it gets through."""
        for n in range(1, 12):
            ids = [self.piece(f"{name} {n} {k}", {f"{name}{n}{k}.txt": "a\n"}, status=status) for k in range(pieces)]
            argv = [("0" if x == "1" else x) if not ok else x for x in self.command(name, ids)]
            cut = self.cut_before([*argv, "--grant", self.issue(argv)] if grant else argv, n)
            for i in ids:
                with self.subTest(cut_before_write=n, piece=i):
                    queue, run = self.both(i)
                    self.assertFalse(queue is ok and run is not ok, "the queue has a verdict the run never got")
                    self.assertTrue(cut or (queue, run) == (ok, ok))
            if not cut:
                self.assertGreater(n, pieces + 1)    # every write was tried as the last one
                return
            with contextlib.redirect_stdout(io.StringIO()):      # giving the verdict again completes it
                self.assertEqual(cli.main(argv), 0)
            for i in ids:
                with self.subTest(again_after=n, piece=i):
                    self.assertEqual(self.both(i), (ok, ok))
        self.fail("the command never got through")

    def test_done(self):
        self.every_cut("done")

    def test_done_two(self):
        self.every_cut("done", pieces=2)

    def test_done_with_a_grant(self):
        self.every_cut("done", grant=True)

    def test_done_two_with_a_grant(self):
        self.every_cut("done", pieces=2, grant=True)

    def test_done_not_ok_with_a_grant(self):
        self.every_cut("done", pieces=2, grant=True, ok=False)

    def test_accept(self):
        self.every_cut("accept")

    def test_accept_with_a_grant(self):
        self.every_cut("accept", grant=True)

    def test_verify(self):
        self.every_cut("verify", status="unverified")

    def test_verify_with_a_grant(self):
        self.every_cut("verify", grant=True, status="unverified")


class TestSlowVerdicts(VerdictEnv):
    """A verdict can take longer than a queue lock is good for (it archives the run's session, and waits its turn)."""
    def granted(self):
        ids = [self.piece(f"slow {k}", {f"slow{k}.txt": "a\n"}) for k in range(2)]
        argv = ["q", "done", *ids, "--ok", "1", *[x for i in ids for x in ("--note", f"{i}: read it")],
                "--cwd", str(self.work)]
        return ids, argv, self.issue(argv)

    def during_the_first(self, argv, gid, act):
        real, seen = verdicts.verify_locked, []

        def slow(*a, **k):
            if not seen:
                seen.append(1)
                act()
            return real(*a, **k)
        with mock.patch.object(verdicts, "verify_locked", slow):
            return self.in_process(argv, gid)

    def test_others_can_write_the_queue_meanwhile_and_all_is_recorded(self):
        ids, argv, gid = self.granted()
        code, out = self.during_the_first(
            argv, gid, lambda: wq.add(self.work, "meanwhile", "another piece"))    # waits for the lock when it is held
        self.assertEqual((code, self.row(gid)["state"]), (0, "done"), out)
        items = wq.load(self.work)["items"]
        self.assertEqual([items[i]["verdict"] for i in ids], [True, True])
        self.assertEqual(len(items), 3)

    def test_a_piece_that_changed_meanwhile_is_not_overwritten(self):
        ids, argv, gid = self.granted()
        code, out = self.during_the_first(argv, gid, lambda: wq.update(self.work, ids[1], note="something new"))
        self.refused((code, out), gid, "outcome_unknown")
        self.assertIn(f"the queue was not updated: {ids[1]} changed", out["why"])
        self.assertIn("verdicts written: ", out["why"])
        self.assertEqual([wq.load(self.work)["items"][i]["verdict"] for i in ids], [None, None])

    def test_a_busy_verdict_names_its_run_and_leaves_the_grant(self):
        ids, argv, gid = self.granted()
        run = wq.load(self.work)["items"][ids[1]]["run"]
        with verdicts.verdict_lock(self.p, run):
            code, out = self.in_process(argv, gid)
        self.refused((code, out), gid, "lock")
        self.assertIn(run, out["why"])
        self.assertEqual((self.in_process(argv, gid)[0], self.row(gid)["state"]), (0, "done"))

    def half(self, got, gid, *said):
        self.refused(got, gid, "outcome_unknown")
        for x in (*said, "The grant was used"):
            self.assertIn(x, got[1]["why"])

    def test_a_queue_that_stays_locked_says_the_verdicts_are_written(self):
        for error in (PermissionError("still busy"), RuntimeError("still busy")):       # Windows; elsewhere
            with self.subTest(type(error).__name__):
                ids, argv, gid = self.granted()
                busy = mock.patch.object(wq, "_lock", side_effect=error)
                try:
                    got = self.during_the_first(argv, gid, busy.start)
                finally:
                    busy.stop()
                self.half(got, gid, "the queue was not updated: still busy", "verdicts written: ")
                self.assertEqual([self.both(i) for i in ids], [(None, True)] * 2)

    def test_a_queue_lock_lost_right_before_the_write(self):
        ids, argv, gid = self.granted()
        real = wq._append_many

        def taken_over(root, events, check=None):
            next(f for f in self.work.rglob("*.lock") if f.name == "queue.lock").write_bytes(b"somebody else")
            return real(root, events, check)
        with mock.patch.object(wq, "_append_many", taken_over):
            got = self.in_process(argv, gid)
        self.half(got, gid, "the queue was not updated: queue lock lost", "verdicts written: ")
        self.assertEqual([self.both(i) for i in ids], [(None, True)] * 2)

    def test_a_queue_write_that_fails_says_it_may_be_partly_there(self):
        ids, argv, gid = self.granted()

        def full(root, events, check=None):
            check()                                     # the last look at the lock, then the write itself fails
            raise OSError("disk full")
        with mock.patch.object(wq, "_append_many", full):
            got = self.in_process(argv, gid)
        self.half(got, gid, "the queue may be only partly updated: disk full", "verdicts written: ")

    def test_a_second_verdict_that_fails_names_the_first(self):
        ids, argv, gid = self.granted()
        first, second = (wq.load(self.work)["items"][i]["run"] for i in ids)
        real = verdicts._write_record

        def full(folder, record):
            if record["run_id"] == second:
                raise OSError("disk full")
            return real(folder, record)
        with mock.patch.object(verdicts, "_write_record", full):
            got = self.in_process(argv, gid)
        self.half(got, gid, f"the verdict of run {second} may be missing", f"verdicts written: {first})")
        self.assertEqual([self.both(i) for i in ids], [(None, True), (None, None)])

    def test_a_verdict_whose_ledger_line_fails_is_not_called_missing_for_sure(self):
        i = self.piece("one", {"one.txt": "a\n"})
        argv = ["q", "done", i, "--ok", "1", "--cwd", str(self.work)]
        gid, real = self.issue(argv), ledger.append_event

        def full(p, event):
            if event.get("type") == "verify":
                raise OSError("disk full")
            return real(p, event)
        with mock.patch.object(ledger, "append_event", full):
            got = self.in_process(argv, gid)
        self.half(got, gid, "may be missing or incomplete: disk full", "no other verdict was written")
        self.assertEqual(self.both(i), (None, True))

    def test_a_piece_without_a_run(self):
        i = wq.add(self.work, "by hand", "done by hand")["id"]
        argv = ["q", "done", i, "--ok", "1", "--note", "read it", "--cwd", str(self.work)]
        gid = self.issue(argv)
        self.assertEqual((self.in_process(argv, gid)[0], self.row(gid)["state"]), (0, "done"))
        self.assertIs(wq.load(self.work)["items"][i]["verdict"], True)
