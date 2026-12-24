"""The project a run worked in, from its folder. A small module so that posting a run to its project's board
(delegate) and `ccx verify list --project` need not import the web UI (#1527); ui.project_root is the same
function."""
from __future__ import annotations

import re
from pathlib import Path

from .gitpaths import worktree_repo


def project_root(cwd: str | None) -> Path | None:
    """The project a run worked in: worktrees fold back into their repo, then the nearest folder with a .ccx
    folder or a .git; else the folder itself. No subprocess, no writes."""
    if not cwd:
        return None
    try:
        c = Path(cwd).resolve()                     # one spelling per folder (Windows short names, symlinks)
        c = worktree_repo(c) or c
    except RuntimeError:                            # a symlink loop (3.11, 3.12): the folder as it was written down
        return Path(cwd)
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


def queue_piece(record: dict) -> tuple[str, str] | None:
    """(` --cwd ...` for `ccx q`, the piece's id) of a run a queue started. An id is good in its own folder only; of
    a run in a worktree that folder is not known (it may be a subfolder): then the first is ""."""
    label = str(record.get("label") or "")
    if not (label.startswith("q:") and str(record.get("parent_run") or "").startswith("q-")):
        return None
    root = "" if worktree_repo(record.get("cwd")) else str(record.get("cwd") or "")
    return (f' --cwd "{root}"' if re.search(r"[^\w./:~-]", root) else f" --cwd {root}" if root else ""), label[2:]
