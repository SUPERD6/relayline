"""What a write run left in the repository's git config (#1656): a warning, never a block.

`.git/config` is in no diff, and some of its keys name programs git starts by itself, say where a push goes or who a
commit is by. Codex keeps `.git` read-only in its workspace-write sandbox; Claude's edit tools do too, but ccx lets its
write runs call `git` and `python`. Blocking the file is no way out: `git push -u`, `git checkout --track` and `git
branch -m` write it and fail when they cannot. So it is read before and after, and what those commands do not write is
named. Key names only: a value can hold a token, and so can the middle part of a key (`url.https://<token>@…`).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .runners import exe_path, real_objects

# what `git push -u`, `git checkout --track`, `git branch -m` and `git submodule add` / `init` write
ORDINARY = re.compile(r"branch\..+\.(?:remote|merge|rebase)|submodule\..+\.(?:url|active)", re.I | re.S)
PLAIN = re.compile(r"[\w./+-]{1,60}")     # a middle part shown as it is; anything else becomes "…"
UNREADABLE = "(git cannot read this file)"
SHOWN = 10

State = dict[Path, "dict[str, list[str]] | None"]     # None: git cannot read the file


def _read(path: Path) -> dict[str, list[str]] | None:
    if not path.exists():
        return {}
    # from the top of the drive: inside a repository git reads that one's config first, and stops if it is broken
    r = subprocess.run([exe_path("git"), "config", "--file", str(path), "--no-includes", "--list", "-z"],
                       cwd=path.anchor or None, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
    if r.returncode != 0:
        return None
    out: dict[str, list[str]] = {}
    for item in r.stdout.split("\0"):
        if item:
            key, _, value = item.partition("\n")
            out.setdefault(key, []).append(value)
    return out


def state(cwd: Path) -> State | None:
    """The repository's own config files as they are now; None outside a repository or when git cannot be run. It holds
    the values: keep it in memory, never write it to a record."""
    try:
        r = subprocess.run([exe_path("git"), "rev-parse", "--git-common-dir", "--git-dir"], cwd=cwd,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
        dirs = r.stdout.splitlines()
        if r.returncode != 0 or len(dirs) != 2:
            return None
        common, own = ((Path(cwd) / d).resolve() for d in dirs)
        return {f: _read(f) for f in (common / "config", own / "config.worktree")}
    except (OSError, subprocess.SubprocessError):
        return None


def _shown(key: str) -> str:
    section, _, rest = key.partition(".")
    middle, dot, name = rest.rpartition(".")
    return f"{section}.{middle if PLAIN.fullmatch(middle) else '…'}.{name}" if dot else key


def changed(before: State | None) -> list[str]:
    """The names of the keys added, changed or removed since `before`, without what ordinary git commands write."""
    names: set[str] = set()
    for path, old in (before or {}).items():
        try:
            new = _read(path)
        except (OSError, subprocess.SubprocessError):
            new = None
        if old is None or new is None:
            if (old is None) != (new is None):
                names.add(UNREADABLE)
            continue
        names |= {_shown(k) for k in {*old, *new} if old.get(k) != new.get(k) and not ORDINARY.fullmatch(k)}
    return sorted(names)


def said(names: list[str]) -> str:
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return (f"git_config: the repository's git config changed during this run ({', '.join(names[:SHOWN])}{more}); it "
            "is in no diff and `ccx undo` does not put it back: look at it before you run git here")
