"""The project a run worked in, from its folder. A small module so that posting a run to its project's board
(delegate) and `ccx verify list --project` need not import the web UI (#1527); ui.project_root is the same
function."""
from __future__ import annotations

import re
from pathlib import Path

from .gitpaths import worktree_repo
from .printed import folder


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


def in_folder(root) -> str:
    """` --cwd ...` as one types it, "" when the folder is not known."""
    return f" --cwd {folder(root)}" if re.search(r"[^\w./:~-]", str(root)) else f" --cwd {root}" if str(root) else ""


def queue_piece(record: dict) -> tuple[str, str] | None:
    """(` --cwd ...` for `ccx q`, the piece's id) of a run a queue started. An id is good in its own folder only; of
    a run in a worktree that folder is not known (it may be a subfolder): then the first is ""."""
    label = str(record.get("label") or "")
    if not (label.startswith("q:") and str(record.get("parent_run") or "").startswith("q-")):
        return None
    root = "" if worktree_repo(record.get("cwd")) else str(record.get("cwd") or "")
    return in_folder(root), label[2:]


def capped_piece(record: dict) -> str | None:
    """The command with which its queue goes on with a piece that a spending cap has stopped; None: no piece, or not one the
    queue has stopped (its agent was done and only the review did not run, or it waits for an answer), so the run is resumed."""
    kind = record.get("kind") or "ok"
    if kind == "check_baseline_failed" or (record.get("ok") and str(kind).startswith("ok")
                                           and (record.get("result") or {}).get("status") != "failed"):
        return None
    if not (piece := queue_piece(record)):
        return None
    never = (record.get("max_usd") or {}).get("day") and not record.get("attempts") and not record.get("review_of")
    return f"ccx q{piece[0]} run" + ("" if never else f" --retry {piece[1]} --if-run {record['run_id']}")            # never started: it is still in its turn
