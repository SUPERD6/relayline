"""#765: find the git filter drivers (`filter.<name>.clean` / `.smudge` / `.process`) that a task folder's own git
configuration defines, so a read-mode Claude sub-agent can be started with those names switched off.

Why by name: `git status`, `git diff --no-ext-diff --no-textconv`, `git blame --no-textconv`, `git ls-files -m` run
the program of a driver for every file that has a `filter=<name>` attribute (from `.gitattributes`,
`.git/info/attributes` or `core.attributesFile`) and whose stat does not match the index. No attribute or config
switch turns filters off as a whole, but a `GIT_CONFIG_*` entry for `filter.<name>.clean` etc. outranks the repository
config, and the names are readable before the run starts. Measured on git 2.54.0.windows.1 (docs/threat-model.md):
an empty `clean`, `smudge` and `process` plus `required=false` makes git run nothing (`required=true` with only the
empty programs makes every command fail with "clean filter 'name' failed").

Reading the configuration runs no program (`git config --list` does not look at the index or hooks; measured with a
`core.fsmonitor` trap). Only drivers defined at the repository level (scope `local`, or `worktree`) are listed: a
driver your own global git config defines (git-lfs, for example) is a program you chose and stays as it is, unless the
repository config redefines the same name."""
from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

from .runners import exe_path

SCAN_TIMEOUT_S = 30
PROGRAM_VARS = ("clean", "smudge", "process")
REPO_SCOPES = ("local", "worktree")
# a name has to be written into a GIT_CONFIG_KEY_n value and be read back by git unchanged
_UNUSABLE = ("\n", "\x00", "�")


def _parse(out: str, scoped: bool) -> tuple[list[str], list[str]]:
    """(names, names that cannot be put into an environment entry) from `git config --list -z` output. With
    `--show-scope` every entry is `scope NUL key NL value NUL`; without it just `key NL value NUL`."""
    parts = out.split("\x00")
    names: list[str] = []
    bad: list[str] = []
    entries = []
    if scoped:
        for i in range(0, len(parts) - 1, 2):
            if parts[i] in REPO_SCOPES:
                entries.append(parts[i + 1])
    else:
        entries = parts
    for entry in entries:
        key = entry.split("\n", 1)[0]
        head, _, var = key.rpartition(".")
        section, _, name = head.partition(".")
        if section.lower() != "filter" or not name or var.lower() not in PROGRAM_VARS:
            continue
        if any(ch in name for ch in _UNUSABLE):
            bad.append(name.encode("ascii", "backslashreplace").decode("ascii"))
        elif name not in names:
            names.append(name)
    return names, bad


def scan_filter_names(cwd: Path, env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """(driver names to switch off, reasons some could not be switched off or found). Both empty: the folder's git
    configuration defines no filter program, or the folder is not in a git repository (then there is nothing for a
    git command to run). `env`: the environment the sub-agent's git would get."""
    try:
        git = exe_path("git")
    except FileNotFoundError:
        return [], []                      # no git for the sub-agent to run either
    base = {k: v for k, v in env.items() if not k.upper().startswith(("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_",
                                                                      "GIT_CONFIG_VALUE_"))}
    base["GIT_OPTIONAL_LOCKS"] = "0"
    for argv, scoped in ((["config", "--list", "-z", "--show-scope", "--includes"], True),
                         (["config", "--local", "--list", "-z", "--includes"], False)):   # git before 2.26: no --show-scope
        try:
            r = subprocess.run([git, *argv], cwd=str(cwd), env=base, capture_output=True, timeout=SCAN_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError) as e:
            return [], [f"could not read the git configuration ({type(e).__name__})"]
        if r.returncode == 129 and scoped:
            continue                        # unknown option: try the older form
        if r.returncode != 0:
            tail = (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:120]
            return [], [f"could not read the git configuration (git exit {r.returncode}: {tail})"]
        names, bad = _parse(r.stdout.decode("utf-8", "replace"), scoped)
        return names, ([f"filter name(s) that cannot be switched off: {', '.join(bad)}"] if bad else [])
    return [], ["could not read the git configuration (git config refused the options)"]
