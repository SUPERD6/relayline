"""#1678, #1379: one `ccx mem delta` (and one `ccx turn`) asks git about its folder once and passes the answer down: find_root, the relay hint
and the task-checkpoint lines used to start a git process each (find_root even twice). Fake CLIs only."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_ccx import Env

from ccx import cli, project
from ccx.commands.board import turn_output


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

    def test_one_git_process_for_a_whole_turn(self):
        """Also in a repository without .ccx/context.md, where the folder is found by git alone."""
        for known in (True, False):
            with self.subTest(project=known):
                if not known:
                    (self.work / ".ccx" / "context.md").unlink()
                real, seen = subprocess.run, []

                def spy(argv, *a, **k):
                    if Path(str(argv[0])).stem.lower() == "git":
                        seen.append(list(argv))
                    return real(argv, *a, **k)
                with mock.patch("subprocess.run", spy):
                    turn_output("claude", {"session_id": "s1", "prompt": "hi", "cwd": str(self.work)}, 0)
                self.assertEqual(len(seen), 1, seen)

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
        hub = Path(self.tmp.name) / "hub"
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": self.tmp.name}):   # no repo above, anywhere
            g = project.git_dirs(hub)
            self.assertEqual((g.common, g.top, g.error), (None, None, None))
            self.assertIsNone(project.find_root(hub, git=g))

    def test_an_older_git_is_asked_the_old_way(self):
        """git before 2.31 prints `--path-format=absolute` back and the common dir relative: not two paths."""
        real, top = subprocess.run, str(self.work.resolve()).replace("\\", "/")

        def old_git(argv, *a, **k):
            if "--path-format=absolute" in argv:
                return subprocess.CompletedProcess(argv, 0, "--path-format=absolute\n.git\n" + top + "\n", "")
            if argv[-1] == "--git-common-dir":
                return subprocess.CompletedProcess(argv, 0, ".git\n", "")
            if argv[-1] == "--show-toplevel":
                return subprocess.CompletedProcess(argv, 0, top + "\n", "")
            return real(argv, *a, **k)
        with mock.patch("subprocess.run", old_git):
            g = project.git_dirs(self.work)
        self.assertEqual(g.common, (self.work / ".git").resolve())
        self.assertEqual(g.top.resolve(), self.work.resolve())
        self.assertEqual(project.find_root(self.work, git=g), self.work.resolve())

    def _noted(self, git):
        from ccx import relay_hint
        with mock.patch.object(relay_hint.hooktimeout, "note") as note:
            self.assertEqual(relay_hint.pending_line(self.work, "codex", git=git), "")
        return [(type(c.args[0]).__name__, c.args[1]) for c in note.call_args_list]

    def test_git_missing_or_slow_is_still_recorded_by_the_relay_hint(self):
        with mock.patch.object(project, "git_exe", side_effect=FileNotFoundError("git")):
            g = project.git_dirs(self.work)
        self.assertIsInstance(g.error, FileNotFoundError)
        self.assertEqual(self._noted(g), [("FileNotFoundError", "relay packet hint")])
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 20)):
            g = project.git_dirs(self.work)
        self.assertIsInstance(g.error, subprocess.TimeoutExpired)
        self.assertEqual(self._noted(g), [("TimeoutExpired", "relay packet hint")])

    def test_checkpoint_root_still_comes_first(self):
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        script = Path(cli.__file__).parents[1] / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py"
        r = subprocess.run([sys.executable, str(script), "init", "--title", "the other task", "--step", "one"],
                           cwd=other, capture_output=True, text=True, encoding="utf-8",
                           env={**self.env, "CHECKPOINT_ROOT": str(other)})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        with mock.patch.dict(os.environ, {"CHECKPOINT_ROOT": str(other)}):
            seen, printed = self._delta()
        self.assertEqual(len(seen), 1, seen)
        self.assertIn("the other task", printed)

    def test_a_waiting_relay_packet_is_shown_from_the_shared_answer(self):
        for args in (("add", "."), ("-c", "user.email=t@example.invalid", "-c", "user.name=T", "commit", "-qm", "init",
                                    "--allow-empty")):
            subprocess.run(["git", *args], cwd=self.work, capture_output=True, check=True)
        r = self.ccx("relay", "capture", "--goal", "finish parser", "--progress", "partial", "--next-step", "tests",
                     "--session-id", "session-1", "--source", "claude")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        pid = json.loads(r.stdout)["packet"]
        f = self.work / ".ccx" / "relay" / (pid + ".json")
        packet = json.loads(f.read_text(encoding="utf-8"))
        packet.update(state="quota_stopped", quota_signal={"kind": "quota", "source": "explicit_usage_text"})
        f.write_text(json.dumps(packet), encoding="utf-8")
        real, seen = subprocess.run, []

        def spy(argv, *a, **k):
            if Path(str(argv[0])).stem.lower() == "git":
                seen.append(list(argv))
            return real(argv, *a, **k)
        args = cli.parse(["mem", "delta", "--as", "codex", "--peek"])
        with mock.patch("subprocess.run", spy), mock.patch("sys.stdout") as out:
            args.fn(args)
        printed = "".join(c.args[0] for c in out.write.call_args_list if c.args)
        self.assertEqual(len(seen), 1, seen)
        self.assertIn(pid, printed)

    def test_relay_hint_uses_the_given_top(self):
        from ccx import relay_hint
        g = project.GitDirs(self.work.resolve(), None, None)
        with mock.patch("ccx.relay_state.root", side_effect=AssertionError("asked git again")):
            self.assertEqual(relay_hint.pending_line(self.work, "codex", git=g), "")
