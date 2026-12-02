"""#765: find the git filter drivers (`filter.<name>.clean` / `.smudge` / `.process`) that a task folder's own git
configuration defines, so a read-mode Claude sub-agent can be started with those names switched off.

Why by name: `git status`, `git diff --no-ext-diff --no-textconv`, `git blame --no-textconv`, `git ls-files -m` run
the program of a driver for every file that has a `filter=<name>` attribute (from `.gitattributes`,
`.git/info/attributes` or `core.attributesFile`) and whose stat does not match the index (a changed size is enough
for git to call the file modified without running the filter, so only a same-size change shows the program run). No
attribute or config switch turns filters off as a whole, but a `GIT_CONFIG_*` entry for `filter.<name>.clean` etc.
outranks the repository config, and the names are readable before the run starts. Measured on git 2.54.0.windows.1
(docs/threat-model.md): an empty `clean`, `smudge` and `process` plus `required=false` makes git run nothing
(`required=true` with only the empty programs makes every command fail with "clean filter 'name' failed").

The drivers of a submodule or of a nested repository recorded in the index (a gitlink, mode 160000) run too, in the
child process git starts for them under `git status` / `git diff` of the parent, and the child inherits the
`GIT_CONFIG_*` entries; so the names are collected from the folder's repository and, recursively, from every checked
out gitlink, and switched off together.

Reading the configuration runs no program (`git config --list` does not look at the index or hooks; measured with a
`core.fsmonitor` trap). Only drivers defined at the repository level (scope `local`, or `worktree`) are listed: a
driver your own global git config defines (git-lfs, for example) is a program you chose and stays as it is, unless the
repository config redefines the same name.

Fail closed: when the names cannot be read (git exits non-zero, times out) or cannot be written into an environment
entry (a name with a newline, a NUL or bytes that are not UTF-8), the second item of the result says why and the
caller refuses to start the run."""
from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

from .runners import exe_path

SCAN_TIMEOUT_S = 30
PROGRAM_VARS = ("clean", "smudge", "process")
REPO_SCOPES = ("local", "worktree")
MAX_DEPTH = 8                              # gitlinks inside gitlinks; a deeper tree is refused, not skipped
# a name has to be written into a GIT_CONFIG_KEY_n value and be read back by git unchanged
_UNUSABLE = ("\n", "\x00", "�")
# git's messages (the scan runs with LC_ALL=C) for a folder in which git itself will not run: nothing to switch off
_NO_REPO = ("not a git repository", "dubious ownership", "must be run in a work tree")


def _parse(out: str) -> tuple[list[str], list[str]]:
    """(names, names that cannot be put into an environment entry) from `git config --list -z --show-scope` output:
    every entry is `scope NUL key NL value NUL`. The name is what lies between `filter.` and the last dot, so an empty
    name (`[filter ""]`, key `filter..clean`) counts; a two-part key such as `filter.clean` is no driver."""
    parts = out.split("\x00")
    names: list[str] = []
    bad: list[str] = []
    for i in range(0, len(parts) - 1, 2):
        if parts[i] not in REPO_SCOPES:
            continue
        key = parts[i + 1].split("\n", 1)[0]
        head, _, var = key.rpartition(".")
        section, dot, name = head.partition(".")
        if section.lower() != "filter" or not dot or var.lower() not in PROGRAM_VARS:
            continue
        if any(ch in name for ch in _UNUSABLE):
            bad.append(name.encode("ascii", "backslashreplace").decode("ascii"))
        elif name not in names:
            names.append(name)
    return names, bad


def _run(git: str, argv: list[str], cwd: Path, env: Mapping[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([git, *argv], cwd=str(cwd), env=dict(env), capture_output=True, timeout=SCAN_TIMEOUT_S)


def _fail(what: str, r: subprocess.CompletedProcess) -> str:
    tail = (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:120]
    return f"{what} failed (git exit {r.returncode}: {tail})"


def _scan_repo(git: str, cwd: Path, env: Mapping[str, str], names: list[str], bad: list[str], seen: set[str],
               depth: int) -> None:
    top_r = _run(git, ["rev-parse", "--show-toplevel"], cwd, env)
    if top_r.returncode != 0:
        if any(m in top_r.stderr.decode("utf-8", "replace") for m in _NO_REPO):
            return                          # git itself will not run commands here
        bad.append(_fail("reading the repository location", top_r))
        return
    top = Path(top_r.stdout.decode("utf-8", "replace").strip())
    key = str(top.resolve())
    if key in seen:
        return
    seen.add(key)
    cfg = _run(git, ["config", "--list", "-z", "--show-scope", "--includes"], top, env)
    if cfg.returncode != 0:
        bad.append(_fail("reading the git configuration", cfg))
        return
    found, unusable = _parse(cfg.stdout.decode("utf-8", "replace"))
    for n in found:
        if n not in names:
            names.append(n)
    if unusable:
        bad.append(f"filter name(s) that cannot be written into an environment entry: {', '.join(unusable)}")
    ls = _run(git, ["ls-files", "-s", "-z"], top, env)
    if ls.returncode != 0:
        bad.append(_fail("listing the index", ls))
        return
    for entry in ls.stdout.decode("utf-8", "surrogateescape").split("\x00"):
        meta, _, path = entry.partition("\t")
        if not meta.startswith("160000 "):
            continue
        try:
            sub = top / path
            if not (sub / ".git").exists():
                continue                    # a gitlink that is not checked out: git has no repository to run in
            if depth >= MAX_DEPTH:
                bad.append(f"more than {MAX_DEPTH} levels of submodules or nested repositories under {top.name}")
                return
            _scan_repo(git, sub, env, names, bad, seen, depth + 1)
        except (UnicodeError, ValueError):
            bad.append("a submodule path that cannot be passed to git")


def scan_filter_names(cwd: Path, env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """(driver names to switch off, reasons the run must not start). Both empty: no filter program is defined by the
    folder's repository, its submodules and nested repositories, or git will not run in the folder at all. `env`: the
    environment the sub-agent's git would get."""
    try:
        git = exe_path("git")
    except FileNotFoundError:
        return [], []                      # no git for the sub-agent to run either
    base = {k: v for k, v in env.items() if not k.upper().startswith(("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_",
                                                                      "GIT_CONFIG_VALUE_"))}
    base["GIT_OPTIONAL_LOCKS"] = "0"
    base["LC_ALL"] = "C"
    names: list[str] = []
    bad: list[str] = []
    try:
        _scan_repo(git, Path(cwd), base, names, bad, set(), 0)
    except (OSError, subprocess.SubprocessError) as e:
        bad.append(f"could not run git ({type(e).__name__})")
    return names, bad
