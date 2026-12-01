"""#682 / #747: the task repo's own git config (and hooks folder) can name programs that the allowed read-mode git
commands run (`core.fsmonitor`, `diff.external`, `diff.<name>.textconv`, `gpg.program` through `log.showSignature` or a
`pretty.<name>` alias, the `post-index-change` hook). Two defences, both tested here:
- environment entries that outrank the repo config (ccx/readguard.py git_guard_env), and the options the hook now
  requires where no environment entry can switch the program off (`--no-ext-diff`, `--no-textconv`);
- the real thing: a throwaway repo whose config points at scripts that only write marker files, real git, and the
  assertion that no marker appears for any command the hook lets through.
Real git only (no Claude, no network); skipped where git is missing."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx import readguard  # noqa: E402
from ccx.readguard import check, git_guard_env  # noqa: E402

# --- the hook: options that switch off programs the environment cannot switch off ----------------------------------

REFUSED_WITHOUT_FLAGS = [
    "git diff", "git diff HEAD~1", "git diff --stat", "git diff --no-ext-diff", "git diff --no-textconv",
    "git diff --cached --name-only", "git --no-pager diff", "git diff -- path",
    "git diff --no-ext-diff -- --no-textconv",              # after `--` it is a path, not an option
    "git show", "git show HEAD", "git show HEAD:README.md", "git show --stat HEAD",
    "git blame a.py", "git blame -L 1,3 a.py", "git blame --porcelain a.py",
    "git log -p", "git log -p -3", "git log -u", "git log --patch", "git log --patch-with-stat", "git log --cc",
    "git log --patch-with-raw", "git log -U3", "git log --unified=3", "git log -n 5 -p --stat",
    "git log --format=%H -p",
]
ALLOWED_WITH_FLAGS = [
    "git diff --no-ext-diff --no-textconv", "git diff --no-textconv --no-ext-diff HEAD~1 -- a.py",
    "git diff --stat --no-ext-diff --no-textconv", "git --no-pager diff --no-ext-diff --no-textconv",
    "git show --no-textconv HEAD", "git show HEAD:README.md --no-textconv", "git blame --no-textconv a.py",
    "git blame -L 10,20 --no-textconv a.py", "git log -p --no-textconv", "git log --no-textconv -p -3",
    "git log -U3 --no-textconv", "git log --cc --no-textconv",
    # a log that prints no patch needs no flag
    "git log", "git log --oneline", "git log --stat -5", "git log --name-only", "git log -n 3 --format='%h %s'",
    "git status", "git ls-files", "git rev-parse HEAD",
]


@pytest.mark.parametrize("cmd", REFUSED_WITHOUT_FLAGS)
def test_a_program_running_git_command_must_carry_the_switch(cmd):
    reason = check(cmd)
    assert reason and "--no-textconv" in reason, (cmd, reason)
    assert "diff.external" in reason and "For example" in reason         # the sub-agent is told how to write it


@pytest.mark.parametrize("cmd", ALLOWED_WITH_FLAGS)
def test_the_same_commands_with_the_switch_pass(cmd):
    assert check(cmd) is None, (cmd, check(cmd))


def test_diff_names_both_missing_flags():
    assert "--no-ext-diff --no-textconv" in check("git diff")
    assert "--no-textconv" in check("git diff --no-ext-diff") and "--no-ext-diff" not in \
        check("git diff --no-ext-diff").split("must be written with")[1].split("in read mode")[0]


PRETTY_REFUSED = ["git log --pretty=sig -1", "git log --format=sig -1", "git show --no-textconv --pretty=sig",
                  "git log --pretty=sho", "git log --pretty=one", "git log --pretty=ONELINE", "git log --pretty=x",
                  "git log --pretty= -1", "git log --pretty=mboxrd",
                  "git log --pretty='%G?' -1", "git log --format='%H %GS' -1", "git log --pretty=format:%G?",
                  "git log --pretty=tformat:%GK"]
PRETTY_ALLOWED = [f"git log --pretty={n} -1" for n in sorted(readguard.PRETTY_BUILTIN)] + [
    "git log --format=oneline", "git log --format=%H", "git log --pretty=format:%H", "git log --pretty=tformat:%h",
    "git log --pretty='format:%h %s'", "git log --format='%H %s'", "git show --no-textconv --pretty=fuller HEAD",
    "git log --oneline"]


@pytest.mark.parametrize("cmd", PRETTY_REFUSED)
def test_pretty_names_that_are_not_built_in_are_refused(cmd):
    assert check(cmd), cmd


@pytest.mark.parametrize("cmd", PRETTY_ALLOWED)
def test_built_in_pretty_names_and_literal_formats_pass(cmd):
    assert check(cmd) is None, (cmd, check(cmd))


def test_the_refusal_says_what_to_write_instead():
    msg = check("git log --pretty=sig -1")
    assert "pretty.<name>" in msg and "oneline" in msg and "format:<placeholders>" in msg


# --- the environment entries ---------------------------------------------------------------------------------------

def _pairs(env: dict) -> dict[str, str]:
    n = int(env["GIT_CONFIG_COUNT"])
    return {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(n)}


def test_git_guard_env_switches_off_the_config_keys_that_run_programs(tmp_path):
    env = git_guard_env({}, tmp_path)
    pairs = _pairs(env)
    assert pairs["core.fsmonitor"] == "false" and pairs["log.showSignature"] == "false"
    for key in ("gpg.program", "gpg.openpgp.program", "gpg.x509.program", "gpg.ssh.program"):
        assert not Path(pairs[key]).exists(), key              # names nothing: git reports "unverifiable", runs nothing
    assert Path(pairs["core.hooksPath"]).is_dir() and not any(Path(pairs["core.hooksPath"]).iterdir())
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert "\\" not in "".join(pairs.values())                  # forward slashes only, so a value is one path on Windows


def test_git_guard_env_keeps_entries_the_environment_already_has(tmp_path):
    base = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "a",
            "GIT_CONFIG_KEY_1": "core.fsmonitor", "GIT_CONFIG_VALUE_1": "evil"}
    env = git_guard_env(base, tmp_path)
    assert int(env["GIT_CONFIG_COUNT"]) > 2 and "GIT_CONFIG_KEY_0" not in env and "GIT_CONFIG_KEY_1" not in env
    merged = {**base, **env}
    n = int(merged["GIT_CONFIG_COUNT"])
    last = {}
    for i in range(n):
        last[merged[f"GIT_CONFIG_KEY_{i}"]] = merged[f"GIT_CONFIG_VALUE_{i}"]       # git: the later entry wins
    assert last["user.name"] == "a" and last["core.fsmonitor"] == "false"


@pytest.mark.parametrize("count", ["", "x", "-3", "1.5"])
def test_git_guard_env_survives_a_bad_count(tmp_path, count):
    env = git_guard_env({"GIT_CONFIG_COUNT": count}, tmp_path)
    n = int(env["GIT_CONFIG_COUNT"])
    assert n >= 7 and _pairs(env)["core.fsmonitor"] == "false"


def test_read_run_gets_the_environment():
    got = B.capture("claude", "read", False)
    env = got["child_env"]
    pairs = _pairs(env)
    assert pairs["core.fsmonitor"] == "false" and env["GIT_OPTIONAL_LOCKS"] == "0"
    assert got["record"].get("read_repo_settings") == "ignored"
    # the entries live under the run folder ccx owns, not in the task repo
    assert "no-hooks" in pairs["core.hooksPath"] and "/runs/" in pairs["core.hooksPath"].replace("\\", "/")


def test_write_and_codex_runs_do_not():
    for to, mode in (("claude", "write"), ("codex", "read"), ("codex", "write")):
        env = B.capture(to, mode, False)["child_env"]
        assert "GIT_OPTIONAL_LOCKS" not in env and not any(k.startswith("GIT_CONFIG_KEY_") for k in env), (to, mode)


def test_the_switch_turns_the_environment_off_too():
    env = B.capture("claude", "read", False, tiers_extra="[claude_subagent]\nread_guard = false\n")["child_env"]
    assert "GIT_OPTIONAL_LOCKS" not in env and not any(k.startswith("GIT_CONFIG_KEY_") for k in env)


def test_an_older_claude_code_still_gets_the_environment(monkeypatch):
    # the hook needs Claude Code 2.1.295+; the environment entries do not depend on it
    from ccx import delegate
    monkeypatch.setattr(delegate, "_claude_version", lambda: "2.1.200 (Claude Code)")
    assert "GIT_OPTIONAL_LOCKS" in B.capture("claude", "read", False)["child_env"]


def test_run_json_records_the_environment_state():
    assert B.capture("claude", "read", False)["record"]["read_git_env"] == "on"


# --- real git ------------------------------------------------------------------------------------------------------

pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
PY = sys.executable.replace("\\", "/")


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    e = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    for k in [k for k in e if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]:
        if env is None or k not in env:
            e.pop(k)
    if env is None:
        e.pop("GIT_CONFIG_COUNT", None)
    return subprocess.run(["git", *args], cwd=repo, env=e, capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def trap(tmp_path_factory):
    """A repo whose own config names a program for every route measured: each program only writes a marker file."""
    root = tmp_path_factory.mktemp("trap682")
    repo, marks = root / "repo", root / "marks"
    repo.mkdir()
    marks.mkdir()
    mark = root / "mark682.py"
    mark.write_text(
        "import pathlib, sys\n"
        f"pathlib.Path({str(marks)!r}, sys.argv[1]).write_text('x')\n"
        "if sys.argv[1] == 'textconv':\n"
        "    sys.stdout.write(open(sys.argv[2]).read())\n", encoding="utf-8", newline="")
    m = f'"{PY}" "{str(mark).replace(chr(92), "/")}"'

    def script(path: Path, tag: str) -> str:
        # a /bin/sh script: git runs hooks through sh, and on Windows Git for Windows maps this shebang too
        path.write_text(f'#!/bin/sh\nexec "{PY}" "{str(mark).replace(chr(92), "/")}" {tag}\n', encoding="utf-8", newline="")
        path.chmod(0o755)
        return str(path).replace("\\", "/")

    def run(*a):
        r = _git(repo, *a)
        assert r.returncode == 0, (a, r.stderr)
        return r

    run("init", "-q")
    run("config", "user.name", "t")
    run("config", "user.email", "t@t")
    (repo / "a.txt").write_text("one\n", encoding="utf-8", newline="")
    (repo / ".gitattributes").write_text("a.txt diff=drv\n", encoding="utf-8", newline="")
    run("add", "-A")
    run("commit", "-qm", "first")
    (repo / "a.txt").write_text("two\n", encoding="utf-8", newline="")
    run("commit", "-qam", "second")
    # HEAD becomes a commit with a signature header, so %G? / --show-signature call the gpg program
    tree = run("rev-parse", "HEAD^{tree}").stdout.strip()
    parent = run("rev-parse", "HEAD~1").stdout.strip()        # its tree differs from the parent's: log -p has a patch
    obj = (f"tree {tree}\nparent {parent}\nauthor t <t@t> 1700000000 +0000\ncommitter t <t@t> 1700000000 +0000\n"
           "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n\nsigned\n")
    sig = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--literally", "--stdin"], cwd=repo,
                         input=obj.encode(), capture_output=True, check=True).stdout.decode().strip()
    run("reset", "-q", "--hard", sig)
    hooks = repo / ".git" / "hooks"
    script(hooks / "post-index-change", "hook")
    run("config", "core.fsmonitor", f"{m} fsmonitor")
    run("config", "diff.external", f"{m} extdiff")
    run("config", "diff.drv.textconv", f"{m} textconv")
    run("config", "gpg.program", script(root / "gpg-prog", "gpg"))
    run("config", "log.showSignature", "true")
    run("config", "pretty.sig", "%G? %h")
    (repo / "a.txt").write_text("three\n", encoding="utf-8", newline="")          # something for diff and blame to show
    (repo / "b.txt").write_text("new\n", encoding="utf-8", newline="")
    tick = [0]

    def probe(args: list[str], env: dict | None = None) -> list[str]:
        """Run git with the repo's trap armed; the markers that appeared."""
        for f in marks.iterdir():
            f.unlink()
        tick[0] += 1
        t = 1_600_000_000 + tick[0] * 7                       # a new mtime every time: the index entry is stale, so
        os.utime(repo / "a.txt", (t, t))                      # `git status` / `git diff` refresh and write the index
        _git(repo, *args, env=env)
        return sorted(f.name for f in marks.iterdir())

    return repo, probe, root


GUARDED = lambda root: {**git_guard_env({}, root / "scratch")}  # noqa: E731


@pytestmark_git
@pytest.mark.parametrize("args,expect", [
    (["status"], {"fsmonitor", "hook"}), (["diff"], {"extdiff"}), (["log", "-p", "-1"], {"textconv", "gpg"}),
    (["log", "-1"], {"gpg"}), (["log", "--pretty=sig", "-1"], {"gpg"}), (["show", "HEAD"], {"textconv", "gpg"}),
    (["blame", "a.txt"], {"textconv", "fsmonitor"}), (["ls-files", "-m"], {"fsmonitor"})])
def test_control_the_trap_fires_without_the_guard(trap, args, expect):
    """If this fails the test below proves nothing: the repo's config must really run the markers' scripts."""
    _repo, probe, _root = trap
    got = set(probe(args))
    assert expect <= got, (args, sorted(got))


@pytestmark_git
@pytest.mark.parametrize("args", [
    ["status"], ["status", "--porcelain"], ["log", "-1"], ["log", "-1", "--no-textconv", "-p"],
    ["show", "--no-textconv", "HEAD"], ["blame", "--no-textconv", "a.txt"], ["ls-files"], ["ls-files", "-m"],
    ["diff", "--no-ext-diff", "--no-textconv"], ["diff", "--no-ext-diff", "--no-textconv", "HEAD"],
    ["rev-parse", "HEAD"], ["log", "--oneline", "-3"], ["log", "--format=%G?", "-1"],
    ["log", "--pretty=oneline", "-1"], ["show", "--no-textconv", "--format=%GS", "HEAD"],
    ["log", "--pretty=sig", "-1"]])      # the hook refuses this one, but the environment alone stops gpg as well
def test_the_guard_environment_stops_every_route(trap, args):
    _repo, probe, root = trap
    assert probe(args, env=GUARDED(root)) == [], args


@pytestmark_git
def test_the_hooks_path_alone_stops_the_hook(trap):
    """GIT_OPTIONAL_LOCKS=0 already keeps `git status` from writing the index; core.hooksPath must hold by itself."""
    _repo, probe, root = trap
    env = GUARDED(root)
    env.pop("GIT_OPTIONAL_LOCKS")
    assert "hook" in probe(["status"])
    assert probe(["status"], env=env) == []
    assert probe(["diff", "--no-ext-diff", "--no-textconv"], env=env) == []


@pytestmark_git
def test_an_empty_or_false_value_does_not_switch_diff_external_off(trap):
    """Why the hook requires the options: measured, there is no environment value that turns `diff.external` off."""
    _repo, probe, _root = trap
    for value in ("", "false"):
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.external", "GIT_CONFIG_VALUE_0": value}
        r = _git(trap[0], "diff", env=env)
        assert r.returncode != 0 or probe(["diff"], env=env), value       # it fails or still runs: never a clean off


@pytestmark_git
def test_the_guard_keeps_git_output_the_same_for_a_normal_repo(trap, tmp_path):
    """The overrides must not change what an honest repo prints (a missing gpg program shows N, not an error exit)."""
    repo, _probe, root = trap
    r = _git(repo, "log", "-1", "--format=%G?|%s", env=GUARDED(root))
    assert r.returncode == 0 and r.stdout.strip() == "N|signed", (r.stdout, r.stderr)
    r = _git(repo, "status", "--porcelain", env=GUARDED(root))
    assert r.returncode == 0 and "a.txt" in r.stdout and "b.txt" in r.stdout


def _flag_cases():
    extra = {"log": ["-1"], "show": ["HEAD"], "diff": ["HEAD"], "blame": ["a.txt"]}
    for sub in ("log", "show", "diff", "blame"):
        flags, valued = readguard.GIT_SUBCOMMANDS[sub]
        words = sorted(flags)
        for name, allowed in sorted(valued.items()):
            words.append(f"{name}={sorted(allowed)[0] if allowed else '1'}")
        for w in words:
            yield sub, w, extra[sub]


@pytestmark_git
def test_no_command_the_hook_allows_runs_a_program(trap):
    """The guarantee, against real git: for every option the hook lists for log / show / diff / blame, alone and with
    the switches the hook asks for, whatever the hook lets through writes no marker with the guard environment on."""
    _repo, probe, root = trap
    env = GUARDED(root)
    allowed = ran = 0
    survivors = []
    for sub, word, extra in _flag_cases():
        for lead in ([], ["--no-ext-diff", "--no-textconv"], ["--no-textconv"]):
            cmd = " ".join(["git", sub, *lead, word, *extra])
            if check(cmd) is not None:
                continue
            allowed += 1
            ran += 1
            got = probe([sub, *lead, word, *extra], env=env)
            if got:
                survivors.append((cmd, got))
    assert not survivors, survivors
    assert allowed > 100                                                # the loop really covered the lists


@pytestmark_git
def test_what_the_hook_refuses_for_missing_switches_would_have_run_a_program(trap):
    """The other direction: each refusal for a missing switch is not idle; real git runs a marker script there even
    with the guard environment on, because no environment entry can stop textconv or diff.external."""
    _repo, probe, root = trap
    env = GUARDED(root)
    for args in (["diff"], ["log", "-p", "-1"], ["show", "HEAD"], ["blame", "a.txt"]):
        assert check(" ".join(["git", *args])) is not None
        assert probe(args, env=env), args
