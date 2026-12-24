"""Two scripted writers and a real joint check (#1479). No provider or user settings."""
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "demo" / "joint_check.py"


def run_demo(tmp_path, **overrides):
    scratch = tmp_path / "temp space"
    scratch.mkdir()
    env = {**os.environ, "TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch), **overrides}
    return subprocess.run([sys.executable, "-I", "-S", "-B", str(SCRIPT)], env=env, cwd=tmp_path,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=180)


def test_joint_check_reopens_the_same_piece_and_leaves_the_caller_alone(tmp_path):
    outer = tmp_path / "caller"
    outer.mkdir()
    guard = outer / "config.toml"
    guard.write_text("invalid caller config", encoding="utf-8")
    r = run_demo(tmp_path, GIT_DIR=str(outer), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="commit.gpgsign",
                 GIT_CONFIG_VALUE_0="true", CCX_HUB=str(outer), CCX_CONFIG=str(guard), HOME=str(outer),
                 USERPROFILE=str(outer), CODEX_HOME=str(outer), CODEX_SQLITE_HOME=str(outer),
                 CLAUDE_CONFIG_DIR=str(outer), DSH_HOME=str(outer))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert "scripted" in lines[0].lower()
    assert [s.split()[0] for s in lines[1:]] == ["CHECK", "CHECK", "MERGE", "ROLLBACK", "REOPEN", "RETRY", "PASS"]
    assert lines[1].split()[1] == lines[3].split()[1] == "q1"
    assert all(lines[i].split()[1] == "q2" for i in (2, 4, 5, 6))
    assert "USD" in lines[4] and "EUR" in lines[4]
    assert "2 accepted" in lines[-1]
    assert list(outer.iterdir()) == [guard] and guard.read_text(encoding="utf-8") == "invalid caller config"
    assert not list((tmp_path / "temp space").iterdir())


def test_joint_check_requires_git_instead_of_printing_a_canned_result(tmp_path):
    r = run_demo(tmp_path, PATH=str(tmp_path))
    assert r.returncode != 0 and "Git is required" in r.stderr
    assert "PASS" not in r.stdout


@pytest.mark.parametrize("failure", [{}, {"exit": 1, "tail": "unrelated error"},
                                     {"exit": 2, "tail": "expected USD, got EUR"}])
def test_unexpected_failure_is_not_proof_of_the_conflict(failure):
    demo = runpy.run_path(str(SCRIPT))
    rows = [{"id": "q1", "result": "merged", "head": "a", "check": {"passed": True}},
            {"id": "q2", "result": "rolled_back", "check": failure}]
    with pytest.raises(RuntimeError, match="cause of rollback"):
        demo["verify_rollback"](rows, "q1", "q2", "a")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows double-click launcher")
def test_windows_joint_check_launcher_does_not_hide_a_failure(tmp_path):
    launcher = "try-joint-check.cmd"

    def click(folder):
        env = {**os.environ, "PATH": str(Path(sys.executable).parent) + ";" + os.environ["PATH"]}
        return subprocess.run([os.environ["COMSPEC"], "/d", "/c", ".\\" + launcher], cwd=folder,
                              capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=180)

    ok = click(SCRIPT.parent)
    assert ok.returncode == 0 and b"PASS" in ok.stdout and b"ROLLBACK" in ok.stdout, (ok.stdout, ok.stderr)
    incomplete = tmp_path / "partial & offline"
    incomplete.mkdir()
    (incomplete / launcher).write_bytes((SCRIPT.parent / launcher).read_bytes())
    failed = click(incomplete)
    assert failed.returncode and b"PASS" not in failed.stdout and b"Demo failed" in failed.stdout


@pytest.mark.parametrize("records", [
    [{"id": "q1", "run": "first"}, {"id": "q2", "run": "old"}, {"id": "q2", "run": "repair"}],
    [{"id": "q1"}, {"id": "q2", "run": "repair"}],
    [{"id": "q1", "run": "different"}, {"id": "q2", "run": "repair"}],
    [{"id": "q1", "run": "first"}, {"id": "q2", "run": "old"}],
])
def test_the_reopened_queue_must_match_both_runs_exactly(records):
    demo = runpy.run_path(str(SCRIPT))
    with pytest.raises(RuntimeError, match="queue"):
        demo["checked_items"](records, {"q1": "first", "q2": "repair"})


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("unexpected", ["refused", "rollback_failed", "conflict", "failed", "dirty_after"])
def test_extra_failures_cannot_be_hidden_by_a_successful_merge(retry, unexpected):
    demo = runpy.run_path(str(SCRIPT))
    accepted = ("q2", "repair") if retry else ("q1", "first")
    reply = {"accepted": [{"id": accepted[0], "run": accepted[1], "head": "tip", "check": {"passed": True}}],
             unexpected: [{"id": "q3"}]}
    rolled_back = None if retry else ("q2", "old")
    if not retry:
        reply["rolled_back"] = [{"id": "q2", "run": "old"}]
    with pytest.raises(RuntimeError, match="unexpected acceptance"):
        demo["verify_acceptance"](reply, accepted, "tip", rolled_back)


def test_rollback_must_not_contradict_the_check_result():
    demo = runpy.run_path(str(SCRIPT))
    bad = {"exit": 1, "passed": True, "tail": "expected USD, got EUR"}
    rows = [{"id": "q1", "result": "merged", "head": "a", "check": {"passed": True}},
            {"id": "q2", "result": "rolled_back", "check": bad}]
    with pytest.raises(RuntimeError, match="cause of rollback"):
        demo["verify_rollback"](rows, "q1", "q2", "a")


def test_a_dirty_checkout_cannot_confirm_the_rollback(tmp_path):
    demo = runpy.run_path(str(SCRIPT))
    calls = {("show", "HEAD:currency.txt"): "USD", ("status", "--porcelain"): "M  currency.txt"}
    # A staged edit can leave both the shop commit and the price check looking right.
    check = demo["verify_shop"]
    check.__globals__["git"] = lambda cwd, *args: calls[args]
    with pytest.raises(RuntimeError, match="working tree"):
        check(tmp_path)


@pytest.mark.parametrize("bad", ["accepted", "rolled_back", "error"])
def test_the_cli_and_the_journal_cannot_report_incompatible_outcomes(bad):
    demo = runpy.run_path(str(SCRIPT))
    good = {"passed": True}
    failure = {"exit": 1, "tail": "expected USD, got EUR"}
    if bad == "error":
        rows = [{"id": "q1", "result": "merged", "head": "tip", "check": good},
                {"id": "q2", "result": "rolled_back", "check": failure, "rollback_error": "incomplete"}]
        with pytest.raises(RuntimeError, match="cause of rollback"):
            demo["verify_rollback"](rows, "q1", "q2", "tip")
        return
    if bad == "accepted":
        good["exit"] = 1
    else:
        failure["passed"] = True
    reply = {"accepted": [{"id": "q1", "run": "first", "head": "tip", "check": good}],
             "rolled_back": [{"id": "q2", "run": "old", "check": failure}]}
    with pytest.raises(RuntimeError):
        demo["verify_acceptance"](reply, ("q1", "first"), "tip", ("q2", "old"))
