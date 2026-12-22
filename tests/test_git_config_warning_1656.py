"""#1656: a write run that leaves a change in the repository's git config says so, by the name of the key only.
Fake CLIs only; the git commands are real ones in temporary repositories."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import gitconfig  # noqa: E402
from ccx.desk_events import _needs_lead  # noqa: E402
from test_ccx import Env  # noqa: E402

ID = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always"]
SECRET = "s3cret-value"


def git(cwd, *args):
    return subprocess.run(["git", *ID, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    (path / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(path, "add", "a.py")
    git(path, "commit", "-qm", "init")
    return path


class TestState(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.repo = repo(self.tmp / "work")

    def test_what_ordinary_git_commands_write_is_not_named(self):
        git(self.tmp, "init", "-q", "--bare", "o.git")
        lib = repo(self.tmp / "lib")
        git(self.repo, "remote", "add", "origin", str(self.tmp / "o.git"))
        before = gitconfig.state(self.repo)
        git(self.repo, "checkout", "-q", "-b", "feature/a.b")
        git(self.repo, "push", "-qu", "origin", "HEAD")
        git(self.repo, "checkout", "-q", "--track", "-b", "other", "origin/feature/a.b")
        git(self.repo, "branch", "-m", "other", "renamed")
        git(self.repo, "submodule", "add", "-q", str(lib), "lib")
        git(self.repo, "commit", "-qm", "lib")
        self.assertIn(b"[submodule", (self.repo / ".git" / "config").read_bytes())
        self.assertEqual(gitconfig.changed(before), [])

    def test_other_keys_are_named_when_added_changed_or_removed(self):
        git(self.repo, "config", "core.fsmonitor", "false")
        git(self.repo, "config", "alias.gone", "status")
        before = gitconfig.state(self.repo)
        git(self.repo, "config", "core.fsmonitor", "./run-me")
        git(self.repo, "config", "--unset", "alias.gone")
        git(self.repo, "config", "filter.lfs.clean", "./run-me")
        git(self.repo, "config", "branch.main.description", "text")
        self.assertEqual(gitconfig.changed(before),
                         ["alias.gone", "branch.main.description", "core.fsmonitor", "filter.lfs.clean"])

    def test_the_middle_of_a_key_that_may_hold_a_token_is_not_shown(self):
        before = gitconfig.state(self.repo)
        git(self.repo, "config", f"url.https://me:{SECRET}@example.com/.insteadOf", "https://example.com/")
        names = gitconfig.changed(before)
        self.assertEqual(names, ["url.….insteadof"])
        self.assertNotIn(SECRET, gitconfig.said(names))

    def test_a_linked_worktree_sees_the_common_file_and_its_own(self):
        wt = self.tmp / "wt"
        git(self.repo, "config", "extensions.worktreeConfig", "true")
        git(self.repo, "worktree", "add", "-q", str(wt))
        before = gitconfig.state(wt)
        git(wt, "config", "core.hooksPath", "hooks")
        git(wt, "config", "--worktree", "core.fsmonitor", "./run-me")
        self.assertEqual(gitconfig.changed(before), ["core.fsmonitor", "core.hookspath"])

    def test_a_file_git_cannot_read_any_more_is_said(self):
        before = gitconfig.state(self.repo)
        with (self.repo / ".git" / "config").open("a", encoding="utf-8") as f:
            f.write("[broken\n")
        self.assertEqual(gitconfig.changed(before), [gitconfig.UNREADABLE])

    def test_outside_a_repository_there_is_nothing_to_compare(self):
        self.assertEqual(gitconfig.changed(gitconfig.state(self.tmp)), [])

    def test_a_long_list_is_cut_in_the_sentence(self):
        self.assertIn("k9 and 2 more)", gitconfig.said([f"a.k{i}" for i in range(12)]))


class TestRun(Env):
    def setUp(self):
        super().setUp()
        repo(self.work)
        self.config = self.work / ".git" / "config"
        self.plain = self.config.read_text(encoding="utf-8")

    def go(self, *extra, **env):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", *extra, "change it", env=env)
        self.assertIn(r.returncode, (0, 1, 2), r.stderr)
        return json.loads(r.stdout), r

    def write(self, text):
        return f"{self.config}={self.plain}{text}"

    def test_the_receipt_names_the_key_and_never_the_value(self):
        out, r = self.go("--review", "off", FAKE_TOUCH="1",
                         FAKE_WRITE=self.write(f"[http]\n\textraHeader = {SECRET}\n"))
        self.assertEqual(out["git_config_changed"], ["http.extraheader"])
        self.assertIn("git_config: ", out["needs_lead"])
        self.assertTrue(out["ok"])                                  # a warning: the result stays what it was
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        run = next(self.hub.rglob(out["run_id"]))
        kept = "".join(f.read_text(encoding="utf-8", errors="replace") for f in run.glob("*.json"))
        self.assertIn("http.extraheader", kept)
        self.assertNotIn(SECRET, kept)
        record = json.loads((run / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(_needs_lead(record, {}))
        self.assertEqual(record["git_config_changed"], ["http.extraheader"])

    def test_a_run_that_leaves_it_alone_says_nothing(self):
        out, _ = self.go("--review", "off", FAKE_TOUCH="1")
        self.assertNotIn("git_config_changed", out)
        self.assertNotIn("git_config", out.get("needs_lead") or "")

    def test_a_fix_round_is_compared_with_the_state_before_the_first_run(self):
        out, _ = self.go("--review", "on", FAKE_REVIEW="issues,pass", FAKE_TOUCH="1",
                         FAKE_WRITE=self.write("[core]\n\tfsmonitor = ./run-me\n"))
        self.assertIn("fixed_after_review_of", out)
        self.assertEqual(out["git_config_changed"], ["core.fsmonitor"])


if __name__ == "__main__":
    unittest.main()
