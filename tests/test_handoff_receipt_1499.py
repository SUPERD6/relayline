"""#1499: controlled cross-client handoff directed wake and receipt state machine (off by default)."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import work_repo  # noqa: E402

from ccx import project, wake  # noqa: E402
from ccx.config import Paths  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _run_cli(*args: str, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    merged = {**os.environ, **(env or {})}
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True, text=True, encoding="utf-8", env=merged,
    )


def test_four_states_strict_distinction_and_no_silent_downgrade(tmp_path):
    """delivered != read != accepted != blocked; reading or showing never counts as accepted."""
    repo = work_repo(tmp_path)
    project.init(repo)
    hub = tmp_path / "hub"
    env = {"CCX_HUB": str(hub)}

    # 1. Deliver handoff -> initial state is strictly `delivered`, auto-wake off by default.
    r1 = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "step5-baton", "## Next\n- Verify PR checks\n",
        env=env,
    )
    assert r1.returncode == 0, r1.stderr
    out1 = json.loads(r1.stdout)
    assert out1["handoff_id"] == "step5-baton"
    assert out1["receipt_state"] == "delivered"
    assert out1["wake"]["attempted"] is False
    assert out1["wake"]["via"] == "off"
    assert not (Paths(hub).state / "wake").exists() or list((Paths(hub).state / "wake").glob("*.json")) == []

    # 2. Peek (advance=False) does NOT even move delivered -> read.
    _ = project.pending_handoff(repo, "claude", advance=False)
    rs0 = _run_cli("handoff", "--cwd", str(repo), "--receipt-status", "--handoff-id", "step5-baton", env=env)
    assert rs0.returncode == 0, rs0.stderr
    assert json.loads(rs0.stdout)["item"]["state"] == "delivered"

    # 3. Session-start display (advance=True) marks `read`, NEVER `accepted`.
    shown = project.pending_handoff(repo, "claude", advance=True)
    assert "Verify PR checks" in shown
    rs1 = _run_cli("handoff", "--cwd", str(repo), "--receipt-status", "--handoff-id", "step5-baton", env=env)
    assert rs1.returncode == 0, rs1.stderr
    st1 = json.loads(rs1.stdout)["item"]
    assert st1["state"] == "read"
    assert st1["accepted"] is False

    # 4. Explicit blocked state records reason and never counts as accepted.
    rb = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "step5-baton",
        "--by", "claude", "--state", "blocked", "--reason", "waiting for CI artifact",
        env=env,
    )
    assert rb.returncode == 0, rb.stderr
    blk = json.loads(rb.stdout)
    assert blk["state"] == "blocked"
    assert blk["reason"] == "waiting for CI artifact"
    assert blk["transfer_lead"] is False

    # 5. Explicit accept transitions blocked -> accepted with step info, still transfer_lead=False.
    ra = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "step5-baton",
        "--by", "claude", "--state", "accepted", "--step", "Step 5.2",
        env=env,
    )
    assert ra.returncode == 0, ra.stderr
    acc = json.loads(ra.stdout)
    assert acc["state"] == "accepted"
    assert acc["step"] == "Step 5.2"
    assert acc["transfer_lead"] is False

    # 6. A late `read` ack must NEVER silently downgrade `accepted` back to `read`.
    r_late_read = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "step5-baton",
        "--by", "claude", "--state", "read",
        env=env,
    )
    assert r_late_read.returncode == 0, r_late_read.stderr
    late = json.loads(r_late_read.stdout)
    assert late["state"] == "accepted"
    assert late["downgrade_ignored"] is True


def test_directed_wake_only_targets_named_session_and_falls_back_visibly(tmp_path):
    """Wake notifies ONLY the specified target client/session; unsupported or broadcast falls back visibly."""
    repo = work_repo(tmp_path)
    project.init(repo)
    hub = tmp_path / "hub"
    p = Paths(hub)
    env = {"CCX_HUB": str(hub)}

    # 1. Explicit --wake directed at claude session `sess-target`
    r = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "wake-directed-1", "--wake", "--target-session", "sess-target",
        "## Next\n- Check PR #1499\n",
        env=env,
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["wake"]["attempted"] is True
    assert out["wake"]["ok"] is True
    assert out["wake"]["via"] == "hook"
    assert out["wake"]["target"] == "claude"
    assert out["wake"]["target_session"] == "sess-target"

    # Unrelated session or vendor MUST NOT see or consume the notice.
    assert wake.take(p, "claude", "sess-other", repo) == []
    assert wake.take(p, "codex", "sess-target", repo) == []
    # Exact target session receives it once, then queue is empty.
    got = wake.take(p, "claude", "sess-target", repo)
    assert len(got) == 1
    assert "wake-directed-1" in got[0]
    assert wake.take(p, "claude", "sess-target", repo) == []

    # 2. Target tool without start/turn hook support (e.g. gemini) degrades visibly without dropping handoff.
    r_unsup = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "gemini",
        "--handoff-id", "wake-unsup-1", "--wake",
        "## Next\n- Manual read required\n",
        env=env,
    )
    assert r_unsup.returncode == 0, r_unsup.stderr
    out_u = json.loads(r_unsup.stdout)
    assert out_u["receipt_state"] == "delivered"
    assert out_u["wake"]["attempted"] is True
    assert out_u["wake"]["ok"] is False
    assert out_u["wake"]["via"] == "unsupported"
    assert out_u["wake"]["fallback"] == "visible_pending"
    assert Path(out_u["handoff"]).exists()

    # 3. Broadcast `--to any` refuses auto-wake and stays visibly pending.
    r_any = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "any",
        "--handoff-id", "wake-any-1", "--wake",
        "## Next\n- Open task\n",
        env=env,
    )
    assert r_any.returncode == 0, r_any.stderr
    out_a = json.loads(r_any.stdout)
    assert out_a["wake"]["attempted"] is False
    assert out_a["wake"]["via"] == "skipped_broadcast"
    assert out_a["wake"]["fallback"] == "visible_pending"


def test_idempotent_redelivery_and_conflict_rejection(tmp_path):
    """Duplicate delivery with the same handoff_id must not duplicate files, downgrade state, or re-wake."""
    repo = work_repo(tmp_path)
    project.init(repo)
    hub = tmp_path / "hub"
    p = Paths(hub)
    env = {"CCX_HUB": str(hub)}

    r1 = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "idem-42", "--wake", "--target-session", "s1",
        "## Next\n- Run tests\n",
        env=env,
    )
    assert r1.returncode == 0, r1.stderr
    out1 = json.loads(r1.stdout)
    assert out1.get("duplicate") is False
    # Consume the first wake notice and mark accepted.
    assert len(wake.take(p, "claude", "s1", repo)) == 1
    ra = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "idem-42",
        "--by", "claude", "--state", "accepted",
        env=env,
    )
    assert ra.returncode == 0, ra.stderr

    # Re-delivering the exact same handoff_id is a safe idempotent no-op: no new file, no downgrade, no re-wake.
    before_files = sorted((repo / ".ccx" / "handoffs").glob("*.md"))
    r2 = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "idem-42", "--wake", "--target-session", "s1",
        "## Next\n- Run tests\n",
        env=env,
    )
    assert r2.returncode == 0, r2.stderr
    out2 = json.loads(r2.stdout)
    assert out2["duplicate"] is True
    assert out2["handoff"] == out1["handoff"]
    assert out2["receipt_state"] == "accepted"
    assert out2["wake"]["attempted"] is False
    assert out2["wake"]["via"] == "duplicate_skipped"
    assert sorted((repo / ".ccx" / "handoffs").glob("*.md")) == before_files
    assert wake.take(p, "claude", "s1", repo) == []

    # Conflicting sender/target under the same handoff_id must fail cleanly.
    r_conflict = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "claude", "--to", "codex",
        "--handoff-id", "idem-42", "## Next\n- Hijack\n",
        env=env,
    )
    assert r_conflict.returncode != 0

    # Conflicting content or target_session under the same handoff_id must also fail cleanly.
    r_diff_body = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "idem-42", "--target-session", "s1",
        "## Next\n- Different task\n",
        env=env,
    )
    assert r_diff_body.returncode != 0
    r_diff_sess = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "idem-42", "--target-session", "s2",
        "## Next\n- Run tests\n",
        env=env,
    )
    assert r_diff_sess.returncode != 0

    # Path traversal in --handoff-id must fail cleanly.
    r_bad = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "../escape", "bad",
        env=env,
    )
    assert r_bad.returncode != 0


def test_receipt_never_transfers_lead_and_blocks_wake_or_ack_loops(tmp_path):
    """A receipt file must set transfer_lead=false, preserve .ccx/handoff.md, block wake loops, and refuse ack."""
    repo = work_repo(tmp_path)
    project.init(repo)
    hub = tmp_path / "hub"
    p = Paths(hub)
    # Turn on config handoff.auto_wake = true at the REAL user_tiers path (<hub>/ccx/tiers.toml).
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text("[handoff]\nauto_wake = true\n", encoding="utf-8")
    env = {"CCX_HUB": str(hub)}

    r1 = _run_cli(
        "handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude",
        "--handoff-id", "loop-guard-1", "## Next\n- Review diff\n",
        env=env,
    )
    assert r1.returncode == 0, r1.stderr
    out1 = json.loads(r1.stdout)
    assert out1["wake"]["attempted"] is True
    assert out1["wake"]["ok"] is True
    assert out1["wake"]["via"] == "hook"
    # Consume and assert the config-driven wake notice actually arrived for claude.
    notices = wake.take(p, "claude", None, repo)
    assert len(notices) == 1 and "loop-guard-1" in notices[0]

    baton_before = (repo / ".ccx" / "handoff.md").read_text(encoding="utf-8")

    # First ack WITHOUT --write-receipt, then backfill WITH --write-receipt + --wake.
    r_ack_no_file = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "loop-guard-1",
        "--by", "claude", "--state", "accepted", "--step", "Step 5",
        env=env,
    )
    assert r_ack_no_file.returncode == 0, r_ack_no_file.stderr
    assert "receipt_file" not in json.loads(r_ack_no_file.stdout)

    # Backfill --write-receipt AND explicit --wake: MUST create receipt file, MUST NOT wake codex,
    # MUST NOT transfer lead, and MUST NOT overwrite .ccx/handoff.md.
    r_ack = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "loop-guard-1",
        "--by", "claude", "--state", "accepted", "--step", "Step 5",
        "--write-receipt", "--wake",
        env=env,
    )
    assert r_ack.returncode == 0, r_ack.stderr
    ack = json.loads(r_ack.stdout)
    assert ack["duplicate"] is False
    assert ack["transfer_lead"] is False
    assert ack["kind"] == "receipt"
    assert ack["wake"]["attempted"] is False
    assert ack["wake"]["via"] == "blocked_receipt_loop"
    assert wake.take(p, "codex", None, repo) == []
    assert (repo / ".ccx" / "handoff.md").read_text(encoding="utf-8") == baton_before
    receipt_path = Path(ack["receipt_file"])
    assert receipt_path.exists()
    content = receipt_path.read_text(encoding="utf-8")
    assert "<!-- ccx:handoff from=claude to=codex " in content
    assert "<!-- ccx:receipt ref=loop-guard-1 state=accepted transfer_lead=false -->" in content
    assert "transfer_lead: false" in content

    # Duplicate identical --ack with --write-receipt does NOT write a second receipt file.
    before_files = sorted((repo / ".ccx" / "handoffs").glob("*.md"))
    r_ack2 = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", "loop-guard-1",
        "--by", "claude", "--state", "accepted", "--step", "Step 5",
        "--write-receipt",
        env=env,
    )
    assert r_ack2.returncode == 0, r_ack2.stderr
    ack2 = json.loads(r_ack2.stdout)
    assert ack2["duplicate"] is True
    assert sorted((repo / ".ccx" / "handoffs").glob("*.md")) == before_files

    # Attempting to --ack the receipt's own id is rejected (no receipt-of-receipt ping-pong).
    receipt_id = ack["receipt_handoff_id"]
    r_pingpong = _run_cli(
        "handoff", "--cwd", str(repo), "--ack", receipt_id,
        "--by", "codex", "--state", "accepted",
        env=env,
    )
    assert r_pingpong.returncode != 0


def test_legacy_handoff_cli_remains_compatible_and_requires_to(tmp_path):
    """Existing `ccx handoff --by X --to Y text` keeps its fields (`paste` only where something has to be pasted, see
    test_handoff_arrives); omitting --to exits with code 2."""
    repo = work_repo(tmp_path)
    project.init(repo)
    env = {"CCX_HUB": str(tmp_path / "hub")}

    r_ok = _run_cli("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", "legacy note", env=env)
    assert r_ok.returncode == 0, r_ok.stderr
    out = json.loads(r_ok.stdout)
    for key in ("handoff", "latest", "chars", "to", "reaches"):
        assert key in out
    assert out["to"] == "claude"
    assert out["receipt_state"] == "delivered"
    assert out["wake"]["via"] == "off"

    r_missing_to = _run_cli("handoff", "--cwd", str(repo), "--by", "codex", "missing to", env=env)
    assert r_missing_to.returncode == 2


def test_cross_project_wake_isolation_strict_bool_self_guards_and_safety(tmp_path):
    """Two repos sharing a hub do not overwrite wakes; string 'false' stays off; self-ack/self-wake/symlinks blocked."""
    from ccx import handoff_receipt

    # 1. Non-bool string "false" in config MUST NOT enable auto_wake.
    assert handoff_receipt.auto_wake_enabled({"handoff": {"auto_wake": "false"}}) is False
    assert handoff_receipt.auto_wake_enabled({"handoff": {"auto_wake": "true"}}) is False
    assert handoff_receipt.auto_wake_enabled({"handoff": {"auto_wake": True}}) is True

    # 2. Same handoff_id across two projects under one shared hub keeps both wakes intact.
    (tmp_path / "proj_a").mkdir()
    (tmp_path / "proj_b").mkdir()
    repo_a = work_repo(tmp_path / "proj_a")
    repo_b = work_repo(tmp_path / "proj_b")
    project.init(repo_a)
    project.init(repo_b)
    hub = tmp_path / "hub"
    p = Paths(hub)
    env = {"CCX_HUB": str(hub)}

    ra = _run_cli("handoff", "--cwd", str(repo_a), "--by", "codex", "--to", "claude",
                  "--handoff-id", "shared-id", "--wake", "--target-session", "sA", "task A", env=env)
    rb = _run_cli("handoff", "--cwd", str(repo_b), "--by", "codex", "--to", "claude",
                  "--handoff-id", "shared-id", "--wake", "--target-session", "sB", "task B", env=env)
    assert ra.returncode == 0 and rb.returncode == 0
    assert len(wake.take(p, "claude", "sA", repo_a)) == 1
    assert len(wake.take(p, "claude", "sB", repo_b)) == 1

    # 3. Broadcast `--to any` rejects sender self-ack.
    r_bc = _run_cli("handoff", "--cwd", str(repo_a), "--by", "codex", "--to", "any",
                    "--handoff-id", "bc-1", "open task", env=env)
    assert r_bc.returncode == 0
    r_self_ack = _run_cli("handoff", "--cwd", str(repo_a), "--ack", "bc-1",
                          "--by", "codex", "--state", "accepted", env=env)
    assert r_self_ack.returncode != 0

    # 4. Same-vendor `--wake` without a distinct `--target-session` refuses self-wake.
    r_sw = _run_cli("handoff", "--cwd", str(repo_a), "--by", "claude", "--to", "claude",
                    "--handoff-id", "self-w", "--wake", "fresh baton", env=env)
    assert r_sw.returncode == 0, r_sw.stderr
    assert json.loads(r_sw.stdout)["wake"]["via"] == "skipped_self_wake"

    # 5. Uninitialized directory `--ack nonexistent` fails without creating `.ccx/`.
    bare = tmp_path / "bare"
    bare.mkdir()
    r_bare = _run_cli("handoff", "--cwd", str(bare), "--ack", "missing", "--by", "claude",
                      "--state", "accepted", env=env)
    assert r_bare.returncode != 0
    assert not (bare / ".ccx").exists()

    # 6. Corrupt non-dict entry in handoff.receipts.json causes clean non-zero error on --receipt-status.
    (repo_b / ".ccx" / "handoff.receipts.json").write_text('{"v": 1, "items": {"bad": "not-a-dict"}}', encoding="utf-8")
    r_corrupt = _run_cli("handoff", "--cwd", str(repo_b), "--receipt-status", env=env)
    assert r_corrupt.returncode != 0

    # 7. Symlink/junction at `.ccx/handoffs` escaping outside repo is rejected cleanly.
    (tmp_path / "proj_link").mkdir()
    repo_link = work_repo(tmp_path / "proj_link")
    project.init(repo_link)
    outside = tmp_path / "outside_handoffs"
    outside.mkdir()
    hdir = repo_link / ".ccx" / "handoffs"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(hdir))
    else:
        hdir.symlink_to(outside, target_is_directory=True)
    r_link = _run_cli("handoff", "--cwd", str(repo_link), "--by", "codex", "--to", "claude", "escape", env=env)
    assert r_link.returncode != 0
    assert list(outside.glob("*.md")) == []
