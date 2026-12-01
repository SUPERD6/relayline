"""#766: ccx's own git calls in the task folder (before and after every run: snapshots, diffs, `git status`) ran what
the folder's own git config and hooks name (`core.fsmonitor`, the `post-index-change` hook), in every mode, because ccx
used the caller's environment. `ccx/gitenv.py` `env_for` now gives each such call the entries the read-mode sub-agent
got in #682 / #747 (read-only commands: all of them; others: only `core.fsmonitor=false`).

Real git, a throwaway repo whose config and hook point at scripts that only write marker files (the same trap as
tests/test_readguard_682.py). Each test says what its control is: the unguarded command that does write the marker.
A developer's own global git config is kept out (GIT_CONFIG_GLOBAL / GIT_CONFIG_NOSYSTEM)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ccx.runners  # noqa: F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx import gitenv, gitstate, review, workspace
from ccx.config import SETTINGS, load_config, paths

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
PY = sys.executable.replace("\\", "/")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=120)


@pytest.fixture
def trap(tmp_path, monkeypatch):
    """(repo, marker_names): the repo's fsmonitor program and post-index-change / post-checkout hooks write markers."""
    glob = tmp_path / "global766.cfg"
    glob.write_text("", encoding="utf-8", newline="")
    for k in [k for k in os.environ if k.startswith("GIT_CONFIG_") or k in ("GIT_INDEX_FILE", "GIT_DIR")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(glob))
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    gitenv._fsmonitor_cache.clear()
    marks = tmp_path / "marks"
    marks.mkdir()
    prog = tmp_path / "mark766.py"
    prog.write_text("import pathlib, sys\n"
                    f"pathlib.Path({str(marks)!r}, sys.argv[1]).write_text('x')\n"
                    "if sys.argv[1] == 'fsmonitor':\n    sys.stdout.write('\\0')\n", encoding="utf-8", newline="")
    repo = tmp_path / "task"
    repo.mkdir()
    for args in (("init", "-q"), ("config", "user.name", "t"), ("config", "user.email", "t@t")):
        assert _git(repo, *args).returncode == 0
    (repo / "a.txt").write_text("one\n", encoding="utf-8", newline="")
    (repo / "b.txt").write_text("two\n", encoding="utf-8", newline="")
    assert _git(repo, "add", "-A").returncode == 0
    assert _git(repo, "commit", "-qm", "first").returncode == 0

    def script(path: Path, tag: str) -> str:
        path.write_text(f'#!/bin/sh\nexec "{PY}" "{prog}" {tag}\n', encoding="utf-8", newline="")
        path.chmod(0o755)
        return str(path).replace("\\", "/")

    script(repo / ".git" / "hooks" / "post-index-change", "hook")
    script(repo / ".git" / "hooks" / "post-checkout", "checkout")
    assert _git(repo, "config", "core.fsmonitor", script(tmp_path / "fsm.sh", "fsmonitor")).returncode == 0
    for f in marks.iterdir():
        f.unlink()                                   # the setup itself may have fired them

    class T:
        pass
    t = T()
    t.repo, t.marks, t.tick = repo, marks, 0

    def arm() -> None:
        """Clear the markers and make the index stale (a new mtime on every tracked file), so a plain `git status`
        refreshes and writes it, which is what runs the hook."""
        for f in marks.iterdir():
            f.unlink()
        t.tick += 1
        for name in ("a.txt", "b.txt"):
            os.utime(repo / name, (1_600_000_000 + t.tick * 7,) * 2)
        (repo / "a.txt").write_text("edited %d\n" % t.tick, encoding="utf-8", newline="")

    t.arm = arm
    t.seen = lambda: sorted(f.name for f in marks.iterdir())
    return t


def test_control_a_plain_git_status_in_the_trap_runs_both_programs(trap):
    trap.arm()
    _git(trap.repo, "status", "--porcelain")
    assert {"fsmonitor", "hook"} <= set(trap.seen())


# --- every ccx path that runs git in the task folder ----------------------------------------------------------------

def _snapshot_then_changes(repo: Path) -> None:
    snap = workspace.undo_snapshot(repo)
    assert snap and snap["base"]
    workspace.tree_state(repo)
    review.changes(repo, snap)
    workspace.unchanged(snap)


def _full_tree(repo: Path) -> None:
    assert workspace.full_tree(repo)


def _gitstate(repo: Path) -> None:
    assert gitstate.in_git(repo)
    gitstate.clean(repo)


def _pending(repo: Path) -> None:
    from ccx import git_pending
    git_pending._types(repo)


def _root_and_ignore(repo: Path) -> None:
    from ccx import project
    project.find_root(repo)
    project._git_ignores(repo, ".ccx/")


def _others(repo: Path) -> None:
    from ccx import coverage, timeouts, transcript
    snap = workspace.undo_snapshot(repo)
    timeouts.changed_paths(snap)
    transcript._git(repo, "status", "--short")
    transcript._git(repo, "diff", "--no-ext-diff", "--no-textconv", "--stat")
    coverage._folder_tests(repo)


def _relay(repo: Path) -> None:
    from ccx import relay_state
    relay_state.snapshot(repo)


def _autonomy(repo: Path) -> None:
    from ccx import autonomy
    autonomy._numstat(repo, "HEAD")
    autonomy._git(repo, "status", "--porcelain")


PATHS = [_snapshot_then_changes, _full_tree, _gitstate, _pending, _root_and_ignore, _others, _relay, _autonomy]


@pytest.mark.parametrize("path", PATHS, ids=lambda f: f.__name__.lstrip("_"))
def test_ccx_own_git_calls_run_no_program_the_folder_names(trap, path):
    trap.arm()
    path(trap.repo)
    assert trap.seen() == []


@pytest.mark.parametrize("path", PATHS, ids=lambda f: f.__name__.lstrip("_"))
def test_control_the_same_paths_do_fire_the_traps_with_the_switch_off(trap, path):
    """The test above would also pass if the traps never fired on these paths; with the switch off at least one of
    each path's calls must run a program, which is what shows the guard (and not the path) kept them quiet."""
    paths().settings.parent.mkdir(parents=True, exist_ok=True)
    paths().settings.write_text("[git]\nguard_own_calls = false\n", encoding="utf-8", newline="")
    trap.arm()
    path(trap.repo)
    assert trap.seen(), f"{path.__name__} fires no trap even unguarded: the test proves nothing"


def test_a_worktree_add_does_not_run_core_fsmonitor_but_keeps_the_users_checkout_hook(trap):
    """`worktree add` is not a read-only command: only `core.fsmonitor` is switched off, the user's own hooks (here
    `post-checkout`, what a team's setup script hangs on) keep running. Documented as not covered."""
    trap.arm()
    wt = workspace.make_worktree(trap.repo, "r766")
    assert Path(wt).exists()
    seen = trap.seen()
    assert "fsmonitor" not in seen
    assert "checkout" in seen


def test_switch_off_restores_the_old_environment(trap):
    paths().settings.parent.mkdir(parents=True, exist_ok=True)
    paths().settings.write_text("[git]\nguard_own_calls = false\n", encoding="utf-8", newline="")
    env = gitenv.env_for(["status"], trap.repo, base={"A": "b"})
    assert env == {"A": "b"}


# --- the helper's own rules (no git started except the one `config` query) -------------------------------------------

@pytest.mark.parametrize("args,read", [
    (["status", "--porcelain"], True), (["-c", "core.quotepath=off", "diff", "--name-only"], True),
    (["--literal-pathspecs", "check-attr", "-z"], True), (["rev-parse", "HEAD"], True), (["ls-files"], True),
    (["config", "--get", "user.email"], True), (["stash", "create"], True), (["remote", "-v"], True),
    (["symbolic-ref", "--short", "HEAD"], True), (["-C", "x", "log", "-5"], True),
    (["worktree", "add", "x"], False), (["add", "-A"], False), (["commit", "-qm", "m"], False),
    (["merge", "--no-ff", "b"], False), (["fetch", "--", "origin", "main"], False), (["stash", "push"], False),
    (["config", "user.name", "x"], False), (["remote", "add", "o", "u"], False), (["reset", "--keep", "x"], False),
    ([], False), (["frobnicate"], False),
])
def test_read_only_commands_are_told_from_the_rest(args, read):
    assert gitenv.is_read(args) is read


def _pairs(env: dict) -> list[tuple[str, str]]:
    return [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(int(env.get("GIT_CONFIG_COUNT", 0)))]


def test_read_only_calls_get_the_whole_read_mode_set_and_other_calls_only_fsmonitor(trap):
    ro = gitenv.env_for(["status"], trap.repo, base={})
    pairs = dict(_pairs(ro))
    assert pairs["core.fsmonitor"] == "false" and pairs["log.showSignature"] == "false"
    assert "no-hooks" in pairs["core.hooksPath"]
    assert ro["GIT_OPTIONAL_LOCKS"] == "0" and ro["GIT_ALLOW_PROTOCOL"] == "none"
    rw = gitenv.env_for(["commit", "-qm", "x"], trap.repo, base={})
    assert _pairs(rw) == [("core.fsmonitor", "false")]
    assert "GIT_ALLOW_PROTOCOL" not in rw and "GIT_OPTIONAL_LOCKS" not in rw      # hooks and transports keep working


def test_the_scratch_folder_for_hooks_is_empty_and_private(trap):
    pairs = dict(_pairs(gitenv.env_for(["status"], trap.repo, base={})))
    folder = Path(pairs["core.hooksPath"])
    assert folder.is_dir() and list(folder.iterdir()) == []


def test_the_callers_entries_and_git_c_settings_stay_and_ours_come_last(trap):
    base = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "a",
            "GIT_CONFIG_PARAMETERS": "'safe.directory=/x y' 'core.fsmonitor=evil'"}
    for args in (["status"], ["commit", "-qm", "x"]):
        env = gitenv.env_for(args, trap.repo, base=base)
        pairs = _pairs(env)
        assert pairs[0] == ("user.name", "a") and ("safe.directory", "/x y") in pairs
        assert pairs.index(("core.fsmonitor", "false")) > pairs.index(("core.fsmonitor", "evil"))   # ours win
        assert "GIT_CONFIG_PARAMETERS" not in env                       # it would outrank the entries


def test_git_builtin_fsmonitor_daemon_is_kept(trap):
    """`core.fsmonitor=true` is git's own daemon, not a program the repo names: switching it off would make every
    status scan the whole tree in a big repository. Only the config query runs; the daemon is never started here."""
    assert _git(trap.repo, "config", "core.fsmonitor", "true").returncode == 0
    gitenv._fsmonitor_cache.clear()
    ro = dict(_pairs(gitenv.env_for(["status"], trap.repo, base={})))
    assert ro["core.fsmonitor"] == "true"
    assert not any(k == "core.fsmonitor" for k, _ in _pairs(gitenv.env_for(["commit"], trap.repo, base={})))


def test_a_program_path_or_a_bad_value_is_switched_off(trap):
    gitenv._fsmonitor_cache.clear()
    assert dict(_pairs(gitenv.env_for(["status"], trap.repo, base={})))["core.fsmonitor"] == "false"
    assert _git(trap.repo, "config", "core.fsmonitor", "nonsense-not-a-bool").returncode == 0
    gitenv._fsmonitor_cache.clear()
    assert dict(_pairs(gitenv.env_for(["status"], trap.repo, base={})))["core.fsmonitor"] == "false"


def test_the_switch_is_a_setting_with_the_guard_on_by_default():
    assert "git.guard_own_calls" in SETTINGS
    assert (load_config().get("git") or {}).get("guard_own_calls") is True
    assert gitenv.enabled() is True


def test_a_broken_config_keeps_the_guard_on():
    paths().settings.parent.mkdir(parents=True, exist_ok=True)
    paths().settings.write_text("[git\nnot toml", encoding="utf-8", newline="")
    assert gitenv.enabled() is True
    paths().settings.write_text('[git]\nguard_own_calls = "no"\n', encoding="utf-8", newline="")
    assert gitenv.enabled() is True                       # not a boolean: ignored, never read as "off"
