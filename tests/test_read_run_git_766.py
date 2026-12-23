"""#766: during a `ccx run --mode read`, ccx's own git calls in the task folder (all of them come from
ccx/git_pending.py: `rev-parse`, `diff --name-only`, `status`, checked with GIT_TRACE for Codex and Claude, with and
without --check and --context) ran the programs the folder's own config and hooks name (`core.fsmonitor`, the
`post-index-change` hook). Now they get the read-mode sub-agent's git guard environment (`readguard.git_guard_env`),
under the same switch, `[claude_subagent] read_guard`, and read the index alone (`ls-files -u`), which starts neither the
hook nor a filter (#765) with the switch off either, unless a conflict was staged during the run. Write mode is deliberately unchanged: its sub-agent runs the
repository's code anyway, so the guard there would protect nothing (see docs/threat-model.md).

Through the real command line (`ccx run`, fake CLIs), real git, a repo whose fsmonitor program, hook and clean filter
write marker files. The controls: with the switch off the fsmonitor program still runs, in a write run all three do."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import git_pending
from test_takeover import CSID, QUOTA_CLAUDE, TOOL, claude_lines

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
FAKES = Path(__file__).resolve().parent / "fakes"
PY = sys.executable.replace("\\", "/")


def _git(repo: Path, *args: str, env: dict) -> None:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, (args, r.stderr)


@pytest.fixture
def world(tmp_path):
    """env for the ccx process, the trap repo, and a function that lists the markers the traps wrote."""
    tmp_path = tmp_path / "w766"                     # conftest already made hub/, codex-home/ ... in tmp_path
    for sub in ("hub", "codex", "claude", "work", "marks"):
        (tmp_path / sub).mkdir(parents=True)
    glob = tmp_path / "global766.cfg"
    glob.write_text("", encoding="utf-8", newline="")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG_", "CCX_", "CODEX_", "CLAUDE"))
           and k not in ("GIT_INDEX_FILE", "GIT_DIR", "FAKE_STATUS")}
    env.update({"CCX_HUB": str(tmp_path / "hub"), "CODEX_HOME": str(tmp_path / "codex"),
                "CODEX_SQLITE_HOME": str(tmp_path / "codex"),
                "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"), "DSH_HOME": str(tmp_path / "dsh"),
                "CCX_CODEX_BIN": str(FAKES / "fake_codex.py"), "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py"),
                "FAKE_LOG": str(tmp_path / "calls.jsonl"), "CCX_AB_RATE": "0", "CCX_NO_BENCH_REFRESH": "1",
                "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_AUTO_ARCHIVE": "1", "CCX_NO_LOCATE": "1",
                "CCX_CONFIG": str(tmp_path / "user-config.toml"), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": str(glob), "GIT_TERMINAL_PROMPT": "0"})
    work, marks = tmp_path / "work", tmp_path / "marks"
    prog = tmp_path / "mark766.py"
    prog.write_text("import pathlib, sys\n"
                    f"pathlib.Path({str(marks)!r}, sys.argv[1]).write_text('x')\n"
                    "if sys.argv[1] == 'fsmonitor':\n    sys.stdout.write('\\0')\n"
                    "if sys.argv[1] == 'filter':\n    sys.stdout.buffer.write(sys.stdin.buffer.read())\n", encoding="utf-8", newline="")

    def script(path: Path, tag: str) -> str:
        path.write_text(f'#!/bin/sh\nexec "{PY}" "{prog}" {tag}\n', encoding="utf-8", newline="")
        path.chmod(0o755)
        return str(path).replace("\\", "/")

    for args in (("init", "-q"), ("config", "user.name", "t"), ("config", "user.email", "t@t")):
        _git(work, *args, env=env)
    (work / "a.txt").write_text("one\n", encoding="utf-8", newline="")
    _git(work, "add", "-A", env=env)
    _git(work, "commit", "-qm", "first", env=env)
    script(work / ".git" / "hooks" / "post-index-change", "hook")
    _git(work, "config", "core.fsmonitor", script(tmp_path / "fsm.sh", "fsmonitor"), env=env)
    (work / ".git" / "info").mkdir(exist_ok=True)
    (work / ".git" / "info" / "attributes").write_text("a.txt filter=mark\n", encoding="utf-8", newline="")
    _git(work, "config", "filter.mark.clean", script(tmp_path / "clean.sh", "filter"), env=env)

    class W:
        pass
    w = W()
    w.env, w.work, w.tmp = env, work, tmp_path

    def run(to: str, *extra: str, config: str | None = None) -> subprocess.CompletedProcess:
        """Arm the traps (stale index: a changed mtime), run ccx, return the result; markers via w.seen()."""
        for f in marks.iterdir():
            f.unlink()
        os.utime(work / "a.txt", (1_600_000_000, 1_600_000_000))
        cfg = tmp_path / "hub" / "ccx" / "settings.toml"          # what `ccx config set` writes
        cfg.parent.mkdir(parents=True, exist_ok=True)
        if config is None:
            cfg.unlink(missing_ok=True)
        else:
            cfg.write_text(config, encoding="utf-8", newline="")
        return subprocess.run([sys.executable, str(FAKES / "ccx_wait.py"), "run", "--from", "claude", "--to", to,
                               "--tier", "T2", *extra, "look at a.txt"], cwd=work, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=300)

    w.run = run
    w.seen = lambda: sorted(f.name for f in marks.iterdir())
    return w


RUNS = [("codex", ()), ("codex", ("--check", f'"{PY}" -c pass')), ("codex", ("--context", "on")),
        ("claude", ()), ("claude", ("--check", f'"{PY}" -c pass')), ("claude", ("--context", "on"))]
IDS = [f"{to}{'-' + extra[0].lstrip('-') if extra else ''}" for to, extra in RUNS]


@pytest.mark.parametrize("to,extra", RUNS, ids=IDS)
def test_a_read_run_starts_none_of_the_programs_the_folder_names(world, to, extra):
    r = world.run(to, "--mode", "read", *extra)
    assert r.returncode == 0, r.stderr
    assert world.seen() == []


@pytest.mark.parametrize("extra", [("--bg", "--wait", "60"), ()], ids=["background", "plain"])
def test_reading_the_conversation_to_carry_on_starts_none_either(world, extra):
    """The page about it once came with what `git status` and `git diff` say; the next AI looks at that itself."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(world.work.resolve()))
    f = world.tmp / "claude" / "projects" / slug / f"{CSID}.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text("".join(json.dumps({"cwd": str(world.work.resolve()), **x}) + "\n" for x in claude_lines(*TOOL, QUOTA_CLAUDE)),
                 encoding="utf-8", newline="")
    r = world.run("codex", "--mode", "read", "--carry-on", f"claude:{CSID}", *extra)
    assert r.returncode == 0, r.stderr + r.stdout
    (call,) = [x for x in (world.tmp / "calls.jsonl").read_text(encoding="utf-8").splitlines() if "ASKED-" in x]
    assert "fix the parser and add tests" in call and "On disk now" not in call
    assert world.seen() == []


@pytest.mark.parametrize("to,extra", RUNS, ids=IDS)
def test_control_with_read_guard_off_reading_the_index_starts_the_fsmonitor_program_alone(world, to, extra):
    r = world.run(to, "--mode", "read", *extra, config="[claude_subagent]\nread_guard = false\n")
    assert r.returncode == 0, r.stderr
    assert world.seen() == ["fsmonitor"]


@pytest.mark.parametrize("to", ["codex", "claude"])
def test_a_write_run_is_unchanged_it_still_starts_them(world, to):
    """Decided, not forgotten: a write run's sub-agent executes the repository's code anyway."""
    world.run(to, "--mode", "write", "--check", f'"{PY}" -c pass')      # exit 2: the fake changed nothing
    assert {"fsmonitor", "hook", "filter"} <= set(world.seen())


# --- git_pending itself ---------------------------------------------------------------------------------------------

def test_without_a_scratch_folder_the_environment_is_the_callers_own():
    assert git_pending.guard_env(None) is None


def test_the_guard_environment_has_the_read_mode_entries_and_no_git_c_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'safe.directory=/x y'")
    env = git_pending.guard_env(tmp_path)
    pairs = [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(int(env["GIT_CONFIG_COUNT"]))]
    assert ("safe.directory", "/x y") in pairs and ("core.fsmonitor", "false") in pairs
    assert "GIT_CONFIG_PARAMETERS" not in {k.upper() for k in env}
    assert env["GIT_OPTIONAL_LOCKS"] == "0" and (tmp_path / "no-hooks").is_dir()
