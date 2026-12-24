"""#1080: the `q ls` line of a partial piece gives the same next step as `q run` (`_partial_next`): a run id, the task
text placeholder, and for a worktree piece the `q accept` order. The command it names can be typed as given (fakes only)."""
import re

from ccx import queue as wq
from test_queue_partial_1053 import PARTIAL, PartialEnv


class TestQlsPartialHint(PartialEnv):
    def line(self, a):
        return next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(a + " "))

    def test_line_names_a_command_that_can_be_typed(self):
        a, _ = self.pair()
        self.q("run", env=PARTIAL)
        run = self.items()[a]["run"]
        line = self.line(a)
        self.assertIn(f'ccx resume {run} --brief-file FILE', line)
        self.assertNotIn(f"ccx resume {run},", line)                     # the old form, which exits for lack of text
        self.assertIn(f"ccx q done {a} --ok 1", line)
        self.assertNotIn("ccx q accept", line)                           # ran in the project folder
        rows = [x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(a + " ")]
        self.assertEqual(len(rows), 1)                                   # the piece takes one line
        # the command as the line gives it, with a task text, starts the run again instead of exiting
        before = len(self.agent_runs())
        r = self.ccx("resume", run, "finish what is left")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.agent_runs()), before + 1)

    def test_worktree_piece_has_the_accept_order(self):
        a, _ = self.pair()
        self.q("run", env=PARTIAL)
        wq.update(self.work, a, worktree="/w/a", branch="ccx/a", verdict=None)
        line = self.line(a)
        self.assertRegex(line, re.escape(f"ccx q done {a} --ok 1` and `ccx q accept {a}"))

    def test_no_run_id_gives_a_placeholder(self):
        a, _ = self.pair()
        self.q("run", env=PARTIAL)
        wq.update(self.work, a, run=None)
        self.assertIn('ccx resume <run> --brief-file FILE', self.line(a))
