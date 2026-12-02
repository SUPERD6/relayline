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
out gitlink, and switched off together. The configuration and the index are read in the folder git itself starts in
(the task folder, or the gitlink's folder `nest/`), not in what `--show-toplevel` says: a repository whose
`core.worktree` names another folder is read by git through `nest/.git`, and its own `filter.*` keys apply there.

The scan is a process of ccx's own, so it must not run what the repository names either: `git ls-files` refreshes the
index and runs `core.fsmonitor` (measured), so every git call of the scan carries the entries of `git_guard_env`
(`core.fsmonitor=false`, an empty `core.hooksPath`, no lazy fetch, no protocol); `rev-parse` and `config --list` ran no
program in the same measurement. Only drivers defined at the repository level (scope `local`, or `worktree`) are
listed: a driver your own global git config defines (git-lfs, for example) is a program you chose and stays as it is,
unless the repository config redefines the same name.

The scan has to see what the sub-agent's git will see (third review of #792: every route found so far was a place where
the two differed). So: the same environment, config entries included (the caller's `git -c` settings become entries as
for the sub-agent: a `safe.directory` there lets git run in a repository the scan would otherwise call "dubious");
minus only what the scan's own commands read and the sub-agent's status/diff do not (`GIT_CONFIG`, which only
`git config` reads, and the pathspec switches, which would make the scan's `:/` match nothing). A gitlink is scanned
the way git starts its child process there (run-command.c `prepare_other_repo_env`): the repository variables of
`local_repo_env` removed and `GIT_DIR=.git`, so a caller's `GIT_DIR` / `GIT_WORK_TREE` (ccx run from a git hook) does
not point the scan back at the parent, and an explicit `GIT_DIR` skips the ownership check there as it does for git.

Fail closed: when there is no git on ccx's PATH (the sub-agent's shell may still find one: Git Bash adds its own, a
login shell its PATH), when the names cannot be read (git exits non-zero or cannot be started, a git before 2.26
without `--show-scope`, the scan takes longer than SCAN_TOTAL_S) or cannot be written into an environment entry (a
name with a newline, a NUL or bytes that are not UTF-8), the second item of the result says why and the caller
refuses to start the run."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

from .readguard import git_guard_env
from .runners import exe_path

# git's `local_repo_env` (environment.c) less the two `sanitize_repo_env` keeps (GIT_CONFIG_PARAMETERS and
# GIT_CONFIG_COUNT, run-command.c): what git removes from the environment of the process it starts in a submodule
# (`prepare_submodule_repo_env`), which then gets GIT_DIR=.git. Checked against git master, 2026-12-02.
LOCAL_REPO_ENV = ("GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE",
                  "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS",
                  "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE", "GIT_COMMON_DIR")
# read by the scan's own commands only: `git config` takes its file from GIT_CONFIG (no other command reads it), and
# the pathspec switches turn the scan's `:/` into a literal name
SCAN_ONLY_ENV = ("GIT_CONFIG", "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS",
                 "GIT_ICASE_PATHSPECS")
NO_GIT = ("ccx's PATH has no git, but the sub-agent's shell may still find one (Git Bash adds its own, a login shell "
          "its PATH) and run the folder's filters; put git's folder on the PATH ccx runs with")

SCAN_TOTAL_S = 60.0                        # the whole scan, every git call and every submodule; longer is refused
PROGRAM_VARS = ("clean", "smudge", "process")
REPO_SCOPES = ("local", "worktree")
MAX_DEPTH = 8                              # gitlinks inside gitlinks; a deeper tree is refused, not skipped
# a name has to be written into a GIT_CONFIG_KEY_n value and be read back by git unchanged
_UNUSABLE = ("\n", "\x00", chr(0xFFFD))
# git's messages (the scan runs with LC_ALL=C) for a folder in which git itself will not run: nothing to switch off
_NO_REPO = ("not a git repository", "dubious ownership", "must be run in a work tree")


class _TooLong(Exception):
    pass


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


class _Scan:
    def __init__(self, git: str, env: Mapping[str, str]):
        self.git, self.env = git, dict(env)
        # a gitlink's process, as git starts it (see LOCAL_REPO_ENV)
        self.child_env = {k: v for k, v in self.env.items() if k.upper() not in LOCAL_REPO_ENV}
        self.child_env["GIT_DIR"] = ".git"
        self.deadline = time.monotonic() + SCAN_TOTAL_S
        self.names: list[str] = []
        self.bad: list[str] = []
        self.seen: set[str] = set()

    def run(self, argv: list[str], cwd: Path, child: bool = False) -> subprocess.CompletedProcess:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise _TooLong
        try:
            return subprocess.run([self.git, *argv], cwd=str(cwd), env=self.child_env if child else self.env,
                                  capture_output=True, timeout=left)
        except subprocess.TimeoutExpired:
            raise _TooLong from None

    @staticmethod
    def fail(what: str, r: subprocess.CompletedProcess) -> str:
        tail = (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:120]
        return f"{what} failed (git exit {r.returncode}: {tail})"

    def repo(self, start: Path, depth: int) -> None:
        """`start` is the folder git itself starts in: the task folder, or a gitlink's folder. The configuration and the
        index are read there; `--show-toplevel` only says where the gitlink paths of that index begin."""
        loc = self.run(["rev-parse", "--show-toplevel", "--absolute-git-dir"], start, depth > 0)
        if loc.returncode != 0:
            if any(m in loc.stderr.decode("utf-8", "replace") for m in _NO_REPO):
                return                      # git itself will not run commands here
            self.bad.append(self.fail("reading the repository location", loc))
            return
        lines = loc.stdout.decode("utf-8", "replace").splitlines()
        if len(lines) < 2:
            self.bad.append("reading the repository location gave no answer")
            return
        top, gitdir = Path(lines[0].strip()), lines[1].strip()
        key = str(Path(gitdir).resolve())
        if key in self.seen:
            return
        self.seen.add(key)
        cfg = self.run(["config", "--list", "-z", "--show-scope", "--includes"], start, depth > 0)
        if cfg.returncode == 129:
            self.bad.append("git older than 2.26 (no --show-scope)")
            return
        if cfg.returncode != 0:
            self.bad.append(self.fail("reading the git configuration", cfg))
            return
        found, unusable = _parse(cfg.stdout.decode("utf-8", "replace"))
        for n in found:
            if n not in self.names:
                self.names.append(n)
        if unusable:
            self.bad.append(f"filter name(s) that cannot be written into an environment entry: {', '.join(unusable)}")
        ls = self.run(["ls-files", "-s", "-z", "--full-name", "--", ":/"], start, depth > 0)
        if ls.returncode != 0:
            self.bad.append(self.fail("listing the index", ls))
            return
        for entry in ls.stdout.decode("utf-8", "surrogateescape").split("\x00"):
            meta, _, path = entry.partition("\t")
            if not meta.startswith("160000 "):
                continue
            try:
                sub = top / path
                if not (sub / ".git").exists():
                    continue                # a gitlink that is not checked out: git has no repository to run in
                if depth >= MAX_DEPTH:
                    self.bad.append(f"more than {MAX_DEPTH} levels of submodules or nested repositories under "
                                    f"{top.name}")
                    return
                self.repo(sub, depth + 1)
            except (UnicodeError, ValueError):
                self.bad.append("a submodule path that cannot be passed to git")


def find_git(env: Mapping[str, str]) -> str | None:
    """The git the scan runs: on Windows the `.exe` on ccx's PATH (`exe_path`, never the current folder), elsewhere
    the one `env`'s PATH gives (what a POSIX launch with that environment would start). None when there is none."""
    if os.name == "nt":
        try:
            return exe_path("git")
        except FileNotFoundError:
            return None
    return shutil.which("git", path=env.get("PATH", os.defpath))


def scan_filter_names(cwd: Path, env: Mapping[str, str], scratch: Path) -> tuple[list[str], list[str]]:
    """(driver names to switch off, reasons the run must not start). Both empty: no filter program is defined by the
    folder's repository, its submodules and nested repositories, or git will not run in the folder at all. `env`: the
    environment the sub-agent would get before the guard entries (ccx/delegate.py `base`). `scratch`: a folder ccx
    owns, for the empty hooks folder of the guard entries."""
    git = find_git(env)                   # once, here: a FileNotFoundError later is a failure like any other
    if not git:
        return [], [NO_GIT]
    # what the sub-agent's git gets: the caller's `git -c` settings turned into entries, then the guard's (no filter
    # names yet: the scan lists repository-level keys whatever outranks them)
    base = {k: v for k, v in env.items() if k.upper() != "GIT_CONFIG_PARAMETERS"}
    base.update(git_guard_env(env, Path(scratch)))
    base = {k: v for k, v in base.items() if k.upper() not in SCAN_ONLY_ENV}
    base["LC_ALL"] = "C"                  # git's messages in English, for _NO_REPO
    scan = _Scan(git, base)
    try:
        scan.repo(Path(cwd), 0)
    except _TooLong:
        scan.bad.append(f"the scan took longer than {SCAN_TOTAL_S:.0f} seconds")
    except FileNotFoundError:
        scan.bad.append("could not run git (the task folder or git is gone)")
    except (OSError, subprocess.SubprocessError) as e:
        scan.bad.append(f"could not run git ({type(e).__name__})")
    return scan.names, scan.bad
