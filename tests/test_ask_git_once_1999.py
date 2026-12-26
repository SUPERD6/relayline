"""#1999: what one look at a repository needs to know is asked in one git process, and the answers are the same."""
import ast
import copy
import os
import subprocess
from pathlib import Path

import pytest

from ccx import autonomy, git_pending, namecheck, project, readwatch, snapshots
from ccx.gitpaths import places

ID = ["-c", "user.name=t", "-c", "user.email=t@example.com"]


def git(cwd, *args, ok=True):
    r = subprocess.run(["git", *ID, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    assert not ok or r.returncode == 0, r.stderr
    return r.stdout


def make(top: Path) -> Path:
    top.mkdir(parents=True)
    git(top, "init", "-q", "-b", "main")
    (top / "sub").mkdir()
    (top / "sub" / "a.txt").write_text("one\n", encoding="utf-8")
    git(top, "add", ".")
    git(top, "commit", "-qm", "one")
    return top


@pytest.fixture
def repo(tmp_path):
    return make(tmp_path / "work")


def merging(where: Path) -> None:
    """Leave a merge under way in `where`, with sub/a.txt in conflict."""
    git(where, "switch", "-qc", "other")
    (where / "sub" / "a.txt").write_text("theirs\n", encoding="utf-8")
    git(where, "commit", "-qam", "theirs")
    git(where, "switch", "-qc", "ours", "HEAD^")
    (where / "sub" / "a.txt").write_text("ours\n", encoding="utf-8")
    git(where, "commit", "-qam", "ours")
    git(where, "merge", "other", ok=False)


@pytest.fixture
def started(monkeypatch):
    """The arguments of every process started from here on."""
    seen, popen = [], subprocess.Popen.__init__

    def init(self, args, *a, **k):
        seen.append([str(x) for x in args])
        return popen(self, args, *a, **k)
    monkeypatch.setattr(subprocess.Popen, "__init__", init)
    return seen


def test_one_look_asks_git_where_things_are_once(repo, tmp_path, started):
    for look in (lambda: git_pending.inspect(repo / "sub"), lambda: readwatch.look(repo / "sub", tmp_path / "scratch"),
                 lambda: autonomy.plain_l0(project_paths(tmp_path), {}, repo)):
        started.clear()
        look()
        assert len([x for x in started if "rev-parse" in x and "--verify" not in x]) == 1, started


def project_paths(tmp_path):
    from ccx.config import Paths
    return Paths(tmp_path / "hub")


@pytest.mark.parametrize("folder", [".", "sub"])
@pytest.mark.parametrize("linked", [False, True])
def test_an_operation_under_way_is_seen_from_any_folder(repo, tmp_path, folder, linked):
    where = repo
    if linked:                                             # its MERGE_HEAD is not in the shared git folder
        where = tmp_path / "tree"
        git(repo, "worktree", "add", "-q", "-b", "side", str(where))
    before = git_pending.inspect(where / folder)
    assert (before["status"], before["operations"], before["unmerged"]) == ("known", [], [])
    merging(where)
    after = git_pending.inspect(where / folder, before)
    assert (after["operations"], after["unmerged"]) == (["merge"], ["sub/a.txt"])
    if linked:
        assert git_pending.inspect(repo)["operations"] == []


@pytest.mark.parametrize("made, said", [("rebase-merge", ["rebase"]), ("rebase-apply", ["rebase"]),
                                        ("CHERRY_PICK_HEAD", ["cherry-pick"])])
def test_the_other_operations(repo, made, said):
    (repo / ".git" / made).mkdir()
    assert git_pending.inspect(repo)["operations"] == said
    (repo / ".git" / "MERGE_HEAD").write_text("", encoding="utf-8")
    assert git_pending.inspect(repo)["operations"] == ["merge", *said]


def test_a_merge_that_begins_during_a_look_is_seen(repo, monkeypatch):
    """Where it would be is asked first; whether it is there, last."""
    types = git_pending._types

    def slow(*args):
        (repo / ".git" / "MERGE_HEAD").write_text("", encoding="utf-8")
        return types(*args)
    monkeypatch.setattr(git_pending, "_types", slow)
    assert git_pending.inspect(repo)["operations"] == ["merge"]


@pytest.mark.skipif(os.name == "nt", reason="a link needs a right of its own on Windows")
def test_a_git_folder_that_is_a_link_is_looked_at_by_its_name(repo, tmp_path):
    """readwatch looks at the same paths again after a hold: where the link leads by then counts."""
    os.rename(repo / ".git", tmp_path / "real")
    (repo / ".git").symlink_to(tmp_path / "real")
    f, _ = readwatch.look(repo, tmp_path / "scratch")["files"][b".git/config"]
    assert f == repo.resolve() / ".git" / "config"


def test_what_changes_between_two_looks_is_seen(repo, tmp_path):
    """Where things are is asked anew at each look: nothing is kept from the one before the run."""
    first = readwatch.look(repo, tmp_path / "scratch")
    (repo / ".git" / "hooks").mkdir(exist_ok=True)
    (repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    (repo / ".git" / "config").write_text((repo / ".git" / "config").read_text() + "[x]\n\ty = 1\n")
    (repo / "sub" / "a.txt").write_text("two\n", encoding="utf-8")
    then = readwatch.look(repo, tmp_path / "scratch")
    changed = {k for k in first["files"].keys() | then["files"].keys()
               if first["files"].get(k, (0, 0))[1] != then["files"].get(k, (0, 0))[1]}
    assert changed == {b".git/hooks/pre-commit", b".git/config", b"sub/a.txt"}
    os.rename(repo / ".git", tmp_path / "moved")           # the git folder itself is another one now
    (repo / ".git").write_text(f"gitdir: {(tmp_path / 'moved').as_posix()}\n", encoding="utf-8")
    assert readwatch.look(repo, tmp_path / "scratch")["files"][b".git/config"][0].samefile(tmp_path / "moved" / "config")


@pytest.mark.parametrize("folder, asked", [(".", 1), ("sub", 3)])
@pytest.mark.parametrize("index", [None, "elsewhere"])
def test_the_copies_go_where_git_keeps_its_objects(repo, started, monkeypatch, folder, asked, index):
    if index:                                              # git reads a relative one from the top, not from `sub`
        monkeypatch.setenv("GIT_INDEX_FILE", index)
    store = snapshots.open_store(repo / folder)
    g = snapshots.Git(store, 60)
    objects, own = snapshots._own(g, "objects"), snapshots._own(g, "index")
    assert len(started) == asked
    top = repo.resolve()
    assert (objects.resolve(), own.resolve()) == (top / ".git" / "objects", top / (index or ".git/index"))


def test_outside_a_repository(tmp_path):
    assert snapshots.open_store(tmp_path) is None
    assert git_pending.inspect(tmp_path)["status"] == "Unknown"
    assert readwatch.look(tmp_path, tmp_path / "scratch") is None


def old_git(cwd, asked):
    """git before 2.31: prints --path-format back, and paths relative to the folder it runs in."""
    def ask(*args):
        asked.append(args)
        echo = [a for a in args if a.startswith("--path-format")]
        return "".join(x + "\n" for x in echo) + git(cwd, *[a for a in args if a not in echo])
    return ask


def test_an_older_git_is_asked_one_by_one(repo):
    want = ("--show-toplevel",), ("--git-common-dir",), ("--git-path", "MERGE_HEAD")
    asked = []
    got = places(old_git(repo / "sub", asked), repo / "sub", *want)
    assert len(asked) == 4
    assert [os.path.realpath(x) for x in got] == [os.path.realpath(x) for x in (
        repo, repo / ".git", repo / ".git" / "MERGE_HEAD")]


@pytest.mark.skipif(os.name == "nt", reason="Windows allows no line break in a name")
def test_a_folder_with_a_line_break_in_its_name(tmp_path):
    odd = make(tmp_path / "two\nlines")
    merging(odd)
    assert git_pending.inspect(odd / "sub")["operations"] == ["merge"]
    assert readwatch.look(odd, tmp_path / "scratch")["files"][b"sub/a.txt"][0] == odd.resolve() / "sub" / "a.txt"


def test_no_answer_is_no_answer():
    assert places(lambda *a: None, Path("."), ("--show-toplevel",)) is None
    replies = iter(["one line\n", None])
    assert places(lambda *a: next(replies), Path("."), ("--show-toplevel",)) is None


@pytest.mark.parametrize("linked", [False, True])
def test_a_plain_run_knows_the_same_folders(repo, tmp_path, linked, monkeypatch):
    where = repo
    if linked:
        where = tmp_path / "tree"
        git(repo, "worktree", "add", "-q", "-b", "side", str(where))
    seen = []
    monkeypatch.setattr(autonomy, "_l0_around", lambda p, cfg, tops, *a, **k: seen.append(tops))
    autonomy.plain_l0(project_paths(tmp_path), {}, where / "sub")
    assert seen == [[(where / "sub").resolve(), *autonomy.git_tops(where / "sub")]]
    assert len(seen[0]) == 3


@pytest.mark.parametrize("error", [None, OSError("busy")])
def test_a_git_that_did_not_answer_is_asked_again(repo, tmp_path, monkeypatch, error):
    """An L0 of the project must not be missed because git was slow, or failed, once."""
    monkeypatch.setattr(autonomy, "git_dirs", lambda start: project.GitDirs(start, None, None, error))
    seen = []
    monkeypatch.setattr(autonomy, "_l0_around", lambda p, cfg, tops, *a, **k: seen.append(tops))
    autonomy.plain_l0(project_paths(tmp_path), {}, repo / "sub")
    assert repo.resolve() in [x.resolve() for x in seen[0]]


@pytest.mark.parametrize("source", ["import os\n", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import os\n"])
def test_a_tree_is_copied_only_where_there_is_something_to_take_out(source, monkeypatch):
    """#2022"""
    copied, real = [], copy.deepcopy
    monkeypatch.setattr(namecheck.copy, "deepcopy", lambda x: copied.append(x) or real(x))
    guarded = "TYPE_CHECKING" in source
    assert namecheck.type_checking_only(ast.parse(source)) == ({"os"} if guarded else set())
    assert len(copied) == guarded
