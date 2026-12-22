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


class TestCutBetweenTheTwoWrites(GrantEnv):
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

    def both(self, i):
        it = wq.load(self.work)["items"][i]
        return it.get("verdict"), (ledger.load_run(self.p, it["run"]).get("verdict") or {}).get("ok")

    def every_cut(self, name, pieces=1, grant=False, status="done"):
        """Each place the command could die, on fresh pieces, until it gets through."""
        for n in range(1, 12):
            ids = [self.piece(f"{name} {n} {k}", {f"{name}{n}{k}.txt": "a\n"}, status=status) for k in range(pieces)]
            argv = self.command(name, ids)
            cut = self.cut_before([*argv, "--grant", self.issue(argv)] if grant else argv, n)
            for i in ids:
                with self.subTest(cut_before_write=n, piece=i):
                    queue, run = self.both(i)
                    self.assertFalse(queue is True and run is not True, "the queue says accepted, the run was never judged")
                    self.assertEqual(cut or (queue, run) == (True, True), True)
            if not cut:
                self.assertGreater(n, pieces + 1)    # every write was tried as the last one
                return
            with contextlib.redirect_stdout(io.StringIO()):      # giving the verdict again completes it
                self.assertEqual(cli.main(argv), 0)
            for i in ids:
                with self.subTest(again_after=n, piece=i):
                    self.assertEqual(self.both(i), (True, True))
        self.fail("the command never got through")

    def test_done(self):
        self.every_cut("done")

    def test_done_two(self):
        self.every_cut("done", pieces=2)

    def test_done_with_a_grant(self):
        self.every_cut("done", grant=True)

    def test_done_two_with_a_grant(self):
        self.every_cut("done", pieces=2, grant=True)

    def test_accept(self):
        self.every_cut("accept")

    def test_accept_with_a_grant(self):
        self.every_cut("accept", grant=True)

    def test_verify(self):
        self.every_cut("verify", status="unverified")

    def test_verify_with_a_grant(self):
        self.every_cut("verify", grant=True, status="unverified")
