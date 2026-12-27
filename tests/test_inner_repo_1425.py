"""#1425: a repository of its own that lies inside another project's folder does not use that project's queue, memory
or handoff. Subfolders, folders without a repository and linked worktrees find their project as before, and an outer
project at L0 still holds for a run started in the inner repository."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import learn, project
from test_autonomy_plain_run import RUN, calls, queue_one
from test_projects import run_ccx, run_env

ROOT = Path(__file__).resolve().parents[1]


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


def test_a_git_dir_that_lies_elsewhere_and_a_bare_repository(tmp_path, outer):
    inner = outer / "inner"
    git(outer, "init", "-q", f"--separate-git-dir={outer / 'meta'}", str(inner))
    assert project.find_root(inner) is None
    assert learn.cp_root(inner).resolve() == inner.resolve()            # the message board's folder without a project
    git(outer, "init", "-q", "--bare", str(outer / "bare"))
    assert project.find_root(outer / "bare") is None


def test_git_before_2_31_prints_the_unknown_path_format_back(tmp_path, outer, monkeypatch):
    git(outer, "worktree", "add", "-q", str(tmp_path / "wt"))
    (outer / "src").mkdir()
    real = subprocess.run

    def old_git(cmd, *a, **k):
        fmt = "--path-format=absolute"
        r = real([x for x in cmd if x != fmt], *a, **k)
        if fmt in cmd:
            r.stdout = f"{fmt}\n{r.stdout}"
        return r
    monkeypatch.setattr(subprocess, "run", old_git)
    for d in (outer, outer / "src", tmp_path / "wt"):
        assert project.find_root(d) == outer.resolve(), d
        assert learn.cp_root(d).resolve() == outer.resolve(), d


def ask_first(tmp_path, env, where: Path, *cmd):
    code, out = run_ccx(env, *cmd, "--cwd", str(where), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)


def test_an_outer_project_at_l0_still_holds_for_a_run_in_the_inner_repository(tmp_path, outer):
    env, inner = run_env(tmp_path), repo(outer / "inner")
    (outer / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    ask_first(tmp_path, env, inner, *RUN, "--mode", "read")
    project.handoff(inner, "claude", "codex", "go on")                  # this gives the inner one its own .ccx/
    assert project.find_root(inner) == inner.resolve()
    ask_first(tmp_path, env, inner, *RUN, "--mode", "read")


def test_l0_at_the_top_of_the_outer_repository_holds_through_a_project_in_between(tmp_path):
    env, top = run_env(tmp_path), repo(tmp_path / "top")
    (top / ".ccx").mkdir()
    (top / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    project.init(top / "sub")
    inner = repo(top / "sub" / "inner")
    queue_one(env, inner)
    code, out = run_ccx(env, "q", "--cwd", str(inner), "run")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    ask_first(tmp_path, env, inner, *RUN, "--mode", "read")


def test_l0_of_the_project_that_keeps_the_git_folder_holds(tmp_path, outer):
    env, work = run_env(tmp_path), tmp_path / "work"
    git(outer, "init", "-q", f"--separate-git-dir={outer / 'meta'}", str(work))
    git(work, "commit", "-q", "--allow-empty", "-m", "start")
    (outer / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    assert project.find_root(work) is None
    ask_first(tmp_path, env, work, *RUN, "--mode", "read")


def test_worktrees_of_a_bare_repository_share_the_folder_beside_it(tmp_path):
    source, home = repo(tmp_path / "source"), tmp_path / "home"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(home / "all.git"))
    for name in ("one", "two"):
        git(home / "all.git", "worktree", "add", "-q", "-b", name, str(home / name))
        assert learn.cp_root(home / name) == home
    assert learn.cp_root(home / "all.git") == home


def q_asks_first(env, where: Path):
    code, out = run_ccx(env, "q", "--cwd", str(where), "run")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out


def l0(d: Path):
    (d / ".ccx").mkdir(parents=True, exist_ok=True)
    (d / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")


def test_under_a_default_of_l0_an_outer_folder_the_catalog_does_not_list_goes_by_the_inner_level(tmp_path, outer, monkeypatch):
    from ccx import autonomy, projects
    from ccx.autonomy import plain_l0
    from ccx.config import load_config, paths
    for k, v in run_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    p, inner = paths(), repo(outer / "inner")
    projects.save(p, {"projects": [{"name": "inner", "path": str(inner), "aliases": [], "kind": "folder"}]})
    autonomy.set_level(p, "L0")
    assert plain_l0(p, load_config(p), inner)["level"] == "L0"
    autonomy.set_level(p, "L2", "inner")
    assert plain_l0(p, load_config(p), inner) is None


def test_l0_in_the_main_checkout_of_an_outer_worktree_holds(tmp_path, outer):
    env = run_env(tmp_path)
    git(outer, "worktree", "add", "-q", str(tmp_path / "wt"))
    l0(outer)
    inner = repo(tmp_path / "wt" / "inner")
    queue_one(env, inner)
    q_asks_first(env, inner)
    ask_first(tmp_path, env, inner, *RUN, "--mode", "read")


def test_l0_of_a_home_folder_that_is_a_project_holds(tmp_path, outer):
    env = {**run_env(tmp_path), "HOME": str(outer), "USERPROFILE": str(outer)}
    l0(outer)
    ask_first(tmp_path, env, repo(outer / "inner"), *RUN, "--mode", "read")


def test_l0_of_an_outer_folder_that_only_the_catalog_knows_holds(tmp_path, monkeypatch):
    from ccx import autonomy, projects
    from ccx.autonomy import plain_l0
    from ccx.config import load_config, paths
    for k, v in run_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    d = tmp_path / "noted"
    inner = repo(d / "inner")
    (d / "AGENTS.md").write_text("notes\n", encoding="utf-8")
    p = paths()
    projects.save(p, {"projects": [{"name": "noted", "path": str(d), "aliases": [], "kind": "folder"}]})
    assert plain_l0(p, load_config(p), inner) is None
    autonomy.set_level(p, "L0", "noted")
    assert plain_l0(p, load_config(p), inner)["project"] == "noted"


def test_under_a_default_of_l0_a_level_given_to_the_inner_project_holds_once_it_is_a_project_of_its_own(tmp_path, outer, monkeypatch):
    from ccx import autonomy, projects
    from ccx.autonomy import plain_l0
    from ccx.config import load_config, paths
    for k, v in run_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    p, inner = paths(), repo(outer / "inner")
    projects.save(p, {"projects": [{"name": d.name, "path": str(d), "aliases": [], "kind": "folder"}
                                   for d in (outer, inner)]})
    autonomy.set_level(p, "L0")
    assert plain_l0(p, load_config(p), inner)["level"] == "L0"
    autonomy.set_level(p, "L2", "inner")
    # it went by the outer project's level before; that a run needs no yes any more must not come with an update of ccx
    assert plain_l0(p, load_config(p), inner)["project"] == "outer"
    autonomy.set_level(p, "L1", "outer")
    assert plain_l0(p, load_config(p), inner) is None
    autonomy.set_level(p, "L0", "outer")
    assert plain_l0(p, load_config(p), inner)["project"] == "outer"
    autonomy.store(p).unlink()
    autonomy.set_level(p, "L2", "inner")
    project.init(inner)
    assert plain_l0(p, load_config(p), inner) is None
    (outer / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    assert "autonomy.toml" in plain_l0(p, load_config(p), inner)["source"]
    (outer / ".ccx" / "autonomy.toml").unlink()
    (outer / "sub").mkdir()
    projects.save(p, {"projects": [{"name": "outer", "path": str(outer / "sub" / ".."), "aliases": []},
                                   {"name": "inner", "path": str(inner), "aliases": []}]})
    autonomy.set_level(p, "L0", "outer")
    assert plain_l0(p, load_config(p), inner)["project"] == "outer"


def said(env, cwd, *args):
    r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), *args], cwd=cwd, env=env, capture_output=True, text=True,
                       encoding="utf-8", stdin=subprocess.DEVNULL)
    assert r.returncode == 0, (args, r.stdout, r.stderr)
    return [x for x in r.stderr.splitlines() if "this repository has nothing in its own" in x], r.stdout


@pytest.mark.parametrize("what, fill, use", [
    ("queue", ("q", "add", "rename foo", "--to", "codex"), ("q", "ls")),
    ("message board", ("say", "hello", "--from", "claude", "--to", "all"), ("board", "--as", "claude")),
    ("memory", ("mem", "add", "--project", "we use tabs"), ("project", "status")),
    ("handoffs", ("handoff", "--to", "codex", "--by", "claude", "half done"), ("handoff", "--receipt-status"))])
def test_where_the_old_ones_are_is_said_until_there_are_own_ones(tmp_path, outer, what, fill, use):
    env, inner = {**run_env(tmp_path), "CCX_LEAD": "claude"}, repo(outer / "inner")      # whoever runs the tests
    project.init(inner)
    (inner / "src").mkdir()
    assert said(env, inner, *use)[0] == []    # nothing old
    assert said(env, outer, *fill)[0] == []
    for cwd in (inner, inner / "src"):
        lines, out = said(env, cwd, *use)
        assert len(lines) == 1 and f"its own {what} yet" in lines[0], lines
        assert str(outer.resolve() / ".ccx") in lines[0] and "nothing in its own" not in out
    assert said(env, outer, *use)[0] == []                                   # the outer one itself
    assert len(said(env, inner, *fill)[0]) == 1
    assert said(env, inner, *use)[0] == []                                   # it has its own now


def test_a_folder_that_never_used_the_outer_one_is_told_nothing(tmp_path, outer):
    env = run_env(tmp_path)
    assert said(env, outer, "q", "add", "rename foo", "--to", "codex")[0] == []
    (outer / "plain").mkdir()
    between = repo(outer / "between")
    deep = repo(between / "deep")
    main = repo(tmp_path / "main")
    git(main, "worktree", "add", "-q", str(outer / "wt"))
    for d in (outer / "plain", deep, outer / "wt", main):
        assert project.left_outside(d, "queue") is None, d
    assert project.left_outside(between, "queue") == outer.resolve()


@pytest.mark.parametrize("compacted", ["inner", "outer"])
def test_compacted_memory_still_counts(tmp_path, outer, compacted):
    env, inner = run_env(tmp_path), repo(outer / "inner")
    project.init(inner)
    for d in (outer, inner) if compacted == "inner" else (outer,):
        said(env, d, "mem", "add", "--project", "we use tabs")
    d = inner if compacted == "inner" else outer
    said(env, d, "project", "compact")
    assert not (d / ".ccx" / "journal.jsonl").read_text(encoding="utf-8")
    assert (project.left_outside(inner, "memory") is None) == (compacted == "inner")


def test_a_run_of_an_empty_queue_is_no_queue(tmp_path, outer):
    env, inner = run_env(tmp_path), repo(outer / "inner")
    project.init(inner)
    said(env, outer, "q", "run")
    assert (outer / ".ccx" / "queue" / "last-run.json").is_file()
    assert said(env, inner, "q", "ls")[0] == []                              # the outer one is empty too
    said(env, outer, "q", "add", "rename foo", "--to", "codex")
    said(env, inner, "q", "run")
    assert len(said(env, inner, "q", "ls")[0]) == 1


def test_fresh_says_it_too_and_a_note_that_fails_stops_nothing(tmp_path, outer, monkeypatch):
    from argparse import Namespace
    from ccx import cli
    inner = repo(outer / "inner")
    (outer / ".ccx" / "handoffs").mkdir(parents=True, exist_ok=True)
    (outer / ".ccx" / "handoffs" / "a.md").write_text("half done", encoding="utf-8")
    out = []
    monkeypatch.setattr("builtins.print", lambda *x, **k: out.append(x[0]))
    cli._say_left_outside(Namespace(cmd="fresh", cwd=str(inner)))
    assert len(out) == 1 and str(outer.resolve() / ".ccx") in out[0]

    def broken(*x, **k):
        raise UnicodeEncodeError("utf-8", "\udcff", 0, 1, "surrogates not allowed")
    monkeypatch.setattr("builtins.print", broken)
    cli._say_left_outside(Namespace(cmd="fresh", cwd=str(inner)))


def test_a_button_that_fails_shows_the_error_not_the_note(tmp_path, monkeypatch):
    from ccx import config, ui
    p = config.Paths(tmp_path / "hub")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 3, '{"ok": false, "error": "no room"}', "ccx: note: nothing in its own handoffs yet\nreal trouble\n"))
    out = ui.execute(p, ["ccx", "verify", "r1", "--ok", "1"], background=False)
    assert out["err"] == "real trouble\n" and "no room" in out["out"] and out["ok"] is False


def every_layout(tmp_path: Path, outer: Path) -> list[Path]:
    """One folder of each kind of checkout git knows, and folders without one."""
    source, home, plain = repo(tmp_path / "source"), tmp_path / "home", tmp_path / "plain"
    (outer / "src").mkdir()
    plain.mkdir()
    inner = repo(outer / "inner")
    git(outer, "worktree", "add", "-q", str(tmp_path / "wt"))
    git(inner, "worktree", "add", "-q", str(outer / "inner-wt"))
    git(tmp_path, "init", "-q", f"--separate-git-dir={tmp_path / 'meta'}", str(tmp_path / "apart"))
    git(tmp_path, "clone", "-q", "--bare", str(source), str(home / "all.git"))
    git(home / "all.git", "worktree", "add", "-q", "-b", "one", str(home / "one"))
    git(source, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "sub")
    git(source / "sub", "worktree", "add", "-q", str(tmp_path / "sub-wt"))
    return [outer, outer / "src", outer / ".git", inner, inner / ".git", outer / "inner-wt", tmp_path / "wt", plain,
            tmp_path / "apart", home / "all.git", home / "one", source / "sub", tmp_path / "sub-wt"]


@pytest.mark.parametrize("older_git", [False, True])
def test_the_folder_found_with_one_git_process_is_the_one_found_with_two(tmp_path, outer, monkeypatch, older_git):
    dirs = every_layout(tmp_path, outer)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    real, asked = subprocess.run, []

    def spy(cmd, *a, **k):
        asked.append(cmd)
        if not older_git:
            return real(cmd, *a, **k)
        fmt = "--path-format=absolute"                       # git before 2.31 does not know it and prints it back
        r = real([x for x in cmd if x != fmt], *a, **k)
        if fmt in cmd:
            r.stdout = f"{fmt}\n{r.stdout}"
        return r
    monkeypatch.setattr(subprocess, "run", spy)
    for d in dirs:
        want = project.find_root(d) or learn.cp_root(d)
        asked.clear()
        assert learn.root_of(d) == want, d
        if not older_git:
            assert len(asked) == 1, (d, asked)


def test_a_git_that_could_not_be_run_is_asked_again(outer):
    src = repo(outer / "inner") / "src"
    src.mkdir()
    said = project.GitDirs(src.resolve(), None, None, FileNotFoundError("git"))
    assert learn.cp_root(src, said=said).resolve() == src.parent.resolve()
