"""#1526: the memory, board and routing-state locks are OS locks (oslock.hold / task_routing._Lock) the system lets go
of when the holder dies. Nobody deletes or takes them over after 10 s any more, so two writers are never inside at once;
a busy lock in a session hook skips that step within the hook's time; a command waits its 10 s, then stops with a
clear error and writes nothing. The old file names (memory.lock, board.lock, <state>.lock) are not used."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from test_ccx import Env
from ccx import board, cli, hookbudget, hooktimeout, learn, memory, oslock, project
from ccx.config import paths
from ccx.lang import say

ROOT = Path(__file__).resolve().parent.parent
TR_FILE = ROOT / "skills" / "task-routing" / "scripts" / "task_routing.py"


def _routing_script():
    spec = importlib.util.spec_from_file_location("tr_1526", TR_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _child(code: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def _wait_line(proc: subprocess.Popen, want: str, timeout: float = 30) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        line = proc.stdout.readline()
        if line.strip() == want:
            return
        if not line and proc.poll() is not None:
            raise AssertionError(f"child ended before {want!r}: {proc.stderr.read()}")
    raise AssertionError(f"no {want!r} from the child")


@contextlib.contextmanager
def held(path: Path):
    """Hold the OS lock at `path` from this process (another handle, so every other taker meets it)."""
    f = oslock.take(path, 1, RuntimeError)
    try:
        yield
    finally:
        oslock.let_go(f)


# ------------------------------------------------------------------ never two holders at once
def _pairs(log: Path) -> list[str]:
    lines = log.read_text(encoding="utf-8").split()
    assert len(lines) % 2 == 0
    for i in range(0, len(lines), 2):           # every "in" is followed by the same holder's "out"
        who_in, who_out = lines[i].split(":"), lines[i + 1].split(":")
        assert who_in[1] == "in" and who_out == [who_in[0], "out"], lines[i:i + 2]
    return lines


def test_processes_never_hold_the_memory_lock_together(tmp_path):
    log = tmp_path / "inside.log"
    code = (f"import time\nfrom ccx import memory\nfrom ccx.config import paths\np = paths()\n"
            f"for i in range(15):\n"
            f"    with memory._lock(p, timeout=60):\n"
            f"        open({str(log)!r}, 'a').write('%s:in ' % NAME)\n"
            f"        time.sleep(0.01)\n"
            f"        open({str(log)!r}, 'a').write('%s:out ' % NAME)\n")
    kids = [_child(f"NAME = 'p{n}'\n" + code) for n in range(3)]
    for k in kids:
        assert k.wait(120) == 0, k.stderr.read()
    assert len(_pairs(log)) == 3 * 15 * 2


@pytest.mark.parametrize("which", ["board", "routing"])
def test_threads_never_hold_the_board_or_routing_lock_together(tmp_path, which):
    log, root = [], tmp_path / "proj"
    tr = _routing_script()
    target = tmp_path / "routing-state.json"
    lock = threading.Lock()

    def taker(n):
        if which == "board":
            return board._lock(root, timeout=60)
        # the skill script's own lock and ccx's lock for the same file must keep each other out too
        return tr._Lock(target, wait=60) if n % 2 else learn.state_lock(target, timeout=60)

    def work(n):
        for _ in range(15):
            with taker(n):
                with lock:
                    log.append(f"t{n}:in")
                time.sleep(0.005)
                with lock:
                    log.append(f"t{n}:out")

    ts = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
    f = tmp_path / "log"
    f.write_text(" ".join(log), encoding="utf-8")
    assert len(_pairs(f)) == 4 * 15 * 2


# ------------------------------------------------------------------ a dead holder keeps nobody out
def test_a_killed_holder_does_not_block_the_next_one(tmp_path):
    p = paths()
    kid = _child("import time\nfrom ccx import memory\nfrom ccx.config import paths\n"
                 "with memory._lock(paths()):\n    print('held', flush=True)\n    time.sleep(120)\n")
    try:
        _wait_line(kid, "held")
        with pytest.raises(memory.Busy):          # really held by the child
            with mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2), memory._lock(p):
                pass
    finally:
        kid.kill()                                 # our own child, by its handle
        kid.wait(30)
    t0 = time.monotonic()
    with memory._lock(p, timeout=5):
        pass
    assert time.monotonic() - t0 < 2


def test_a_hook_cut_off_by_its_time_limit_leaves_no_lock_behind(tmp_path):
    """The issue's case: the start hook leaves with os._exit while its worker holds the memory lock."""
    p = paths()
    kid = _child("import sys, time\nfrom ccx import hooktimeout, memory\nfrom ccx.config import paths\np = paths()\n"
                 "def fn():\n    with memory._lock(p):\n        sys.__stdout__.write('held\\n'); sys.__stdout__.flush()\n"
                 "        time.sleep(120)\n"
                 "hooktimeout.run('mem delta', fn, p, timeout=1.0)\n")
    _wait_line(kid, "held")
    assert kid.wait(30) == 0                      # os._exit(0) at the limit
    assert hooktimeout.log_file(p).exists()
    t0 = time.monotonic()
    with memory._lock(p, timeout=5):
        pass
    assert time.monotonic() - t0 < 2
    assert not (p.state / "memory.lock").exists()    # the old name is not made


# ------------------------------------------------------------------ the old file names
def test_old_lock_files_do_not_matter_and_are_left_alone(tmp_path):
    p = paths()
    root = tmp_path / "proj"
    old = [p.state / "memory.lock", root / ".ccx" / "board.lock", p.state / "routing-state.json.lock"]
    for f in old:                                  # what an older ccx (or one that crashed) leaves
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    t0 = time.monotonic()
    memory.add(p, "a note", by="codex")
    board.post(root, "codex", "claude", "hello")
    tr = learn.module(p, "routing")
    with learn.state_lock(tr.state_path()):
        pass
    assert time.monotonic() - t0 < 3
    assert all(f.exists() for f in old)
    assert (p.state / memory.LOCK_NAME).exists() and (root / ".ccx" / board.LOCK_NAME).exists()
    assert ".ccx/*.lock" in (root / ".gitignore").read_text(encoding="utf-8")   # the new file stays: ignored


# ------------------------------------------------------------------ a command waits, then says so and writes nothing
def test_a_busy_memory_lock_stops_a_command_with_a_clear_error():
    p = paths()
    memory.add(p, "first", by="codex")
    before = memory._journal(p).read_text(encoding="utf-8")
    out = io.StringIO()
    with held(p.state / memory.LOCK_NAME), mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2), \
            contextlib.redirect_stdout(out):
        rc = cli.main(["mem", "add", "second", "--by", "codex"])
    assert rc == 3
    err = json.loads(out.getvalue())
    assert err["ok"] is False and "memory is busy" in err["error"] and "nothing was written" in err["error"]
    assert memory._journal(p).read_text(encoding="utf-8") == before


def test_the_default_wait_outside_a_hook_is_still_ten_seconds():
    assert not hookbudget.in_hook()
    assert hookbudget.lock_wait(10.0) == 10.0


def test_a_busy_routing_script_lock_raises_and_record_says_so(tmp_path, monkeypatch):
    tr = _routing_script()
    target = tmp_path / "state.json"
    with held(target.with_name("state.json.os.lock")):
        with pytest.raises(tr.LockBusy):
            with tr._Lock(target, wait=0.2):
                pass
        monkeypatch.setenv("TASK_ROUTING_HOME", str(tmp_path))
        real = tr._Lock
        monkeypatch.setattr(tr, "_Lock", lambda t: real(t, wait=0.2))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = tr.main(["record", "--rung", "codex:m:low", "--b", "4", "--ok", "1"])
    assert rc == 3 and "busy" in json.loads(out.getvalue())["error"]
    assert not target.exists()


def test_record_outcomes_learns_nothing_while_one_of_its_locks_is_busy():
    """Both state locks are taken first: a busy split lock leaves the routing state as it was (no half record)."""
    p = paths()
    tr, sp = learn.module(p, "routing"), learn.module(p, "split")
    rec = {"route": {"b": 4, "minutes": 10}, "attempts": [{"agent": "codex", "model": "m", "effort": "low"}]}
    before = tr.state_path().read_bytes() if tr.state_path().exists() else None
    with held(sp.state_path().with_name(sp.state_path().name + ".os.lock")), \
            mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2):
        with pytest.raises(learn.Busy):
            learn.record_outcomes(p, rec, final_ok=True)
    assert (tr.state_path().read_bytes() if tr.state_path().exists() else None) == before
    assert "kind_noted" not in rec
    assert learn.record_outcomes(p, rec, final_ok=True)           # free again: learned once, whole


# ------------------------------------------------------------------ in a hook: skip within the budget
def test_inside_a_hook_the_wait_is_short_and_inside_the_budget():
    seen = []

    def fn():
        seen.append(hookbudget.lock_wait(10.0))
        return 0

    hooktimeout.run("mem delta", fn, paths(), timeout=2.0)
    assert 0 < seen[0] <= hookbudget.HOOK_LOCK_WAIT_S
    with hookbudget.using(hookbudget.Budget(0.4, clock=lambda: 100.0)):       # 0.4 s left: half of it
        assert hookbudget.lock_wait(10.0) == pytest.approx(0.2)
    hooktimeout.run("mem delta", fn, paths(), timeout=0)          # no limit set: still a hook, still short
    assert seen[1] == hookbudget.HOOK_LOCK_WAIT_S


class TestHooksSkipABusyLock(Env):
    HOOK = {"CCX_HOOK_TIMEOUT_S": "2", "CCX_NO_START_ARCHIVE": "1"}

    def test_session_start_skips_busy_memory_and_shows_it_next_time(self):
        p = paths()
        project.init(self.work)
        memory.add(p, "hub note one", by="codex")
        memory.add(project.ProjectPaths(self.work), "project line one", by="codex")
        with held(p.state / memory.LOCK_NAME), held(self.work / ".ccx" / memory.LOCK_NAME):
            t0 = time.monotonic()
            r = self.ccx("mem", "delta", "--as", "claude", env=self.HOOK)
            took = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(took, 15)                            # a busy lock never waits out the old 10 s per step
        self.assertIn(say("hint_mem_busy", p), r.stdout)
        self.assertIn(say("hint_project_busy", p), r.stdout)
        self.assertNotIn("hub note one", r.stdout)
        self.assertIn("shared memory notes skipped this time", r.stderr)
        self.assertFalse(hooktimeout.log_file(p).exists())   # inside the budget: no os._exit
        rows = [json.loads(x) for x in hooktimeout.error_log(p).read_text(encoding="utf-8").splitlines()]
        self.assertIn("shared memory notes", {x["step"] for x in rows})
        r = self.ccx("mem", "delta", "--as", "claude", env=self.HOOK)
        self.assertIn("hub note one", r.stdout)                # the cursor had not moved
        self.assertIn("project line one", r.stdout)

    def test_a_turn_skips_a_busy_board_and_shows_the_message_next_turn(self):
        project.init(self.work)
        board.post(self.work, "codex", "claude", "board hello")
        stdin = json.dumps({"cwd": str(self.work), "prompt": "go on"})
        with held(self.work / ".ccx" / board.LOCK_NAME):
            t0 = time.monotonic()
            r = self.ccx("turn", "--as", "claude", env=self.HOOK, stdin=stdin)
            took = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(took, 15)
        self.assertIn(board.BUSY_LINE, r.stdout)
        self.assertNotIn("board hello", r.stdout)
        self.assertIn("skipped this time", r.stderr)
        self.assertFalse(hooktimeout.log_file(paths()).exists())
        r = self.ccx("turn", "--as", "claude", env=self.HOOK, stdin=stdin)
        self.assertIn("board hello", r.stdout)


# ------------------------------------------------------------------ verdicts while the learned state is busy
def _run(p, rid="r-1526"):
    from ccx import ledger
    d = p.runs / rid
    d.mkdir(parents=True)
    rec = {"run_id": rid, "ok": True, "state": "finished", "result": {"status": "done"}, "kind": "ok",
           "route": {"b": 4}, "attempts": [{"agent": "codex", "model": "m", "effort": "low"}]}
    ledger.write_record(d, rec)
    return rid, rec


def test_a_verdict_is_written_even_when_learning_from_it_waits_in_vain():
    """Callers such as `ccx accept` or `ccx undo --wrong` have done their part before the verdict: it is written, the
    answer says what was not learned, and `learned` stays unset so a later `ccx verify` learns it."""
    from ccx import ledger, verdicts
    p = paths()
    rid, _ = _run(p)
    tr = learn.module(p, "routing")
    with held(tr.state_path().with_name(tr.state_path().name + ".os.lock")), \
            mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2):
        out = verdicts.verify(p, rid, True, "looks right")
    assert out["verdict"] is True and "busy" in out["learn_skipped"]
    rec = ledger.load_run(p, rid)
    assert rec["verdict"]["ok"] is True and rec.get("learned") is None
    again = verdicts.verify(p, rid, True, "looks right")            # free now: learned this time
    assert again["learned"] and "learn_skipped" not in again


def test_a_probable_verdict_is_not_written_while_the_learned_state_is_busy():
    """The sweep's own verdict: nothing written at all, so a later sweep does all of it (never a verdict that taught
    routing nothing)."""
    from ccx import ledger, verdicts
    p = paths()
    rid, rec = _run(p)
    before = (p.runs / rid / "run.json").read_bytes()
    tr = learn.module(p, "routing")
    with held(tr.state_path().with_name(tr.state_path().name + ".os.lock")), \
            mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2):
        with pytest.raises(learn.Busy):
            verdicts._soft_verdict(p, ledger.load_run(p, rid), True, "", "auto")
    assert (p.runs / rid / "run.json").read_bytes() == before
