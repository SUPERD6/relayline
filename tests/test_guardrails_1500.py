"""#1500: bounded handoff start-up context and safe, dry-run-first project storage pruning."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import GIT_ENV, git, work_repo  # noqa: E402

from ccx import ledger, project, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _run_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    merged = {**os.environ, **(env or {})}
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"), *args],
        capture_output=True, text=True, encoding="utf-8", env=merged,
    )


def _write_handoff(root: Path, by: str, to: str, text: str, idx: int) -> Path:
    stamp = f"2026-12-20T10:{idx // 60:02d}:{idx % 60:02d}"
    with mock.patch.object(project.time, "strftime", return_value=stamp):
        out = project.handoff(root, by, to, text)
    return Path(out["handoff"])


def test_pending_handoff_bounds_many_unseen_handoffs_and_advances_cursor(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    for i in range(40):
        _write_handoff(root, "codex", "claude", f"## Next\n- task item number {i}\n", i + 1)

    first = project.pending_handoff(root, "claude")
    assert "task item number 39" in first
    # Only the newest HANDOFF_OLDER_MAX older handoffs are listed individually; the rest are summarized in one line.
    older_block = first[first.index("[older handoffs not seen yet]"):]
    assert "task item number 38" in older_block
    assert "task item number 34" in older_block
    assert "task item number 0" not in older_block
    omitted = 40 - 1 - project.HANDOFF_OLDER_MAX
    assert f"{omitted} earlier unseen handoff(s) omitted" in first
    assert len(first) < 8000

    # Advancing the cursor means the next session start sees nothing stale.
    assert project.pending_handoff(root, "claude") == ""


def test_pending_handoff_keeps_small_parallel_batch_unchanged(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write_handoff(root, "codex", "claude", "## Next\n- older parallel task\n", 1)
    _write_handoff(root, "codex", "claude", "## Next\n- newest parallel task\n", 2)

    out = project.pending_handoff(root, "claude")
    assert "newest parallel task" in out
    assert "older parallel task" in out
    assert "earlier unseen handoff(s) omitted" not in out


def test_project_prune_archives_only_seen_excess_handoffs_and_old_reports(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)

    files = [_write_handoff(repo, "codex", "claude", f"## Next\n- handoff {i}\n", i + 1) for i in range(6)]
    # Mark only the first 3 handoffs as seen by their target ("claude"); leave files[3] unseen.
    seen_file = repo / ".ccx" / "handoff.seen.json"
    seen_file.write_text(json.dumps({"claude": [f.name for f in files[:3]]}), encoding="utf-8")

    reports = repo / ".ccx" / "reports" / "sub"
    reports.mkdir(parents=True)
    old_rep = reports / "old.log"
    new_rep = reports / "new.log"
    old_rep.write_text("old log\n", encoding="utf-8")
    new_rep.write_text("new log\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(old_rep, (old_ts, old_ts))

    hub = tmp_path / "hub"
    p = Paths(hub)
    rid_old = "20261001-010101-aaaa"
    (p.runs / rid_old).mkdir(parents=True)
    ledger.write_record(p.runs / rid_old, {
        "run_id": rid_old, "ts": old_ts, "state": "finished", "cwd": str(workspace.canonical(repo)),
    })

    # Dry-run via CLI changes nothing on disk.
    r_dry = _run_cli(
        "project", "prune", "--cwd", str(repo),
        "--keep-handoffs", "2", "--keep-reports-days", "30", "--keep-runs-days", "30", "--no-worktrees",
        env={"CCX_HUB": str(hub)},
    )
    assert r_dry.returncode == 0, r_dry.stderr
    dry = json.loads(r_dry.stdout)
    assert dry["mode"] == "dry-run"
    assert sorted(dry["handoffs"]["candidates"]) == sorted(f.name for f in files[:3])
    kept_reasons = {row["name"]: row["reason"] for row in dry["handoffs"]["kept"]}
    assert kept_reasons[files[3].name] == "unseen"
    assert kept_reasons[files[4].name] == "within_keep_limit"
    assert kept_reasons[files[5].name] == "within_keep_limit"
    assert [row["rel"] for row in dry["reports"]["candidates"]] == ["sub/old.log"]
    assert dry["runs"]["action"] == "report_only"
    assert dry["runs"]["old_finished_count"] == 1
    assert all(f.exists() for f in files)
    assert old_rep.exists()

    # Apply moves only seen excess handoffs and old reports to .ccx/archives/, never deletes runs.
    r_apply = _run_cli(
        "project", "prune", "--cwd", str(repo), "--apply",
        "--keep-handoffs", "2", "--keep-reports-days", "30", "--keep-runs-days", "30", "--no-worktrees",
        env={"CCX_HUB": str(hub)},
    )
    assert r_apply.returncode == 0, r_apply.stderr
    applied = json.loads(r_apply.stdout)
    assert applied["mode"] == "apply"
    assert len(applied["handoffs"]["archived"]) == 3
    for f in files[:3]:
        assert not f.exists()
        assert (repo / ".ccx" / "archives" / "handoffs" / f.name).exists()
        assert (repo / ".ccx" / "archives" / "handoffs" / (f.stem + ".items.json")).exists()
    for f in files[3:]:
        assert f.exists()
    assert not old_rep.exists()
    assert (repo / ".ccx" / "archives" / "reports" / "sub" / "old.log").exists()
    assert new_rep.exists()
    assert (p.runs / rid_old / "run.json").exists()


def test_project_prune_worktrees_removes_only_merged_clean_ccx_worktrees(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    project.init(repo)

    wt_root = repo.parent / workspace.SIBLING_WORKTREE_DIR / repo.name
    wt_root.mkdir(parents=True)

    wt_clean = wt_root / "run-merged-clean"
    wt_dirty = wt_root / "run-merged-dirty"
    wt_unmerged = wt_root / "run-unmerged-clean"
    wt_user = wt_root / "user-feature"
    wt_active = wt_root / "run-merged-active"

    git(repo, "worktree", "add", "-b", "ccx/merged-clean", str(wt_clean), "HEAD")
    git(repo, "worktree", "add", "-b", "ccx/merged-dirty", str(wt_dirty), "HEAD")
    (wt_dirty / "untracked.txt").write_text("keep me\n", encoding="utf-8")

    git(repo, "worktree", "add", "-b", "ccx/unmerged-clean", str(wt_unmerged), "HEAD")
    (wt_unmerged / "new_work.py").write_text("x = 1\n", encoding="utf-8")
    git(wt_unmerged, "add", "new_work.py")
    git(wt_unmerged, "commit", "-qm", "unmerged work")

    git(repo, "worktree", "add", "-b", "feat/user-branch", str(wt_user), "HEAD")
    git(repo, "worktree", "add", "-b", "ccx/merged-active", str(wt_active), "HEAD")

    hub = tmp_path / "hub"
    p = Paths(hub)
    (p.runs / "20261221-010101-live").mkdir(parents=True)
    ledger.write_record(p.runs / "20261221-010101-live", {
        "run_id": "20261221-010101-live",
        "ts": time.time(),
        "state": "running",
        "cwd": str(workspace.canonical(wt_active)),
    })

    # Dry-run: identifies only wt_clean; touches nothing.
    r_dry = _run_cli("project", "prune", "--cwd", str(repo), env={"CCX_HUB": str(hub)})
    assert r_dry.returncode == 0, r_dry.stderr
    dry = json.loads(r_dry.stdout)
    cand_paths = [row["path"] for row in dry["worktrees"]["candidates"]]
    assert cand_paths == [str(workspace.canonical(wt_clean))]
    kept = {row["path"]: row["reason"] for row in dry["worktrees"]["kept"]}
    assert kept[str(workspace.canonical(wt_dirty))] == "dirty_working_tree"
    assert kept[str(workspace.canonical(wt_unmerged))] == "unmerged_commits"
    assert kept[str(workspace.canonical(wt_user))] == "non_ccx_branch"
    assert kept[str(workspace.canonical(wt_active))] == "active_run"
    assert wt_clean.exists()

    # Apply: removes only wt_clean; every unsafe worktree remains untouched.
    r_apply = _run_cli("project", "prune", "--cwd", str(repo), "--apply", env={"CCX_HUB": str(hub)})
    assert r_apply.returncode == 0, r_apply.stderr
    applied = json.loads(r_apply.stdout)
    assert [row["path"] for row in applied["worktrees"]["removed"]] == [str(workspace.canonical(wt_clean))]
    assert not wt_clean.exists()
    assert (wt_dirty / "untracked.txt").read_text(encoding="utf-8") == "keep me\n"
    assert (wt_unmerged / "new_work.py").exists()
    assert wt_user.exists()
    assert wt_active.exists()


def test_project_prune_rejects_negative_limits(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _run_cli("project", "prune", "--cwd", str(repo), "--keep-handoffs", "-1")
    assert r.returncode != 0
