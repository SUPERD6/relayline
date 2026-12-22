"""#1678: one `ccx mem delta` asks git about its folder once and passes the answer down: find_root, the relay hint
and the task-checkpoint lines used to start a git process each (find_root even twice). Fake CLIs only."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_ccx import Env

from ccx import cli, project


class TestStartupGitOnce(Env):
    def setUp(self):
        super().setUp()
        for args in (("init",), ("config", "user.email", "test@example.invalid"), ("config", "user.name", "Test")):
            subprocess.run(["git", *args], cwd=self.work, capture_output=True, check=True)
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        self.assertEqual(self.ccx("config", "set", "relay.enabled", "true").returncode, 0)
        self._cwd = os.getcwd()
        os.chdir(self.work)

    def tearDown(self):
        os.chdir(self._cwd)             # before the work folder goes (Windows will not remove a current folder)
        super().tearDown()

    def _delta(self, *extra):
        """mem delta in this process; returns (git argvs run, what it printed)."""
        real, seen = subprocess.run, []

        def spy(argv, *a, **k):
            if Path(str(argv[0])).stem.lower() == "git":
                seen.append(list(argv))
            return real(argv, *a, **k)
        args = cli.parse(["mem", "delta", "--as", "claude", "--peek", *extra])
        with mock.patch("subprocess.run", spy), mock.patch("sys.stdout") as out:
            args.fn(args)
        printed = "".join(c.args[0] for c in out.write.call_args_list if c.args)
        return seen, printed

    def test_one_git_process_for_the_whole_start(self):
        seen, _ = self._delta()
        self.assertEqual(len(seen), 1, seen)           # before: four (find_root twice, relay root, checkpoint root)
        self.assertIn("--git-common-dir", seen[0])
        self.assertIn("--show-toplevel", seen[0])

    def test_unfinished_task_line_still_shows(self):
        tasks = self.work / ".ccx" / "tasks"
        r = subprocess.run([sys.executable, str(Path(cli.__file__).parents[1] / "skills" / "task-checkpoint" /
                            "scripts" / "checkpoint.py"), "init", "--title", "parser work", "--step", "one"],
                           cwd=self.work, capture_output=True, text=True, encoding="utf-8",
                           env={k: v for k, v in self.env.items() if k != "CHECKPOINT_ROOT"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(any(tasks.iterdir()))
        seen, printed = self._delta()
        self.assertEqual(len(seen), 1, seen)
        self.assertIn("parser", printed)

    def test_git_dirs_inside_dot_git_keeps_the_common_dir(self):
        g = project.git_dirs(self.work / ".git")
        self.assertIsNotNone(g.common)                 # git prints it, then fails on --show-toplevel
        self.assertEqual(g.common.resolve(), (self.work / ".git").resolve())
        self.assertIsNone(g.top)
        self.assertEqual(project.find_root(self.work / ".git", git=g), self.work.resolve())

    def test_git_dirs_outside_a_repo(self):
        g = project.git_dirs(Path(self.tmp.name) / "hub")
        self.assertIsNone(g.top)
        # a hub folder below no repo: no common dir, find_root finds nothing
        if g.common is None:
            self.assertIsNone(project.find_root(Path(self.tmp.name) / "hub", git=g))

    def test_relay_hint_uses_the_given_top(self):
        from ccx import relay_hint
        g = project.GitDirs(self.work.resolve(), None, None)
        with mock.patch("ccx.relay_state.root", side_effect=AssertionError("asked git again")):
            self.assertEqual(relay_hint.pending_line(self.work, "codex", git=g), "")
