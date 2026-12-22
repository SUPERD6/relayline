"""The project a run worked in, from its folder. A small module so that posting a run to its project's board
(delegate) and `ccx verify list --project` need not import the web UI (#1527); ui.project_root is the same
function."""
from __future__ import annotations

from pathlib import Path


def project_root(cwd: str | None) -> Path | None:
    """The project a run worked in: worktrees fold back into their repo, then the nearest folder with a .ccx
    folder or a .git; else the folder itself. No subprocess, no writes."""
    from .workspace import worktree_repo
    if not cwd:
        return None
    try:
        c = Path(cwd).resolve()                     # one spelling per folder (Windows short names, symlinks)
    except OSError:
        c = Path(cwd)
    c = worktree_repo(c) or c
    home = Path.home().resolve()
    for d in (c, *c.parents):
        if d == home and c != home:                 # ~/.ccx is ccx's own settings, not a project
            break
        if (d / ".ccx" / "context.md").exists() or (d / ".ccx" / "queue").is_dir() or (d / ".git").exists():
            return d
    return c
