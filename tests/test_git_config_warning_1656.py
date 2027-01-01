"""#1656: a write run that leaves a change in the repository's git config says so, by the name of the key only.
Fake CLIs only; the git commands are real ones in temporary repositories."""
import json
import os
import subprocess
import sys
import tempfile
import time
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

    @unittest.skipUnless(os.path.lexists("/proc/self/cwd"), "only Linux has these links")
    def test_a_file_reached_by_a_link_that_leads_every_program_elsewhere_counts(self):
        """As for a hook: ccx looks from its own folder, and finds the same text there, another one, or nothing."""
        lib, here, work = repo(self.tmp / "lib"), self.tmp / "here", self.repo
        for name in ("lib", "sub/lib2"):
            git(work, "submodule", "add", "-q", str(lib), name)
        git(work, "config", "extensions.worktreeConfig", "true")
        git(work, "worktree", "add", "-q", str(self.tmp / "wt"))
        for f, text in (("team.cfg", "[include]\n\tpath = d1/b\n"), ("d1/b", "[include]\n\tpath = d2/c\n"),
                        ("d1/d2/c", "[include]\n\tpath = e\n"), ("d1/d2/e", "# ours\n")):
            (work / f).parent.mkdir(exist_ok=True, parents=True)
            (work / f).write_text(text, encoding="utf-8")
        git(work, "config", "include.path", "../team.cfg")
        here.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        dot, own = work / ".git", self.tmp / "work" / ".git" / "worktrees" / "wt"
        for file in (dot / "config", dot / "index", dot / "config.worktree", work / ".gitmodules", work / "team.cfg",
                     work / "d1" / "d2" / "e", dot / "modules" / "lib" / "config", dot / "modules" / "lib" / "index",
                     work / "lib" / ".git", work / "sub" / "lib2" / ".git", own / "config.worktree", own / "commondir",
                     self.tmp / "wt" / ".git"):
            text = file.read_bytes() if file.exists() else None
            for at in (here, work):                      # where ccx was started
                os.chdir(at)
                before = gitconfig.state(work)
                self.assertEqual(gitconfig.changed(before, work), [])
                for there in {None, text}:
                    with self.subTest(file=str(file.relative_to(self.tmp)), at=at.name, same_text=there is not None):
                        file.unlink(missing_ok=True)
                        file.symlink_to("/proc/self/cwd/c")
                        if there is not None:
                            (at / "c").write_bytes(there)
                        try:
                            _, risky, look_at = gitconfig._changes(before, work)
                            self.assertIn(gitconfig.UNREADABLE, risky)
                            self.assertIn(file, [x for x, _ in look_at])
                            again = gitconfig.state(work)        # a person said it is all right: not once more
                            self.assertNotIn(gitconfig.UNREADABLE, gitconfig.changed(again, work))
                        finally:
                            file.unlink()
                            (at / "c").unlink(missing_ok=True)
                            if text is not None:
                                file.write_bytes(text)

    @unittest.skipUnless(os.path.lexists("/proc/self/cwd"), "only Linux has these links")
    def test_what_a_person_has_to_open_is_named_wherever_such_a_way_is_written(self):
        lib, work = repo(self.tmp / "lib"), self.repo
        git(work, "submodule", "add", "-q", str(lib), "lib")
        git(work, "worktree", "add", "-q", str(self.tmp / "wt"))
        own, kept = work / ".git" / "worktrees" / "wt", work / ".git" / "modules" / "lib"
        for file, text in ((work / "lib" / ".git", "gitdir: /proc/self/cwd/g\n"), (own / "commondir", "/proc/self/cwd/g\n"),
                           (work / ".git" / "config", "[include]\n\tpath = /proc/self/cwd/x\n")):
            before, was = gitconfig.state(work), file.read_bytes()
            file.write_bytes((was if file.name == "config" else b"") + text.encode())
            with self.subTest(file.name):
                _, risky, look_at = gitconfig._changes(before, work)
                self.assertIn(gitconfig.UNREADABLE, risky)
                self.assertIn(file, [x for x, _ in look_at])
            file.write_bytes(was)
        before = gitconfig.state(work)
        for folder in (kept, work / ".git" / "objects", work / ".git"):
            folder.rename(self.tmp / "moved")
            folder.symlink_to("/proc/self/cwd/none", target_is_directory=True)
            with self.subTest(folder.name):
                _, risky, look_at = gitconfig._changes(before, work)
                self.assertIn(gitconfig.UNREADABLE, risky)
                self.assertIn(folder, [x for x, _ in look_at])
            folder.unlink()
            (self.tmp / "moved").rename(folder)
        self.assertEqual(gitconfig.changed(before, work), [])
        config, was = work / ".git" / "index", (work / ".git" / "index").read_bytes()
        config.unlink()
        config.symlink_to("/proc/self/cwd/none")
        before = gitconfig.state(work)                   # known, and then it leads to another place
        self.assertEqual(gitconfig.changed(before, work), [])
        config.unlink()
        config.symlink_to("/proc/self/cwd/none2")
        self.assertEqual(gitconfig.changed(before, work), [gitconfig.UNREADABLE])
        config.unlink()
        config.write_bytes(was)

    @unittest.skipUnless(os.path.isdir("/proc/self"), "only Linux has these links")
    def test_a_config_that_includes_thousands_of_files_is_not_gone_through_for_hours(self):
        config, dot = self.repo / ".git" / "config", self.repo / ".git"
        (dot / "ring").write_text("[include]\n\tpath = d0/../d1/x\n", encoding="utf-8")
        (dot / "round").symlink_to(".", target_is_directory=True)
        for i in range(3000):
            (dot / f"d{i}").mkdir()
        was = config.read_bytes() + b"[include]\n\tpath = ring\n\tpath = round/round/ring\n"
        config.write_bytes(was + b"".join(b"\tpath = d%d/x\n" % i for i in range(40)))
        before = gitconfig.state(self.repo)
        self.assertEqual((gitconfig.changed(before, self.repo), before.astray), ([], {}))
        config.write_bytes(was + b"".join(b"\tpath = d%d/x\n" % i for i in range(3000)))
        began = time.monotonic()
        self.assertEqual(gitconfig.changed(before, self.repo), [gitconfig.UNREADABLE, "include.path"])
        before = gitconfig.state(self.repo)              # known: what it names itself is looked at all the same
        self.assertEqual((gitconfig.changed(before, self.repo), [*before.astray]), ([], [config]))
        (dot / "d7" / "x").symlink_to("/proc/self/cwd/none")
        self.assertEqual(gitconfig.changed(before, self.repo), [gitconfig.UNREADABLE])
        self.assertLess(time.monotonic() - began, 20)

    @unittest.skipUnless(os.path.lexists("/proc/self/cwd"), "only Linux has these links")
    def test_a_worktree_is_looked_at_also_when_what_led_there_is_gone(self):
        work, wt = self.repo, self.tmp / "wt"
        git(work, "worktree", "add", "-q", str(wt))
        own = work / ".git" / "worktrees" / "wt"
        os.symlink("loop", self.tmp / "loop")
        for how in ("gone", "link", "loop", "not in worktrees"):
            if how == "not in worktrees":                # only its `.git` leads there
                own = own.rename(self.tmp / "own")
                (own / "commondir").write_text(f"{work / '.git'}\n", encoding="utf-8")
                (wt / ".git").write_text(f"gitdir: {own}\n", encoding="utf-8")
                work = wt
            for name in ("commondir", "index", "HEAD"):
                before, was = gitconfig.state(work), {f: f.read_bytes() for f in (own / "gitdir", own / name)}
                for f in was:
                    f.unlink()
                if how == "link":
                    (own / "gitdir").symlink_to("/proc/self/cwd/none")
                elif how == "loop":
                    (own / "gitdir").write_text(f"{self.tmp / 'loop' / '.git'}\n", encoding="utf-8")
                (own / name).symlink_to("/proc/self/cwd/none")
                with self.subTest(how=how, name=name):
                    _, risky, look_at = gitconfig._changes(before, work)
                    self.assertIn(gitconfig.UNREADABLE, risky)
                    self.assertIn(own / name, [x for x, _ in look_at])
                for f, text in was.items():
                    f.unlink(missing_ok=True)
                    f.write_bytes(text)

    @unittest.skipUnless(os.path.lexists("/proc/self/cwd"), "only Linux has these links")
    def test_a_run_cannot_send_the_person_to_another_file(self):
        here, config = self.tmp / "here", self.repo / ".git" / "config"
        here.mkdir()
        (here / "README").write_bytes(config.read_bytes())
        (here / "c").symlink_to("README")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(here)
        before = gitconfig.state(self.repo)
        for to in ("/proc/self/cwd/c", "//proc/self/cwd/c", "/dev/fd/99"):
            config.unlink()
            os.symlink(to, config)
            with self.subTest(to):
                self.assertEqual({x for x, _ in gitconfig._changes(before, self.repo)[2]}, {config})
        dot = self.tmp / "other" / ".git"
        dot.parent.mkdir()
        (here / "g").mkdir()
        for as_link in (True, False):
            (here / "g" / "commondir").unlink(missing_ok=True)
            if as_link:
                os.symlink("/dev/fd/99", here / "g" / "commondir")
            else:
                (here / "g" / "commondir").write_text("/dev/fd/99\n", encoding="utf-8")
            for to in ("/proc/self/cwd/g", "//proc/self/cwd/g"):
                dot.write_text(f"gitdir: {to}\n", encoding="utf-8")
                with self.subTest(f"a .git that says {to}", as_link=as_link):
                    self.assertEqual({x for _, x in gitconfig._astray({}, [], [dot]).values()}, {dot})

    @unittest.skipUnless(os.path.lexists("/proc/self/cwd"), "only Linux has these links")
    def test_each_way_to_a_folder_of_git_s_own_is_enough(self):
        own, dot, main = self.tmp / "own", self.tmp / "wt" / ".git", self.tmp / "main"
        below = main / "worktrees" / "wt"
        for d in (own, dot.parent, below):
            d.mkdir(parents=True)
        for d in (own, below):
            (d / "HEAD").symlink_to("/proc/self/cwd/none")
        dot.write_text(f"gitdir: {own}\n", encoding="utf-8")
        self.assertIn(own / "HEAD", gitconfig._astray({}, [], [dot]))
        self.assertIn(below / "HEAD", gitconfig._astray({main / "config": {}}, [], []))
        with mock.patch.object(Path, "glob", side_effect=PermissionError):  # as Python 3.11 in a closed folder
            self.assertIn(own / "HEAD", gitconfig._astray({}, [], [dot]))

    def test_git_s_own_commands_make_no_such_way(self):
        lib, work = repo(self.tmp / "lib"), self.repo
        before = gitconfig.state(work)
        for args in (("submodule", "add", "-q", str(lib), "lib"), ("worktree", "add", "-q", str(self.tmp / "wt")),
                     ("worktree", "repair"), ("worktree", "remove", str(self.tmp / "wt")), ("worktree", "prune"),
                     ("submodule", "deinit", "-f", "lib"), ("update-index", "--split-index")):
            git(work, *args)
            self.assertNotIn(gitconfig.UNREADABLE, gitconfig.changed(before, work), args)

    def test_an_ordinary_link_in_place_of_a_config_is_read_as_before(self):
        config, other = self.repo / ".git" / "config", self.repo / "other"
        other.write_bytes(config.read_bytes())
        before = gitconfig.state(self.repo)
        config.unlink()
        try:
            config.symlink_to(Path("..", "other"))       # Windows does not follow a link that says ../other
        except OSError:
            self.skipTest("no right to make links")
        self.assertEqual(gitconfig.changed(before, self.repo), [])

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
