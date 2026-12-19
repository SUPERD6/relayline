"""#1425: a repository of its own that lies inside another project's folder does not use that project's queue, memory
or handoff. Subfolders, folders without a repository and linked worktrees find their project as before, and an outer
project at L0 still holds for a run started in the inner repository."""
import json
import subprocess
from pathlib import Path

import pytest

from ccx import project
from test_autonomy_plain_run import RUN, calls, queue_one
from test_projects import run_ccx, run_env


def git(d: Path, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=d, check=True,
                   capture_output=True)


def repo(d: Path) -> Path:
    d.mkdir(parents=True)
    git(d, "init", "-q")
    git(d, "commit", "-q", "--allow-empty", "-m", "start")
    return d


@pytest.fixture
def outer(tmp_path):
    d = repo(tmp_path / "outer")
    project.init(d)
    return d


def queue_files(d: Path):
    q = d / ".ccx" / "queue"
    return sorted(x.name for x in q.rglob("*") if x.is_file()) if q.is_dir() else []


def test_an_inner_repository_is_not_the_outer_project(outer):
    inner = repo(outer / "vendor" / "inner")
    (inner / "src").mkdir()
    assert project.find_root(inner) is None
    assert project.find_root(inner / "src") is None
    project.init(inner)
    assert project.find_root(inner / "src") == inner.resolve()


def test_the_queue_of_the_outer_project_is_neither_written_nor_read(tmp_path, outer):
    env, inner = run_env(tmp_path), repo(outer / "inner")
    queue_one(env, outer)
    before = {f: f.read_bytes() for f in (outer / ".ccx").rglob("*") if f.is_file()}
    code, out = run_ccx(env, "q", "--cwd", str(inner), "ls", "--long")
    assert code == 0 and "rename foo" not in json.dumps(out), out
    queue_one(env, inner)
    assert {f: f.read_bytes() for f in (outer / ".ccx").rglob("*") if f.is_file()} == before
    assert queue_files(inner)


def test_a_subfolder_and_a_folder_without_a_repository_find_their_project(tmp_path, outer):
    (outer / "a" / "b").mkdir(parents=True)
    assert project.find_root(outer / "a" / "b") == outer.resolve()
    plain = tmp_path / "plain"
    (plain / "x").mkdir(parents=True)
    project.init(plain)
    assert project.find_root(plain / "x") == plain.resolve()


def test_a_linked_worktree_finds_its_main_checkout_also_inside_another_project(tmp_path, outer):
    git(outer, "worktree", "add", "-q", str(tmp_path / "wt"))
    assert project.find_root(tmp_path / "wt") == outer.resolve()
    inner = repo(outer / "inner")
    project.init(inner)
    git(inner, "worktree", "add", "-q", str(outer / "inner-wt"))        # its folder lies in the outer project
    assert project.find_root(outer / "inner-wt") == inner.resolve()


def test_an_outer_project_at_l0_still_holds_for_a_run_in_the_inner_repository(tmp_path, outer):
    env, inner = run_env(tmp_path), repo(outer / "inner")
    (outer / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(inner), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)
