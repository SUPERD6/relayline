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

from ccx import gitpaths, ledger, project, workspace  # noqa: E402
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
    assert (repo_b / ".ccx" / "archives" / "reports" / "old_b.log").exists()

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

    # Deep report whose intermediate archive directory `.ccx/archives/reports/sub` links outside the repo.
    old_rep = repo / ".ccx" / "reports" / "sub" / "deep" / "old.log"
    old_rep.parent.mkdir(parents=True)
    old_rep.write_text("old\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400
    os.utime(old_rep, (old_ts, old_ts))

    outside = tmp_path / "outside_archive"
    outside.mkdir()
    arch_reports = repo / ".ccx" / "archives" / "reports"
    arch_reports.mkdir(parents=True)
    arch_sub = arch_reports / "sub"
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
    assert not (outside / "deep" / "old.log").exists()
    assert any(e["error"] == "unsafe_archive_destination" for e in out["reports"]["errors"])

    # Missing git executable (covering BOTH workspace._worktree_lock -> workspace.exe_path
    # and guardrails._git -> runners.exe_path) returns an error record without crashing.
    from ccx import guardrails
    with mock.patch.object(workspace, "exe_path", side_effect=FileNotFoundError("git not found")), \
            mock.patch.object(guardrails.runners, "exe_path", side_effect=FileNotFoundError("git not found")):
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

    # 2. `.ccx/archives/reports` pointing back to `repo` itself must be rejected in dry-run and apply.
    rdir.mkdir(parents=True)
    old_rep = rdir / "old.log"
    old_rep.write_text("old\n", encoding="utf-8")
    os.utime(old_rep, (old_ts, old_ts))
    arch_reports = repo / ".ccx" / "archives" / "reports"
    arch_reports.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(repo), str(arch_reports))
    else:
        arch_reports.symlink_to(repo, target_is_directory=True)

    res_arch = guardrails.prune_project(repo, Paths(tmp_path / "hub"), apply=True, prune_worktrees=False)
    assert any(e["error"] == "unsafe_symlink_or_reparse" for e in res_arch["reports"]["errors"])
    assert old_rep.exists()
    assert not (repo / "old.log").exists()

    if os.name == "nt":
        os.rmdir(arch_reports)
    else:
        arch_reports.unlink()

    # 3. Project root itself being a reparse point (e.g. OneDrive root) must NOT cause false positives,
    #    while a dangling symlink at `.ccx/handoffs` or `.ccx/archives/handoffs` must still error in dry-run.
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
