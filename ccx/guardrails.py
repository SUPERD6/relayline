"""#1500: storage and context guardrails — dry-run-first pruning for handoffs, reports, runs and ccx worktrees."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import ledger, project, workspace
from .config import Paths

DEFAULT_KEEP_HANDOFFS = 50
DEFAULT_KEEP_REPORTS_DAYS = 30.0
DEFAULT_KEEP_RUNS_DAYS = 30.0
_GIT_TIMEOUT = 15


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _safe_move(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    target = dest
    n = 2
    while target.exists() or target.is_symlink():
        target = dest.with_name(f"{dest.stem}-{n}{dest.suffix}")
        n += 1
    shutil.move(str(src), str(target))
    return target


def _seen_by_target(seen: dict, target: str, name: str, stamp: str) -> bool:
    """True only when every required reader has already seen this handoff."""
    def _one(val) -> bool:
        if isinstance(val, list):
            return name in val
        if isinstance(val, str):
            return bool(stamp) and stamp <= val
        return False

    if target and target != "any":
        return _one(seen.get(target))
    # For `to=any`, require at least one recorded reader and that every recorded reader has seen it.
    readers = [k for k, v in seen.items() if isinstance(v, (list, str))]
    return bool(readers) and all(_one(seen[k]) for k in readers)


def _prune_handoffs(root: Path, *, apply: bool, keep_handoffs: int) -> dict:
    hdir = root / ".ccx" / "handoffs"
    archive_dir = root / ".ccx" / "archives" / "handoffs"
    if not hdir.is_dir():
        return {"total": 0, "total_bytes": 0, "candidates": [], "kept": [], "archived": [], "errors": []}
    files = sorted((f for f in hdir.glob("*.md") if not f.is_symlink()), key=project._order)
    seen = project._seen(root)
    keep_count = max(1, keep_handoffs) if keep_handoffs > 0 else 0
    protected_tail = {f.name for f in files[-keep_count:]} if keep_count else set()
    # Always keep at least the single newest handoff to avoid erasing the active baton.
    if files:
        protected_tail.add(files[-1].name)

    total_bytes = _dir_size(hdir)
    candidates: list[str] = []
    kept: list[dict] = []
    archived: list[dict] = []
    errors: list[dict] = []

    for f in files:
        if f.name in protected_tail:
            kept.append({"name": f.name, "reason": "within_keep_limit"})
            continue
        try:
            doc = f.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            kept.append({"name": f.name, "reason": "unreadable"})
            errors.append({"name": f.name, "error": str(exc)})
            continue
        m = project._HEAD.match(doc)
        if not m:
            kept.append({"name": f.name, "reason": "unrecognized_header"})
            continue
        target, stamp = m.group(2), m.group(3)
        if not _seen_by_target(seen, target, f.name, stamp):
            kept.append({"name": f.name, "reason": "unseen"})
            continue
        candidates.append(f.name)
        if apply:
            try:
                moved = _safe_move(f, archive_dir / f.name)
                sidecar = f.with_name(f.stem + ".items.json")
                moved_side = None
                if sidecar.exists() and not sidecar.is_symlink():
                    moved_side = _safe_move(sidecar, archive_dir / sidecar.name)
                archived.append({
                    "name": f.name,
                    "to": str(workspace.canonical(moved)),
                    **({"sidecar": str(workspace.canonical(moved_side))} if moved_side else {}),
                })
            except OSError as exc:
                errors.append({"name": f.name, "error": str(exc)})

    return {
        "total": len(files),
        "total_bytes": total_bytes,
        "keep_handoffs": keep_handoffs,
        "candidates": candidates,
        "kept": kept,
        "archived": archived,
        "errors": errors,
    }


def _prune_reports(root: Path, *, apply: bool, keep_days: float, now_ts: float) -> dict:
    rdir = root / ".ccx" / "reports"
    archive_dir = root / ".ccx" / "archives" / "reports"
    if not rdir.is_dir():
        return {"total_files": 0, "total_bytes": 0, "candidates": [], "kept_count": 0, "archived": [], "errors": []}
    cutoff = now_ts - keep_days * 86400.0
    total_files = 0
    total_bytes = 0
    candidates: list[dict] = []
    kept_count = 0
    archived: list[dict] = []
    errors: list[dict] = []

    for item in sorted(rdir.rglob("*")):
        try:
            if item.is_symlink() or not item.is_file():
                continue
            st = item.stat()
        except OSError:
            continue
        total_files += 1
        total_bytes += st.st_size
        rel = item.relative_to(rdir).as_posix()
        if st.st_mtime < cutoff:
            candidates.append({"rel": rel, "bytes": st.st_size})
            if apply:
                try:
                    moved = _safe_move(item, archive_dir / rel)
                    archived.append({"rel": rel, "to": str(workspace.canonical(moved)), "bytes": st.st_size})
                except OSError as exc:
                    errors.append({"rel": rel, "error": str(exc)})
        else:
            kept_count += 1

    return {
        "total_files": total_files,
        "total_bytes": total_bytes,
        "keep_reports_days": keep_days,
        "candidates": candidates,
        "kept_count": kept_count,
        "archived": archived,
        "errors": errors,
    }


def _same_or_inside(child: Path, parent: Path) -> bool:
    c = workspace.canonical(child)
    p = workspace.canonical(parent)
    return c == p or c.is_relative_to(p)


def _scan_runs(root: Path, p: Paths, *, keep_days: float, now_ts: float) -> tuple[dict, list[Path]]:
    """Read-only inventory of hub runs tied to this project; also returns active running cwds."""
    cutoff = now_ts - keep_days * 86400.0
    active_cwds: list[Path] = []
    total_runs = 0
    total_bytes = 0
    old_finished = 0
    running = 0
    if not p.runs.is_dir():
        return {
            "action": "report_only",
            "total_runs": 0,
            "total_bytes": 0,
            "old_finished_count": 0,
            "running_count": 0,
            "keep_runs_days": keep_days,
        }, active_cwds

    root_can = workspace.canonical(root)
    wt_sibling = workspace.canonical(root.parent / workspace.SIBLING_WORKTREE_DIR / root.name)
    wt_inside = workspace.canonical(root / ".ccx" / "worktrees")

    for d in p.runs.iterdir():
        if not d.is_dir() or d.is_symlink():
            continue
        rf = d / "run.json"
        if not rf.is_file():
            continue
        try:
            rec = json.loads(rf.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        raw_cwd = rec.get("cwd")
        if not isinstance(raw_cwd, str) or not raw_cwd:
            continue
        try:
            cwd_path = workspace.canonical(Path(raw_cwd))
        except OSError:
            continue
        if not (_same_or_inside(cwd_path, root_can) or _same_or_inside(cwd_path, wt_sibling)
                or _same_or_inside(cwd_path, wt_inside)):
            continue
        total_runs += 1
        total_bytes += _dir_size(d)
        state = rec.get("state")
        if state == "running":
            running += 1
            active_cwds.append(cwd_path)
        else:
            ts = rec.get("ts")
            if isinstance(ts, (int, float)) and ts < cutoff and not (d / "final.lock").exists():
                old_finished += 1

    return {
        "action": "report_only",
        "total_runs": total_runs,
        "total_bytes": total_bytes,
        "old_finished_count": old_finished,
        "running_count": running,
        "keep_runs_days": keep_days,
    }, active_cwds


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=_GIT_TIMEOUT,
    )


def _base_ref(root: Path) -> str:
    for ref in ("refs/remotes/origin/main", "refs/heads/main", "refs/remotes/origin/master", "refs/heads/master"):
        if _git(root, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
            return ref
    return "HEAD"


def _parse_worktrees(text: str) -> list[dict]:
    items: list[dict] = []
    cur: dict = {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):].strip()
        elif line.startswith("branch "):
            cur["branch"] = line[len("branch "):].strip()
        elif line == "detached":
            cur["detached"] = True
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = True
        elif line == "prunable" or line.startswith("prunable "):
            cur["prunable"] = True
    if cur:
        items.append(cur)
    return items


def _prune_worktrees(root: Path, active_cwds: list[Path], *, apply: bool, current_cwd: Path | None) -> dict:
    if not (root / ".git").exists():
        return {"candidates": [], "kept": [], "removed": [], "errors": []}
    listed = _git(root, "worktree", "list", "--porcelain")
    if listed.returncode != 0:
        return {"candidates": [], "kept": [], "removed": [], "errors": [{"error": listed.stderr.strip() or "git worktree list failed"}]}

    root_can = workspace.canonical(root)
    cur_can = workspace.canonical(current_cwd) if current_cwd else None
    wt_sibling = workspace.canonical(root.parent / workspace.SIBLING_WORKTREE_DIR / root.name)
    wt_inside = workspace.canonical(root / ".ccx" / "worktrees")
    base = _base_ref(root)

    candidates: list[dict] = []
    kept: list[dict] = []
    removed: list[dict] = []
    errors: list[dict] = []

    for item in _parse_worktrees(listed.stdout):
        raw_path = item.get("path")
        if not raw_path:
            continue
        wt_path = workspace.canonical(Path(raw_path))
        if wt_path == root_can:
            continue
        # Only inspect linked worktrees placed under ccx's own worktree roots.
        if not (_same_or_inside(wt_path, wt_sibling) or _same_or_inside(wt_path, wt_inside)):
            continue
        wt_str = str(wt_path)
        branch = item.get("branch", "")
        short_branch = branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else branch
        if cur_can and _same_or_inside(cur_can, wt_path):
            kept.append({"path": wt_str, "branch": short_branch, "reason": "current_working_directory"})
            continue
        if item.get("locked"):
            kept.append({"path": wt_str, "branch": short_branch, "reason": "locked"})
            continue
        if not item.get("detached") and not short_branch.startswith("ccx/"):
            kept.append({"path": wt_str, "branch": short_branch, "reason": "non_ccx_branch"})
            continue
        if any(_same_or_inside(a, wt_path) for a in active_cwds):
            kept.append({"path": wt_str, "branch": short_branch, "reason": "active_run"})
            continue
        if not wt_path.exists():
            kept.append({"path": wt_str, "branch": short_branch, "reason": "missing_path"})
            continue
        st = _git(wt_path, "status", "--porcelain", "--untracked-files=all")
        if st.returncode != 0:
            kept.append({"path": wt_str, "branch": short_branch, "reason": "status_unreadable"})
            continue
        if st.stdout.strip():
            kept.append({"path": wt_str, "branch": short_branch, "reason": "dirty_working_tree"})
            continue
        head = item.get("head")
        if not head or _git(root, "merge-base", "--is-ancestor", head, base).returncode != 0:
            kept.append({"path": wt_str, "branch": short_branch, "reason": "unmerged_commits"})
            continue

        entry = {"path": wt_str, "branch": short_branch, "head": head}
        candidates.append(entry)
        if apply:
            rm = _git(root, "worktree", "remove", str(wt_path))
            if rm.returncode == 0:
                removed.append(entry)
            else:
                errors.append({"path": wt_str, "error": rm.stderr.strip() or "git worktree remove failed"})

    return {
        "base": base,
        "candidates": candidates,
        "kept": kept,
        "removed": removed,
        "errors": errors,
    }


def prune_project(
    root: Path,
    p: Paths,
    *,
    apply: bool = False,
    keep_handoffs: int = DEFAULT_KEEP_HANDOFFS,
    keep_reports_days: float = DEFAULT_KEEP_REPORTS_DAYS,
    keep_runs_days: float = DEFAULT_KEEP_RUNS_DAYS,
    prune_worktrees: bool = True,
    current_cwd: Path | None = None,
) -> dict:
    """Inspect (or with apply=True, safely archive/prune) stale project handoffs, reports and clean merged ccx worktrees."""
    if keep_handoffs < 0:
        raise ValueError("keep_handoffs must be >= 0")
    if keep_reports_days < 0:
        raise ValueError("keep_reports_days must be >= 0")
    if keep_runs_days < 0:
        raise ValueError("keep_runs_days must be >= 0")

    root_can = workspace.canonical(root)
    now_ts = time.time()
    handoffs = _prune_handoffs(root_can, apply=apply, keep_handoffs=keep_handoffs)
    reports = _prune_reports(root_can, apply=apply, keep_days=keep_reports_days, now_ts=now_ts)
    runs, active_cwds = _scan_runs(root_can, p, keep_days=keep_runs_days, now_ts=now_ts)
    worktrees = (
        _prune_worktrees(root_can, active_cwds, apply=apply, current_cwd=current_cwd)
        if prune_worktrees
        else {"skipped": True, "candidates": [], "kept": [], "removed": [], "errors": []}
    )
    return {
        "mode": "apply" if apply else "dry-run",
        "project": str(root_can),
        "handoffs": handoffs,
        "reports": reports,
        "runs": runs,
        "worktrees": worktrees,
    }
