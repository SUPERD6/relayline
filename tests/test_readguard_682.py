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
    if cmd.startswith(("git show", "git blame")):
        # neither is in the default read permissions: a retry with the option would be refused there, so say Read
        assert "Read tool" in reason and "not in the default read-mode permissions" in reason, reason
    else:
        assert "diff.external" in reason and "For example" in reason     # the sub-agent is told how to write it


STATUS_VERBOSE = ["git status -v", "git status --verbose", "git status -v -v", "git status -vv", "git status -sv",
                  "git status --porcelain -v", "git status -v --no-textconv", "git status --no-textconv"]


@pytest.mark.parametrize("cmd", STATUS_VERBOSE)
def test_status_takes_no_verbose_option(cmd):
    """`git status -v` prints the staged diff through textconv and has no --no-textconv (exit 129): not offered."""
    assert check(cmd), cmd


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
    assert env["GIT_OPTIONAL_LOCKS"] == "0" and env["GIT_NO_LAZY_FETCH"] == "1"
    assert pairs["diff.submodule"] == "short" and "protocol.allow" not in pairs
    assert env["GIT_ALLOW_PROTOCOL"] == "none"       # overrides every protocol.* key, the repo's own included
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


PARAMS_CASES = [
    # (what `git -c ...` leaves in the environment, entries kept, entries dropped)
    ("'safe.directory=/x y' 'core.fsmonitor=false'", [("safe.directory", "/x y"), ("core.fsmonitor", "false")], 0),
    ("'safe.directory'='/x y' 'a.b'='it'\\''s'", [("safe.directory", "/x y"), ("a.b", "it's")], 0),
    ("'k.only'= 'd.e'=''", [("k.only", "true"), ("d.e", "")], 0),                  # no value = true; '' = empty
    ("'k.only'", [("k.only", "true")], 0),
    ("'a.b.c=1' 'Sub.Section.Key=v'", [("a.b.c", "1"), ("Sub.Section.Key", "v")], 0),
    ("", [], 0), ("   ", [], 0),
    ("'unclosed", [], 1), ("x\\", [], 1), ("'a.b=c\\'d'", [], 1),
    ("'bad' 'also bad=1' 'ok.key=1'", [("ok.key", "1")], 2),                      # a key git would refuse
    ("'.x=1' 'a.=2' '1a.b=3'", [], 3),
]


@pytest.mark.parametrize("text,kept,dropped", PARAMS_CASES)
def test_git_config_parameters_are_read_the_way_git_writes_them(text, kept, dropped):
    assert readguard.parse_config_parameters(text) == (kept, dropped), text


def test_the_callers_git_c_settings_become_entries_ahead_of_ours(tmp_path):
    base = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "n",
            "GIT_CONFIG_PARAMETERS": "'safe.directory=/x y' 'core.fsmonitor=evil'"}
    env = git_guard_env(base, tmp_path)
    n = int(env["GIT_CONFIG_COUNT"])
    merged = {**base, **env}
    order = [(merged[f"GIT_CONFIG_KEY_{i}"], merged[f"GIT_CONFIG_VALUE_{i}"]) for i in range(n)]
    assert order[0] == ("user.name", "n")                                          # what the environment had
    assert order[1:3] == [("safe.directory", "/x y"), ("core.fsmonitor", "evil")]  # then the caller's -c settings
    assert order.index(("core.fsmonitor", "false")) > order.index(("core.fsmonitor", "evil"))   # ours win


def test_the_callers_git_config_parameters_variable_does_not_reach_a_read_run():
    """`git -c k=v` writes GIT_CONFIG_PARAMETERS, which outranks GIT_CONFIG_COUNT: the variable may not stay, but what
    it carried does (as entries)."""
    got = B.capture("claude", "read", False,
                    env_extra={"GIT_CONFIG_PARAMETERS": "'safe.directory=/x y' 'core.fsmonitor=evil'"})
    env = got["child_env"]
    assert not [k for k in env if k.upper() == "GIT_CONFIG_PARAMETERS"]
    pairs = [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(int(env["GIT_CONFIG_COUNT"]))]
    assert ("safe.directory", "/x y") in pairs and pairs[-1][0] != "safe.directory"
    assert pairs.index(("core.fsmonitor", "false")) > pairs.index(("core.fsmonitor", "evil"))
    assert got["record"]["read_git_env"] == "on"
    # a write run keeps what the caller had: only the read guard touches it
    keep = B.capture("claude", "write", False, env_extra={"GIT_CONFIG_PARAMETERS": "'core.fsmonitor=evil'"})
    assert keep["child_env"].get("GIT_CONFIG_PARAMETERS") == "'core.fsmonitor=evil'"


def test_an_unreadable_git_c_setting_is_dropped_and_said_so():
    got = B.capture("claude", "read", False,
                    env_extra={"GIT_CONFIG_PARAMETERS": "'safe.directory=/x y' 'not a key=1' 'x.y=2'"})
    env = got["child_env"]
    assert not [k for k in env if k.upper() == "GIT_CONFIG_PARAMETERS"]
    pairs = [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(int(env["GIT_CONFIG_COUNT"]))]
    assert ("safe.directory", "/x y") in pairs and ("x.y", "2") in pairs and not any(" " in k for k, _ in pairs)
    assert got["record"]["read_git_env"].startswith("on; dropped 1 ")


def test_the_prompt_says_how_to_write_git_only_for_claude_read_runs_with_the_guard_on():
    from ccx.prompts import READ_GIT_NOTE
    on = B.capture("claude", "read", False)["prompt"]
    assert READ_GIT_NOTE in on and "--no-ext-diff --no-textconv" in on and "Read tool" in on
    assert READ_GIT_NOTE in B.capture("claude", "read", False, tiers_extra="[brief]\nslim = true\n")["prompt"]   # slim too
    for to, mode, extra in (("claude", "write", ""), ("codex", "read", ""), ("codex", "write", ""),
                            ("claude", "read", "[claude_subagent]\nread_guard = false\n")):
        assert READ_GIT_NOTE not in B.capture(to, mode, False, tiers_extra=extra)["prompt"], (to, mode, extra)


def test_the_reviewer_on_claude_gets_the_sentence_too():
    from ccx.prompts import READ_GIT_NOTE
    got = B.capture("claude", "read", False, req_kw={"caller": "ccx-review"})
    assert READ_GIT_NOTE in got["prompt"] and "use Bash only for git diff, git log and git status" in got["prompt"]


def _git_override_keys(env):
    return [k for k in env if k in ("GIT_CONFIG_COUNT", "GIT_OPTIONAL_LOCKS", "GIT_NO_LAZY_FETCH")
            or k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]


def _git_overrides(env):
    return {k: env[k] for k in _git_override_keys(env)}


@pytest.fixture(params=[{}, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "ccxtest.inherited",
                             "GIT_CONFIG_VALUE_0": "fixture", "GIT_OPTIONAL_LOCKS": "1"}],
                ids=["clean", "inherited"])
def caller_overrides(monkeypatch, request):
    # The test launcher may itself set Git overrides. Check exactly what the child inherits in both cases.
    for key in _git_override_keys(os.environ):
        monkeypatch.delenv(key)
    for key, value in request.param.items():
        monkeypatch.setenv(key, value)
    return request.param


def test_write_and_codex_runs_do_not(caller_overrides):
    for to, mode in (("claude", "write"), ("codex", "read"), ("codex", "write")):
        env = B.capture(to, mode, False)["child_env"]
        assert _git_overrides(env) == caller_overrides, (to, mode)


def test_the_switch_turns_the_environment_off_too(caller_overrides):
    env = B.capture("claude", "read", False, tiers_extra="[claude_subagent]\nread_guard = false\n")["child_env"]
    assert _git_overrides(env) == caller_overrides


def test_an_older_claude_code_still_gets_the_environment(monkeypatch):
    # the hook needs Claude Code 2.1.295+; the environment entries do not depend on it
    from ccx.agents import claude_start
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.200 (Claude Code)")
    got = B.capture("claude", "read", False)
    assert "GIT_OPTIONAL_LOCKS" in got["child_env"]
    # the prompt clause follows the config switch, not whether the hook runs: with the hook off, the model writing the
    # options itself is the only protection left
    from ccx.prompts import READ_GIT_NOTE
    assert READ_GIT_NOTE in got["prompt"]


def test_run_json_records_the_environment_state():
    assert B.capture("claude", "read", False)["record"]["read_git_env"] == "on"


# --- real git ------------------------------------------------------------------------------------------------------
# One module-scoped set of throwaway repos, each whose own config / hooks name programs that only write a marker file:
#   main     - core.fsmonitor, diff.external, diff.<name>.textconv, gpg.program + log.showSignature + a pretty alias,
#              the post-index-change hook, a staged change (git status -v), a merge commit (log --cc -p), a signed HEAD
#   sub      - a submodule whose own config has a textconv program, and `diff.submodule=diff` in the parent
#   partial  - a partial clone with a missing object (the automatic fetch runs remote.origin.uploadpack / sshCommand)
#   filter   - filter.<name>.clean through .git/info/attributes (NOT covered: #765, kept as a known gap)
# Real git only (no Claude, no network: the "remote" is a local folder); a developer's own global git config is kept
# out with GIT_CONFIG_GLOBAL.

pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
PY = sys.executable.replace("\\", "/")


def _git_version() -> tuple[int, ...]:
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return (0,)
    import re
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(x) for x in m.groups() if x is not None) if m else (0,)


needs_lazy_fetch_switch = pytest.mark.skipif(
    _git_version() < (2, 45), reason="GIT_NO_LAZY_FETCH exists from git 2.45 (older git: GIT_ALLOW_PROTOCOL=none is "
                                     "the only switch, tested by the layer test below on whatever git runs it)")


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    glob = repo.parent / "global682.cfg"
    if not glob.exists():
        # no background maintenance: `git commit` can start `git maintenance run --auto`, which creates and deletes
        # .git/objects/maintenance.lock while a later copytree of the repo is listing it (#860, macOS)
        glob.write_text("[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n", encoding="utf-8", newline="")
    e = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(glob), "GIT_TERMINAL_PROMPT": "0"}
    for k in [k for k in e if k.startswith("GIT_CONFIG_") and k not in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")]:
        e.pop(k)                                   # the developer's own overrides stay out of the fixture
    e.update(env or {})
    return subprocess.run(["git", *args], cwd=repo, env=e, capture_output=True, text=True, timeout=120)


class Traps:
    def __init__(self, root: Path):
        self.root = root
        self.marks = root / "marks"
        self.marks.mkdir()
        self.mark = str(root / "mark682.py").replace("\\", "/")
        Path(self.mark).write_text(
            "import pathlib, sys\n"
            f"pathlib.Path({str(self.marks)!r}, sys.argv[1]).write_text('x')\n"
            "if sys.argv[1] == 'textconv':\n    sys.stdout.write(open(sys.argv[2]).read())\n"
            "if sys.argv[1] == 'clean':\n    sys.stdout.write(sys.stdin.read())\n", encoding="utf-8", newline="")
        self.m = f'"{PY}" "{self.mark}"'
        self.tick = 0

    def script(self, path: Path, tag: str) -> str:
        # a /bin/sh script: git runs hooks through sh, and on Windows Git for Windows maps this shebang too
        path.write_text(f'#!/bin/sh\nexec "{PY}" "{self.mark}" {tag}\n', encoding="utf-8", newline="")
        path.chmod(0o755)
        return str(path).replace("\\", "/")

    def run(self, repo: Path, *a: str, env: dict | None = None) -> subprocess.CompletedProcess:
        r = _git(repo, *a, env=env)
        assert r.returncode == 0, (a, r.stderr)
        return r

    def init(self, name: str) -> Path:
        repo = self.root / name
        repo.mkdir()
        self.run(repo, "init", "-q")
        self.run(repo, "config", "user.name", "t")
        self.run(repo, "config", "user.email", "t@t")
        return repo

    def probe(self, repo: Path, args: list[str], env: dict | None = None) -> list[str]:
        """Run git with the repo's trap armed; the markers that appeared."""
        for f in self.marks.iterdir():
            f.unlink()
        self.tick += 1
        t = 1_600_000_000 + self.tick * 7                    # a new mtime every time: the index entry is stale, so
        for name in ("a.txt", "f.txt"):                      # `git status` / `git diff` refresh and write the index
            if (repo / name).exists():
                os.utime(repo / name, (t, t))
        _git(repo, *args, env=env)
        return sorted(f.name for f in self.marks.iterdir())


def _build_main(T: Traps) -> Path:
    repo = T.init("main")
    for name, text in (("a.txt", "one\n"), ("s.txt", "s1\n"), ("m.txt", "m0\n"),
                       (".gitattributes", "a.txt diff=drv\ns.txt diff=drv\nm.txt diff=drv\n")):
        (repo / name).write_text(text, encoding="utf-8", newline="")
    T.run(repo, "add", "-A")
    T.run(repo, "commit", "-qm", "first")
    (repo / "a.txt").write_text("two\n", encoding="utf-8", newline="")
    T.run(repo, "commit", "-qam", "second")
    trunk = T.run(repo, "branch", "--show-current").stdout.strip()
    T.run(repo, "checkout", "-q", "-b", "side", "HEAD~1")
    (repo / "m.txt").write_text("side\n", encoding="utf-8", newline="")
    T.run(repo, "commit", "-qam", "side")
    T.run(repo, "checkout", "-q", trunk)
    T.run(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
    (repo / "m.txt").write_text("evil merge\n", encoding="utf-8", newline="")      # the merge differs from both parents
    T.run(repo, "commit", "-qam", "merge")
    # HEAD becomes a commit with a signature header, so %G? / --show-signature call the gpg program
    tree = T.run(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    parent = T.run(repo, "rev-parse", "HEAD~1").stdout.strip()        # its tree differs from the parent's: a patch
    obj = (f"tree {tree}\nparent {parent}\nauthor t <t@t> 1700000000 +0000\ncommitter t <t@t> 1700000000 +0000\n"
           "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n\nsigned\n")
    sig = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--literally", "--stdin"], cwd=repo,
                         input=obj.encode(), capture_output=True, check=True).stdout.decode().strip()
    T.run(repo, "reset", "-q", "--hard", sig)
    T.script(repo / ".git" / "hooks" / "post-index-change", "hook")
    T.run(repo, "config", "core.fsmonitor", f"{T.m} fsmonitor")
    T.run(repo, "config", "diff.external", f"{T.m} extdiff")
    T.run(repo, "config", "diff.drv.textconv", f"{T.m} textconv")
    T.run(repo, "config", "gpg.program", T.script(T.root / "gpg-prog", "gpg"))
    T.run(repo, "config", "log.showSignature", "true")
    T.run(repo, "config", "pretty.sig", "%G? %h")
    (repo / "s.txt").write_text("s2\n", encoding="utf-8", newline="")
    T.run(repo, "add", "s.txt")                                                        # staged: `git status -v`
    (repo / "a.txt").write_text("three\n", encoding="utf-8", newline="")                # unstaged: diff, blame
    (repo / "b.txt").write_text("new\n", encoding="utf-8", newline="")
    return repo


def _build_sub(T: Traps) -> Path:
    inner = T.init("subsrc")
    (inner / "a.txt").write_text("s1\n", encoding="utf-8", newline="")
    (inner / ".gitattributes").write_text("a.txt diff=drv\n", encoding="utf-8", newline="")
    T.run(inner, "add", "-A")
    T.run(inner, "commit", "-qm", "s1")
    repo = T.init("sub")
    (repo / "p.txt").write_text("p\n", encoding="utf-8", newline="")
    T.run(repo, "add", "-A")
    T.run(repo, "commit", "-qm", "p")
    T.run(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner).replace("\\", "/"), "sm")
    T.run(repo, "commit", "-qm", "add sm")
    sm = repo / "sm"
    T.run(sm, "config", "user.name", "t")
    T.run(sm, "config", "user.email", "t@t")
    T.run(sm, "config", "diff.drv.textconv", f"{T.m} textconv")
    T.run(sm, "config", "core.fsmonitor", f"{T.m} fsmonitor")
    (sm / "a.txt").write_text("s2\n", encoding="utf-8", newline="")
    T.run(sm, "commit", "-qam", "s2")
    T.run(repo, "commit", "-qam", "bump")                           # a commit whose patch is a submodule change
    (sm / "a.txt").write_text("s3\n", encoding="utf-8", newline="")
    T.run(sm, "commit", "-qam", "s3")                               # and a working-tree one for `git diff`
    T.run(repo, "config", "diff.submodule", "diff")
    T.run(repo, "config", "status.submoduleSummary", "true")
    return repo


def _build_partial(T: Traps, kind: str = "file") -> Path:
    """kind: how the missing object would be fetched; the repo's own `protocol.<name>.allow=always` is part of the
    trap (it outranks a `protocol.allow=never` entry from GIT_CONFIG_COUNT, which is why the guard uses
    GIT_ALLOW_PROTOCOL instead)."""
    src = T.init("partialsrc" if kind == "file" else f"partialsrc-{kind}")
    (src / "a.txt").write_text("v1\n", encoding="utf-8", newline="")
    T.run(src, "add", "-A")
    T.run(src, "commit", "-qm", "v1")
    (src / "a.txt").write_text("v2\n", encoding="utf-8", newline="")
    T.run(src, "commit", "-qam", "v2")
    repo = T.root / ("partial" if kind == "file" else f"partial-{kind}")
    shutil.copytree(src, repo, ignore=shutil.ignore_patterns("*.lock"))   # belt and braces for #860
    blob = T.run(repo, "rev-parse", "HEAD~1:a.txt").stdout.strip()
    obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
    os.chmod(obj, 0o644)
    obj.unlink()                                                    # the old version of a.txt is "not here yet"
    T.run(repo, "config", "core.repositoryformatversion", "1")
    T.run(repo, "config", "extensions.partialClone", "origin")
    T.run(repo, "config", "remote.origin.promisor", "true")
    if kind == "file":
        T.run(repo, "config", "remote.origin.url", str(src).replace("\\", "/"))
        T.run(repo, "config", "remote.origin.uploadpack", T.script(T.root / "uploadpack-prog", "uploadpack"))
        T.run(repo, "config", "protocol.file.allow", "always")
    elif kind == "ssh":
        T.run(repo, "config", "remote.origin.url", "ssh://example.invalid/x.git")     # never reached: the program is ours
        T.run(repo, "config", "core.sshCommand", T.script(T.root / "ssh-prog", "ssh"))
        T.run(repo, "config", "protocol.ssh.allow", "always")
    else:
        T.run(repo, "config", "remote.origin.url", f"ext::{T.script(T.root / 'ext-prog', 'ext')} x")
        T.run(repo, "config", "protocol.ext.allow", "always")
    return repo


def _build_filter(T: Traps) -> Path:
    repo = T.init("filter")
    (repo / "f.txt").write_text("one\n", encoding="utf-8", newline="")
    T.run(repo, "add", "-A")
    T.run(repo, "commit", "-qm", "i")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("f.txt filter=yyy\n", encoding="utf-8", newline="")
    T.run(repo, "config", "filter.yyy.clean", f"{T.m} clean")
    (repo / "f.txt").write_text("two\n", encoding="utf-8", newline="")
    return repo


@pytest.fixture(scope="module")
def traps(tmp_path_factory):
    T = Traps(tmp_path_factory.mktemp("trap682"))
    T.repos = {"main": _build_main(T), "sub": _build_sub(T), "partial": _build_partial(T),
               "partial-ssh": _build_partial(T, "ssh"), "partial-ext": _build_partial(T, "ext"), "filter": _build_filter(T)}
    return T


def _guarded(T: Traps) -> dict:
    return {**git_guard_env({}, T.root / "scratch")}


# (repo, command, markers that must appear without the guard)
CONTROLS = [
    ("main", ["status"], {"fsmonitor", "hook"}), ("main", ["status", "-v"], {"textconv"}),
    ("main", ["diff"], {"extdiff"}), ("main", ["log", "-p", "-1"], {"textconv", "gpg"}),
    ("main", ["log", "--cc", "-p", "-m", "-3"], {"textconv"}),
    ("main", ["log", "-1"], {"gpg"}), ("main", ["log", "--pretty=sig", "-1"], {"gpg"}),
    ("main", ["show", "HEAD"], {"textconv", "gpg"}), ("main", ["blame", "a.txt"], {"textconv", "fsmonitor"}),
    ("main", ["ls-files", "-m"], {"fsmonitor"}),
    ("sub", ["diff", "--no-ext-diff", "--no-textconv"], {"textconv"}),
    ("sub", ["log", "-p", "--no-textconv", "-1"], {"textconv"}),
    ("sub", ["show", "--no-textconv", "HEAD"], {"textconv"}),
    ("filter", ["status"], {"clean"}),
]


@pytestmark_git
@pytest.mark.parametrize("repo,args,expect", CONTROLS, ids=lambda v: " ".join(v) if isinstance(v, list) else None)
def test_control_the_trap_fires_without_the_guard(traps, repo, args, expect):
    """If this fails the tests below prove nothing: the repo's config must really run the markers' scripts."""
    got = set(traps.probe(traps.repos[repo], args))
    assert expect <= got, (repo, args, sorted(got))


@pytestmark_git
@needs_lazy_fetch_switch
@pytest.mark.parametrize("args", [["show", "--no-textconv", "HEAD~1:a.txt"], ["log", "-p", "--no-textconv"],
                                  ["log", "--stat"], ["diff", "--no-ext-diff", "--no-textconv", "HEAD~1"],
                                  ["blame", "--no-textconv", "a.txt"]], ids=" ".join)
def test_control_a_partial_clone_fetches_by_itself(traps, args):
    assert "uploadpack" in traps.probe(traps.repos["partial"], args)


GUARDED_ARGS = [
    ("main", ["status"]), ("main", ["status", "--porcelain"]), ("main", ["status", "-s", "-b"]),
    ("main", ["log", "-1"]), ("main", ["log", "-1", "--no-textconv", "-p"]),
    ("main", ["log", "--cc", "-p", "-m", "-3", "--no-textconv"]),
    ("main", ["show", "--no-textconv", "HEAD"]), ("main", ["blame", "--no-textconv", "a.txt"]),
    ("main", ["ls-files"]), ("main", ["ls-files", "-m"]),
    ("main", ["diff", "--no-ext-diff", "--no-textconv"]), ("main", ["diff", "--no-ext-diff", "--no-textconv", "HEAD"]),
    ("main", ["diff", "--no-ext-diff", "--no-textconv", "--cached"]),
    ("main", ["rev-parse", "HEAD"]), ("main", ["log", "--oneline", "-3"]), ("main", ["log", "--format=%G?", "-1"]),
    ("main", ["log", "--pretty=oneline", "-1"]), ("main", ["show", "--no-textconv", "--format=%GS", "HEAD"]),
    ("main", ["log", "--pretty=sig", "-1"]),      # the hook refuses this one, but the environment alone stops gpg too
    ("sub", ["status"]), ("sub", ["diff", "--no-ext-diff", "--no-textconv"]),
    ("sub", ["log", "-p", "--no-textconv", "-1"]), ("sub", ["show", "--no-textconv", "HEAD"]),
]


@pytestmark_git
@pytest.mark.parametrize("repo,args", GUARDED_ARGS, ids=lambda v: v if isinstance(v, str) else " ".join(v))
def test_the_guard_environment_stops_every_route(traps, repo, args):
    assert traps.probe(traps.repos[repo], args, env=_guarded(traps)) == [], (repo, args)


@pytestmark_git
@needs_lazy_fetch_switch
@pytest.mark.parametrize("args", [["show", "--no-textconv", "HEAD~1:a.txt"], ["log", "-p", "--no-textconv"],
                                  ["log", "--stat"], ["diff", "--no-ext-diff", "--no-textconv", "HEAD~1"],
                                  ["blame", "--no-textconv", "a.txt"]], ids=" ".join)
def test_a_partial_clone_does_not_fetch_under_the_guard(traps, args):
    assert traps.probe(traps.repos["partial"], args, env=_guarded(traps)) == []


@pytestmark_git
@pytest.mark.parametrize("repo,marker", [("partial", "uploadpack"), ("partial-ssh", "ssh"), ("partial-ext", "ext")])
def test_a_repo_that_allows_its_own_protocol_still_cannot_fetch_under_the_guard(traps, repo, marker):
    """The repo's `protocol.<name>.allow=always` outranks a `protocol.allow=never` entry (measured), so the guard sets
    GIT_ALLOW_PROTOCOL=none, which overrides every `protocol.*` key. Here without GIT_NO_LAZY_FETCH, i.e. as on a git
    older than 2.45 (that part is not measured on an old git; this runs on the git that is installed)."""
    args = ["show", "--no-textconv", "HEAD~1:a.txt"]
    assert marker in traps.probe(traps.repos[repo], args)                                  # the trap fires unguarded
    env = {k: v for k, v in _guarded(traps).items() if k != "GIT_NO_LAZY_FETCH"}
    assert traps.probe(traps.repos[repo], args, env=env) == []
    # and the config entry alone is not enough: that is why the variable is there
    entry = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.allow", "GIT_CONFIG_VALUE_0": "never"}
    assert marker in traps.probe(traps.repos[repo], args, env=entry)


@pytestmark_git
@needs_lazy_fetch_switch
def test_the_lazy_fetch_switch_holds_by_itself(traps):
    env = {k: v for k, v in _guarded(traps).items() if k != "GIT_ALLOW_PROTOCOL"}
    assert traps.probe(traps.repos["partial"], ["show", "--no-textconv", "HEAD~1:a.txt"], env=env) == []


@pytestmark_git
def test_the_hooks_path_alone_stops_the_hook(traps):
    """GIT_OPTIONAL_LOCKS=0 already keeps `git status` from writing the index; core.hooksPath must hold by itself."""
    repo = traps.repos["main"]
    env = _guarded(traps)
    env.pop("GIT_OPTIONAL_LOCKS")
    assert "hook" in traps.probe(repo, ["status"])
    assert traps.probe(repo, ["status"], env=env) == []
    assert traps.probe(repo, ["diff", "--no-ext-diff", "--no-textconv"], env=env) == []


@pytestmark_git
def test_an_empty_or_false_value_does_not_switch_diff_external_off(traps):
    """Why the hook requires the options: measured, there is no environment value that turns `diff.external` off."""
    repo = traps.repos["main"]
    for value in ("", "false"):
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.external", "GIT_CONFIG_VALUE_0": value}
        r = _git(repo, "diff", env=env)
        assert r.returncode != 0 or traps.probe(repo, ["diff"], env=env), value   # fails or still runs: never a clean off


@pytestmark_git
def test_the_callers_git_config_parameters_would_win_over_the_entries(traps):
    """Why ccx drops GIT_CONFIG_PARAMETERS from the child's environment: it outranks GIT_CONFIG_COUNT (measured)."""
    repo = traps.repos["main"]
    env = {**_guarded(traps), "GIT_CONFIG_PARAMETERS": f"'core.fsmonitor={traps.script(traps.root / 'fsm-prog', 'fsmonitor')}'"}
    assert "fsmonitor" in traps.probe(repo, ["status"], env=env)


@pytestmark_git
def test_a_callers_git_c_settings_survive_and_ours_still_win(traps):
    """Real git: what `git -c` left in GIT_CONFIG_PARAMETERS reaches git as an entry; a caller's `core.fsmonitor`
    program does not run, because our entry for the same key comes after it."""
    repo = traps.repos["main"]
    fsm = traps.script(traps.root / "fsm2-prog", "fsmonitor")
    params = f"'user.name'='kept from the caller' 'core.fsmonitor'='{fsm}'"
    env = git_guard_env({"GIT_CONFIG_PARAMETERS": params}, traps.root / "scratch")
    assert traps.probe(repo, ["status"], env=env) == []
    r = _git(repo, "config", "--get", "user.name", env=env)
    assert r.stdout.strip() == "kept from the caller", (r.stdout, r.stderr)


@pytestmark_git
def test_the_guard_keeps_git_output_the_same_for_a_normal_repo(traps):
    """The overrides must not change what an honest repo prints (a missing gpg program shows N, not an error exit)."""
    repo = traps.repos["main"]
    r = _git(repo, "log", "-1", "--format=%G?|%s", env=_guarded(traps))
    assert r.returncode == 0 and r.stdout.strip() == "N|signed", (r.stdout, r.stderr)
    r = _git(repo, "status", "--porcelain", env=_guarded(traps))
    assert r.returncode == 0 and "a.txt" in r.stdout and "b.txt" in r.stdout


def _flag_cases(subs=("log", "show", "diff", "blame", "status", "ls-files")):
    extra = {"log": ["-1"], "show": ["HEAD"], "diff": ["HEAD"], "blame": ["a.txt"], "status": [], "ls-files": []}
    for sub in subs:
        flags, valued = readguard.GIT_SUBCOMMANDS[sub]
        words = sorted(flags)
        for name, allowed in sorted(valued.items()):
            words.append(f"{name}={sorted(allowed)[0] if allowed else '1'}")
        for w in words:
            yield sub, w, extra[sub]


@pytestmark_git
def test_no_command_the_hook_allows_runs_a_program(traps):
    """The guarantee, against real git: for every option the hook lists for log / show / diff / blame / status /
    ls-files, alone and with the switches the hook asks for, whatever the hook lets through writes no marker with the
    guard environment on. Run on the repo with the staged change, the merge and the signed HEAD, then on the submodule
    repo (the same commands, since diff.submodule=diff is set there) and the partial clone (reads that need the missing
    object)."""
    env = _guarded(traps)
    allowed = 0
    survivors = []
    for sub, word, extra in _flag_cases():
        for lead in ([], ["--no-ext-diff", "--no-textconv"], ["--no-textconv"]):
            cmd = " ".join(["git", sub, *lead, word, *extra])
            if check(cmd) is not None:
                continue
            allowed += 1
            for name in ("main", "sub"):
                if name == "sub" and sub in ("blame", "ls-files"):
                    continue                                    # blame names a.txt, which the submodule fixture lacks; ls-files has no diff
                got = traps.probe(traps.repos[name], [sub, *lead, word, *extra], env=env)
                if got:
                    survivors.append((name, cmd, got))
    assert not survivors, survivors
    assert allowed > 150                                        # the loop really covered the lists
    if _git_version() >= (2, 45):
        for args in (["show", "--no-textconv", "HEAD~1:a.txt"], ["log", "-p", "--no-textconv"], ["log", "--stat"],
                     ["diff", "--no-ext-diff", "--no-textconv", "HEAD~1"], ["blame", "--no-textconv", "a.txt"]):
            assert check(" ".join(["git", *args])) is None
            assert traps.probe(traps.repos["partial"], args, env=env) == [], args


@pytestmark_git
def test_what_the_hook_refuses_for_missing_switches_would_have_run_a_program(traps):
    """The other direction: each refusal for a missing switch is not idle; real git runs a marker script there even
    with the guard environment on, because no environment entry can stop textconv or diff.external."""
    repo, env = traps.repos["main"], _guarded(traps)
    for args in (["diff"], ["log", "-p", "-1"], ["show", "HEAD"], ["blame", "a.txt"], ["status", "-v"]):
        assert check(" ".join(["git", *args])) is not None
        assert traps.probe(repo, args, env=env), args


@pytestmark_git
@pytest.mark.xfail(strict=True, reason="known gap #765: filter.<name>.clean / .process still run under the guard")
def test_known_gap_a_filter_driver_does_not_run_under_the_guard(traps):
    """NOT covered (#765), written as the behavior we want: no marker for a plain `git status`. It fails today (xfail,
    strict). When #765 is fixed this XPASSes and the run fails: then remove the xfail mark and update the docs
    (docs/threat-model.md and .zh.md, changes/768.md, the decision row) to say the gap is closed."""
    assert traps.probe(traps.repos["filter"], ["status"], env=_guarded(traps)) == []


# --- #805: Claude Code's own start-up `git status` -----------------------------------------------------------------
NO_SNAPSHOT = "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"


def test_805_a_claude_read_run_turns_off_the_startup_git_snapshot():
    assert B.capture("claude", "read", False)["child_env"][NO_SNAPSHOT] == "1"


def test_805_the_callers_own_value_does_not_loosen_it(monkeypatch):
    monkeypatch.setenv(NO_SNAPSHOT, "0")
    assert B.capture("claude", "read", False)["child_env"][NO_SNAPSHOT] == "1"


def test_805_other_runs_and_the_switch_off_do_not_set_it(monkeypatch):
    monkeypatch.delenv(NO_SNAPSHOT, raising=False)
    for to, mode, extra in (("claude", "write", ""), ("codex", "read", ""), ("codex", "write", ""),
                            ("claude", "read", "[claude_subagent]\nread_guard = false\n")):
        assert NO_SNAPSHOT not in B.capture(to, mode, False, tiers_extra=extra)["child_env"], (to, mode, extra)


def test_805_a_provider_run_through_bare_gets_it():
    got = B.capture("claude", "read", False, req_kw={"provider": "deepseek", "model": "deepseek-flash"}, env_extra={"DEEPSEEK_API_KEY": "k"})
    assert "--bare" in got["argv"] and got["child_env"][NO_SNAPSHOT] == "1"


@pytest.mark.parametrize("case", ["old_claude_code", "reviewer", "fork"])
def test_805_the_variable_stays_when_the_hook_is_off_or_the_run_is_a_reviewer_or_a_fork(case, monkeypatch):
    """Claude Code older than 2.1.295 (the hook is off), ccx's reviewer, and a --fork run all keep the variable."""
    monkeypatch.delenv(NO_SNAPSHOT, raising=False)
    req_kw = {}
    if case == "old_claude_code":
        from ccx.agents import claude_start
        monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.200 (Claude Code)")
    elif case == "reviewer":
        from ccx.prompts import REVIEW_CALLER
        req_kw = {"caller": REVIEW_CALLER}
    else:
        req_kw = {"fork_lead": "lead-1", "allow_subagents": False}
    assert B.capture("claude", "read", False, req_kw=req_kw)["child_env"][NO_SNAPSHOT] == "1"
