"""#1656: a write run that leaves a change in the repository's git config says so, by the name of the key only.
Fake CLIs only; the git commands are real ones in temporary repositories."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import gitconfig, holds  # noqa: E402
from ccx import delegate, merge  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_merge import CFG, _Fake, rec, req  # noqa: E402
from test_pipeline_run_917 import Base  # noqa: E402

ID = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always"]
SECRET = "s3cret-value"


def git(cwd, *args):
    return subprocess.run(["git", *ID, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "maintenance.auto", "false")     # left running after a commit it deletes a worktree folder that
    git(path, "config", "gc.auto", "0")                  # a test has made by hand and not finished (git 2.56, #1864)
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
        git(self.repo, "config", "branch.renamed.pushRemote", "origin")
        git(self.repo, "config", "submodule.lib.update", "rebase")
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
        git(self.repo, "config", "branch.main.mergeOptions", "--no-verify")
        self.assertEqual(gitconfig.changed(before),
                         ["alias.gone", "branch.main.mergeoptions", "core.fsmonitor", "filter.lfs.clean"])

    def test_an_address_as_the_remote_and_a_command_as_the_update_are_named(self):
        git(self.repo, "config", "branch.main.remote", ".")
        before = gitconfig.state(self.repo)
        git(self.repo, "config", "branch.main.remote", "https://example.com/other.git")
        git(self.repo, "config", "branch.main.pushRemote", "elsewhere")
        git(self.repo, "config", "submodule.lib.update", "!./run-me")
        self.assertEqual(gitconfig.changed(before),
                         ["branch.main.pushremote", "branch.main.remote", "submodule.lib.update"])

    def test_a_key_without_a_value_is_not_an_empty_one(self):
        with (self.repo / ".git" / "config").open("a", encoding="utf-8") as f:
            f.write("[core]\n\tfsmonitor =\n")                  # off
        before = gitconfig.state(self.repo)
        f = self.repo / ".git" / "config"
        f.write_text(f.read_text(encoding="utf-8").replace("fsmonitor =", "fsmonitor"), encoding="utf-8")      # on
        self.assertEqual(gitconfig.changed(before), ["core.fsmonitor"])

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
        git(self.repo, "config", "--worktree", "alias.x", "!./run-me")           # the main working tree's own file
        self.assertEqual(gitconfig.changed(before), ["alias.x", "core.fsmonitor", "core.hookspath"])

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
        self.assertEqual(record["git_config_changed"], ["http.extraheader"])

    def test_a_run_that_leaves_it_alone_says_nothing(self):
        out, _ = self.go("--review", "off", FAKE_TOUCH="1")
        self.assertNotIn("git_config_changed", out)
        self.assertNotIn("git_config", out.get("needs_lead") or "")

    def test_a_fix_round_is_compared_with_the_state_before_the_first_run(self):
        out, _ = self.go("--review", "on", FAKE_REVIEW="issues,pass", FAKE_TOUCH="1",
                         FAKE_WRITE=self.write("[user]\n\temail = x@example.com\n"))
        self.assertIn("fixed_after_review_of", out)
        self.assertEqual(out["git_config_changed"], ["user.email"])

    def test_a_queue_piece_says_it(self):
        self.ccx("q", "add", "piece", "--brief", "change it", "--minutes", "5")
        r = self.ccx("q", "run", env={"FAKE_TOUCH": "1", "FAKE_WRITE": self.write("[core]\n\tfsmonitor = ./run-me\n")})
        self.assertEqual(json.loads(r.stdout)["results"][0]["git_config_changed"], ["core.fsmonitor"], r.stdout)

    def test_a_run_cut_off_with_ctrl_c_keeps_it_in_its_record(self):
        def cut_off(*_, **__):
            self.config.write_text(self.plain + "[core]\n\tfsmonitor = ./run-me\n", encoding="utf-8")
            raise KeyboardInterrupt
        req = delegate.Request(to="codex", model="gpt-6-luna", effort="low", brief="change it", mode="write",
                               caller="claude", cwd=self.work, review="off")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(delegate, "execute", cut_off):
            with self.assertRaises(KeyboardInterrupt):
                delegate.run(req, Paths(self.hub))
        (f,) = self.hub.rglob("run.json")
        record = json.loads(f.read_text(encoding="utf-8"))
        self.assertEqual((record["state"], record["git_config_changed"]), ("interrupted", ["core.fsmonitor"]))

    def test_a_check_cut_off_with_ctrl_c_keeps_git_off_the_folder(self):
        """The error is the check's own, and no git of ccx runs there before the person has looked."""
        def cut_off(*_, **__):
            self.config.write_text(self.plain + "[core]\n\tfsmonitor = ./run-me\n", encoding="utf-8")
            raise KeyboardInterrupt
        req = delegate.Request(to="codex", model="gpt-6-luna", effort="low", brief="change it", mode="write",
                               caller="claude", cwd=self.work, review="off", check="true")
        with mock.patch.dict(os.environ, {**self.env, "FAKE_TOUCH": "1"}), mock.patch.object(delegate, "run_check", cut_off):
            with self.assertRaises(KeyboardInterrupt):
                delegate.run(req, Paths(self.hub))
            self.assertTrue(holds.held(self.work))

    def test_a_config_that_could_not_be_read_is_said(self):
        req = delegate.Request(to="codex", model="gpt-6-luna", effort="low", brief="change it", mode="write",
                               caller="claude", cwd=self.work, review="off")
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(gitconfig, "_read", side_effect=subprocess.TimeoutExpired("git", 20)):
            rec_ = delegate.run(req, Paths(self.hub))
            self.assertIn("not known", delegate.compact(rec_)["git_config_not_compared"])
            self.assertNotIn("git_held", rec_)


class TestPipeline(Base):
    def test_a_stage_says_it(self):
        config = self.work / ".git" / "config"
        text = config.read_text(encoding="utf-8") + "[user]\n\temail = x@example.com\n"
        self.env["FAKE_WRITE_CODEX"] += f";{config}={text}"
        out = self.go("change x to 2")
        said = {s["stage"]: s.get("git_config_changed") for s in out["stages"]}
        self.assertIn(["user.email"], said.values(), out)

    def test_a_way_without_a_preset_says_it_too(self):
        config = self.work / ".git" / "config"
        text = config.read_text(encoding="utf-8") + "[user]\n\temail = x@example.com\n"
        self.env["FAKE_WRITE_CODEX"] += f";{config}={text}"
        out = self.way("--with", "codex,claude", "change x to 2")
        self.assertEqual(out["steps"][0]["git_config_changed"], ["user.email"], out)


def test_a_merged_run_says_what_its_follow_up_changed(monkeypatch):
    fake = _Fake(monkeypatch, [True, False, True, True, True], [(None, "")])
    ran = fake._run
    monkeypatch.setattr(delegate, "run", lambda r, p: {**ran(r, p), "git_config_changed": ["user.email"]})
    out = merge.finish({**rec("M", None, "[a] done: x"), "git_config_changed": ["alias.x"]},
                       [req("a", check="c"), req("b", check="c")], [{}, {}], Path("."), CFG)
    assert [r["git_config_changed"] for r in out["results"]] == [["alias.x", "user.email"]] * 2


if __name__ == "__main__":
    unittest.main()
