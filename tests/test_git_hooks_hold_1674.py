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


def lead(tree, to):
    """`.git` in this working tree names another git folder."""
    (tree / ".git").unlink()                             # hidden on Windows, where a hidden file cannot be overwritten
    (tree / ".git").write_text(f"gitdir: {to}\n", encoding="utf-8")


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

    def links(self):
        try:
            (self.top / "try").symlink_to("x")
        except OSError:
            return False
        (self.top / "try").unlink()
        return True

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

    def test_a_device_instead_of_a_folder_is_no_hooks(self):
        """#1840: `core.hooksPath nul`, and a working tree made during the run. Elsewhere a file stands for the device."""
        git(self.work, "config", "core.hooksPath", "nul")
        real, nul = os.scandir, []

        def scandir(at):
            if Path(at).name != "nul":
                return real(at)
            nul.append(at)
            raise OSError(22, "Incorrect function")
        with mock.patch.object(gitconfig.os, "scandir", scandir), self.seen():
            for tree in (self.work, self.top / "wt"):
                if tree != self.work:
                    git(self.work, "worktree", "add", "-q", str(tree))
                if os.name != "nt":
                    (tree / "nul").touch()
        self.assertIn(self.top.resolve() / "wt" / "nul", nul)

    @pytest.mark.skipif(os.name != "nt", reason="only Windows has names that are devices everywhere")
    def test_a_folder_that_has_the_name_of_a_device_is_a_folder(self):
        folder = f"\\\\?\\{self.work.resolve()}\\nul"
        os.mkdir(folder)
        try:
            with open(f"{folder}\\pre-commit", "w", encoding="utf-8", newline="") as f:
                f.write("#!/bin/sh\n")
            # its hooks, or that they cannot be read
            self.assertNotEqual(gitconfig._hook_files(self.work.resolve() / "nul"), {})
        finally:
            shutil.rmtree(folder)       # by this path, and before tearDown: by the plain one Windows removes no `nul`

    def test_one_that_cannot_be_looked_at_counts_and_hides_no_other(self):
        if not self.links():
            self.skipTest("no right to make links")
        for name, to in (("into-a-file", self.work / "a.py" / "x"), ("nowhere", self.top / "none"),
                         ("round", self.hooks / "round"), ("too-long", self.top / ("x" * 300))):
            with self.subTest(name):
                with self.seen(f"hooks/{name}"):
                    (self.hooks / name).symlink_to(to)
                with self.seen("hooks/pre-commit"):
                    self.hook(self.hooks, text=name)
                with self.seen(f"hooks/{name}"):
                    (self.hooks / name).unlink()
                    (self.hooks / name).symlink_to(f"{to}2")
                with self.seen():                                       # it was there before: no finding every time
                    pass
                (self.hooks / name).unlink()

    def swap(self, path, to, folder=False):
        """The link `path` in place of what is there."""
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif os.path.lexists(path):
            path.unlink()
        path.symlink_to(to, target_is_directory=folder)

    def test_a_link_in_place_of_a_hook_counts_though_the_text_is_the_same(self):
        """A merge can change what is there, and nobody would say so."""
        if not self.links():
            self.skipTest("no right to make links")
        for f in (self.hooks, self.work / "tools", self.work / "tools2"):
            self.hook(f)
        for to in ("tools", "tools2"):
            with self.subTest(to), self.seen("hooks/pre-commit"):
                self.swap(self.hooks / "pre-commit", Path("..", "..", to, "pre-commit"))
        with self.seen():
            self.swap(self.hooks / "pre-commit", Path("..", "..", "tools2", "pre-commit"))
        with self.seen("hooks/pre-push"):                               # a folder now
            self.swap(self.hooks / "pre-push", Path("..", "..", "tools"), True)
        with self.seen("hooks/pre-commit"):
            self.swap(self.hooks / "pre-commit", Path("..", "..", "tools"), True)

    def test_a_link_in_place_of_the_hooks_folder_counts(self):
        if not self.links():
            self.skipTest("no right to make links")
        shutil.rmtree(self.hooks, True)
        self.hooks.mkdir()
        with self.seen("hooks"):                                        # nothing there yet
            self.swap(self.hooks, Path("..", "tools"), True)
        self.assertEqual(Path(self.look[0]), self.hooks.parent.resolve() / "hooks")
        (self.work / "tools").mkdir()
        with self.seen():                                               # known by now
            pass
        with self.seen("hooks/pre-commit"):
            self.hook(self.work / "tools")
        with self.seen("hooks", "hooks/pre-commit"):
            shutil.copytree(self.work / "tools", self.work / "tools2")
            self.swap(self.hooks, Path("..", "tools2"), True)
        git(self.work, "config", "core.hooksPath", ".git/my/hooks")
        self.hook(self.work / ".git" / "my" / "hooks")
        shutil.copytree(self.work / ".git" / "my", self.work / "my")
        with self.seen("hooks", "hooks/pre-commit"):                    # the one above it
            self.swap(self.work / ".git" / "my", Path("..", "my"), True)
        git(self.work, "config", "core.hooksPath", ".git/a/b/hooks")
        self.hook(self.work / ".git" / "a" / "b" / "hooks")
        with self.seen("hooks", "hooks/pre-commit"):                    # further up, and nothing there yet
            self.swap(self.work / ".git" / "a", Path("..", "later"), True)

    def test_a_link_behind_the_link_counts(self):
        if not self.links():
            self.skipTest("no right to make links")
        self.hook(self.work / ".git" / "my"), self.hook(self.work / "tools"), self.hooks.mkdir(exist_ok=True)
        self.swap(self.hooks / "pre-commit", Path("..", "my", "pre-commit"))
        with self.seen("hooks/pre-commit"):
            self.swap(self.work / ".git" / "my" / "pre-commit", Path("..", "..", "tools", "pre-commit"))
        with self.seen("hooks/pre-commit"):
            self.swap(self.work / ".git" / "my", Path("..", "tools"), True)

    def test_another_way_to_the_same_file_counts(self):
        """The links on the way can change by a merge as well."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", ".githooks")
        (self.work / ".githooks").mkdir(), self.hook(self.work / "tools", "lint")
        self.swap(self.work / "via", "tools", True), self.swap(self.work / "via2", "tools", True)
        self.swap(self.work / ".githooks" / "pre-commit", Path("..", "via", "lint"))
        with self.seen("hooks/pre-commit"):
            self.swap(self.work / "via", "via2", True)

    def test_a_new_link_is_known_only_where_it_leads_to_the_same_place(self):
        """`x.sh` can change by a merge, what an install writes cannot."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", ".husky/_")
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        self.hook(self.work / ".husky" / "_"), self.hook(wt, "x.sh"), (wt / ".husky" / "_").mkdir(parents=True)
        with self.seen("hooks/pre-commit"):
            self.swap(wt / ".husky" / "_" / "pre-commit", Path("..", "..", "x.sh"))
        for path, to in ((".husky/_/pre-commit", Path("..", "..", "via", "pre-commit")), (".husky/_", Path("..", "via"))):
            with self.subTest(path):
                self.swap(wt / path, "none")
                (wt / path).unlink()
                self.swap(wt / "via", "none", True)
                with self.seen("hooks/pre-commit"):                     # the hook of the other one, by a link of this one
                    self.swap(wt / "via", self.work / ".husky" / "_", True)
                    self.swap(wt / path, to, path.endswith("_"))
        git(self.work, "config", "core.hooksPath", ".githooks")
        (self.work / ".githooks").mkdir(), (wt / "x" / "hooks").mkdir(parents=True)
        self.swap(self.work / ".githooks" / "pre-commit", Path("..", "node_modules", "lint"))
        with self.seen("hooks/pre-commit"):                             # it says the same, and leads to another place
            self.swap(wt / ".githooks", Path("x", "hooks"), True)
            self.swap(wt / ".githooks" / "pre-commit", Path("..", "node_modules", "lint"))

    def test_a_link_that_cannot_even_be_told_from_a_file_hides_no_other(self):
        """Some file systems do not say what an entry is, and a folder can be closed to that question."""
        self.hook(self.hooks), self.hook(self.hooks, "pre-push")
        real = os.scandir

        class Closed:
            def __init__(self, x):
                self.name, self.path, self.stat, self.is_file = x.name, x.path, x.stat, x.is_file
                self.is_symlink = mock.Mock(side_effect=PermissionError) if x.name == "pre-push" else x.is_symlink
        with mock.patch.object(gitconfig.os, "scandir", lambda at: contextlib.nullcontext([Closed(x) for x in real(at)])):
            found = gitconfig._hook_files(self.hooks)
        self.assertEqual({k: v.startswith(gitconfig.CLOSED) for k, v in found.items() if k != "."},
                         {"pre-commit": False, "pre-push": True})

    def test_an_install_that_writes_whole_paths(self):
        """As the junctions of Windows are: into each working tree's own files."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", "node_modules/pkg/hooks")

        def install(tree, store=".store"):
            self.hook(tree / "node_modules" / store / "hooks")
            self.swap(tree / "node_modules" / "pkg", tree / "node_modules" / store, True)
        install(self.work)
        for name, *store in (("one",), ("two", ".other")):
            with self.subTest(name), self.seen(*["hooks/pre-commit"] * len(store)):
                git(self.work, "worktree", "add", "-q", str(self.top / name))
                install(self.top / name, *store)
        for n, to in enumerate((Path("node_modules", ".store"), self.top / "far")):     # the same in both, but that hook
            with self.subTest(to), self.seen("hooks/pre-commit"):                       # does not go through it
                if n:
                    shutil.copytree(self.work / "node_modules" / ".store", self.top / "far")
                    self.swap(self.work / "node_modules" / "pkg", self.top / "far", True)
                wt = self.top / f"via{n}"
                git(self.work, "worktree", "add", "-q", str(wt))
                self.hook(wt / "node_modules" / ".store" / "hooks")
                for tree in (self.work, wt):
                    self.swap(tree / "via", to, True)
                self.swap(wt / "node_modules" / "pkg", Path("..", "via"), True)

    def test_a_new_working_tree_that_takes_node_modules_where_a_package_is_a_link(self):
        """To another folder of the project, as in a repository of several packages."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", "node_modules/pkg/hooks")
        self.hook(self.work / "packages" / "pkg" / "hooks"), (self.work / "node_modules").mkdir()
        self.swap(self.work / "node_modules" / "pkg", Path("..", "packages", "pkg"), True)
        with self.seen():
            git(self.work, "worktree", "add", "-q", str(self.top / "wt"))
            self.swap(self.top / "wt" / "node_modules", self.work / "node_modules", True)

    def test_a_folder_outside_the_project_that_gets_a_link_into_it(self):
        """There is nothing yet where it leads: a merge can bring it."""
        if not self.links():
            self.skipTest("no right to make links")
        shared = self.top / "shared"
        shared.mkdir(), (self.work / "folder").mkdir()
        git(self.work, "config", "core.hooksPath", shared.as_posix())
        for name, to in (("pre-commit", "later"), ("pre-push", "folder")):
            with self.subTest(name), self.seen(f"hooks/{name}"):
                self.swap(shared / name, self.work / to, to == "folder")
            (shared / name).unlink()
        with self.seen("hooks"):
            self.swap(shared, self.work / "later", True)

    def test_from_a_bare_repository(self):
        if not self.links():
            self.skipTest("no right to make links")
        bare = self.top / "bare"
        git(self.top, "clone", "-q", "--bare", str(self.work), str(bare))
        git(bare, "config", "core.hooksPath", "my")
        (bare / "my").mkdir()
        with self.seen("hooks", at=bare):
            self.swap(bare / "my", self.work / "later", True)

    def test_a_working_tree_the_run_put_around_the_folder(self):
        """It is only a line in a file, and makes the folder none of the project's own."""
        if not self.links():
            self.skipTest("no right to make links")
        (self.top / "shared").mkdir(), (self.work / ".git" / "a" / "hooks").mkdir(parents=True)
        for n, (path, folder, top) in enumerate((
                (".git/a/hooks", self.work / ".git" / "a" / "hooks", self.work / ".git" / "a"),
                ((self.work / ".git" / "a" / "hooks").as_posix(), self.work / ".git" / "a" / "hooks", self.work / ".git" / "a"),
                ((self.top / "shared").as_posix(), self.top / "shared", self.top))):
            for before in (False, True):                                # by an earlier run
                with self.subTest(path, before=before):
                    git(self.work, "config", "core.hooksPath", path)
                    self.swap(folder, "none")
                    folder.unlink(), folder.mkdir()
                    entry = self.work / ".git" / "worktrees" / f"x{n}{before}"

                    def add():
                        entry.mkdir(parents=True)
                        (entry / "gitdir").write_text(f"{(top / '.git').resolve().as_posix()}\n", encoding="utf-8")
                        (entry / "commondir").write_text("../..\n", encoding="utf-8")
                        (entry / "HEAD").write_text("ref: refs/heads/x\n", encoding="utf-8")
                    if before:
                        add()
                    with self.seen("hooks"):
                        if not before:
                            add()
                        self.swap(folder, self.work.resolve() / "later", True)
                    shutil.rmtree(entry)

    def test_a_new_working_tree_with_a_folder_all_of_them_share(self):
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", "../shared")
        self.hook(self.top / "far")
        self.swap(self.top / "shared", self.top / "far", True)
        with self.seen():
            git(self.work, "worktree", "add", "-q", str(self.top / "wt"))
        with self.seen("hooks", "hooks/pre-commit"):
            self.hook(self.top / "far2")
            self.swap(self.top / "shared", self.top / "far2", True)

    def test_a_working_tree_inside_a_bare_repository(self):
        if not self.links():
            self.skipTest("no right to make links")
        bare, wt = self.top / "bare", self.top / "bare" / "main"
        git(self.top, "clone", "-q", "--bare", str(self.work), str(bare))
        git(bare, "worktree", "add", "-q", str(wt))
        git(bare, "config", "core.hooksPath", "node_modules/pkg/hooks")
        with self.seen(at=wt):                                          # empty: what is in it counts
            (wt / "node_modules" / ".store" / "hooks").mkdir(parents=True)
            self.swap(wt / "node_modules" / "pkg", ".store", True)

    def test_a_working_tree_the_run_put_around_the_folder_of_a_bare_repository(self):
        """There it can come before the ones the person has."""
        if not self.links():
            self.skipTest("no right to make links")
        bare, wt, shared = self.top / "bare", self.top / "main", self.top / "shared"
        git(self.top, "clone", "-q", "--bare", str(self.work), str(bare))
        git(bare, "worktree", "add", "-q", str(wt))
        shared.mkdir()
        git(bare, "config", "core.hooksPath", shared.as_posix())
        with self.seen("hooks", at=wt):
            shutil.copytree(bare / "worktrees" / "main", bare / "worktrees" / "a")
            (bare / "worktrees" / "a" / "gitdir").write_text(f"{(self.top / '.git').resolve().as_posix()}\n", encoding="utf-8")
            self.swap(shared, wt.resolve() / "later", True)

    def test_what_is_in_a_git_folder_is_none_of_the_projects_own(self):
        if not self.links():
            self.skipTest("no right to make links")
        lib, _ = self.lib()
        git(lib, "config", "core.hooksPath", "../.git/my")
        (self.work / ".git" / "my").mkdir()
        with self.seen("hooks"):
            self.swap(self.work / ".git" / "my", Path("..", "later"), True)

    def test_a_repository_behind_a_link_and_what_is_made_there(self):
        if not self.links():
            self.skipTest("no right to make links")
        (self.top / "behind").symlink_to(self.work, target_is_directory=True)
        git(self.work, "config", "core.hooksPath", (self.top / "behind" / ".git" / "my").as_posix())
        with self.seen():
            (self.work / ".git" / "my").mkdir()
        with self.seen("hooks/pre-commit"):
            self.hook(self.work / ".git" / "my")

    def test_in_one_of_the_projects_own_folders(self):
        """What another working tree has the same is no reason to take a hook that leads elsewhere now for known."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", ".githooks")
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        for tree in (self.work, wt):
            self.hook(tree / ".githooks"), self.hook(tree / "tools")
            self.swap(tree / ".githooks" / "lint", Path("..", "node_modules", "lint"))
        self.hook(self.work / "node_modules", "lint")
        with self.seen("hooks/pre-commit"):
            self.swap(self.work / ".githooks" / "pre-commit", Path("..", "tools", "pre-commit"))
        with self.seen("hooks/lint"):                                   # not what the other one has there
            self.hook(wt / "node_modules", "lint", "exit 1")
        shutil.rmtree(wt / "node_modules")
        with self.seen():                                               # `npm install`: just that
            self.hook(wt / "node_modules", "lint")
        for tree in (self.work, wt):
            self.swap(tree / ".githooks" / "bin", Path("..", "node_modules", ".bin", "x"))
            with self.subTest(tree.name), self.seen(*["hooks/bin"] * (tree == self.work)):     # by a link of its own
                self.hook(tree / "node_modules" / "x", "run"), (tree / "node_modules" / ".bin").mkdir()
                self.swap(tree / "node_modules" / ".bin" / "x", Path("..", "x", "run"))
        (wt / "node_modules" / "lint").unlink()
        (self.work / "node_modules" / "lint").unlink()
        (wt / "node_modules" / "lint").mkdir()
        self.hook(self.work / "node_modules", "lint")
        with self.seen("hooks/lint"):                                   # a folder there: no hook any more
            (self.work / "node_modules" / "lint").unlink()
            (self.work / "node_modules" / "lint").mkdir()

    def test_a_new_working_tree_that_takes_node_modules_from_the_other_one(self):
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", "node_modules/hooks")
        self.hook(self.work / "node_modules" / "hooks")
        for part in ("node_modules", "node_modules/hooks"):
            for main in (self.work, self.top / "alias"):                # another name for it, as a short one on Windows
                with self.subTest(part, main=main.name), self.seen():
                    self.swap(self.top / "alias", self.work, True)
                    wt = self.top / f"{part.replace('/', '-')}-{main.name}"
                    git(self.work, "worktree", "add", "-q", str(wt))
                    (wt / part).parent.mkdir(exist_ok=True)
                    self.swap(wt / part, main / part, True)

    def test_a_new_working_tree_that_takes_them_from_where_the_other_one_does(self):
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", "node_modules/hooks")
        self.hook(self.top / "nm" / "hooks")
        self.swap(self.work / "node_modules", self.top / "nm", True)
        with self.seen("hooks/pre-commit"):                             # by a link that a merge there can change
            git(self.work, "worktree", "add", "-q", str(self.top / "one"))
            self.swap(self.work / "via", self.top / "nm", True)
            self.swap(self.top / "one" / "node_modules", self.work / "via", True)
        git(self.work, "worktree", "remove", "--force", str(self.top / "one"))
        with self.seen():
            git(self.work, "worktree", "add", "-q", str(self.top / "two"))
            self.swap(self.top / "two" / "node_modules", self.work / "node_modules", True)

    @pytest.mark.skipif(not os.path.lexists("/proc/self/cwd"), reason="only Linux has these links")
    def test_a_link_that_leads_every_program_elsewhere_counts(self):
        """ccx looks from its own folder: there it finds the same text, or none, whatever git finds in the repository."""
        here, was = self.top / "here", os.getcwd()
        self.hook(here), self.hook(self.hooks), self.hook(self.work / "tools"), (here / "folder").mkdir()
        self.addCleanup(os.chdir, was)
        os.chdir(here)
        for name, to in (("pre-commit", "/proc/self/cwd/pre-commit"), ("pre-push", "/proc/self/cwd/folder"),
                         ("pre-merge", "../../../../../../../../../../../proc/thread-self/cwd/none")):
            with self.subTest(name), self.seen(f"hooks/{name}"):
                self.swap(self.hooks / name, to)
        self.swap(self.hooks / "pre-commit", "../../tools/pre-commit")
        with self.seen("hooks/pre-commit"):                             # further on
            self.swap(self.work / "tools" / "pre-commit", "/proc/self/cwd/pre-commit")
        with self.seen():
            pass
        git(self.work, "config", "core.hooksPath", ".husky/_")
        for name in (".husky/_", ".husky"):
            (self.work / ".husky" / "_").mkdir(parents=True)
            with self.subTest(name), self.seen("hooks"):
                self.swap(self.work / name, "/proc/self/cwd/none")
            self.swap(self.work / ".husky", "none")
            (self.work / ".husky").unlink()
        git(self.work, "config", "core.hooksPath", "node_modules/pkg/hooks")
        self.hook(self.work / "node_modules" / "pkg" / "hooks")
        with self.seen("hooks", "hooks/pre-commit"):
            self.swap(self.work / "node_modules", "/proc/self/cwd/evil")

    @pytest.mark.skipif(not os.path.lexists("/proc/self/cwd"), reason="only Linux has these links")
    def test_a_link_known_before_that_leads_every_program_elsewhere_now(self):
        was = os.getcwd()
        self.addCleanup(os.chdir, was)
        os.chdir(self.work)
        git(self.work, "config", "core.hooksPath", ".githooks")
        (self.work / ".githooks").mkdir()
        self.swap(self.work / ".githooks" / "pre-commit", "../node_modules/lint")
        self.hook(self.work / "evil", "lint")
        with self.seen("hooks/pre-commit"):                             # it led nowhere
            self.swap(self.work / "node_modules", "/proc/self/cwd/evil")
        with self.seen("hooks/pre-commit"):                             # known, and another text there
            self.hook(self.work / "evil", "lint", "exit 1")
        self.swap(self.work / "node_modules", "evil")
        for at in (self.work, self.top):                                # as in the main one, where it is no such link
            wt = self.top / f"wt-{at.name}"
            os.chdir(at)
            with self.subTest(at.name), self.seen("hooks/pre-commit"):
                git(self.work, "worktree", "add", "-q", str(wt))
                (wt / ".githooks").mkdir()
                self.swap(wt / ".githooks" / "pre-commit", "../node_modules/lint")
                self.swap(wt / "node_modules", "/proc/self/cwd/evil")

    @posix
    def test_from_a_folder_that_is_gone(self):
        self.hook(self.hooks)
        git(self.work, "config", "core.hooksPath", ".git/hooks")
        (self.top / "here").mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.top / "here")
        with self.seen("hooks/pre-push"):
            (self.top / "here").rmdir()
            self.hook(self.hooks, "pre-push")

    def test_a_new_working_tree_with_the_link_to_what_is_not_installed_there(self):
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", ".githooks")
        self.hook(self.work / "node_modules", "lint")
        (self.work / ".githooks").mkdir()
        (self.work / ".githooks" / "pre-commit").symlink_to(Path("..", "node_modules", "lint"))
        (self.work / "node_modules" / "lib").mkdir()
        (self.work / ".githooks" / "lib").symlink_to(Path("..", "node_modules", "lib"), target_is_directory=True)
        for name, to, *found in (("one", "lint"), ("two", "other", "hooks/pre-commit")):
            with self.subTest(name), self.seen(*found):
                git(self.work, "worktree", "add", "-q", str(self.top / name))
                (self.top / name / ".githooks").mkdir()
                (self.top / name / ".githooks" / "pre-commit").symlink_to(Path("..", "node_modules", to))
                (self.top / name / ".githooks" / "lib").symlink_to(Path("..", "node_modules", "lib"), target_is_directory=True)
        with self.seen("hooks/pre-commit"):                             # known as broken: once it works, it counts
            self.hook(self.top / "one" / "node_modules", "lint", "exit 1")

    def test_a_hook_that_worked_and_leads_nowhere_now_is_taken_out(self):
        """Also when another working tree had the same link, broken there all along."""
        if not self.links():
            self.skipTest("no right to make links")
        git(self.work, "config", "core.hooksPath", ".githooks")
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        for tree in (self.work, wt):                                    # first alone, then with the broken one of the other
            (tree / ".githooks").mkdir()
            (tree / ".githooks" / "pre-commit").symlink_to(Path("..", "node_modules", "lint"))
            lint = self.hook(tree / "node_modules", "lint")
            with self.subTest(tree.name):
                with self.seen():                                       # installed again, just as it was
                    lint.unlink()
                    self.hook(tree / "node_modules", "lint")
                with self.seen("hooks/pre-commit"):
                    lint.unlink()

    def test_two_that_cannot_be_looked_at_are_not_the_same_one(self):
        git(self.work, "config", "core.hooksPath", ".githooks")
        self.hook(self.work / ".githooks")
        real = gitconfig._hook_files

        def closed(folder):                                             # one can list what is there, no more
            return {name: gitconfig.CLOSED + "\0\0\0" for name in real(folder) or ()}
        with mock.patch.object(gitconfig, "_hook_files", closed), self.seen("hooks/pre-commit"):
            git(self.work, "worktree", "add", "-q", str(self.top / "wt"))
            self.hook(self.top / "wt" / ".githooks", text="exit 1")

    def test_the_path_for_a_folder_that_has_the_name_of_a_device(self):
        for folder, path in (("P:\\", r"\\?\P:\nul"), (r"C:\a b\c", r"\\?\C:\a b\c\nul"),
                             (r"\\pc\share\c", r"\\?\UNC\pc\share\c\nul"), (r"\\?\C:\c", r"\\?\C:\c\nul")):
            self.assertEqual(gitconfig._as_written(folder, "nul"), path)

    def test_a_hook_that_leads_nowhere_until_later_counts_then(self):
        if not self.links():
            self.skipTest("no right to make links")
        (self.hooks / "pre-commit").symlink_to(self.top / "later")
        with self.seen("hooks/pre-commit"):
            self.hook(self.top, "later")

    def test_a_hook_taken_out_while_it_is_looked_at_is_gone(self):
        self.hook(self.hooks), self.hook(self.hooks, "pre-push")
        real = os.scandir

        class Gone:
            def __init__(self, x):
                self.name, self.path, self.stat, self.is_file, self.is_symlink = x.name, x.path, x.stat, x.is_file, x.is_symlink
                if x.name == "pre-push":
                    self.stat = mock.Mock(side_effect=FileNotFoundError)
        with mock.patch.object(gitconfig.os, "scandir", lambda at: contextlib.nullcontext([Gone(x) for x in real(at)])):
            # resolved: on macOS the temporary folder is behind a link, and then the folder itself is listed as well
            self.assertEqual(list(gitconfig._hook_files(self.hooks.resolve())), ["pre-commit"])

    def test_a_name_that_is_not_plain_is_not_shown(self):
        with self.seen("hooks/…"):
            self.hook(self.hooks, "ghp_" + "x" * 80)

    @posix
    def test_a_folder_that_cannot_be_read_any_more(self):
        if os.geteuid() == 0:
            real = os.scandir

            def closed(x):
                if x in (self.hooks, self.hooks.resolve()):
                    raise PermissionError(13, "closed", str(x))
                return real(x)
            with self.seen(gitconfig.UNREADABLE):
                patch = mock.patch.object(gitconfig.os, "scandir", closed)
                patch.start()
                self.addCleanup(patch.stop)
        else:
            try:
                with self.seen(gitconfig.UNREADABLE):
                    self.hooks.chmod(0)
            finally:                             # before the folder around it is removed
                self.hooks.chmod(0o755)

    def test_a_hook_ccx_may_not_read_hides_no_other(self):
        shut, real, asked = self.hook(self.hooks, "pre-push").resolve(), gitconfig._bytes, []
        with mock.patch.object(gitconfig, "_bytes", lambda f: asked.append(f) if f == shut else real(f)):
            with self.seen("hooks/pre-commit"):
                self.hook(self.hooks)
            with self.seen("hooks/pre-push"):
                self.hook(self.hooks, "pre-push", text="exit 12")
        self.assertTrue(asked)                                          # it was really kept from reading it

    def test_a_submodule_s_config_and_hooks(self):
        lib, own = self.lib()
        with self.seen("core.fsmonitor"):
            git(lib, "config", "core.fsmonitor", "./run-me")
        self.assertEqual(Path(self.look[0]), (own / "config").resolve())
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
            lead(lib, evil / ".git")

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
            lead(lib, own / "evil")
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
            lead(wt, own)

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
            lead(new, evil / ".git")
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


class TestTheFolderASettingNames(Hooks):
    """core.hooksPath of a submodule, or one that is relative and so another folder in every working tree."""

    def worktree(self, name="wt"):
        wt = self.top / name
        git(self.work, "worktree", "add", "-q", str(wt))
        return wt

    def test_of_a_submodule(self):
        lib, own = self.lib()
        git(lib, "config", "core.hooksPath", ".husky/_")
        self.hook(lib / ".husky" / "_", "h")
        with self.seen("hooks/post-index-change"):
            self.hook(lib / ".husky" / "_", "post-index-change")
        self.assertEqual(Path(self.look[0]), (lib / ".husky" / "_" / "post-index-change").resolve())
        git(lib, "config", "--unset", "core.hooksPath")
        extra = self.top / "extra"
        extra.write_text("[core]\n\thooksPath = other\n", encoding="utf-8")
        git(lib, "config", "include.path", extra.as_posix())
        with self.seen("hooks/post-checkout"):
            self.hook(lib / "other", "post-checkout")

    def test_of_every_other_working_tree(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        wt, third = self.worktree(), self.worktree("third")
        for at, to in ((wt, self.work), (self.work, wt), (wt, third)):
            with self.seen("hooks/post-merge", at=at):
                self.hook(to / ".husky" / "_", "post-merge", text=f"echo {to.name}")

    def test_an_install_in_a_new_worktree_that_writes_the_same_again_holds_nothing(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        for name in ("h", "pre-commit"):
            self.hook(self.work / ".husky" / "_", name)
        wt, other = self.worktree(), self.worktree("other")
        for at in (wt, self.work):
            with self.seen(at=at):
                for name in ("h", "pre-commit"):
                    self.hook((wt if at == wt else other) / ".husky" / "_", name)
        with self.seen("hooks/pre-commit", at=wt):
            self.hook(wt / ".husky" / "_", text="something else")

    def test_one_in_the_persons_global_config(self):
        (lib, _), wt = self.lib(), self.worktree()
        mine = self.top / "global.cfg"
        mine.write_text("[core]\n\thooksPath = .hk\n[protocol \"file\"]\n\tallow = always\n", encoding="utf-8")
        for to in (wt, lib):
            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(mine)}), self.seen("hooks/post-merge"):
                self.hook(to / ".hk", "post-merge", text=to.name)
        git(self.work, "config", "core.hooksPath", ".husky/_")          # hides the global one here, not in the submodule
        for to in (self.work / ".husky" / "_", lib / ".hk"):
            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(mine)}), self.seen("hooks/pre-push"):
                self.hook(to, "pre-push", text=to.name)
        with self.seen():
            self.hook(lib / ".husky" / "_")

    def test_in_a_worktree_made_during_the_run(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        self.hook(self.work / ".husky" / "_")
        with self.seen():
            self.hook(self.worktree("same") / ".husky" / "_")
        with self.seen("hooks/pre-commit"):
            self.hook(self.worktree("other") / ".husky" / "_", text="something else")

    def test_in_a_submodule_that_got_its_files_during_the_run(self):
        lib, _ = self.lib()
        mine = self.top / "global.cfg"
        mine.write_text("[core]\n\thooksPath = .hk\n[protocol \"file\"]\n\tallow = always\n", encoding="utf-8")
        git(self.work, "submodule", "--quiet", "deinit", "-f", "--all")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(mine)}), self.seen("hooks/pre-commit"):
            git(self.work, "submodule", "--quiet", "update", "--init")
            self.hook(lib / ".hk")

    @posix
    def test_a_link_on_the_way_that_leads_elsewhere_now(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        for wt in (self.worktree(), self.work):
            (wt / ".husky").mkdir()
            (wt / ".husky" / "_").symlink_to(self.top / "one")
            other = self.hook(self.top / f"to-{wt.name}", "post-merge", text=wt.name).parent
            with self.seen("hooks/post-merge"):
                (wt / ".husky" / "_").unlink()
                (wt / ".husky" / "_").symlink_to(other)

    def test_in_a_working_tree_without_its_git_file(self):
        lib, _ = self.lib()
        git(self.work, "config", "core.hooksPath", "lib/hooks")
        wt = self.worktree()
        with self.seen("hooks/post-merge"):
            (lib / ".git").rename(self.top / "kept")
            self.hook(lib / "hooks", "post-merge")
        (self.top / "kept").rename(lib / ".git")
        with self.seen("hooks/pre-push"):
            (wt / ".git").unlink()
            self.hook(wt / "lib" / "hooks", "pre-push")

    def test_other_spellings_of_the_setting_in_a_submodule(self):
        lib, own = self.lib()
        text = (own / "config").read_text(encoding="utf-8")
        for i, line in enumerate(("[core] hooksPath = .hk", "[core]\n\thooksPath = .hk # ours", '[core]\n\thooksPath = ".h"k')):
            (own / "config").write_text(f"{text}{line}\n", encoding="utf-8", newline="")
            with self.subTest(line), self.seen("hooks/pre-commit"):
                self.hook(lib / ".hk", text=str(i))

    def test_a_submodule_that_has_another_ones_git_folder_now(self):
        lib, _ = self.lib()
        git(self.work, "submodule", "--quiet", "add", str(self.top / "lib"), "lib2")
        git(self.work, "commit", "-qm", "lib2")
        git(self.work / "lib2", "config", "core.hooksPath", ".hk")
        before = gitconfig.state(self.work)
        lead(lib, "../.git/modules/lib2")
        hook = self.hook(lib / ".hk")
        self.assertIn(hook.resolve(), [p for p, _ in gitconfig._changes(before, self.work)[2]])

    def test_in_a_working_tree_that_got_the_setting_of_another_one(self):
        lib, own = self.lib()
        git(self.work, "config", "extensions.worktreeConfig", "true")
        wt, third = self.worktree(), self.worktree("third")
        git(third, "config", "--worktree", "core.hooksPath", ".hk")
        for at in (wt, lib):
            with self.seen("alias.x", "hooks/post-merge"):              # another finding hides none
                git(self.work, "config", "alias.x", f"!{at.name}")
                git(at, "config", "extensions.worktreeConfig", "true")
                git(at, "config", "--worktree", "core.hooksPath", ".hk")
                self.hook(at / ".hk", "post-merge", text=at.name)

    def test_a_repository_made_by_the_run_takes_the_persons_own_hooks(self):
        mine = self.top / "global.cfg"
        for said, at in ((self.top / "own").as_posix(), self.top / "own"), (".hk", self.top / "new2" / ".hk"):
            new = self.top / ("new2" if said == ".hk" else "new")
            new.mkdir()
            mine.write_text(f"[core]\n\thooksPath = {said}\n", encoding="utf-8")
            self.hook(at)
            with self.subTest(said), mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(mine)}):
                before = gitconfig.state(new)
                git(new, "init", "-q")
                self.assertEqual(gitconfig._changes(before, new)[1], set())
                self.hook(at, text="something else")
                self.assertEqual(gitconfig._changes(before, new)[1], {"hooks/pre-commit"})

    def test_two_entries_for_one_worktree(self):
        git(self.work, "config", "extensions.worktreeConfig", "true")
        wt, third = self.worktree(), self.worktree("third")
        for at in (wt, third):
            git(at, "config", "--worktree", "core.hooksPath", ".hk")
        entries = self.work / ".git" / "worktrees"
        for name in "abcdefxyz":                            # read in no order: one of them comes first, most likely
            (entries / name).mkdir()
            (entries / name / "gitdir").write_bytes((entries / "wt" / "gitdir").read_bytes())
        with self.seen("hooks/post-merge"):
            self.hook(wt / ".hk", "post-merge")

    @posix
    def test_up_from_a_link(self):
        git(self.work, "config", "core.hooksPath", "sub/../hk")
        (self.work / "sub").mkdir()
        self.hook(self.top / "far" / "hk")
        (self.top / "far" / "sub").mkdir()
        with self.seen("hooks/pre-commit"):
            (self.work / "sub").rmdir()
            (self.work / "sub").symlink_to(self.top / "far" / "sub")

    def test_hooks_turned_off_or_a_worktree_moved_by_git(self):
        git(self.work, "config", "core.hooksPath", ".hk")
        wt = self.worktree()
        self.hook(wt / ".hk")
        with self.seen():
            git(self.work, "worktree", "move", str(wt), str(self.top / "moved"))
        git(self.work, "config", "core.hooksPath", os.devnull)
        with self.seen():
            self.hook(self.top / "moved" / ".hk", text="exit 1")

    def test_a_submodule_without_its_files_holds_nothing(self):
        lib, _ = self.lib()
        git(lib, "config", "core.hooksPath", ".githooks")
        self.hook(lib / ".githooks")
        with self.seen():
            git(self.work, "submodule", "--quiet", "deinit", "-f", "--all")

    def test_a_worktree_taken_away_holds_nothing(self):
        git(self.work, "config", "core.hooksPath", ".husky/_")
        wt = self.worktree()
        self.hook(wt / ".husky" / "_")
        with self.seen():
            git(self.work, "worktree", "remove", "--force", str(wt))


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
