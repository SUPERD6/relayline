"""Which folder a path really is, and which repository a worktree belongs to, without a git process. For a ccx worktree
the path alone says it, so the worktree need not exist any more; for any other the `.git` file in it does."""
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


def _owner(cwd: Path) -> Path:
    """Read the common directory of ordinary linked Git worktrees without running Git on a poll. Each run's own
    folder decides: never this process's CHECKPOINT_ROOT, which names one project for a whole command."""
    for base in (cwd, *cwd.parents):
        marker = base / ".git"
        if marker.is_dir():
            return base.resolve()
        if marker.is_file():
            line = marker.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir: "):
                raise ValueError("invalid worktree")
            gitdir = (base / line[8:]).resolve()
            common = gitdir / "commondir"
            if common.is_file():
                gitdir = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
            return gitdir.parent
    return cwd.resolve()


def _group(home: Path) -> Path:
    """The repository a linked Git worktree (`git worktree add`) belongs to, for showing and counting only.

    `home` is where a run's queue and board live (`ui.project_root`), and every read or write still uses it. A
    submodule, a bare repository's worktree or a broken `.git` file keeps its own folder: one entry, never the page.
    """
    try:
        if (home / ".git").is_file():
            repo = _owner(home)
            if repo != home and (repo / ".git").is_dir():
                return repo
    except (OSError, ValueError, UnicodeDecodeError, RuntimeError):    # RuntimeError: a symlink loop (3.11, 3.12)
        pass
    return home
