"""The environment for ccx's own `git` calls in a task folder (#766).

A task folder that came with its `.git` can name programs in its own config and hooks: `core.fsmonitor`, the
`post-index-change` hook, gpg and textconv programs, a partial clone's fetch helper. `git status` / `git diff` /
`git stash create` run them, and ccx calls those before and after every run, in every mode. The Claude read-mode
sub-agent got a guard for this in #682 / #747 (`readguard.git_guard_env`); this module gives the same to ccx itself,
through one function, so a call site does not choose entries by hand: `env_for(args, cwd)`.

Two classes of call (`is_read`):
- read-only (status, diff, rev-parse, ls-files, log, ...): the whole `git_guard_env` set. Nothing the user's own hooks
  or network would add is needed for these. That function is the one place the list lives, so a key added there
  (the filter drivers, #765) reaches these calls too.
- everything else (`worktree add`, `add`, `commit`, `merge`, `fetch`, ...): only `core.fsmonitor=false`. The user's
  commit and checkout hooks must keep running, and `fetch` must keep its transport, so those entries are not used.

`core.fsmonitor=true` (git's own built-in daemon, not a program the repository names) is kept as it is: switching it
off would make every status scan the whole tree in a big repository. A path value is switched off. Cost: a user whose
`core.fsmonitor` is a hook program (Watchman) gets no speed-up from it in ccx's own calls; their own `git status` is
unchanged. `[git] guard_own_calls = false` turns all of it off.

Not covered: the programs `fetch` and `worktree add` run (transport, `post-checkout`), `filter.<name>.clean` (#765),
and the commands the *user's check* or the sub-agent runs; docs/threat-model.md says so."""
from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path

_BOOL_TRUE = {"true", "yes", "on", "1"}
_READ = frozenset({"status", "diff", "rev-parse", "ls-files", "log", "show", "check-ignore", "check-attr", "rev-list",
                   "merge-base", "merge-tree", "cherry", "cat-file", "write-tree", "for-each-ref", "show-ref",
                   "describe", "ls-tree", "diff-tree", "diff-index", "diff-files"})

_lock = threading.Lock()
_scratch: list[str] = []
_fsmonitor_cache: dict[str, bool] = {}
_switch_cache: dict[tuple, bool] = {}


def subcommand(args: Sequence[str]) -> tuple[str, list[str]]:
    """(git's subcommand, the words after it) of an argument list that may start with global options
    (`-c k=v`, `-C dir`, `--literal-pathspecs`, `--no-pager`, ...). ("", []) when there is none."""
    i = 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a in ("-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path") and "=" not in a:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return a, args[i + 1:]
    return "", []


def is_read(args: Sequence[str]) -> bool:
    """True for a git command that only reads the repository (so ccx's guard can drop the user's hooks and network
    from it). Unknown commands are not read-only: they get the small set, and the user's hooks keep running."""
    sub, rest = subcommand(args)
    if sub in _READ:
        return True
    words = [w for w in rest if not w.startswith("-")]
    if sub == "config":
        return any(w in ("--get", "--get-all", "--get-regexp", "--list", "-l") for w in rest)
    if sub == "remote":
        return not words or words[0] in ("show", "get-url")
    if sub == "symbolic-ref":
        return len(words) <= 1
    if sub == "stash":
        return bool(words) and words[0] == "create"
    return False


def enabled() -> bool:
    """`[git] guard_own_calls` (default true). Read once per settings-file state; a broken config keeps the guard on."""
    try:
        from .config import load_config, paths
        p = paths()
        key = tuple((str(f), f.stat().st_mtime_ns if f.exists() else 0) for f in (p.user_tiers, p.settings))
    except Exception:  # noqa: BLE001
        return True
    with _lock:
        hit = _switch_cache.get(key)
    if hit is not None:
        return hit
    try:
        value = (load_config(p).get("git") or {}).get("guard_own_calls", True)
        value = value if isinstance(value, bool) else True
    except Exception:  # noqa: BLE001
        value = True
    with _lock:
        _switch_cache.clear()
        _switch_cache[key] = value
    return value


def _scratch_dir() -> Path:
    with _lock:
        if not _scratch:
            d = tempfile.mkdtemp(prefix="ccx-git-guard-")
            _scratch.append(d)
            atexit.register(shutil.rmtree, d, True)
        return Path(_scratch[0])


def _builtin_fsmonitor(cwd: Path | None, base: Mapping[str, str]) -> bool:
    """Is `core.fsmonitor` here a boolean true (git's built-in daemon) rather than a program path? One `git config`
    per folder and process; any doubt answers no."""
    if cwd is None:
        return False
    key = str(cwd)
    with _lock:
        hit = _fsmonitor_cache.get(key)
    if hit is not None:
        return hit
    from .runners import exe_path
    value = False
    try:
        r = subprocess.run([exe_path("git"), "config", "--get", "core.fsmonitor"], cwd=cwd, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=10,
                           env=dict(base))
        value = r.returncode == 0 and r.stdout.strip().lower() in _BOOL_TRUE
    except (OSError, subprocess.SubprocessError):
        pass
    with _lock:
        _fsmonitor_cache[key] = value
    return value


def _entries(env: dict[str, str]) -> list[tuple[int, str, str]]:
    out = []
    try:
        n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
    except ValueError:
        return out
    for i in range(max(0, n)):
        out.append((i, env.get(f"GIT_CONFIG_KEY_{i}", ""), env.get(f"GIT_CONFIG_VALUE_{i}", "")))
    return out


def env_for(args: Sequence[str], cwd: Path | str | None = None, *, base: Mapping[str, str] | None = None,
            read: bool | None = None) -> dict[str, str]:
    """The environment to start `git <args>` with in `cwd`. `base`: what it would otherwise inherit (default: this
    process's). `read`: force the class (a read-only use of a command `is_read` does not know, e.g. `add` into a
    temporary index). With the switch off this is just `base`."""
    env = dict(os.environ if base is None else base)
    if not enabled():
        return env
    from .readguard import git_guard_env, parse_config_parameters
    cwd_path = Path(cwd) if cwd is not None else None
    builtin = _builtin_fsmonitor(cwd_path, env)
    if read if read is not None else is_read(args):
        added = git_guard_env(env, _scratch_dir())
        env.update(added)
        keep_fsmonitor = builtin
    else:
        kept, _ = parse_config_parameters(next((v for k, v in env.items() if k.upper() == "GIT_CONFIG_PARAMETERS"), ""))
        try:
            have = max(0, int(str(env.get("GIT_CONFIG_COUNT", "0")).strip() or 0))
        except ValueError:
            have = 0
        pairs = kept + ([] if builtin else [("core.fsmonitor", "false")])
        if pairs:
            env["GIT_CONFIG_COUNT"] = str(have + len(pairs))
        for n, (k, v) in enumerate(pairs, start=have):
            env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = k, v
        keep_fsmonitor = False
    # `git -c` writes GIT_CONFIG_PARAMETERS, which outranks the entries; its settings are entries ahead of ours now
    for k in [k for k in env if k.upper() == "GIT_CONFIG_PARAMETERS"]:
        env.pop(k)
    if keep_fsmonitor:
        for i, k, _v in reversed(_entries(env)):
            if k == "core.fsmonitor":
                env[f"GIT_CONFIG_VALUE_{i}"] = "true"          # the built-in daemon, as the config already says
                break
    return env
