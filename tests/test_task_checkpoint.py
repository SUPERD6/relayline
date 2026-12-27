"""Tests for the standalone task-checkpoint skill: interrupt, detect, resume."""
import errno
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


class TestCheckpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        g = lambda *a: subprocess.run(["git", *a], cwd=self.repo, capture_output=True, check=True)  # noqa: E731
        g("init", "-q")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        g("config", "commit.gpgsign", "false")
        (self.repo / "a.py").write_text("x = 1\n")
        g("add", "-A")
        g("commit", "-q", "-m", "init")
        self.env = {**os.environ, "CHECKPOINT_ROOT": str(self.repo), "CHECKPOINT_STALE_SECONDS": "60"}

    def tearDown(self):
        self.tmp.cleanup()

    def cp(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, env=self.env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def plan(self, tid):
        return json.loads((self.repo / ".ccx" / "tasks" / tid / "plan.json").read_text(encoding="utf-8"))

    def test_full_interrupt_and_resume_cycle(self):
        tid = self.cp("init", "--title", "Refactor loader", "--step", "parse", "--step", "cache", "--step", "docs")
        self.assertIn(".ccx/tasks/", (self.repo / ".gitignore").read_text())
        # step 1 done with a code change -> snapshot taken, branch untouched
        self.cp("start", tid, "1", "--agent", "codex", "--session", "th-111")
        (self.repo / "a.py").write_text("x = 2\n")
        self.cp("done", tid, "1", "--note", "tests pass")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout
        log = subprocess.run(["git", "log", "--oneline"], cwd=self.repo, capture_output=True, text=True).stdout
        self.assertEqual(len(log.strip().splitlines()), 1, "checkpoint must not commit to the branch")
        snap = self.plan(tid)["steps"][0]["snapshot"]
        self.assertTrue(snap and snap != head.strip())
        refs = subprocess.run(["git", "for-each-ref", "refs/checkpoints"], cwd=self.repo,
                              capture_output=True, text=True).stdout
        self.assertIn(f"refs/checkpoints/{tid}/step-1", refs)
        # step 2 starts, then the process "dies" (no done, heartbeat goes stale)
        self.cp("start", tid, "2", "--agent", "codex", "--session", "th-222")
        self.assertIn("running", self.cp("status", tid))
        self.assertEqual(self.cp("status", "--quiet"), "")       # running task: hook stays silent
        # the heartbeat goes stale: age it instead of sleeping (a busy machine made a 2 s threshold flaky)
        lock = self.repo / ".ccx" / "tasks" / tid / "lock.json"
        data = json.loads(lock.read_text(encoding="utf-8"))
        data["heartbeat"] -= 120
        lock.write_text(json.dumps(data), encoding="utf-8")
        out = self.cp("status", "--quiet")
        self.assertIn("interrupted", out)
        self.assertIn("1/3 steps done", out)
        brief = self.cp("brief", tid)
        self.assertIn("[x] 1. parse", brief)
        self.assertIn("[~] 2. cache", brief)
        self.assertIn("session th-222", brief)
        self.assertIn("Next: step 2", brief)
        self.assertIn(f"git diff {snap[:12]}", brief)

    def test_quota_stop_records_reason_and_retry(self):
        tid = self.cp("init", "--title", "Long job", "--step", "a", "--step", "b")
        self.cp("start", tid, "1", "--agent", "claude", "--session", "s-1")
        self.cp("fail", tid, "1", "--reason", "quota", "--retry-after", "2026-10-23T05:00Z", "--note", "429")
        s = self.cp("status", "--quiet")
        self.assertIn("step 1 quota", s)
        b = self.cp("brief", tid)
        self.assertIn("stopped: quota", b)
        self.assertIn("retry after 2026-10-23T05:00Z", b)
        # restart the step: reason cleared
        self.cp("start", tid, "1", "--agent", "codex")
        self.assertNotIn("reason", self.plan(tid)["steps"][0])

    def test_finish_silences_status_and_torn_log_line_tolerated(self):
        tid = self.cp("init", "--title", "Small", "--step", "only")
        with open(self.repo / ".ccx" / "tasks" / tid / "progress.jsonl", "a") as f:
            f.write('{"ts": "x", "event": "no')   # crash mid-write
        self.cp("note", tid, "still works")
        self.assertIn("still works", self.cp("brief", tid))   # the entry after the torn line survives
        self.cp("start", tid, "1")
        self.cp("done", tid, "1")
        self.cp("finish", tid)
        self.assertEqual(self.cp("status", "--quiet"), "")

    def test_works_outside_git(self):
        d = Path(self.tmp.name) / "plain"
        d.mkdir()
        env = {**self.env, "CHECKPOINT_ROOT": str(d)}
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], cwd=d, env=env,  # noqa: E731
                                        capture_output=True, text=True)
        tid = run("init", "--title", "no git", "--step", "x").stdout.strip()
        self.assertEqual(run("done", tid, "1").returncode, 0)
        self.assertIn("[x] 1. x", run("brief", tid).stdout)



class TestWorktrees(TestCheckpoint):  # reuses setUp; only its own test is new
    def test_worktree_shares_main_task_folder(self):
        wt = Path(self.tmp.name) / "wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(wt)], cwd=self.repo, check=True,
                       capture_output=True)
        env = {k: v for k, v in self.env.items() if k != "CHECKPOINT_ROOT"}
        r = subprocess.run([sys.executable, str(SCRIPT), "init", "--title", "from worktree", "--step", "x"],
                           cwd=wt, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.repo / ".ccx" / "tasks" / r.stdout.strip()).exists())

    def test_the_code_saved_is_that_of_the_worktree_you_are_in(self):
        wt = Path(self.tmp.name) / "wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(wt)], cwd=self.repo, check=True, capture_output=True)
        (self.repo / "a.py").write_text("x = 'main'\n", newline="")
        (wt / "a.py").write_text("x = 'side'\n", newline="")
        (wt / "sub").mkdir()
        other = Path(self.tmp.name) / "other"                       # not of this repository: the task's own folder it is
        other.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=other, check=True, capture_output=True)
        tid = self.cp("init", "--title", "apart", "--step", "1", "--step", "2", "--step", "3", "--step", "4")
        for n, (folder, want) in enumerate(((wt, "side"), (self.repo, "main"), (wt / "sub", "side"), (other, "main")), 1):
            for env in (self.env, {k: v for k, v in self.env.items() if k != "CHECKPOINT_ROOT"})[:1 if folder == other else 2]:
                r = subprocess.run([sys.executable, str(SCRIPT), "done", tid, str(n)], cwd=folder, env=env, capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                got = subprocess.run(["git", "show", f"refs/checkpoints/{tid}/step-{n}:a.py"], cwd=self.repo, capture_output=True, text=True)
                self.assertEqual(got.stdout.strip(), f"x = '{want}'", (n, got.stderr))
        self.assertEqual((wt / "a.py").read_text(), "x = 'side'\n")

    def test_code_that_git_did_not_save_is_said(self):
        tid = self.cp("init", "--title", "refused", "--step", "x", "--step", "y")
        (self.repo / "a.py").write_text("x = 5\n")
        lock = self.repo / ".git" / "refs" / "checkpoints" / tid / "step-1.lock"       # another git is at that name
        lock.parent.mkdir(parents=True)
        lock.write_text("")
        r = subprocess.run([sys.executable, str(SCRIPT), "done", tid, "1"], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("was not saved", r.stderr)
        self.assertEqual((self.plan(tid)["steps"][0]["status"], self.plan(tid)["steps"][0]["snapshot"]), ("done", None))
        # nothing uncommitted: the commit is the state, whether or not it gets a name
        subprocess.run(["git", "checkout", "-q", "a.py"], cwd=self.repo, check=True)
        lock.with_name("step-2.lock").write_text("")
        self.cp("done", tid, "2")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()
        self.assertEqual(self.plan(tid)["steps"][1]["snapshot"], head)

    def test_a_worktree_of_a_bare_repository(self):
        top = Path(self.tmp.name) / "top"
        subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(top / "repo.git")], check=True, capture_output=True)
        subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(top / "wt")], cwd=top / "repo.git", check=True, capture_output=True)
        (top / "wt" / "a.py").write_text("x = 'side'\n")
        env = {**self.env, "CHECKPOINT_ROOT": str(top)}
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], cwd=top / "wt", env=env, capture_output=True, text=True)  # noqa: E731
        tid = run("init", "--title", "bare", "--step", "x").stdout.strip()
        r = run("done", tid, "1")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        got = subprocess.run(["git", "show", f"refs/checkpoints/{tid}/step-1:a.py"], cwd=top / "wt", capture_output=True, text=True)
        self.assertEqual(got.stdout, "x = 'side'\n")


class TestTwoAtOnce(TestCheckpoint):
    def test_steps_done_at_the_same_time_all_count(self):
        n = 12
        (self.repo / "a.py").write_text("x = 7\n")              # git takes the index for a moment to save that
        tid = self.cp("init", "--title", "many", *[x for i in range(n) for x in ("--step", f"s{i}")])
        said = [subprocess.Popen([sys.executable, str(SCRIPT), "done", tid, str(i + 1), "--note", f"n{i}"], cwd=self.repo, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(n)]
        for x in said:
            self.assertEqual((x.communicate(timeout=60)[1], x.returncode), ("", 0))
        self.assertEqual([(s["status"], s["note"]) for s in self.plan(tid)["steps"]], [("done", f"n{i}") for i in range(n)])
        self.assertTrue(all(s["snapshot"] for s in self.plan(tid)["steps"]))
        self.assertEqual([f for f in os.listdir(self.repo / ".ccx" / "tasks" / tid) if f.endswith(".tmp")], [])

    def test_reading_writes_nothing(self):
        """A brief that was being read put the plan back as it was before a step that was done meanwhile."""
        tid = self.cp("init", "--title", "read", "--step", "a")
        d = self.repo / ".ccx" / "tasks" / tid
        before = {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in d.iterdir()}
        self.assertIn("[ ] 1. a", self.cp("brief", tid))
        self.cp("status", tid)
        self.assertEqual({f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in d.iterdir()}, before)

    def test_one_who_waits_too_long_writes_nothing_and_says_so(self):
        spec = importlib.util.spec_from_file_location("checkpoint_two_at_once", SCRIPT)
        cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cp)
        tid = self.cp("init", "--title", "busy", "--step", "a")
        with mock.patch.object(cp, "root", return_value=self.repo), cp.changing(tid) as t:
            t.step(1)["note"] = "mine"
            with self.assertRaisesRegex(SystemExit, "nothing was written"), cp.changing(tid, wait=0.1):
                self.fail("two at once")
            t.save()
        self.assertEqual(self.plan(tid)["steps"][0]["note"], "mine")

    def test_where_no_lock_can_be_had_nothing_is_written(self):
        """A shared disk may refuse locks: two windows there would each write the plan as they read it."""
        spec = importlib.util.spec_from_file_location("checkpoint_no_lock", SCRIPT)
        cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cp)
        tid = self.cp("init", "--title", "far", "--step", "a", "--step", "b")
        d = self.repo / ".ccx" / "tasks" / tid
        before = {f.name: f.read_bytes() for f in d.iterdir()}
        changes = (["start", tid, "1"], ["done", tid, "1"], ["fail", tid, "1", "--reason", "error"], ["note", tid, "x"])
        for code in (errno.ENOTSUP, errno.ENOLCK, errno.EINVAL, errno.ENOSYS):
            for argv in changes:
                with self.subTest(code=code, argv=argv[0]), mock.patch.object(cp, "root", return_value=self.repo), \
                        mock.patch.object(cp, "_os_lock", side_effect=OSError(code, "no locks here")), \
                        mock.patch.object(sys, "argv", ["checkpoint.py", *argv]):
                    with self.assertRaisesRegex(SystemExit, "nothing was written"):
                        cp.main()
                    self.assertEqual({f.name: f.read_bytes() for f in d.iterdir() if f.name != ".write.lock"}, before)

    def test_where_no_lock_can_be_had_no_task_is_made_and_no_snapshot_moves(self):
        spec = importlib.util.spec_from_file_location("checkpoint_no_lock2", SCRIPT)
        cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cp)
        tid = self.cp("init", "--title", "far", "--step", "a")
        self.cp("start", tid, "1")
        self.cp("done", tid, "1")
        refs = lambda: subprocess.run(["git", "for-each-ref"], cwd=self.repo, capture_output=True, text=True, check=True).stdout  # noqa: E731
        before, tasks = refs(), sorted(x.name for x in (self.repo / ".ccx" / "tasks").iterdir())
        self.assertIn(tid, before)
        (self.repo / "later.txt").write_text("later", encoding="utf-8")
        for argv in (["init", "--title", "new", "--step", "a"], ["done", tid, "1"], ["fail", tid, "1", "--reason", "error"], ["snap", tid]):
            with self.subTest(argv=argv[0]), mock.patch.object(cp, "root", return_value=self.repo), \
                    mock.patch.object(cp, "_os_lock", side_effect=OSError(errno.ENOLCK, "no locks here")), \
                    mock.patch.object(sys, "argv", ["checkpoint.py", *argv]):
                with self.assertRaisesRegex(SystemExit, "nothing was written"):
                    cp.main()
                self.assertEqual(refs(), before)
                self.assertEqual(sorted(x.name for x in (self.repo / ".ccx" / "tasks").iterdir()), tasks)


if __name__ == "__main__":
    unittest.main()
