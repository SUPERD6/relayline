"""#1502 follow-up: a session start cut off at its time limit must not mark a handoff as seen without showing it.

The receipt store's lock is held by another process; the session-start hook (`ccx mem delta`) runs with its real
2 s limit. Whatever happens in between, the handoff is shown at least once: in that start, or in the next one."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import work_repo  # noqa: E402

from ccx import project  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
TEXT = "Verify the PR checks before merging"


def _ccx(*args, cwd, env=None, timeout=60):
    return subprocess.run([sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"), *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8", env={**os.environ, **(env or {})},
                          timeout=timeout)


def _hold_lock(lock: Path, seconds: float) -> subprocess.Popen:
    code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from ccx import oslock; "
            "f = oslock.take(Path(sys.argv[2]), 5, lambda: RuntimeError('busy')); print('held', flush=True); "
            "time.sleep(float(sys.argv[3])); oslock.let_go(f)")
    proc = subprocess.Popen([sys.executable, "-B", "-c", code, str(REPO), str(lock), str(seconds)],
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def _seen(repo: Path) -> list:
    f = repo / ".ccx" / "handoff.seen.json"
    return json.loads(f.read_text(encoding="utf-8")).get("claude", []) if f.exists() else []


def test_busy_receipt_lock_never_hides_a_handoff(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _ccx("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", "--handoff-id", "baton-1502",
             f"## Next\n- {TEXT}\n", cwd=repo)
    assert r.returncode == 0, r.stderr
    lock = repo / ".ccx" / "handoff.receipts.lock"
    holder = _hold_lock(lock, 6)
    try:
        t0 = time.monotonic()
        first = _ccx("mem", "delta", "--as", "claude", cwd=repo, env={"CCX_HOOK_TIMEOUT_S": "2"})
        took = time.monotonic() - t0
    finally:
        holder.wait(timeout=30)
    assert first.returncode == 0, first.stderr
    (name,) = [f.name for f in (repo / ".ccx" / "handoffs").glob("*.md")]
    # the invariant: shown in this start, or still unseen so the next start shows it
    assert TEXT in first.stdout or name not in _seen(repo), (took, first.stdout[-500:])
    second = _ccx("mem", "delta", "--as", "claude", cwd=repo, env={"CCX_HOOK_TIMEOUT_S": "0"})
    assert second.returncode == 0, second.stderr
    assert TEXT in first.stdout + second.stdout
    assert name in _seen(repo)
    third = _ccx("mem", "delta", "--as", "claude", cwd=repo, env={"CCX_HOOK_TIMEOUT_S": "0"})
    assert TEXT not in third.stdout               # once shown, once only


def test_deferred_handoff_is_marked_only_on_commit(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _ccx("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", f"## Next\n- {TEXT}\n", cwd=repo)
    assert r.returncode == 0, r.stderr
    assert TEXT in project.pending_handoff(repo, "claude", defer=True)
    assert _seen(repo) == []                      # a hook cut off here leaves it for the next start
    assert TEXT in project.pending_handoff(repo, "claude", defer=True)
    project.commit_handoff()
    assert len(_seen(repo)) == 1
    assert project.pending_handoff(repo, "claude", defer=True) == ""
    project.commit_handoff()                      # nothing pending: a no-op
    project.commit_handoff()
    assert len(_seen(repo)) == 1


def test_busy_lock_leaves_the_receipt_delivered_not_read(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _ccx("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", "--handoff-id", "baton-busy",
             f"## Next\n- {TEXT}\n", cwd=repo)
    assert r.returncode == 0, r.stderr
    holder = _hold_lock(repo / ".ccx" / "handoff.receipts.lock", 3)
    try:
        t0 = time.monotonic()
        assert TEXT in project.pending_handoff(repo, "claude")
        assert time.monotonic() - t0 < 1.5        # the short hook wait, not the 3 s one
    finally:
        holder.wait(timeout=30)
    st = _ccx("handoff", "--cwd", str(repo), "--receipt-status", "--handoff-id", "baton-busy", cwd=repo)
    assert st.returncode == 0, st.stderr
    assert json.loads(st.stdout)["item"]["state"] == "delivered"     # not claimed as read when it could not be


def _start_cut_off(repo, monkeypatch, *, saved: bool):
    """Run the start hook in this process; it is cut off at the step that would save the handoff text, before the
    text is saved (`saved=False`) or right after it (`saved=True`), as `hookbudget.checkpoint` orders them."""
    from ccx import hookbudget
    from ccx.cli import main
    real = hookbudget.hints

    def hints(parts, agent, on_saved=None):
        if any(TEXT in x for x in parts if x):
            if saved and on_saved:
                on_saved()
            raise hookbudget.Exhausted()
        return real(parts, agent, on_saved)
    monkeypatch.setattr(hookbudget, "hints", hints)
    monkeypatch.chdir(repo)
    try:
        main(["mem", "delta", "--as", "claude"])
    except hookbudget.Exhausted:
        pass


def test_start_cut_off_before_the_handoff_is_saved_leaves_it_unseen(tmp_path, monkeypatch):
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _ccx("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", f"## Next\n- {TEXT}\n", cwd=repo)
    assert r.returncode == 0, r.stderr
    _start_cut_off(repo, monkeypatch, saved=False)
    assert _seen(repo) == []                     # not printed, so not marked: the next start shows it
    _start_cut_off(repo, monkeypatch, saved=True)
    assert len(_seen(repo)) == 1                 # printed by the cut-off hook, so marked once (shown once)


def test_checkpoint_marks_after_saving_and_still_stops_at_the_deadline():
    import pytest
    from ccx import hookbudget
    now = [0.0]
    b = hookbudget.Budget(2, clock=lambda: now[0])
    seen_ready = []
    with hookbudget.using(b):
        hookbudget.checkpoint("first", on_saved=lambda: seen_ready.append(b.ready))
        assert seen_ready == ["first\n"]
        now[0] = 5.0                                   # past the deadline: saved and marked, then stopped
        with pytest.raises(hookbudget.Exhausted):
            hookbudget.checkpoint("handoff", on_saved=lambda: seen_ready.append(b.ready))
    assert seen_ready == ["first\n", "handoff\n"]


def test_checkpoint_after_the_runner_printed_saves_and_marks_nothing():
    import pytest
    from ccx import hookbudget
    b = hookbudget.Budget(2)
    marked = []
    with hookbudget.using(b):
        hookbudget.checkpoint("before")
        assert b.take() == "before\n"                  # the hook runner printed this at the hard limit
        with pytest.raises(hookbudget.Exhausted):
            hookbudget.checkpoint("handoff", on_saved=lambda: marked.append(1))
    assert marked == [] and b.ready == "before\n"      # not printed, so not marked: the next start shows it


def test_hard_limit_while_the_handoff_is_built_leaves_it_unseen(tmp_path, monkeypatch):
    """The runner prints at the limit while the worker is still building the handoff; the worker then reaches the
    handoff's checkpoint. Nothing was printed of it, so it stays unseen."""
    import threading
    from ccx import hookbudget, hooktimeout
    repo = work_repo(tmp_path)
    project.init(repo)
    r = _ccx("handoff", "--cwd", str(repo), "--by", "codex", "--to", "claude", f"## Next\n- {TEXT}\n", cwd=repo)
    assert r.returncode == 0, r.stderr
    printed, go = threading.Event(), threading.Event()
    real = project.pending_handoff

    def slow(*a, **k):
        out = real(*a, **k)
        printed.wait(10)                               # held here until the runner has printed and "exited"
        go.set()
        return out
    monkeypatch.setattr(project, "pending_handoff", slow)

    def fake_exit(code):
        printed.set()
        go.wait(10)
        import time as _t
        _t.sleep(0.5)                                  # the worker reaches the checkpoint meanwhile
        raise SystemExit(code)
    monkeypatch.setattr(hooktimeout.os, "_exit", fake_exit)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("CCX_HOOK_TIMEOUT_S", "2")
    from ccx.cli import main
    import sys
    stdout, stderr = sys.stdout, sys.stderr
    try:
        main(["mem", "delta", "--as", "claude"])
    except SystemExit:
        pass
    finally:
        sys.stdout, sys.stderr = stdout, stderr        # the runner "exited" with them still swapped
    assert printed.is_set() and go.is_set()            # the interleaving really happened, not an early stop
    for th in threading.enumerate():
        if th.name == "ccx-hook":                      # the hook's worker (ccx/hooktimeout.py)
            th.join(5)
            assert not th.is_alive()
    assert _seen(repo) == []
