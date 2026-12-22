"""Which folder a path really is, and which repository a ccx worktree belongs to. Read from the path alone: no git
process, and the worktree need not exist any more."""
from __future__ import annotations

import os
from pathlib import Path

SIBLING_WORKTREE_DIR = ".ccx-worktrees"


def canonical(path: str | Path) -> Path:
    """Resolve aliases while keeping paths usable by Git (Windows can return an extended-length prefix)."""
    resolved = str(Path(path).resolve())
    if resolved.startswith("\\\\?\\UNC\\"):
        resolved = "\\\\" + resolved[8:]
    elif resolved.startswith("\\\\?\\"):
        resolved = resolved[4:]
    return Path(resolved)


def worktree_repo(cwd: str | Path | None, *, root_only: bool = False) -> Path | None:
    """Repository owning a ccx worktree in either layout, regardless of today's location setting.
    Resolve aliases without requiring the worktree to exist: saved runs and the UI also need this after removal.
    root_only preserves check statistics' historic treatment of a worktree's subdirectories."""
    if not cwd:
        return None
    parts = canonical(str(cwd).replace("\\", "/")).parts
    compared = tuple(p.casefold() for p in parts) if os.name == "nt" else parts
    for i in range(len(parts) - 2, -1, -1):
        if root_only and i + 3 != len(parts):
            continue
        if compared[i] == SIBLING_WORKTREE_DIR and i + 2 < len(parts):
            return canonical(Path(*parts[:i]) / parts[i + 1])
        if compared[i:i + 2] == (".ccx", "worktrees") and i + 2 < len(parts):
            return canonical(Path(*parts[:i]))
    return None
