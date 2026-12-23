"""#1674: git starts the files in its hooks folder with no setting at all, and `git status` goes into a submodule with
that one's own config and hooks. A write run that changed one of those ends there, like one that changed the config."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from ccx import gitconfig, holds
from test_git_config_hold_1656 import Held as _Held
from test_git_config_warning_1656 import git, repo

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")


class Hooks(_Held):
    def setUp(self):
        super().setUp()
        self.hooks = self.work / ".git" / "hooks"

    def lib(self):
        """A submodule: (its working tree, its git folder)."""
        lib = repo(self.top / "lib")
        git(self.work, "submodule", "--quiet", "add", str(lib), "lib")
        git(self.work, "commit", "-qm", "lib")
        return self.work / "lib", self.work / ".git" / "modules" / "lib"

    def hook(self, folder, name="pre-commit", text="exit 0"):
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / name
        f.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8", newline="")
        f.chmod(0o755)
        return f

    @contextlib.contextmanager
    def seen(self, *names, at=None):
        """What happens inside is named and holds the repository; nothing named: it holds nothing."""
        at = at or self.work
        before, rec = gitconfig.state(at), {}
        yield
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(gitconfig.settle(before, at, "r1", rec), bool(names), rec)
            self.assertEqual(bool(holds.held(at)), bool(names))
            self.look = [h["look_at"] for h in holds.holds()]
            for h in self.hub.rglob("held/*.json"):
                h.unlink()
        self.assertEqual(rec.get("git_held", []), list(names))


class TestWhatCounts(Hooks):
    def test_a_hook_added_changed_or_taken_out(self):
        with self.seen("hooks/pre-commit"):
            f = self.hook(self.hooks)
        self.assertEqual([Path(x).name for x in self.look], ["pre-commit"])
        with self.seen("hooks/pre-commit"):
            self.hook(self.hooks, text="exit 1")
        with self.seen():
            self.hook(self.hooks, text="exit 1")                        # `npm install` writes the same once more
            self.hook(self.hooks, "pre-push.sample")
            git(self.work, "commit", "-q", "--allow-empty", "-nm", "x")
        with self.seen("hooks/pre-commit"):
            f.unlink()

    @posix
    def test_one_that_is_made_executable_counts(self):
        f = self.hook(self.hooks)
        f.chmod(0o644)
        with self.seen("hooks/pre-commit"):
            f.chmod(0o755)

    def test_the_folder_core_hookspath_names(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        self.hook(self.work / ".husky" / "_")
        with self.seen("hooks/pre-commit"):
            self.hook(self.work / ".husky" / "_", text="exit 1")

    def test_from_a_linked_worktree(self):
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        with self.seen("hooks/post-checkout", at=wt):
            self.hook(self.hooks, "post-checkout")

    def test_a_name_that_is_not_plain_is_not_shown(self):
        with self.seen("hooks/…"):
            self.hook(self.hooks, "ghp_" + "x" * 80)

    @posix
    def test_a_folder_that_cannot_be_read_any_more(self):
        if os.geteuid() == 0:
            real = os.scandir

            def closed(x):
                if x == self.hooks:
                    raise PermissionError(13, "closed", str(x))
                return real(x)
            with self.seen(gitconfig.UNREADABLE):
                patch = mock.patch.object(gitconfig.os, "scandir", closed)
                patch.start()
                self.addCleanup(patch.stop)
        else:
            with self.seen(gitconfig.UNREADABLE):
                self.hooks.chmod(0)
                self.addCleanup(self.hooks.chmod, 0o755)

    def test_a_hook_ccx_may_not_read_hides_no_other(self):
        shut, real = self.hook(self.hooks, "pre-push"), gitconfig._bytes
        with mock.patch.object(gitconfig, "_bytes", lambda f: None if f == shut else real(f)):
            with self.seen("hooks/pre-commit"):
                self.hook(self.hooks)
            with self.seen("hooks/pre-push"):
                self.hook(self.hooks, "pre-push", text="exit 12")

    def test_a_submodule_s_config_and_hooks(self):
        lib, own = self.lib()
        with self.seen("core.fsmonitor"):
            git(lib, "config", "core.fsmonitor", "./run-me")
        self.assertEqual(Path(self.look[0]), own / "config")
        with self.seen("hooks/post-checkout"):
            self.hook(own / "hooks", "post-checkout")
        with self.seen("core.fsmonitor"):
            git(lib, "config", "--unset", "core.fsmonitor")
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        with self.seen("alias.x", at=wt):
            git(lib, "config", "alias.x", "!./run-me")

    def test_a_file_a_submodule_s_config_includes(self):
        lib, own = self.lib()
        extra = self.top / "extra"
        extra.write_text("[core]\n\tabbrev = 12\n", encoding="utf-8")
        git(lib, "config", "include.path", extra.as_posix())
        with self.seen("alias.st"):
            extra.write_text("[alias]\n\tst = !./run-me\n", encoding="utf-8")

    def test_a_submodule_led_to_another_repository(self):
        lib, _own = self.lib()
        evil = repo(self.top / "evil")
        with self.seen(gitconfig.MOVED):
            (lib / ".git").unlink()
            (lib / ".git").write_text(f"gitdir: {evil / '.git'}\n", encoding="utf-8")

    def test_a_submodule_s_files_said_to_be_somewhere_else(self):
        _lib, own = self.lib()
        for text in ("../../../elsewhere", "../../../../lib"):
            with self.seen("core.worktree"):
                git(self.work, "config", "--file", str(own / "config"), "core.worktree", text)

    def test_a_submodule_with_its_git_folder_in_its_own_files(self):
        """`git submodule add` of a clone that is there already leaves it as it is."""
        repo(self.top / "lib")
        git(self.top, "clone", "-q", str(self.top / "lib"), str(self.work / "deep" / "lib"))
        with self.seen():
            git(self.work, "submodule", "--quiet", "add", str(self.top / "lib"), "deep/lib")
        lib = self.work / "deep" / "lib"
        with self.seen("core.fsmonitor"):
            git(lib, "config", "core.fsmonitor", "./run-me")
        with self.seen("hooks/post-checkout"):
            self.hook(lib / ".git" / "hooks", "post-checkout")
        evil = repo(self.top / "evil")
        with self.seen(gitconfig.MOVED, "core.fsmonitor", "hooks/post-checkout"):     # and what was there is gone
            shutil.move(lib / ".git", self.top / "was")
            (lib / ".git").write_text(f"gitdir: {evil / '.git'}\n", encoding="utf-8")

    def test_a_repository_that_only_the_index_names(self):
        """`git status` goes into it without a line in `.gitmodules`."""
        inner = repo(self.work / "tools")
        far = repo(self.work / "tools" / "deep")
        with self.seen("core.fsmonitor"):
            git(self.work, "add", "tools")
            git(inner, "config", "core.fsmonitor", "./run-me")
        with self.seen("alias.x"):
            git(inner, "add", "deep")
            git(far, "config", "alias.x", "!./run-me")
        elsewhere = self.top / "elsewhere"
        with self.seen("hooks/post-checkout"):
            git(self.work, "init", "-q", f"--separate-git-dir={elsewhere}", str(self.work / "apart"))
            git(self.work / "apart", "commit", "-q", "--allow-empty", "-m", "x")
            git(self.work, "add", "apart")
            self.hook(elsewhere / "hooks", "post-checkout")
        with self.seen("alias.y"):
            git(self.work / "apart", "config", "alias.y", "!./run-me")

    def test_the_index_is_read_as_git_writes_it(self):
        for kind in ("sha1", "sha256"):
            at = self.top / kind
            git(self.top, "init", "-q", f"--object-format={kind}", str(at))
            for name in ("a", "dir/b", "dir/" + "n" * 130, "ünï", "z z"):
                (at / name).parent.mkdir(parents=True, exist_ok=True)
                (at / name).write_text(name, encoding="utf-8")
            git(at, "add", "-A")
            null = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=at, input=b"x", capture_output=True,
                                  check=True).stdout.decode().strip()
            links = ["dir/sub", "last ü", "m"]
            for x in links:
                git(at, "update-index", "--add", "--cacheinfo", f"160000,{null},{x}")
            for version in ("2", "4"):
                git(at, "update-index", "--index-version", version)
                self.assertEqual(sorted(gitconfig._index_links((at / ".git" / "index").read_bytes())), links)
            (at / "later").write_text("x", encoding="utf-8")
            git(at, "add", "-N", "later")                    # an entry with more flags: version 3
            git(at, "update-index", "--index-version", "3")
            data = (at / ".git" / "index").read_bytes()
            self.assertEqual((data[7], sorted(gitconfig._index_links(data))), (3, links))
            self.assertEqual(gitconfig._index_links(data[:200]), [])
            git(at, "rm", "-q", "--cached", "-r", ".")
            git(at, "update-index", "--add", "--cacheinfo", f"160000,{null},lib")
            self.assertEqual(gitconfig._index_links((at / ".git" / "index").read_bytes()), ["lib"])

    def test_one_that_leads_nowhere_hides_no_other(self):
        for x in ("a", "b"):
            git(self.work, "init", "-q", f"--separate-git-dir={self.top / ('far-' + x)}", str(self.work / x))
            git(self.work / x, "commit", "-q", "--allow-empty", "-m", "x")
        git(self.work, "add", "a", "b")
        real = holds.follow

        def closed(f):
            if f.parent.name == "a":
                raise PermissionError(13, "closed", str(f))
            return real(f)
        with mock.patch.object(holds, "follow", closed), self.seen("alias.x"):
            git(self.work / "b", "config", "alias.x", "!./run-me")

    def test_a_closed_folder_that_a_file_of_the_run_s_leads_to(self):
        """`HEAD` and `commondir` beside `.git` name one more git folder; asking for it can be refused."""
        closed = self.top / "closed"
        closed.mkdir()
        inside = str((closed / "x").resolve())
        (self.work / "HEAD").write_text("x", encoding="utf-8")
        (self.work / "commondir").write_text(inside, encoding="utf-8")
        for name in ("exists", "is_dir", "is_file"):         # as Python 3.11 to 3.13 do it
            def refuse(path, *a, real=getattr(Path, name), **k):
                if str(path).startswith(inside):
                    raise PermissionError(13, "no", str(path))
                return real(path, *a, **k)
            patch = mock.patch.object(Path, name, refuse)
            patch.start()
            self.addCleanup(patch.stop)
        with self.seen():
            pass
        with self.seen("core.fsmonitor", "hooks/pre-commit"):
            git(self.work, "config", "core.fsmonitor", "./run-me")
            self.hook(self.hooks)

    def test_a_comparison_that_ends_in_an_error_holds(self):
        with self.seen(gitconfig.UNREADABLE):
            patch = mock.patch.object(gitconfig, "_submodules", side_effect=RuntimeError("anything"))
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(Path(self.look[0]), (self.work / ".git" / "config").resolve())

    def test_a_link_that_leads_to_itself_is_held(self):
        real = Path.resolve

        def old(path, *a, **k):                              # as Python up to 3.12 does it
            if path.name == "round":
                raise RuntimeError("Symlink loop")
            return real(path, *a, **k)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(Path, "resolve", old):
            holds.hold("git", self.work, look_at="x", names=["n"], why="w", repo=self.top / "round")
            self.assertTrue(holds.held(self.work))

    def test_a_submodule_led_to_a_folder_nothing_else_names(self):
        lib, own = self.lib()
        repo(self.top / "evil")
        git(self.top / "evil", "config", "core.fsmonitor", "./run-me")
        with self.seen("core.fsmonitor"):
            shutil.copytree(self.top / "evil" / ".git", own / "evil")
            (lib / ".git").write_text(f"gitdir: {own / 'evil'}\n", encoding="utf-8")
            git(self.work, "rm", "-q", "--cached", "lib", ".gitmodules")
            (self.work / ".gitmodules").unlink()

    def test_a_name_this_system_cannot_have_hides_no_other(self):
        real = os.fsdecode

        def windows(x):
            if x == b"bad":
                raise UnicodeDecodeError("utf-8", x, 0, 1, "no")
            return real(x)
        with mock.patch.object(gitconfig.os, "fsdecode", windows):
            self.assertEqual(gitconfig._values(b"path", b"path = bad\npath = lib\n"), ["lib"])
            self.assertEqual(gitconfig._decoded([b"bad", b"lib"]), ["lib"])

    def test_a_worktree_led_to_one_of_our_submodules_is_named(self):
        _lib, own = self.lib()
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        with self.seen(gitconfig.MOVED):
            (wt / ".git").write_text(f"gitdir: {own}\n", encoding="utf-8")

    def test_from_a_worktree_the_main_checkout_led_to_a_submodule_is_named(self):
        _lib, own = self.lib()
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        with self.seen(gitconfig.MOVED, at=wt):
            (self.work / ".git" / "commondir").write_text("modules/lib\n", encoding="utf-8")

    def test_a_worktree_made_during_the_run_and_led_away_is_named(self):
        evil, new = repo(self.top / "evil"), self.top / "new"
        with self.seen(gitconfig.MOVED, "core.fsmonitor"):
            git(self.work, "worktree", "add", "-q", str(new))
            (new / ".git").write_text(f"gitdir: {evil / '.git'}\n", encoding="utf-8")
            git(self.work, "config", "core.fsmonitor", "./run-me")

    def test_another_repository_where_a_worktree_was_deleted_is_named(self):
        old = self.top / "old"
        git(self.work, "worktree", "add", "-q", str(old))
        shutil.rmtree(old)
        with self.seen(gitconfig.MOVED):
            repo(old)

    def test_a_submodule_that_takes_another_one_s_place(self):
        self.lib()
        with self.seen():
            git(self.work, "rm", "-q", "lib")
            git(self.work, "submodule", "--quiet", "add", "--name", "lib2", str(self.top / "lib"), "lib")
        with self.seen("alias.x"):
            git(self.work / "lib", "config", "alias.x", "!./run-me")

    def test_folders_that_lead_round_in_a_circle_end(self):
        lib, own = self.lib()
        for x in ("a", "b"):
            (self.work / x).mkdir()
        (self.work / ".gitmodules").write_text("".join(f'[submodule "{x}"]\n\tpath = {x}/..\n' for x in "ab")
                                               + '[submodule "up"]\n\tpath = ../lib\n', encoding="utf-8")
        with contextlib.suppress(OSError, NotImplementedError):      # Windows may not allow a link
            (own / "modules").symlink_to(own.parent, target_is_directory=True)
        with self.seen("hooks/pre-commit"):
            self.hook(self.hooks)

    @posix
    def test_a_pipe_is_not_waited_for(self):
        lib, own = self.lib()
        os.mkfifo(self.work / ".git" / "hooks" / "pipe")
        with self.seen():
            (self.work / ".gitmodules").unlink()
            os.mkfifo(self.work / ".gitmodules")

    def test_a_submodule_s_git_folder_that_moves_into_ours(self):
        repo(self.top / "lib")
        git(self.top, "clone", "-q", str(self.top / "lib"), str(self.work / "lib"))
        git(self.work, "submodule", "--quiet", "add", str(self.top / "lib"), "lib")
        git(self.work / "lib", "submodule", "--quiet", "add", str(repo(self.top / "part")), "part")   # one of its own
        git(self.work / "lib", "commit", "-qm", "part")
        with self.seen():
            git(self.work, "submodule", "--quiet", "absorbgitdirs")
        self.assertTrue((self.work / "lib" / ".git").is_file())

    def test_a_submodule_of_another_worktree(self):
        self.lib()
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        git(wt, "submodule", "--quiet", "update", "--init")
        with self.seen("alias.x"):
            git(wt / "lib", "config", "alias.x", "!./run-me")

    def test_ordinary_work_with_submodules_holds_nothing(self):
        lib, own = self.lib()
        with self.seen():
            git(lib, "config", "user.name", "x")
            git(lib, "checkout", "-q", "-b", "f")
            git(lib, "sparse-checkout", "set", "x")
            git(self.work, "submodule", "--quiet", "add", str(self.top / "lib"), "deep/er")
        clone = self.top / "clone"
        git(self.top, "clone", "-q", str(self.work), str(clone))
        (clone / "f").write_text("x", encoding="utf-8")
        with self.seen(at=clone):
            git(clone, "submodule", "--quiet", "update", "--init")
        with self.seen(at=clone):
            git(clone, "mv", "lib", "moved")
        with self.seen(at=clone):
            git(clone, "submodule", "--quiet", "deinit", "-f", "--all")
        with self.seen(at=clone):
            shutil.rmtree(clone / ".git" / "modules", onerror=lambda fn, p, _: (os.chmod(p, 0o700), fn(p)))

    def test_a_new_submodule_that_comes_with_a_hook(self):
        with self.seen("hooks/post-checkout"):
            _, own = self.lib()
            self.hook(own / "hooks", "post-checkout")

    def test_an_unchanged_submodule_costs_no_git(self):
        self.lib()
        before, real, asked = gitconfig.state(self.work), subprocess.run, []

        def run(argv, *a, **k):
            asked.append(argv)
            return real(argv, *a, **k)
        with mock.patch.object(gitconfig.subprocess, "run", run):
            gitconfig.changed(before, self.work)
        self.assertFalse([x for x in asked if "modules" in str(x)], asked)


class TestARun(Hooks):
    def test_a_hook_the_sub_agent_wrote_is_not_started(self):
        """The check would run a git command that starts it, and so would the review."""
        f = self.hooks / "reference-transaction"
        self.plant = {"FAKE_TOUCH": "1", "FAKE_WRITE": f"{f}=#!/bin/sh\n: > '{self.mark.as_posix()}'\n"}
        out, _ = self.go("--check", f'"{sys.executable}" -c "print(1)"')
        rec = self.record(out["run_id"])
        self.assertEqual((rec["git_held"], rec["kind"]), (["hooks/reference-transaction"], "env"), out)
        self.assertFalse(rec.get("check"))
        self.assertIn("ccx held --kind git --ok", out["needs_lead"])
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "again")
        self.assertIn("reference-transaction", json.loads(r.stdout)["error"])
