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
        glob.write_text("", encoding="utf-8", newline="")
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
        for name in ("a.txt", "f.txt", "sm/f.txt", "nested/f.txt", "wt/f.txt", "../tw-wt/f.txt"):   # `git status` / `git diff` refresh and write the index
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
    shutil.copytree(src, repo)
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


def _build_filter(T: Traps, name: str = "filter", source: str = "info", drivers: tuple[str, ...] = ("clean",),
                  required: bool = False, driver_name: str = "yyy") -> Path:
    """#765: a repo whose `f.txt` carries `filter=<driver_name>` (attribute from `source`: `.git/info/attributes`,
    a `.gitattributes` in the work tree, or the file `core.attributesFile` names) and whose config gives the driver
    programs that only write a marker (`clean` / `smudge` / `process`; `required=true` makes git fail when a program
    does). The work tree file differs from the index, so git has to run the clean filter to compare them."""
    repo = T.init(name)
    (repo / "f.txt").write_text("one\n", encoding="utf-8", newline="")
    T.run(repo, "add", "-A")
    T.run(repo, "commit", "-qm", "i")
    line = f"f.txt filter={driver_name}\n"
    if source == "info":
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "attributes").write_text(line, encoding="utf-8", newline="")
    elif source == "gitattributes":
        (repo / ".gitattributes").write_text(line, encoding="utf-8", newline="")
    else:
        assert source == "global"
        attrs = repo.parent / f"attrs-{name}"
        attrs.write_text(line, encoding="utf-8", newline="")
        T.run(repo, "config", "core.attributesFile", str(attrs).replace("\\", "/"))
    for d in drivers:
        T.run(repo, "config", f"filter.{driver_name}.{d}", f"{T.m} {d}")
    if required:
        T.run(repo, "config", f"filter.{driver_name}.required", "true")
    (repo / "f.txt").write_text("two\n", encoding="utf-8", newline="")
    return repo


def _build_gitlink_filter(T: Traps, name: str, kind: str) -> Path:
    """#765 review: the driver is defined by a repository INSIDE the task repo (a submodule, or a nested repo that
    `git add` recorded as a gitlink without a `.gitmodules`), not by the task repo's own config. A same-size change
    in `<sub>/f.txt` makes the child process that the parent's `git status` / `git diff` starts for it run the clean
    program. Returns the parent."""
    sub = "sm" if kind == "submodule" else "nested"
    src = T.init(f"{name}-src") if kind == "submodule" else None
    parent = T.init(name)
    if kind == "submodule":
        (src / "f.txt").write_text("one\n", encoding="utf-8", newline="")
        T.run(src, "add", "-A")
        T.run(src, "commit", "-qm", "i")
        T.run(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(src).replace("\\", "/"), sub)
    else:
        inner = parent / sub
        inner.mkdir()
        T.run(inner, "init", "-q")
        T.run(inner, "config", "user.name", "t")
        T.run(inner, "config", "user.email", "t@t")
        (inner / "f.txt").write_text("one\n", encoding="utf-8", newline="")
        T.run(inner, "add", "-A")
        T.run(inner, "commit", "-qm", "i")
        T.run(parent, "add", sub)                      # a gitlink, no .gitmodules
    T.run(parent, "commit", "-qm", "p")
    gitdir = Path(T.run(parent / sub, "rev-parse", "--absolute-git-dir").stdout.strip())
    (gitdir / "info").mkdir(exist_ok=True)
    (gitdir / "info" / "attributes").write_text("f.txt filter=subf\n", encoding="utf-8", newline="")
    T.run(parent / sub, "config", "filter.subf.clean", f"{T.m} clean")
    (parent / sub / "f.txt").write_text("two\n", encoding="utf-8", newline="")
    return parent


def _build_worktree_redirect(T: Traps, name: str, kind: str) -> Path:
    """#765 second review: the repository's `core.worktree` names ANOTHER folder (`wt/`, or `tw-wt/` beside the repo),
    which holds a same-size `f.txt` that differs from the index. `git` starts in the repository folder (the task
    folder, or the gitlink's folder `nest/`) and reads that repository's config, but `--show-toplevel` answers with
    the other folder, which belongs to a different repository (or none). `kind`: `nested` (a gitlink whose repo does
    this) or `task` (the task folder's own repo does)."""
    if kind == "nested":
        parent = T.init(name)
        inner = parent / "nest"
        inner.mkdir()
        wt = parent / "wt"
        wt.mkdir()
        T.run(inner, "init", "-q")
        T.run(inner, "config", "user.name", "t")
        T.run(inner, "config", "user.email", "t@t")
        (inner / "f.txt").write_text("one\n", encoding="utf-8", newline="")
        T.run(inner, "add", "f.txt")
        T.run(inner, "commit", "-qm", "i")
        T.run(parent, "add", "nest")
        T.run(parent, "commit", "-qm", "p")
        repo_dir = inner
    else:
        parent = T.init(name)
        wt = T.root / "tw-wt"
        wt.mkdir()
        (parent / "f.txt").write_text("one\n", encoding="utf-8", newline="")
        T.run(parent, "add", "f.txt")
        T.run(parent, "commit", "-qm", "i")
        repo_dir = parent
    (wt / "f.txt").write_text("two\n", encoding="utf-8", newline="")
    (repo_dir / ".git" / "info").mkdir(exist_ok=True)
    (repo_dir / ".git" / "info" / "attributes").write_text("f.txt filter=w3\n", encoding="utf-8", newline="")
    T.run(repo_dir, "config", "filter.w3.clean", f"{T.m} clean")
    T.run(repo_dir, "config", "core.worktree", str(wt).replace("\\", "/"))
    if kind == "task":
        (parent / "f.txt").unlink()                    # the repo's own folder holds no work tree files any more
    return parent


def _build_fsmonitor_trap(T: Traps, name: str, kind: str) -> Path:
    """#765 second review: ccx's OWN scan must not run the repository's `core.fsmonitor` (`git ls-files` does).
    `plain`: the task repo's config names it; `submodule`: only the submodule's own config does."""
    if kind == "plain":
        repo = T.init(name)
        (repo / "f.txt").write_text("one\n", encoding="utf-8", newline="")
        T.run(repo, "add", "-A")
        T.run(repo, "commit", "-qm", "i")
        T.run(repo, "config", "core.fsmonitor", T.script(T.root / f"fsm-{name}", "fsmonitor"))
        return repo
    src = T.init(f"{name}-src")
    (src / "f.txt").write_text("one\n", encoding="utf-8", newline="")
    T.run(src, "add", "-A")
    T.run(src, "commit", "-qm", "i")
    parent = T.init(name)
    T.run(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(src).replace("\\", "/"), "sm")
    T.run(parent, "commit", "-qm", "p")
    T.run(parent / "sm", "config", "core.fsmonitor", T.script(T.root / f"fsm-{name}", "fsmonitor"))
    return parent


def _build_bytes_name_filter(T: Traps, name: str) -> Path:
    """#765 review: a driver name that is not UTF-8 (bytes ff): it cannot be written into an environment entry."""
    repo = _build_filter(T, name, driver_name="ZZZNAME")
    cfg = repo / ".git" / "config"
    cfg.write_bytes(cfg.read_bytes().replace(b'"ZZZNAME"', b'"\xff"'))
    attrs = repo / ".git" / "info" / "attributes"
    attrs.write_bytes(b"f.txt filter=\xff\n")
    return repo


# name -> (source of the attribute, drivers, required): every route #765 measured, plus the ones that decide whether
# an empty program is enough (`required=true` makes git fail on one) and the dotted / mixed-case names
FILTER_REPOS = {
    "filter": ("info", ("clean",), False), "filter-info-process": ("info", ("process",), False),
    "filter-gitattributes-clean": ("gitattributes", ("clean",), False),
    "filter-gitattributes-process": ("gitattributes", ("process",), False),
    "filter-global-clean": ("global", ("clean",), False), "filter-global-process": ("global", ("process",), False),
    "filter-all-three": ("info", ("clean", "smudge", "process"), False),
    "filter-required-clean": ("info", ("clean",), True), "filter-required-process": ("gitattributes", ("process",), True),
}


@pytest.fixture(scope="module")
def traps(tmp_path_factory):
    T = Traps(tmp_path_factory.mktemp("trap682"))
    T.repos = {"main": _build_main(T), "sub": _build_sub(T), "partial": _build_partial(T),
               "partial-ssh": _build_partial(T, "ssh"), "partial-ext": _build_partial(T, "ext"),
               **{n: _build_filter(T, n, *spec) for n, spec in FILTER_REPOS.items()}}
    T.repos["filter-dotted"] = _build_filter(T, "filter-dotted", driver_name="My.Drv")
    T.repos["filter-unicode"] = _build_filter(T, "filter-unicode", driver_name="spät")
    T.repos["filter-empty"] = _build_filter(T, "filter-empty", driver_name="")
    T.repos["filter-submodule"] = _build_gitlink_filter(T, "filter-submodule", "submodule")
    T.repos["filter-nested"] = _build_gitlink_filter(T, "filter-nested", "nested")
    T.repos["filter-bytes"] = _build_bytes_name_filter(T, "filter-bytes")
    T.repos["redirect-nested"] = _build_worktree_redirect(T, "redirect-nested", "nested")
    T.repos["redirect-task"] = _build_worktree_redirect(T, "redirect-task", "task")
    T.repos["fsm-plain"] = _build_fsmonitor_trap(T, "fsm-plain", "plain")
    T.repos["fsm-submodule"] = _build_fsmonitor_trap(T, "fsm-submodule", "submodule")
    return T


def _guarded(T: Traps) -> dict:
    return {**git_guard_env({}, T.root / "scratch")}


def _guarded_for(T: Traps, repo: Path, **kw) -> dict:
    """The environment ccx gives a read-mode run started in `repo`: the filter names are read from its config first
    (what ccx/delegate.py does). The scan sees the same git config as the fixture's other git calls."""
    from ccx.gitfilters import scan_filter_names
    names, bad = scan_filter_names(repo, _scan_env(T), T.root / "scratch")
    assert not bad, bad
    return {**git_guard_env({}, T.root / "scratch", names), **kw}


def _scan_env(T: Traps) -> dict:
    """The fixture's own git environment (no system or developer global config), for ccx's scan of a repo."""
    e = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(T.root / "global682.cfg")}
    for k in [k for k in e if k.startswith("GIT_CONFIG_") and k not in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")]:
        e.pop(k)
    return e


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
    ("filter-dotted", ["status"], {"clean"}), ("filter-empty", ["status"], {"clean"}),
    ("filter-bytes", ["status"], {"clean"}),
    *[(r, args, {"clean"}) for r in ("redirect-nested", "redirect-task")
      for args in (["status"], ["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"])],
    *[(r, args, {"clean"}) for r in ("filter-submodule", "filter-nested")
      for args in (["status"], ["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"])],
    ("filter-unicode", ["status"], {"clean"}),
    # #765: every filter route measured: the attribute from each of the three sources, `clean` and `process` (`smudge`
    # never runs under the commands the hook allows: it is in the repos only to show that), `required=true`
    # (`process` takes precedence over `clean` when both are set: only `process` runs)
    *[(n, ["status"], {"process"} if "process" in spec[1] else {"clean"}) for n, spec in FILTER_REPOS.items()],
    *[("filter", args, {"clean"}) for args in (["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"],
                                               ["diff", "--no-ext-diff", "--no-textconv", "HEAD"],
                                               ["diff", "--no-ext-diff", "--no-textconv", "--stat"],
                                               ["blame", "--no-textconv", "f.txt"], ["ls-files", "-m"])],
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




# --- #765: filter drivers (`filter.<name>.clean` / `.process`) --------------------------------------------------------
# No environment value switches filters off as a whole, but an entry for each driver NAME outranks the repo config, and
# ccx reads the names from the repo config before the run (ccx/gitfilters.py). Measured with the scripts above.

FILTER_ALL = [*FILTER_REPOS, "filter-dotted", "filter-unicode", "filter-empty", "filter-submodule", "filter-nested"]
FILTER_COMMANDS = [["status"], ["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"],
                   ["diff", "--no-ext-diff", "--no-textconv", "HEAD"], ["diff", "--no-ext-diff", "--no-textconv", "--stat"],
                   ["blame", "--no-textconv", "f.txt"], ["ls-files", "-m"], ["log", "-p", "--no-textconv", "-1"],
                   ["show", "--no-textconv", "HEAD"]]


@pytestmark_git
@pytest.mark.parametrize("repo", FILTER_ALL)
def test_filter_drivers_do_not_run_under_the_guard(traps, repo):
    """For every attribute source, every driver kind and `required=true`: with the names switched off, no command the
    hook lets through runs a program, and none of them fails."""
    env = _guarded_for(traps, traps.repos[repo])
    for args in FILTER_COMMANDS:
        if args[0] == "blame" and repo in ("filter-submodule", "filter-nested"):
            continue                                  # these two repos have no f.txt at the top
        assert check(" ".join(["git", *args])) is None, args
        got = traps.probe(traps.repos[repo], args, env=env)
        assert got == [], (repo, args, got)
        r = _git(traps.repos[repo], *args, env=env)
        assert r.returncode == 0, (repo, args, r.stderr)


@pytestmark_git
@pytest.mark.parametrize("repo", FILTER_ALL)
def test_the_names_are_what_stops_a_filter(traps, repo):
    """The control: the same guard environment WITHOUT the names (the state before #765) leaves the driver running. If
    this ever stops holding, the test above proves nothing."""
    got = traps.probe(traps.repos[repo], ["status"], env=_guarded(traps))
    assert got, repo
    assert set(got) <= {"clean", "process"}


@pytestmark_git
def test_no_command_the_hook_allows_runs_a_filter(traps):
    """Every option the hook lists for the commands that look at the work tree (status, diff, blame, ls-files), alone
    and with the switches the hook asks for, on a clean-driver repo, a process-driver repo behind a
    `core.attributesFile` and a `required=true` repo: no marker."""
    extra = {"diff": ["HEAD"], "blame": ["f.txt"], "status": [], "ls-files": []}
    allowed, survivors = 0, []
    for name in ("filter", "filter-global-process", "filter-required-clean"):
        env = _guarded_for(traps, traps.repos[name])
        for sub, word, _ in _flag_cases(("status", "diff", "blame", "ls-files")):
            for lead in ([], ["--no-ext-diff", "--no-textconv"], ["--no-textconv"]):
                args = [sub, *lead, word, *extra[sub]]
                if check(" ".join(["git", *args])) is not None:
                    continue
                allowed += 1
                got = traps.probe(traps.repos[name], args, env=env)
                if got:
                    survivors.append((name, args, got))
    assert not survivors, survivors
    assert allowed > 100                                          # the loop really covered the lists


@pytestmark_git
def test_an_empty_program_alone_breaks_a_required_filter(traps):
    """Why `required` is set to false too: with `required=true` left as the repo has it, an empty program makes every
    command fail (git: "clean filter 'yyy' failed"), which would break the sub-agent's git instead of protecting it."""
    repo = traps.repos["filter-required-clean"]
    entries = [("filter.yyy.clean", ""), ("filter.yyy.smudge", ""), ("filter.yyy.process", "")]
    env = {"GIT_CONFIG_COUNT": str(len(entries))}
    for i, (k, v) in enumerate(entries):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
    r = _git(repo, "status", env=env)
    assert r.returncode != 0 and "filter" in r.stderr, (r.returncode, r.stderr)


@pytestmark_git
def test_switching_filters_off_keeps_git_output_the_same_otherwise(traps):
    repo = traps.repos["filter"]
    r = _git(repo, "status", "--porcelain", env=_guarded_for(traps, repo))
    assert r.returncode == 0 and r.stdout.strip() == "M f.txt", (r.stdout, r.stderr)


# the scan itself

@pytestmark_git
def test_the_scan_lists_repo_level_drivers_only(traps, tmp_path):
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter"]
    inc = tmp_path / "inc.cfg"
    _git(repo, "config", "-f", str(inc), "filter.included.clean", "prog")
    _git(repo, "config", "include.path", str(inc).replace("\\", "/"))
    _git(repo, "config", "extensions.worktreeConfig", "true")
    _git(repo, "config", "--worktree", "filter.fromworktree.process", "prog")
    _git(repo, "config", "filter.onlyrequired.required", "true")             # no program: nothing to switch off
    _git(repo, "config", "filter.A.B.c.smudge", "prog")                        # a dotted, mixed-case name
    env = _scan_env(traps)
    glob = Path(env["GIT_CONFIG_GLOBAL"])
    old = glob.read_text(encoding="utf-8")
    try:
        glob.write_text('[filter "lfs"]\n\tclean = git-lfs clean -- %f\n\tprocess = git-lfs filter-process\n',
                        encoding="utf-8", newline="")
        names, bad = scan_filter_names(repo, env, tmp_path / "scratch")
    finally:
        glob.write_text(old, encoding="utf-8", newline="")
        for key in ("include.path", "extensions.worktreeConfig", "filter.onlyrequired.required", "filter.A.B.c.smudge"):
            _git(repo, "config", "--unset", key)
        _git(repo, "config", "--worktree", "--unset", "filter.fromworktree.process")
    assert bad == []
    assert sorted(names) == sorted(["yyy", "included", "fromworktree", "A.B.c"]), names      # lfs is yours: left alone


def test_the_scan_finds_nothing_outside_a_repository(tmp_path):
    from ccx.gitfilters import scan_filter_names
    if shutil.which("git") is None:
        pytest.skip("needs git")
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    assert scan_filter_names(tmp_path, env, tmp_path / "scratch") == ([], [])


def test_the_scan_says_so_when_it_cannot_read_the_config(tmp_path):
    from ccx.gitfilters import scan_filter_names
    if shutil.which("git") is None:
        pytest.skip("needs git")
    names, bad = scan_filter_names(tmp_path / "missing", dict(os.environ), tmp_path / "scratch")
    assert names == [] and len(bad) == 1 and "could not run git" in bad[0], bad


def test_the_scan_parser_reads_the_scoped_output():
    from ccx.gitfilters import _parse
    scoped = ("global\x00filter.g.clean\nx\x00local\x00core.bare\nfalse\x00local\x00filter.a.b.clean\nprog\x00"
              "worktree\x00filter.w.process\nprog\x00local\x00filter.v.required\ntrue\x00local\x00filter.nl\x00"
              "local\x00filter..clean\nprog\x00local\x00filter.clean\nx\x00local\x00filter.\ufffd.clean\nprog\x00"
              "local\x00filter.q\x01.smudge\nprog\x00")
    names, bad = _parse(scoped)
    assert names == ["a.b", "w", "", "q\x01"] and bad == ["\\ufffd"], (names, bad)    # empty name counts; filter.clean does not


def test_filter_names_become_four_entries_after_the_ones_the_caller_has(tmp_path):
    base = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "a"}
    env = {**base, **git_guard_env(base, tmp_path, ["yyy", "A.B"])}
    pairs = _pairs(env)
    for name in ("yyy", "A.B"):
        assert [pairs[f"filter.{name}.{v}"] for v in ("clean", "smudge", "process", "required")] == ["", "", "", "false"]
    assert pairs["user.name"] == "a" and pairs["core.fsmonitor"] == "false"
    assert int(env["GIT_CONFIG_COUNT"]) == len(_pairs(git_guard_env({}, tmp_path))) + 1 + 8
    assert git_guard_env({}, tmp_path) == git_guard_env({}, tmp_path, [])        # no names: byte for byte as before


# what a read-mode run records and says (no real git config is read from the user's folder here: a minimal `.git`)

MINI_GIT = {".git/HEAD": "ref: refs/heads/main\n", ".git/objects/info/.keep": "", ".git/refs/heads/.keep": "",
            ".git/config": '[core]\n\trepositoryformatversion = 0\n[filter "yyy"]\n\tclean = prog\n'
                           '[filter "My.Drv"]\n\tprocess = prog\n'}


@pytestmark_git
def test_a_read_run_switches_the_folders_filters_off_and_records_it():
    got = B.capture("claude", "read", False, files=MINI_GIT)
    pairs = _pairs(got["child_env"])
    assert pairs["filter.yyy.clean"] == "" and pairs["filter.My.Drv.process"] == "" and pairs["filter.yyy.required"] == "false"
    assert got["record"]["read_git_filters"] == "switched off: yyy, My.Drv"
    assert got["record"]["read_git_env"] == "on"


@pytestmark_git
def test_a_folder_without_filters_gets_no_filter_entries():
    got = B.capture("claude", "read", False)
    assert not any(k.startswith("filter.") for k in _pairs(got["child_env"]))
    assert got["record"]["read_git_filters"] == "none defined in the repo, its submodules or nested repos"


@pytest.mark.parametrize("bad", [["reading the git configuration failed (git exit 128: boom)"],
                                 ["filter name(s) that cannot be written into an environment entry: \\xff"]])
def test_a_scan_that_cannot_finish_stops_the_run_and_says_why(monkeypatch, bad):
    """Fail closed (review of #792): a filter program that could not be switched off is not warned about and then
    run: the read-mode attempt does not start, run.json says `refused: ...`, and the error names the two ways out."""
    from ccx import delegate, gitfilters
    monkeypatch.setattr(gitfilters, "scan_filter_names", lambda cwd, env, scratch: (["yyy"], list(bad)))
    records = []
    real = delegate._write_record
    monkeypatch.setattr(delegate, "_write_record", lambda run_dir, rec: (records.append(dict(rec)), real(run_dir, rec))[1])
    with pytest.raises(ValueError) as e:
        B.capture("claude", "read", False)
    msg = str(e.value)
    assert bad[0] in msg and "Codex read-only run" in msg and "[claude_subagent] read_guard = false" in msg, msg
    last = [r for r in records if r.get("read_git_filters")][-1]
    assert last["read_git_filters"] == f"refused: {bad[0]}" and last["ok"] is False and last["kind"] == "error"


def test_the_switch_turns_the_filter_entries_off_too():
    got = B.capture("claude", "read", False, files=MINI_GIT, tiers_extra="[claude_subagent]\nread_guard = false\n")
    assert not any(k.startswith("GIT_CONFIG_KEY_") for k in got["child_env"])
    assert got["record"]["read_git_filters"] == "off: [claude_subagent] read_guard = false"


def test_write_and_codex_runs_do_not_scan_for_filters():
    for to, mode in (("claude", "write"), ("codex", "read")):
        got = B.capture(to, mode, False, files=MINI_GIT)
        assert "read_git_filters" not in got["record"], (to, mode)
        assert not any(k.startswith("GIT_CONFIG_KEY_") for k in got["child_env"])


# --- review of #792: three routes the first version let through ------------------------------------------------------

@pytestmark_git
@pytest.mark.parametrize("repo", ["filter-submodule", "filter-nested"])
def test_a_submodules_or_nested_repos_filter_is_switched_off_with_the_parents(traps, repo):
    """The driver is defined inside the submodule's (or nested repo's) own config; the parent's `git status` / `git diff`
    start a child process for it, which inherits the GIT_CONFIG_* entries. The scan finds the name through the index's
    gitlinks (mode 160000), with or without a `.gitmodules`. The control (names left out) is in CONTROLS above."""
    from ccx.gitfilters import scan_filter_names
    names, bad = scan_filter_names(traps.repos[repo], _scan_env(traps), traps.root / "scratch")
    assert names == ["subf"] and bad == [], (names, bad)
    env = _guarded_for(traps, traps.repos[repo])
    for args in (["status"], ["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"],
                 ["diff", "--no-ext-diff", "--no-textconv", "--stat"], ["ls-files", "-m"]):
        got = traps.probe(traps.repos[repo], args, env=env)
        assert got == [], (repo, args, got)
    assert traps.probe(traps.repos[repo], ["status"], env=_guarded(traps)) == ["clean"]        # without the sub's names


@pytestmark_git
def test_a_submodule_that_is_not_checked_out_is_skipped_and_a_gitlink_loop_is_not_followed(traps, tmp_path):
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter-submodule"]
    sm = repo / "sm"
    hidden = tmp_path / "sm-hidden"
    sm.rename(hidden)
    try:
        sm.mkdir()                                              # a gitlink whose folder is empty: no repository to run in
        assert scan_filter_names(repo, _scan_env(traps), traps.root / "scratch") == ([], [])
    finally:
        sm.rmdir()
        hidden.rename(sm)


@pytestmark_git
def test_an_empty_driver_name_is_switched_off(traps):
    """`[filter ""]` with a `filter=` attribute: the key is `filter..clean`, which git accepts as an entry."""
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter-empty"]
    assert scan_filter_names(repo, _scan_env(traps), traps.root / "scratch") == ([""], [])
    env = _guarded_for(traps, repo)
    assert _pairs(env)["filter..clean"] == "" and _pairs(env)["filter..required"] == "false"
    for args in FILTER_COMMANDS:
        assert traps.probe(repo, args, env=env) == [], args
    assert traps.probe(repo, ["status"], env=_guarded(traps)) == ["clean"]


@pytestmark_git
def test_a_driver_name_that_cannot_be_an_entry_is_reported_not_skipped(traps):
    """A non-UTF-8 name: the driver runs under the guard (the control), so the scan must say it cannot be switched
    off, which makes ccx refuse to start the run (test_a_scan_that_cannot_finish_stops_the_run_and_says_why)."""
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter-bytes"]
    names, bad = scan_filter_names(repo, _scan_env(traps), traps.root / "scratch")
    assert names == [] and len(bad) == 1 and "cannot be written into an environment entry" in bad[0], (names, bad)
    assert traps.probe(repo, ["status"], env=_guarded(traps)) == ["clean"]                      # nothing stops it


def test_the_scan_has_no_old_git_fallback():
    """`git config --local --list` (the fallback of the first version) missed `config.worktree` and was never run on a
    real git: removed; a git that rejects `--show-scope` (before 2.26) makes the scan fail and the run refuse."""
    import inspect
    from ccx import gitfilters
    assert "--local" not in inspect.getsource(gitfilters)


# --- second review of #792 ---------------------------------------------------------------------------------------------

@pytestmark_git
@pytest.mark.parametrize("repo", ["fsm-plain", "fsm-submodule"])
def test_the_scan_itself_runs_no_program_the_repository_names(traps, repo):
    """`git ls-files` refreshes the index and runs `core.fsmonitor`: the scan runs in ccx's own process, before the
    sub-agent starts, so every git call of the scan carries the guard entries. Control first: the bare call fires."""
    from ccx.gitfilters import scan_filter_names
    top = traps.repos[repo]
    where = top if repo == "fsm-plain" else top / "sm"
    assert traps.probe(where, ["ls-files", "-s"]) == ["fsmonitor"]                       # the call the scan makes
    for f in traps.marks.iterdir():
        f.unlink()
    assert scan_filter_names(top, _scan_env(traps), traps.root / "scratch") == ([], [])
    assert sorted(f.name for f in traps.marks.iterdir()) == []


@pytestmark_git
@pytest.mark.parametrize("repo,expect", [("redirect-nested", "w3"), ("redirect-task", "w3")])
def test_a_repository_whose_core_worktree_names_another_folder_is_read_where_git_starts(traps, repo, expect):
    """The control is in CONTROLS (the trap fires for status, status --porcelain and diff). The scan must read the
    config in the folder git starts in, not in `--show-toplevel`'s answer (the other folder)."""
    from ccx.gitfilters import scan_filter_names
    top = traps.repos[repo]
    names, bad = scan_filter_names(top, _scan_env(traps), traps.root / "scratch")
    assert names == [expect] and bad == [], (names, bad)
    env = _guarded_for(traps, top)
    for args in (["status"], ["status", "--porcelain"], ["diff", "--no-ext-diff", "--no-textconv"],
                 ["diff", "--no-ext-diff", "--no-textconv", "--stat"], ["ls-files", "-m"]):
        assert traps.probe(top, args, env=env) == [], (repo, args)
    assert traps.probe(top, ["status"], env=_guarded(traps)) == ["clean"]               # the names are what stops it


def test_the_scan_has_a_total_time_limit(monkeypatch, tmp_path):
    """300 gitlinks took about 20 seconds in the review; the whole scan has one limit, and going over it refuses the run."""
    from ccx import gitfilters
    if shutil.which("git") is None:
        pytest.skip("needs git")
    monkeypatch.setattr(gitfilters, "SCAN_TOTAL_S", 0.0)
    names, bad = gitfilters.scan_filter_names(tmp_path, dict(os.environ), tmp_path / "scratch")
    assert names == [] and bad == ["the scan took longer than 0 seconds"], bad


def test_a_git_before_2_26_is_named_in_the_reason(monkeypatch, tmp_path):
    from ccx import gitfilters

    class R:
        def __init__(self, rc, out=b"", err=b""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def fake(self, argv, cwd, child=False):
        return R(0, f"{tmp_path}\n{tmp_path / '.git'}\n".encode()) if argv[0] == "rev-parse" else R(129, b"", b"unknown option")
    monkeypatch.setattr(gitfilters._Scan, "run", fake)
    monkeypatch.setattr(gitfilters, "find_git", lambda env: "git")
    names, bad = gitfilters.scan_filter_names(tmp_path, {}, tmp_path / "scratch")
    assert names == [] and bad == ["git older than 2.26 (no --show-scope)"], bad


def test_the_scan_runs_once_per_run_not_once_per_attempt(monkeypatch):
    from ccx import gitfilters
    calls = []
    monkeypatch.setattr(gitfilters, "scan_filter_names", lambda cwd, env, scratch: (calls.append(1), ([], []))[1])
    got = B.capture("claude", "read", False, results=[{"_kind": "model"}, {"status": "done", "summary": "ok"}])
    assert len(got["attempts_argv"]) == 2 and len(calls) == 1, (len(got["attempts_argv"]), calls)   # two Claude attempts, one scan


# --- third review of #792: where the scan and the sub-agent's git saw different things ------------------------------
# Each test: the scan must find the name (it found none before the fix), and the control shows that the sub-agent's
# git, in the environment ccx gives it WITHOUT that name, runs the filter.

GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")


def _sub_agent_env(T: Traps, caller: dict, names=()) -> dict:
    """What ccx/delegate.py gives a read-mode sub-agent whose caller's environment has `caller` on top of the
    fixture's git environment: the guard entries (after the caller's own, `git -c` turned into entries), without
    GIT_CONFIG_PARAMETERS."""
    base = {**_scan_env(T), **caller}
    env = {k: v for k, v in base.items() if k != "GIT_CONFIG_PARAMETERS"}
    env.update(git_guard_env(base, T.root / "scratch", names))
    return env


def _probe_exact(T: Traps, repo: Path, args: list[str], env: dict) -> list[str]:
    """Like Traps.probe, but `env` is the whole environment (Traps.probe drops every GIT_CONFIG_* of its own)."""
    for f in T.marks.iterdir():
        f.unlink()
    T.tick += 1
    t = 1_600_000_000 + T.tick * 7
    for name in ("f.txt", "sm/f.txt", "nested/f.txt"):
        if (repo / name).exists():
            os.utime(repo / name, (t, t))
    subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, timeout=120)
    return sorted(f.name for f in T.marks.iterdir())


@pytestmark_git
@pytest.mark.parametrize("no_default", [None, "1"], ids=["cwd-searched", "NoDefaultCurrentDirectoryInExePath"])
def test_no_git_on_ccxs_path_refuses_although_the_sub_agents_shell_finds_one(traps, monkeypatch, no_default):
    """Must-fix 1: with git only in Git Bash ("Use Git from Git Bash only"), ccx's PATH has no git while the
    sub-agent's Bash finds /mingw64/bin/git, so "no git for ccx" is not "no git for the sub-agent". The scan refuses
    (it said `([], [])` before). The Claude session sets NoDefaultCurrentDirectoryInExePath, a user's terminal does not:
    both, since the lookup must not depend on it."""
    from ccx import gitfilters
    repo = traps.repos["filter"]
    if no_default is None:
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    else:
        monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", no_default)
    nogit = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                            if p and shutil.which("git", path=p) is None)
    monkeypatch.setenv("PATH", nogit)
    env = {**_scan_env(traps), "PATH": nogit}
    assert gitfilters.find_git(env) is None
    assert gitfilters.scan_filter_names(repo, env, traps.root / "scratch") == ([], [gitfilters.NO_GIT])
    if os.name == "nt" and GIT_BASH.exists():
        # the control: the same PATH, through Git Bash as Claude Code starts it, still finds git and runs the filter
        for f in traps.marks.iterdir():
            f.unlink()
        t = 1_600_000_000 + 99_991
        os.utime(repo / "f.txt", (t, t))
        r = subprocess.run([str(GIT_BASH), "-c", "command -v git && git status --porcelain"], cwd=repo, env=env,
                           capture_output=True, text=True, timeout=120)
        assert "git" in r.stdout and "clean" in [f.name for f in traps.marks.iterdir()], (r.stdout, r.stderr)


def test_a_launch_failure_after_git_was_found_refuses_and_keeps_nothing_silent(monkeypatch, tmp_path):
    """Must-fix 1, second half: once git was found, a FileNotFoundError (the folder or git went away) is a failure,
    not "no git": the names gathered so far are not dropped either."""
    from ccx import gitfilters

    class R:
        def __init__(self, rc, out=b"", err=b""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def fake(self, argv, cwd, child=False):
        if argv[0] == "rev-parse":
            return R(0, f"{tmp_path}\n{tmp_path / '.git'}\n".encode())
        if argv[0] == "config":
            return R(0, b"local\x00filter.yyy.clean\nprog\x00")
        raise FileNotFoundError("git")
    monkeypatch.setattr(gitfilters._Scan, "run", fake)
    monkeypatch.setattr(gitfilters, "find_git", lambda env: "git")
    names, bad = gitfilters.scan_filter_names(tmp_path, {}, tmp_path / "scratch")
    assert names == ["yyy"] and bad == ["could not run git (the task folder or git is gone)"], (names, bad)


def test_a_read_run_whose_path_has_no_git_is_refused(tmp_path, monkeypatch):
    from ccx import gitfilters
    monkeypatch.setattr(gitfilters, "find_git", lambda env: None)
    with pytest.raises(ValueError) as e:
        B.capture("claude", "read", False)
    assert "ccx's PATH has no git" in str(e.value) and "read_guard = false" in str(e.value), str(e.value)


@pytestmark_git
def test_a_callers_git_dir_does_not_hide_a_submodules_filter(traps):
    """Must-fix 2: ccx started from a git hook has GIT_DIR / GIT_WORK_TREE set. git's own process for a submodule drops
    them (local_repo_env) and sets GIT_DIR=.git; the scan of the submodule kept them and read the parent again."""
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter-submodule"]
    caller = {"GIT_DIR": str(repo / ".git"), "GIT_WORK_TREE": str(repo), "GIT_INDEX_FILE": str(repo / ".git" / "index")}
    names, bad = scan_filter_names(repo, {**_scan_env(traps), **caller}, traps.root / "scratch")
    assert names == ["subf"] and bad == [], (names, bad)
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller)) == ["clean"]          # the control
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller, names)) == []


@pytestmark_git
def test_a_callers_git_config_variable_does_not_hide_the_repos_filter(traps, tmp_path):
    """GIT_CONFIG is read by `git config` only ("no effect on other Git commands", git-config docs): with it set, the
    scan's `git config --list` read that file instead of the repository's, while `git status` reads the repository."""
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter"]
    other = tmp_path / "other.cfg"
    other.write_text("", encoding="utf-8")
    caller = {"GIT_CONFIG": str(other)}
    names, bad = scan_filter_names(repo, {**_scan_env(traps), **caller}, traps.root / "scratch")
    assert names == ["yyy"] and bad == [], (names, bad)
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller)) == ["clean"]
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller, names)) == []


@pytestmark_git
def test_a_callers_pathspec_switch_does_not_hide_a_submodules_filter(traps):
    """GIT_LITERAL_PATHSPECS=1 turns the scan's `:/` into a file name that matches nothing, so no gitlink was listed;
    the sub-agent's `git status` goes into the submodule all the same."""
    from ccx.gitfilters import scan_filter_names
    repo = traps.repos["filter-submodule"]
    caller = {"GIT_LITERAL_PATHSPECS": "1"}
    names, bad = scan_filter_names(repo, {**_scan_env(traps), **caller}, traps.root / "scratch")
    assert names == ["subf"] and bad == [], (names, bad)
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller)) == ["clean"]
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller, names)) == []


def _ownership_test_supported(T: Traps) -> bool:
    """GIT_TEST_ASSUME_DIFFERENT_OWNER makes git treat every repository as someone else's (git's own test switch);
    a git that ignores it cannot run the two tests below."""
    r = _git(T.repos["filter"], "rev-parse", "--show-toplevel", env={"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"})
    return r.returncode != 0 and "dubious ownership" in r.stderr


@pytestmark_git
@pytest.mark.parametrize("form", ["git -c", "entries"])
def test_the_callers_safe_directory_reaches_the_scan_as_it_reaches_the_sub_agent(traps, form):
    """The scan dropped the caller's `git -c` settings and GIT_CONFIG_COUNT entries; the sub-agent keeps them (as
    entries). `safe.directory` is honoured from them (command scope is protected config), so the sub-agent's git ran
    in a repository the scan called "dubious ownership" and skipped."""
    from ccx.gitfilters import scan_filter_names
    if not _ownership_test_supported(traps):
        pytest.skip("this git ignores GIT_TEST_ASSUME_DIFFERENT_OWNER")
    repo = traps.repos["filter"]
    caller = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1",
              **({"GIT_CONFIG_PARAMETERS": "'safe.directory=*'"} if form == "git -c" else
                 {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"})}
    names, bad = scan_filter_names(repo, {**_scan_env(traps), **caller}, traps.root / "scratch")
    assert names == ["yyy"] and bad == [], (names, bad)
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller)) == ["clean"]
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller, names)) == []


@pytestmark_git
def test_a_submodule_is_scanned_the_way_git_starts_its_process_there(traps):
    """git starts the submodule's process with GIT_DIR=.git, which skips the ownership check; the scan discovered the
    repository instead, got "dubious ownership" for a submodule the caller had not listed in safe.directory (only the
    parent), and skipped it while the parent's `git status` ran its filter."""
    from ccx.gitfilters import scan_filter_names
    if not _ownership_test_supported(traps):
        pytest.skip("this git ignores GIT_TEST_ASSUME_DIFFERENT_OWNER")
    repo = traps.repos["filter-submodule"]
    top = _git(repo, "rev-parse", "--show-toplevel").stdout.strip()
    caller = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
              "GIT_CONFIG_VALUE_0": top}
    sub = _git(repo / "sm", "rev-parse", "--show-toplevel", env=caller)
    assert sub.returncode != 0 and "dubious ownership" in sub.stderr        # discovery there is refused
    names, bad = scan_filter_names(repo, {**_scan_env(traps), **caller}, traps.root / "scratch")
    assert names == ["subf"] and bad == [], (names, bad)
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller)) == ["clean"]
    assert _probe_exact(traps, repo, ["status"], _sub_agent_env(traps, caller, names)) == []


def test_a_read_run_keeps_claude_codes_own_start_up_git_status_out():
    """Claude Code runs `git status` itself at start-up (its prompt's git snapshot), outside the Bash tool and with its
    own GIT_CONFIG_* in place of ours: the filter ran there with the entries set (Claude Code 2.1.316, Windows,
    measured by hand on 2026-12-02; no test here starts the real CLI). CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1 kept it
    from running in the same measurement."""
    got = B.capture("claude", "read", False, files=MINI_GIT)
    assert got["child_env"].get("CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS") == "1"
    off = B.capture("claude", "read", False, files=MINI_GIT, tiers_extra="[claude_subagent]\nread_guard = false\n")
    assert "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS" not in off["child_env"]
    for to, mode in (("claude", "write"), ("codex", "read")):
        assert "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS" not in B.capture(to, mode, False)["child_env"], (to, mode)
