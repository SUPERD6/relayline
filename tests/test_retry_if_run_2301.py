"""#2301: the retry that ccx suggests is for one run of one piece (`--if-run`). Pasted later, it starts nothing and changes
nothing when the queue it finds has another run under that number. A retry typed by hand is as before. Fake CLIs only."""
import shutil
from unittest import mock

from test_queue_pipeline import QEnv

from ccx import cli, ledger, queue as wq, stop
from ccx.config import Paths
from ccx.runroot import capped_piece


class TestRetryIfRun(QEnv):
    def stopped(self, root=None):
        """A piece that ran and was stopped, and the command that ccx suggests for it, without what is before `run`."""
        root = root or self.work
        i = self.q("--cwd", str(root), "add", "look", "--brief", "look", "--to", "codex", "--mode", "read")["id"]
        self.q("--cwd", str(root), "run", "--from", "claude")
        run = wq.load(root)["items"][i]["run"]
        wq.update(root, i, status="blocked", why=wq.STOPPED, verdict=None)
        words = stop.way_on(ledger.load_run(Paths(self.hub), run)).split()
        return i, run, words[words.index("run"):]

    def state(self, root):
        return wq.load(root)["items"], len(self.calls())

    def refused(self, root, args, *named):
        for more in ((), ("--bg",), ("--max-usd", "5"), ("--bg", "--max-usd", "5")):
            with self.subTest(args=args, more=more):
                before = self.state(root)
                r = self.ccx("q", "--cwd", str(root), *args, "--from", "claude", *more)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                for name in (*named, "ccx q"):
                    self.assertIn(name, r.stdout + r.stderr)
                self.assertEqual(self.state(root), before)
                self.assertEqual(list((self.hub / "ccx" / "queue-runs").glob("q-*.json")), [])       # and none in the background

    def test_the_suggested_command_names_its_run(self):
        i, run, args = self.stopped()
        self.assertEqual(args, ["run", "--retry", i, "--if-run", run])
        rec = {**ledger.load_run(Paths(self.hub), run), "ok": False, "kind": "max_usd"}
        self.assertTrue(capped_piece(rec).endswith(f" run --retry {i} --if-run {run}"))

    def test_an_unchanged_queue_starts_it(self):
        i, run, args = self.stopped()
        calls = len(self.calls())
        self.assertEqual([r["id"] for r in self.q(*args, "--from", "claude", "--max-usd", "5")["results"]], [i])
        self.assertEqual((len(self.calls()), wq.load(self.work)["items"][i]["max_usd"]), (calls + 1, 5))

    def test_another_run_of_the_piece(self):
        i, run, args = self.stopped()
        self.q("run", "--retry", i, "--from", "claude")                      # by hand, as before
        now = wq.load(self.work)["items"][i]["run"]
        self.assertNotEqual(now, run)
        wq.update(self.work, i, status="blocked", why=wq.STOPPED)
        self.refused(self.work, args, run, now)
        self.q("run", "--retry", i, "--from", "claude")                      # and it still can be

    def test_a_task_put_in_its_place(self):
        i, run, args = self.stopped()
        for folder in (self.work / ".ccx" / "queue", self.hub / "ccx" / "queues"):      # the queue was begun anew
            shutil.rmtree(folder)
        self.assertEqual(self.q("add", "another", "--brief", "another", "--to", "codex", "--mode", "read")["id"], i)
        wq.update(self.work, i, status="blocked", why=wq.STOPPED)
        self.refused(self.work, args, run)

    def test_the_same_number_in_another_project(self):
        i, run, args = self.stopped()
        other = self.work.parent / "other"
        other.mkdir()
        j, theirs, _ = self.stopped(other)
        self.assertEqual(i, j)
        self.refused(other, args, run, theirs)

    def test_it_changed_after_the_first_look(self):
        """What the command looked at before it had the queue to itself does not count."""
        from ccx.commands import workqueue
        i, run, args = self.stopped()
        wq.update(self.work, i, run="20990101-000000-other")
        before = self.state(self.work)
        with mock.patch.dict("os.environ", self.env), mock.patch.object(workqueue, "_check_retry_options"):
            try:
                cli.main(["q", "--cwd", str(self.work), *args, "--from", "claude", "--max-usd", "5"])
            except (SystemExit, ValueError):
                pass
        self.assertEqual(self.state(self.work), before)

    def test_it_is_said_with_retry_only(self):
        r = self.ccx("q", "run", "--if-run", "r", "--from", "claude")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--if-run requires --retry", r.stdout + r.stderr)

    def test_a_piece_without_a_run_is_not_that_run(self):
        """Its start failed, or it begins again: the command was for work that is gone."""
        i, run, args = self.stopped()
        wq.update(self.work, i, run=None)
        self.refused(self.work, args, run)
