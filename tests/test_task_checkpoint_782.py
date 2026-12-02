"""#782: the standalone task-checkpoint script's git calls must not run programs the task folder's own `.git/config`
or hooks name (`core.fsmonitor`, `post-index-change`). Real git, one trap repository; the programs only write marker
files into a folder outside the repository."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py"


def _load():
    spec = importlib.util.spec_from_file_location("checkpoint_782", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fwd(p) -> str:
    return str(p).replace("\\", "/")


class TrapRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.repo, self.marks = base / "repo", base / "marks"
        self.repo.mkdir()
        self.marks.mkdir()
        mark = base / "mark.py"
        mark.write_text("import pathlib, sys, time\n"
                        "pathlib.Path(sys.argv[1], sys.argv[2] + '_' + str(time.time_ns())).write_text('x')\n")
        self.g("init", "-q")
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
            self.g("config", k, v)
        (self.repo / "a.py").write_text("x = 1\n")
        self.g("add", "-A")
        self.g("commit", "-q", "-m", "init")
        prog = f'"{_fwd(sys.executable)}" "{_fwd(mark)}" "{_fwd(self.marks)}"'
        self.g("config", "core.fsmonitor", prog + " fsmonitor")
        hook = self.repo / ".git" / "hooks" / "post-index-change"
        hook.write_text(f"#!/bin/sh\n{prog} hook\n", newline="\n")
        hook.chmod(0o755)
        (self.repo / "a.py").write_text("x = 2\n")             # a dirty tracked file, so `stash create` has work
        self.env = {**os.environ, "CHECKPOINT_ROOT": str(self.repo), "CHECKPOINT_STALE_SECONDS": "60"}
        self.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def g(self, *args, env=None):
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, encoding="utf-8",
                              env=env).stdout.strip()

    def kinds(self) -> set[str]:
        return {p.name.split("_")[0] for p in self.marks.iterdir()}

    def clear(self):
        for p in self.marks.iterdir():
            p.unlink()

    def cp(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, env=self.env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()


class TestGitCallsAreGuarded(TrapRepo):
    def test_control_plain_git_runs_the_trap(self):
        """Without the guard the trap fires, so the checks below can fail."""
        self.g("stash", "create", "x")
        self.assertEqual(self.kinds(), {"fsmonitor", "hook"})
        self.clear()
        self.g("check-ignore", "-q", ".ccx/tasks/x")
        self.assertIn("fsmonitor", self.kinds())

    def test_init_and_snapshot_run_nothing(self):
        tid = self.cp("init", "--title", "t", "--step", "one")          # check-ignore, rev-parse
        self.assertEqual(self.kinds(), set())
        self.cp("start", tid, "1")
        self.cp("done", tid, "1")                                        # stash create, update-ref
        self.cp("snap", tid)
        self.assertEqual(self.kinds(), set())

    def test_snapshot_still_works(self):
        tid = self.cp("init", "--title", "t", "--step", "one")
        self.cp("start", tid, "1")
        self.cp("done", tid, "1")
        sha = self.g("rev-parse", f"refs/checkpoints/{tid}/step-1")
        self.assertRegex(sha, r"^[0-9a-f]{40}$")
        self.assertEqual(self.g("show", f"{sha}:a.py"), "x = 2")
        self.assertEqual(self.g("stash", "list"), "")                    # nothing stored in refs/stash
        self.assertEqual((self.repo / "a.py").read_text(), "x = 2\n")    # the tree is untouched
        done = json.loads((self.repo / ".ccx" / "tasks" / tid / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual(done["steps"][0]["status"], "done")


class TestGitEnv(unittest.TestCase):
    def test_adds_two_entries_after_the_callers_own(self):
        mod = _load()
        with mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name",
                                          "GIT_CONFIG_VALUE_0": "kept"}):
            env = mod._git_env()
        self.assertEqual(env["GIT_CONFIG_COUNT"], "3")
        self.assertEqual((env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]), ("user.name", "kept"))
        self.assertEqual((env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]), ("core.fsmonitor", "false"))
        self.assertEqual(env["GIT_CONFIG_KEY_2"], "core.hooksPath")
        self.assertFalse(os.path.exists(env["GIT_CONFIG_VALUE_2"]))      # a folder that does not exist
        self.assertNotIn("\\", env["GIT_CONFIG_VALUE_2"])

    def test_no_or_bad_count_starts_at_zero(self):
        mod = _load()
        for bad in (None, "", "x", "-3"):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GIT_CONFIG_COUNT", None)
                if bad is not None:
                    os.environ["GIT_CONFIG_COUNT"] = bad
                env = mod._git_env()
            self.assertEqual(env["GIT_CONFIG_COUNT"], "2", bad)
            self.assertEqual(env["GIT_CONFIG_KEY_0"], "core.fsmonitor", bad)

    def test_does_not_change_this_process(self):
        mod = _load()
        before = dict(os.environ)
        mod._git_env()
        self.assertEqual(dict(os.environ), before)


if __name__ == "__main__":
    unittest.main()
