"""#1228: a read-only run after which files are different says so, and claims no more than that. Fake CLIs only."""
import json
import os
import sys
import time

import pytest

from ccx import readwatch
from ccx.config import Paths
from test_ccx import Env
from test_untracked_edit_1558 import git, make_repo, write


class TestReadRun(Env):
    def setUp(self):
        super().setUp()
        make_repo(self.work)

    def look(self, *extra, wrote="", mode="read", **env):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", mode, "--review", "off",
                     "--no-fallback", *extra, "look at a.py",
                     env={"FAKE_WRITE_CODEX": f"{self.work}{os.sep}{wrote}" if wrote else "", **env})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        return out, json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))

    def test_a_file_written_by_a_read_only_run_is_named(self):
        for wrote, name in (("a.py=x = 2\n", "a.py"), ("new.py=x = 2\n", "new.py"), ("new.py=x = 3\n", "new.py")):
            with self.subTest(wrote):
                out, rec = self.look(wrote=wrote)
                self.assertEqual(rec["changed_meanwhile"], {"files": [name], "count": 1})
                self.assertEqual(out["changed_meanwhile"], rec["changed_meanwhile"])
                self.assertIn(f"1 file was written or removed ({name}) while this read-only run worked: by it, or by "
                              "someone else here",
                              out["recap"])
                self.assertIs(out["ok"], True)                       # a notice: nothing is put back or failed
        self.assertEqual((self.work / "new.py").read_text(encoding="utf-8").strip(), "x = 3")

    def test_nothing_is_said_when_nothing_changed(self):
        (self.work / "a.py").write_text("x = 7\n", encoding="utf-8")          # uncommitted work of the person's own
        (self.work / "mine.txt").write_text("notes\n", encoding="utf-8")
        out, rec = self.look()
        self.assertNotIn("changed_meanwhile", rec)
        self.assertNotIn("while this read-only run", out["recap"])

    def test_what_the_check_of_ccx_writes_is_not_put_on_the_run(self):
        out, rec = self.look("--check", 'python -c "open(\'made.txt\', \'w\').close()"')
        self.assertTrue((self.work / "made.txt").exists())
        self.assertNotIn("changed_meanwhile", rec)

    def test_a_write_run_says_it_as_before(self):
        out, rec = self.look(wrote="a.py=x = 2\n", mode="write")
        self.assertIn("1 file changed", rec["diffstat"])
        self.assertNotIn("changed_meanwhile", rec)


class TestNoRepository(Env):
    def test_a_folder_without_git_claims_nothing(self):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read", "--review", "off",
                     "--no-fallback", "look", env={"FAKE_WRITE_CODEX": f"{self.work}{os.sep}new.py=x\n"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("changed_meanwhile", json.loads(r.stdout))


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "w").mkdir()
    make_repo(tmp_path / "w")
    return tmp_path / "w"


@pytest.fixture
def watch(repo, tmp_path):
    (tmp_path / "run").mkdir()
    return readwatch.Watch(repo, tmp_path / "run")


def test_every_way(repo, watch):
    write(repo / "half.py", "x = 1\n")
    write(repo / "gone.txt", "1\n")
    watch.start()
    assert watch.stop() is None
    watch.start()
    write(repo / "half.py", "x = 22\n")
    (repo / "gone.txt").unlink()
    (repo / "a.py").unlink()
    write(repo / "旧 文件.py", "x = 3\n")
    write(repo / ".ccx" / "x.json", "{}")
    assert watch.stop() == {"files": ["a.py", "gone.txt", "half.py", "旧 文件.py"], "count": 4}
    watch.start()                                              # a second attempt adds to the first
    write(repo / "late.py", "x = 4\n")
    assert watch.stop()["count"] == 5


def test_putting_files_in_or_out_of_the_index_writes_none(repo, watch):
    """A lead who commits its own new files meanwhile: only HEAD moved."""
    write(repo / "new.py", "x = 1\n")
    watch.start()
    git(repo, "add", "new.py")
    git(repo, "rm", "-q", "--cached", "a.py")
    assert watch.stop() is None
    watch.start()
    git(repo, "commit", "-qm", "by the lead")
    found = watch.stop()
    assert found == {"files": [], "count": 0, "head": True}
    assert readwatch.said(found).startswith("HEAD moved to another commit while this read-only run worked")


def test_git_settings_count_but_not_what_git_notes_about_branches(repo, watch):
    watch.start()
    git(repo, "branch", "-q", "other")
    git(repo, "config", "branch.other.remote", "origin")
    git(repo, "branch", "-q", "-D", "other")
    assert watch.stop() is None
    watch.start()
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "core.editor", "x")
    write(repo / ".git" / "info" / "attributes", "* text\n")
    assert watch.stop()["files"] == [".git/config", ".git/config.worktree", ".git/info/attributes"]
    for more in ('[branch "x"] [core]\n\tpager = other\n', '[branchless "core"]\n\tmainBranch = m\n'):
        watch.start()
        with open(repo / ".git" / "config", "a", encoding="utf-8", newline="") as f:
            f.write(more)
        assert ".git/config" in watch.stop()["files"]


def test_a_name_that_only_comes_into_the_list_or_leaves_it(repo, watch, monkeypatch):
    """An ignore rule changed: the files themselves were not touched."""
    write(repo / "big" / "one.log", "1\n")
    old = time.time() - 60
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    os.utime(repo / "big" / "one.log", (old, old))
    watch.start()
    write(exclude, "*.log\n")
    assert watch.stop()["files"] == [".git/info/exclude"]
    monkeypatch.setattr(readwatch, "CLOCK", 0)      # its other time says when this test made it, and cannot be set back
    w = readwatch.Watch(repo, watch.scratch)
    w.start()
    write(exclude, "")
    assert w.stop()["files"] == [".git/info/exclude"]


@pytest.mark.skipif(sys.platform != "linux", reason="names no other system takes")
def test_odd_names(repo, watch):
    for raw in (b"caf\xe9.txt", b'"q"'):
        path = os.fsencode(repo) + b"/" + raw
        for do in (lambda: open(path, "w").close(), lambda: open(path, "a").write("more"), lambda: os.unlink(path)):
            w = readwatch.Watch(repo, watch.scratch)
            w.start()
            do()
            assert w.stop()["count"] == 1, raw


def test_many_files_and_another_commit(repo, watch):
    watch.start()
    for n in range(12):
        write(repo / f"f{n:02}.py", "1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "by it")
    found = watch.stop()
    assert (len(found["files"]), found["count"], found["head"]) == (8, 12, True)
    assert readwatch.said(found).startswith(
        "12 files were written or removed (f00.py, f01.py, f02.py, +9 more) and HEAD moved to another commit")


def test_too_slow_or_no_answer_claims_nothing(repo, watch, monkeypatch):
    watch.start()
    write(repo / "a.py", "x = 22\n")
    monkeypatch.setattr(readwatch, "TIMEOUT", -1.0)
    assert watch.stop() is None
    monkeypatch.undo()
    assert watch.stop() is None                                # nothing to compare with any more


@pytest.mark.skipif(os.name == "nt", reason="a hook that is a shell script; test_read_run_git_766 has Windows")
def test_a_hook_written_meanwhile_is_not_started(repo, watch, tmp_path):
    ran = tmp_path / "ran"
    watch.start()
    for name in ("post-index-change", "fsmonitor"):
        f = repo / ".git" / "hooks" / name
        f.parent.mkdir(exist_ok=True)
        f.write_text(f"#!/bin/sh\ntouch '{ran}'\n", encoding="utf-8")
        f.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(repo / ".git" / "hooks" / "fsmonitor"))
    git(repo, "config", "filter.x.clean", f"touch '{ran}'; cat")
    write(repo / ".gitattributes", "* filter=x\n")
    write(repo / "a.py", "x = 22\n")
    if ran.exists():
        ran.unlink()                                           # `git config` itself may ask the monitor
    assert watch.stop() == {"files": [".git/config", ".git/hooks/fsmonitor", ".git/hooks/post-index-change",
                                      ".gitattributes", "a.py"], "count": 5}
    assert not ran.exists()
