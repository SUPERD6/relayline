"""#1500: bounded handoff start-up context and safe, dry-run-first project storage pruning."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import GIT_ENV, git, work_repo  # noqa: E402

from ccx import (  # noqa: E402
    gitpaths, guardrails, handoff_receipt, handoff_receipt_store, ledger, packs, project, workspace,
)
from ccx.config import Paths  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _in_pack(repo: Path) -> set[str]:
    (pack,) = (repo / ".ccx" / "archives").glob("tidy-*.zip")
    return {f["name"] for f in packs.listing(pack)["files"]}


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
    ledger.claim_final(p.runs / rid_old, "test")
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

    # Apply puts only seen excess handoffs and old reports into one pack in .ccx/archives/, never deletes runs.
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
        assert not f.exists() and not f.with_name(f.stem + ".items.json").exists()
    for f in files[3:]:
        assert f.exists()
    assert not old_rep.exists()
    assert _in_pack(repo) == {".ccx/reports/sub/old.log"} | {
        ".ccx/handoffs/" + n for f in files[:3] for n in (f.name, f.stem + ".items.json")}
    assert applied["pack"]["files"] == 7 and applied["pack"]["name"] in applied["pack"]["bring_back"]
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
    (p.runs / wt_clean.name).mkdir()                # (without the record of its run a worktree stays)
    ledger.write_record(p.runs / wt_clean.name, {"run_id": wt_clean.name, "ts": time.time(), "state": "done",
                                                 "cwd": str(workspace.canonical(wt_clean))})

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

    # Non-empty apply followed by a second apply is idempotent: zero candidates, removals, or archives.
    r_apply2 = _run_cli("project", "prune", "--cwd", str(repo), "--apply", env={"CCX_HUB": str(hub)})
    assert r_apply2.returncode == 0, r_apply2.stderr
    applied2 = json.loads(r_apply2.stdout)
    assert applied2["worktrees"]["candidates"] == []
    assert applied2["worktrees"]["removed"] == []
    assert applied2["reports"]["archived"] == []
    assert applied2["handoffs"]["archived"] == []


def test_project_prune_rejects_negative_limits(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    for args in (
        ("--keep-handoffs", "-1"),
        ("--keep-reports-days", "nan"),
        ("--keep-runs-days", "inf"),
    ):
        r = _run_cli("project", "prune", "--cwd", str(repo), *args)
        assert r.returncode != 0


def test_project_cwd_before_prune_targets_explicit_project_and_rejects_missing(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    repo_a = work_repo(tmp_path / "a")
    repo_b = work_repo(tmp_path / "b")
    project.init(repo_a)
    project.init(repo_b)

    rep_a = repo_a / ".ccx" / "reports" / "old_a.log"
    rep_b = repo_b / ".ccx" / "reports" / "old_b.log"
    rep_a.parent.mkdir(parents=True)
    rep_b.parent.mkdir(parents=True)
    rep_a.write_text("a\n", encoding="utf-8")
    rep_b.write_text("b\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(rep_a, (old_ts, old_ts))
    os.utime(rep_b, (old_ts, old_ts))

    r = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"),
         "project", "--cwd", str(repo_b), "prune", "--apply", "--no-worktrees"],
        cwd=str(repo_a), capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "CCX_HUB": str(tmp_path / "hub")},
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["project"] == str(workspace.canonical(repo_b))
    assert rep_a.exists()
    assert not rep_b.exists()
    assert _in_pack(repo_b) == {".ccx/reports/old_b.log"}

    # Invalid explicit --cwd before prune must fail with exit code 3 instead of touching repo_a.
    r_bad = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"),
         "project", "--cwd", str(tmp_path / "missing"), "prune", "--no-worktrees"],
        cwd=str(repo_a), capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "CCX_HUB": str(tmp_path / "hub")},
    )
    assert r_bad.returncode == 3


def test_to_any_handoff_excludes_sender_from_seen_requirement(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    f1 = _write_handoff(repo, "codex", "any", "## Next\n- broadcast 1\n", 1)
    _write_handoff(repo, "codex", "any", "## Next\n- broadcast 2\n", 2)

    seen_file = repo / ".ccx" / "handoff.seen.json"
    # Legacy string cursor for sender alone must NOT mark `from=codex to=any` as seen.
    seen_file.write_text(json.dumps({"codex": "2026-12-21T00:00:00"}), encoding="utf-8")
    r1 = _run_cli("project", "prune", "--cwd", str(repo), "--keep-handoffs", "1", "--no-worktrees",
                  env={"CCX_HUB": str(tmp_path / "hub")})
    assert r1.returncode == 0, r1.stderr
    assert json.loads(r1.stdout)["handoffs"]["candidates"] == []

    # Once a non-sender reader (`claude`) has seen it, even when `codex` is also in seen.json, it becomes eligible.
    seen_file.write_text(json.dumps({"codex": [], "claude": [f1.name]}), encoding="utf-8")
    r2 = _run_cli("project", "prune", "--cwd", str(repo), "--keep-handoffs", "1", "--no-worktrees",
                  env={"CCX_HUB": str(tmp_path / "hub")})
    assert r2.returncode == 0, r2.stderr
    assert json.loads(r2.stdout)["handoffs"]["candidates"] == [f1.name]


def test_prune_skips_starting_run_in_progress_git_op_nested_worktree_and_external_link(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "mainrepo").mkdir()
    repo = work_repo(tmp_path / "mainrepo")
    project.init(repo)

    # External directory linked under .ccx/reports must never be traversed or moved.
    outside = tmp_path / "outside"
    outside.mkdir()
    secret_old = outside / "do_not_move.log"
    secret_old.write_text("external\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(secret_old, (old_ts, old_ts))

    reports = repo / ".ccx" / "reports"
    reports.mkdir(parents=True)
    link = reports / "ext_link"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)

    wt_root = repo.parent / workspace.SIBLING_WORKTREE_DIR / repo.name
    wt_root.mkdir(parents=True)

    # 1. Starting run (run dir created before run.json is published)
    starting_id = "20261221-030303-init"
    wt_starting = wt_root / starting_id
    git(repo, "worktree", "add", "-b", f"ccx/{starting_id}", str(wt_starting), "HEAD")
    hub = tmp_path / "hub"
    p = Paths(hub)
    (p.runs / starting_id).mkdir(parents=True)

    # 2. Worktree with an in-progress git rebase marker
    wt_rebase = wt_root / "run-rebasing"
    git(repo, "worktree", "add", "--detach", str(wt_rebase), "HEAD")
    gdir = Path(git(wt_rebase, "rev-parse", "--git-dir"))
    if not gdir.is_absolute():
        gdir = wt_rebase / gdir
    (gdir / "rebase-merge").mkdir(parents=True)

    # 3. Outer worktree containing a nested dirty registered worktree under ignored .ccx/
    wt_outer = wt_root / "run-outer"
    git(repo, "worktree", "add", "-b", "ccx/run-outer", str(wt_outer), "HEAD")
    wt_nested = wt_outer / ".ccx" / "nested-wt"
    git(repo, "worktree", "add", "-b", "ccx/run-nested", str(wt_nested), "HEAD")
    (wt_nested / "keep.txt").write_text("nested work\n", encoding="utf-8")

    # 4. Corrupt run.json in shared hub must not crash prune and must protect its run_id.
    corrupt_id = "20261221-040404-bad"
    (p.runs / corrupt_id).mkdir(parents=True)
    (p.runs / corrupt_id / "run.json").write_text("{broken json", encoding="utf-8")
    wt_corrupt = wt_root / corrupt_id
    git(repo, "worktree", "add", "-b", f"ccx/{corrupt_id}", str(wt_corrupt), "HEAD")

    r = _run_cli("project", "prune", "--cwd", str(repo), "--apply", env={"CCX_HUB": str(hub)})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)

    # External file untouched and link reported as skipped error.
    assert secret_old.exists()
    assert out["reports"]["archived"] == []
    assert any(e["error"] == "skipped_symlink_or_reparse" for e in out["reports"]["errors"])

    kept = {row["path"]: row["reason"] for row in out["worktrees"]["kept"]}
    assert kept[str(workspace.canonical(wt_starting))] == "active_run"
    assert kept[str(workspace.canonical(wt_rebase))] == "git_operation_in_progress"
    assert kept[str(workspace.canonical(wt_outer))] == "has_nested_worktree"
    assert kept[str(workspace.canonical(wt_corrupt))] == "active_run"
    assert wt_starting.exists()
    assert wt_rebase.exists()
    assert wt_outer.exists()
    assert wt_corrupt.exists()
    # Second apply is idempotent: nothing removed or archived.
    r2 = _run_cli("project", "prune", "--cwd", str(repo), "--apply", env={"CCX_HUB": str(hub)})
    assert r2.returncode == 0, r2.stderr
    out2 = json.loads(r2.stdout)
    assert out2["worktrees"]["removed"] == []
    assert out2["reports"]["archived"] == []
    assert out2["handoffs"]["archived"] == []


def test_prune_blocks_intermediate_archive_link_and_handles_missing_git_exe(tmp_path):
    (tmp_path / "repo").mkdir()
    repo = work_repo(tmp_path / "repo")
    project.init(repo)

    # The archives folder itself links outside the repo: no pack is written there and the report stays.
    old_rep = repo / ".ccx" / "reports" / "sub" / "deep" / "old.log"
    old_rep.parent.mkdir(parents=True)
    old_rep.write_text("old\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(old_rep, (old_ts, old_ts))

    outside = tmp_path / "outside_archive"
    outside.mkdir()
    arch_sub = repo / ".ccx" / "archives"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(arch_sub))
    else:
        arch_sub.symlink_to(outside, target_is_directory=True)

    r = _run_cli("project", "prune", "--cwd", str(repo), "--apply", "--no-worktrees",
                 env={"CCX_HUB": str(tmp_path / "hub")})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert old_rep.exists()
    assert not list(outside.iterdir())
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in out["reports"]["errors"])

    # Missing git executable (covering BOTH workspace._worktree_lock -> workspace.git_exe
    # and guardrails._git -> runners.git_exe) returns an error record without crashing.
    from ccx import guardrails
    with mock.patch.object(workspace, "git_exe", side_effect=FileNotFoundError("git not found")), \
            mock.patch.object(guardrails.runners, "git_exe", side_effect=FileNotFoundError("git not found")):
        res = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=False)
    assert res["worktrees"]["errors"] and "git not found" in res["worktrees"]["errors"][0]["error"]


def test_prune_rejects_self_root_links_dangling_links_and_allows_reparse_project_root(tmp_path):
    from ccx import guardrails

    (tmp_path / "repo").mkdir()
    repo = work_repo(tmp_path / "repo")
    project.init(repo)

    # Create an old source file directly in repo root that MUST NEVER be moved.
    src_file = repo / "important_source.py"
    src_file.write_text("print('keep')\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(src_file, (old_ts, old_ts))

    # 1. `.ccx/reports` pointing back to `repo` itself must be rejected (both dry-run and apply).
    rdir = repo / ".ccx" / "reports"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(repo), str(rdir))
    else:
        rdir.symlink_to(repo, target_is_directory=True)

    res_dry = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=False, prune_worktrees=False)
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in res_dry["reports"]["errors"])
    res_app = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True, prune_worktrees=False)
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in res_app["reports"]["errors"])
    assert src_file.exists()

    # Clean up the self-link before testing archive self-link.
    if os.name == "nt":
        os.rmdir(rdir)
    else:
        rdir.unlink()

    # 2. `.ccx/archives` pointing back to `repo` itself must be rejected in dry-run and apply.
    rdir.mkdir(parents=True)
    old_rep = rdir / "old.log"
    old_rep.write_text("old\n", encoding="utf-8")
    os.utime(old_rep, (old_ts, old_ts))
    arch_reports = repo / ".ccx" / "archives"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(repo), str(arch_reports))
    else:
        arch_reports.symlink_to(repo, target_is_directory=True)

    res_arch = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True, prune_worktrees=False)
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in res_arch["reports"]["errors"])
    assert old_rep.exists()
    assert not (repo / "old.log").exists() and not list(repo.glob("tidy-*.zip"))

    if os.name == "nt":
        os.rmdir(arch_reports)
    else:
        arch_reports.unlink()

    # 3. Project root itself being a reparse point (e.g. OneDrive root) must NOT cause false positives,
    #    while a dangling symlink at `.ccx/handoffs` or `.ccx/archives` must still error in dry-run.
    real_is_link = gitpaths._is_link_or_reparse
    repo_norm = os.path.normcase(os.path.normpath(os.path.abspath(str(workspace.canonical(repo)))))
    dangling_hdir = os.path.normcase(os.path.normpath(os.path.abspath(str(workspace.canonical(repo) / ".ccx" / "handoffs"))))

    def _fake_is_link(pth: Path) -> bool:
        norm = os.path.normcase(os.path.normpath(os.path.abspath(str(pth))))
        if norm == repo_norm:
            return True  # simulate OneDrive/reparse project root
        if norm == dangling_hdir:
            return True  # simulate dangling symlink on non-existent .ccx/handoffs
        return real_is_link(pth)

    with mock.patch.object(gitpaths, "_is_link_or_reparse", side_effect=_fake_is_link):
        assert gitpaths._path_stays_inside(workspace.canonical(repo) / ".ccx" / "reports", workspace.canonical(repo))
        res_reparse = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=False, prune_worktrees=False)
    assert res_reparse["reports"]["errors"] == []
    assert [c["rel"] for c in res_reparse["reports"]["candidates"]] == ["old.log"]
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in res_reparse["handoffs"]["errors"])


def test_prune_protects_concurrent_resume_run_and_nul_cwd_in_corrupt_run(tmp_path, monkeypatch):
    from ccx import guardrails

    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "mainrepo").mkdir()
    repo = work_repo(tmp_path / "mainrepo")
    project.init(repo)

    wt_root = repo.parent / workspace.SIBLING_WORKTREE_DIR / repo.name
    wt_root.mkdir(parents=True)
    wt_resumed = wt_root / "20261221-010101-old"
    git(repo, "worktree", "add", "-b", "ccx/20261221-010101-old", str(wt_resumed), "HEAD")

    hub = tmp_path / "hub"
    p = Paths(hub)
    # Corrupt run.json with NUL byte in cwd must not crash _scan_runs.
    (p.runs / "20261221-000001-nul").mkdir(parents=True)
    ledger.write_record(p.runs / "20261221-000001-nul", {
        "run_id": "20261221-000001-nul",
        "state": "done",
        "cwd": "bad\x00path",
    })

    # Inject a concurrent resume/follow-up run (brand new run_id reusing wt_resumed)
    # AFTER _scan_runs returns and RIGHT BEFORE `git worktree remove` would execute.
    real_git = guardrails._git
    injected = {"done": False}

    def _racy_git(cwd: Path, *args: str):
        res = real_git(cwd, *args)
        if not injected["done"] and len(args) >= 2 and args[0] == "merge-base" and args[1] == "--is-ancestor":
            injected["done"] = True
            resume_id = "20261221-090909-resume"
            (p.runs / resume_id).mkdir(parents=True)
            ledger.write_record(p.runs / resume_id, {
                "run_id": resume_id,
                "state": "running",
                "cwd": str(workspace.canonical(wt_resumed)),
            })
        return res

    with mock.patch.object(guardrails, "_git", side_effect=_racy_git):
        out = guardrails.prune_project(repo, p, apply=True)

    assert injected["done"]
    assert wt_resumed.exists()
    assert out["worktrees"]["removed"] == []
    kept = {row["path"]: row["reason"] for row in out["worktrees"]["kept"]}
    assert kept[str(workspace.canonical(wt_resumed))] == "active_run"


def _merged_worktree(repo: Path, name: str) -> Path:
    wt = repo.parent / workspace.SIBLING_WORKTREE_DIR / repo.name / name
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", "-b", f"ccx/{name}", str(wt), "HEAD")
    return wt


def test_prune_keeps_worktree_whose_ignored_files_no_tool_makes_again(tmp_path, monkeypatch):
    """#1868: `git worktree remove` deletes ignored files without a word."""
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    (repo / ".gitignore").write_text(".env\nnode_modules/\n__pycache__/\nbuild/\ntarget/\nmyenv/\nlocal/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore")
    project.init(repo)
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ccx ignores")

    secret, own_build, odd_name, tagged, tools_only = (
        _merged_worktree(repo, n) for n in ("secret", "own-build", "odd-name", "tagged", "tools-only"))
    (tagged / "myenv").mkdir()                          # the same in one its tool tagged as a cache
    (tagged / "myenv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (tagged / "myenv" / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n", encoding="utf-8")
    (tagged / "myenv" / ".env").write_text("KEY=only here\n", encoding="utf-8")
    (secret / ".env").write_text("KEY=only here\n", encoding="utf-8")
    (secret / "node_modules" / "x").mkdir(parents=True)
    (secret / "node_modules" / "x" / "i.js").write_text("1\n", encoding="utf-8")
    (own_build / "build").mkdir()                       # a name tools use, but nothing says a tool made this one
    (own_build / "build" / "thesis.pdf").write_text("mine\n", encoding="utf-8")
    (odd_name / "local" / "bin").mkdir(parents=True)            # someone's own file beside a virtual environment
    (odd_name / "local" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (odd_name / "local" / "笔记 one.txt").write_text("mine\n", encoding="utf-8")
    for rel, text in (*((f".ccx/{n}", "{}") for n in ("cursors.json", "handoff.seen.json", "handoff.shown.json")),
                      (".ccx/sum/1.log", "out\n"), (".ccx/sum/.gitignore", "*\n"),
                      (".ccx/a.lock", ""), ("node_modules/x/i.js", "1\n"), ("__pycache__/a.pyc", "x"), ("myenv/pyvenv.cfg", "home = x\n"),
                      ("target/CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n"), ("target/o.bin", "x")):
        f = tools_only / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    p = Paths(tmp_path / "hub")
    for apply in (False, True):
        wt = guardrails.prune_project(repo, p, apply=apply)["worktrees"]
        assert [Path(c["path"]).name for c in wt["candidates"]] == ["tools-only"]
        kept = {Path(k["path"]).name: k for k in wt["kept"]}
        assert {k["reason"] for k in kept.values()} == {"ignored_files"}
        assert kept["secret"]["ignored"] == [".env"] and kept["secret"]["ignored_count"] == 1
        assert kept["own-build"]["ignored"] == ["build/"]
        assert kept["odd-name"]["ignored"] == ["local/"]
        assert kept["tagged"]["ignored"] == ["myenv/"]
        assert wt["errors"] == []
    assert not tools_only.exists()
    assert (secret / ".env").read_text(encoding="utf-8") == "KEY=only here\n"
    assert (own_build / "build" / "thesis.pdf").exists() and (odd_name / "local" / "笔记 one.txt").exists()


def test_prune_keeps_worktree_when_git_cannot_list_ignored_files(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    project.init(repo)
    wt = _merged_worktree(repo, "clean")
    real = guardrails._git
    monkeypatch.setattr(guardrails, "_git", lambda cwd, *a: subprocess.CompletedProcess(a, 1, "", "no")
                        if "--ignored" in a else real(cwd, *a))
    out = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True)["worktrees"]
    assert out["removed"] == [] and wt.exists()
    assert out["kept"][0]["reason"] == "status_unreadable"


def _reasons(root: Path, *, apply: bool = False, keep: int = 1) -> tuple[list[str], dict]:
    out = guardrails.prune_project(root, Paths(root.parent / "hub"), apply=apply, keep_handoffs=keep,
                                   prune_worktrees=False)["handoffs"]
    return out["candidates"], {k["name"]: k["reason"] for k in out["kept"]}


def test_prune_keeps_handoffs_the_start_only_counted(tmp_path):
    """#1869: a start with many unseen handoffs shows six and gives the number of the rest."""
    root = tmp_path / "proj"
    root.mkdir()
    files = [_write_handoff(root, "codex", "claude", f"## Next\n- item {i}\n", i + 1) for i in range(12)]
    names = [f.name for f in files]
    shown = project.pending_handoff(root, "claude")
    counted, told = names[:6], names[6:]
    assert all(n not in shown for n in counted) and all(n in shown for n in told)
    assert project.pending_handoff(root, "claude") == ""        # still not listed again

    cands, kept = _reasons(root)
    assert cands == told[:-1]
    assert {n: kept[n] for n in counted} == dict.fromkeys(counted, "only_counted")

    # A second round adds to the list, it does not replace it; an older ccx leaves the key where it is.
    more = [_write_handoff(root, "codex", "claude", f"## Next\n- again {i}\n", 100 + i).name for i in range(8)]
    project.pending_handoff(root, "claude")
    seen = json.loads((root / ".ccx" / "handoff.seen.json").read_text(encoding="utf-8"))
    assert seen["counted"]["claude"] == [*counted, *more[:2]]

    # Read after all, and said so: it may go, the others stay.
    handoff_receipt.acknowledge(root, Paths(tmp_path / "hub"), {}, handoff_id=files[0].stem, by="claude", state="read")
    cands, kept = _reasons(root, apply=True)
    assert names[0] in cands and not files[0].exists()
    assert kept[names[1]] == "only_counted" and files[1].exists()


def test_prune_keeps_a_broadcast_one_reader_was_only_told_the_number_of(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    names = [_write_handoff(root, "codex", "any", f"## Next\n- item {i}\n", i + 1).name for i in range(8)]
    project.pending_handoff(root, "claude", max_older=20)
    project.pending_handoff(root, "gemini")
    cands, kept = _reasons(root)
    assert cands == names[2:-1]
    assert kept[names[0]] == kept[names[1]] == "only_counted"


def test_prune_keeps_handoffs_without_the_answer_they_asked_for(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    p = Paths(tmp_path / "hub")

    def send(i: int, by: str = "codex", **kw) -> str:
        with mock.patch.object(project.time, "strftime", return_value=f"2026-12-20T10:00:{i:02d}"):
            return Path(handoff_receipt.deliver(root, p, {}, by=by, to="claude", text=f"## Next\n- item {i}\n",
                                                wake_fn=lambda *a: None, **kw)["handoff"]).name

    plain, asked, answered, blocked, late = (
        send(1), send(2, wake_opt=True), send(3, target_session="s1"), send(4), send(5))
    to_self = send(6, by="claude")                             # `ccx fresh`: a start never marks these `read`
    project.pending_handoff(root, "claude", max_older=20)
    send(59)                                                    # the newest always stays
    handoff_receipt.acknowledge(root, p, {}, handoff_id=Path(answered).stem, by="claude", state="accepted")
    handoff_receipt.acknowledge(root, p, {}, handoff_id=Path(blocked).stem, by="claude", state="blocked",
                                reason="no key")
    # What an older ccx only counted: in the seen list, but the receipt never left `delivered`.
    store = root / ".ccx" / "handoff.receipts.json"
    data = json.loads(store.read_text(encoding="utf-8"))
    data["items"][Path(late).stem]["state"] = "delivered"
    store.write_text(json.dumps(data), encoding="utf-8")

    cands, kept = _reasons(root)
    assert cands == [plain, answered, to_self]
    assert (kept[asked], kept[blocked], kept[late]) == ("not_acknowledged", "blocked", "not_marked_read")

    store.write_text("{ broken", encoding="utf-8")
    out = guardrails.prune_project(root, p, apply=True, keep_handoffs=1, prune_worktrees=False)["handoffs"]
    assert out["candidates"] == out["archived"] == []
    assert {k["reason"] for k in out["kept"]} == {"within_keep_limit", "receipts_unreadable"}
    assert out["errors"][0]["name"] == "handoff.receipts.json"


def test_prune_names_what_is_in_git(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    project.init(repo)
    files = [_write_handoff(repo, "codex", "claude", f"## Next\n- item {i}\n", i + 1) for i in range(3)]
    rep = repo / ".ccx" / "reports" / "sub" / "旧.md"
    rep.parent.mkdir(parents=True)
    rep.write_text("old\n", encoding="utf-8")
    git(repo, "add", str(files[0]), str(rep))
    git(repo, "commit", "-qm", "with a handoff")
    os.utime(rep, (1, 1))
    project.pending_handoff(repo, "claude")
    out = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True, keep_handoffs=1, prune_worktrees=False)
    assert out["handoffs"]["candidates"] == [f.name for f in files[:2]]
    assert out["handoffs"]["tracked_by_git"] == [files[0].name]
    assert out["reports"]["tracked_by_git"] == ["sub/旧.md"]
    assert "tracked_by_git" not in guardrails.prune_project(
        repo, Paths(tmp_path / "hub"), keep_handoffs=1, prune_worktrees=False)["handoffs"]


def test_prune_keeps_worktree_with_files_git_was_told_not_to_look_at(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    for name in ("conf.ini", "left-out.txt"):
        (repo / name).write_text("shared\n", encoding="utf-8")
    git(repo, "add", "conf.ini", "left-out.txt")
    git(repo, "commit", "-qm", "files")
    (repo / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "whole .ccx ignored")
    project.init(repo)
    edited, sparse, undo = (_merged_worktree(repo, n) for n in ("edited", "sparse", "undo"))
    git(edited, "update-index", "--assume-unchanged", "conf.ini")
    (edited / "conf.ini").write_text("mine\n", encoding="utf-8")
    git(sparse, "update-index", "--skip-worktree", "left-out.txt")
    (sparse / "left-out.txt").unlink()                          # as a sparse checkout does
    (undo / ".ccx" / "undo").mkdir(parents=True)
    (undo / ".ccx" / "undo" / "a").write_text("x", encoding="utf-8")
    (undo / ".ccx" / "b.lock").write_text("", encoding="utf-8")

    wt = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True)["worktrees"]
    kept = {Path(k["path"]).name: k for k in wt["kept"]}
    assert (kept["edited"]["reason"], kept["edited"]["hidden"]) == ("hidden_from_status", ["conf.ini"])
    assert kept["undo"]["ignored"] == [".ccx/undo"]
    assert (edited / "conf.ini").read_text(encoding="utf-8") == "mine\n"
    assert [Path(r["path"]).name for r in wt["removed"]] == ["sparse"]


def _send(root: Path, i: int, *, by: str = "codex", to: str = "claude", **kw) -> str:
    with mock.patch.object(project.time, "strftime", return_value=f"2026-12-20T10:00:{i:02d}"):
        return Path(handoff_receipt.deliver(root, Paths(root.parent / "hub"), {}, by=by, to=to,
                                            text=f"## Next\n- item {i}\n", wake_fn=lambda *a: None, **kw)["handoff"]).name


def _kept(root: Path) -> tuple[list[str], dict]:
    out = guardrails.prune_project(root, Paths(root.parent / "hub"), keep_handoffs=1, prune_worktrees=False)["handoffs"]
    return out["candidates"], {k["name"]: k for k in out["kept"]}


def _ack(root: Path, hid: str, by: str, state: str, **kw) -> dict:
    return handoff_receipt.acknowledge(root, Paths(root.parent / "hub"), {}, handoff_id=hid, by=by, state=state, **kw)


def test_prune_names_the_id_to_answer_and_the_file_name_answers_it_too(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    own = _send(root, 1, handoff_id="task-7", wake_opt=True)
    _send(root, 59)
    project.pending_handoff(root, "claude")
    row = _kept(root)[1][own]
    assert (row["reason"], row["handoff_id"], row["waits_for"]) == ("not_acknowledged", "task-7", ["claude"])

    assert _ack(root, Path(own).stem, "claude", "read")["handoff_id"] == "task-7"       # by the file's name: same entry
    assert _kept(root)[0] == [own]
    _ack(root, "task-7", "claude", "blocked", reason="no key")
    store = root / ".ccx" / "handoff.receipts.json"
    data = json.loads(store.read_text(encoding="utf-8"))
    assert len(data["items"]) == 2
    # The second entry an older ccx made of it does not hide the answer.
    data["items"][Path(own).stem] = {**data["items"]["task-7"], "state": "read", "acked_by": "claude"}
    store.write_text(json.dumps(data), encoding="utf-8")
    row = _kept(root)[1][own]
    assert (row["reason"], row["handoff_id"]) == ("blocked", "task-7")
    _ack(root, "task-7", "claude", "accepted")
    assert _kept(root)[0] == [own]


def test_only_counted_through_ccx_handoff_answers_and_broadcasts(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    names = [_send(root, i) for i in range(1, 9)]
    project.pending_handoff(root, "claude")
    cands, kept = _kept(root)
    assert cands == names[2:-1]
    assert kept[names[0]] == {"name": names[0], "reason": "only_counted", "handoff_id": Path(names[0]).stem,
                              "waits_for": ["claude"]}
    _ack(root, Path(names[0]).stem, "claude", "read")
    assert names[0] in _kept(root)[0]

    # Taken by one reader of a broadcast, only counted for the other: it waits for that one.
    everyone = [_send(root, 10 + i, to="any") for i in range(8)]
    project.pending_handoff(root, "claude", max_older=20)
    project.pending_handoff(root, "gemini")
    _ack(root, Path(everyone[0]).stem, "claude", "accepted")
    row = _kept(root)[1][everyone[0]]
    assert (row["reason"], row["waits_for"]) == ("only_counted", ["gemini"])
    _ack(root, Path(everyone[0]).stem, "gemini", "accepted")
    assert everyone[0] in _kept(root)[0]

    # An answer cannot be answered, so it does not wait for one.
    for n in names:
        _ack(root, Path(n).stem, "claude", "accepted", write_receipt=True)
    project.pending_handoff(root, "codex")
    receipts = [n for n in _kept(root)[0] if "claude-to-codex" in n]
    assert len(receipts) == 7                                   # the newest of the eight always stays


def test_full_receipts_file_keeps_what_waits_for_its_reader(tmp_path, monkeypatch):
    monkeypatch.setattr(handoff_receipt_store, "KEEP_ITEMS", 4)
    root = tmp_path / "proj"
    root.mkdir()
    blocked, asked = _send(root, 1), _send(root, 2, target_session="s1")
    _ack(root, Path(blocked).stem, "claude", "blocked", reason="no key")
    for i in range(3, 12):
        _send(root, i)
    project.pending_handoff(root, "claude", max_older=20)
    _send(root, 59)
    kept = _kept(root)[1]
    assert (kept[blocked]["reason"], kept[asked]["reason"]) == ("blocked", "not_acknowledged")
    for n in (blocked, asked):                                  # archived or gone: no reason to hold a place
        (root / ".ccx" / "handoffs" / n).unlink()
    _send(root, 58)
    items = json.loads((root / ".ccx" / "handoff.receipts.json").read_text(encoding="utf-8"))["items"]
    assert len(items) == 4 and Path(blocked).stem not in items


def test_full_receipts_file_still_lets_a_counted_one_go(tmp_path, monkeypatch):
    monkeypatch.setattr(handoff_receipt_store, "KEEP_ITEMS", 4)
    root = tmp_path / "proj"
    root.mkdir()
    names = [_send(root, i) for i in range(1, 13)]
    project.pending_handoff(root, "claude")
    assert _kept(root)[1][names[0]]["reason"] == "only_counted"
    _ack(root, Path(names[0]).stem, "claude", "accepted")
    items = json.loads((root / ".ccx" / "handoff.receipts.json").read_text(encoding="utf-8"))["items"]
    assert Path(names[0]).stem not in items                     # no room for it, and it is let go all the same
    cands, kept = _kept(root)
    assert names[0] in cands and kept[names[1]]["reason"] == "only_counted"


def test_prune_survives_odd_receipts_and_says_when_git_does_not_answer(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo = work_repo(tmp_path)
    project.init(repo)
    names = [_send(repo, i) for i in (1, 2)]
    project.pending_handoff(repo, "claude")
    store = repo / ".ccx" / "handoff.receipts.json"
    data = json.loads(store.read_text(encoding="utf-8"))
    data["items"][Path(names[0]).stem]["history"] = [{"state": "read", "by": ["x"]}, 3]
    store.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(guardrails, "_git", lambda cwd, *a: subprocess.CompletedProcess(a, 128, "", "no"))
    out = guardrails.prune_project(repo, Paths(tmp_path / "hub"), keep_handoffs=1, prune_worktrees=False)["handoffs"]
    assert out["candidates"] == [names[0]]
    assert "git did not say" in out["errors"][0]["error"]
