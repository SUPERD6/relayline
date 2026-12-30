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
from test_queue_accept import AcceptEnv
from ccx import board, cli, hookbudget, hooktimeout, learn, memory, oslock, project
from ccx import queue as wq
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
            f"    with memory.locked(p, timeout=60):\n"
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
                 "with memory.locked(paths()):\n    print('held', flush=True)\n    time.sleep(120)\n")
    try:
        _wait_line(kid, "held")
        with pytest.raises(memory.Busy):          # really held by the child
            with mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2), memory.locked(p):
                pass
    finally:
        kid.kill()                                 # our own child, by its handle
        kid.wait(30)
    t0 = time.monotonic()
    with memory.locked(p, timeout=5):
        pass
    assert time.monotonic() - t0 < 2


def test_a_hook_cut_off_by_its_time_limit_leaves_no_lock_behind(tmp_path):
    """The issue's case: the start hook leaves with os._exit while its worker holds the memory lock."""
    p = paths()
    kid = _child("import sys, time\nfrom ccx import hooktimeout, memory\nfrom ccx.config import paths\np = paths()\n"
                 "def fn():\n    with memory.locked(p):\n        sys.__stdout__.write('held\\n'); sys.__stdout__.flush()\n"
                 "        time.sleep(120)\n"
                 "hooktimeout.run('mem delta', fn, p, timeout=1.0)\n")
    _wait_line(kid, "held")
    assert kid.wait(30) == 0                      # os._exit(0) at the limit
    assert hooktimeout.log_file(p).exists()
    t0 = time.monotonic()
    with memory.locked(p, timeout=5):
        pass
    assert time.monotonic() - t0 < 2
    assert not (p.state / "memory.lock").exists()    # the old name is not made


# ------------------------------------------------------------------ the old file names
def _old(f: Path, age: float = 0.0) -> Path:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("", encoding="utf-8")
    if age:
        os.utime(f, (time.time() - age, time.time() - age))
    return f


def test_old_lock_files_do_not_matter_and_are_left_alone(tmp_path):
    p = paths()
    root = tmp_path / "proj"
    # what an older ccx that crashed leaves (more than 10 s old), and the routing state's old name, never waited for
    old = [_old(p.state / "memory.lock", 60), _old(root / ".ccx" / "board.lock", 60),
           _old(p.state / "routing-state.json.lock")]
    t0 = time.monotonic()
    memory.add(p, "a note", by="codex")
    board.post(root, "codex", "claude", "hello")
    tr = learn.module(p, "routing")
    with learn.state_lock(tr.state_path()):
        pass
    assert time.monotonic() - t0 < 3
    assert all(f.exists() for f in old)
    assert (p.state / memory.LOCK_NAME).exists() and (root / ".ccx" / board.LOCK_NAME).exists()
    assert (root / ".ccx" / "seen" / ".gitignore").read_text(encoding="utf-8") == "*\n"     # the new file stays: ignored


@pytest.mark.parametrize("which", ["memory", "board"])
def test_a_young_old_style_lock_is_waited_for_and_never_deleted(tmp_path, which):
    """During the upgrade an older ccx still writes under memory.lock / board.lock: once the OS lock is held, a file of
    that name younger than 10 s is waited for (within the same wait), then Busy; it is never deleted here."""
    p = paths()
    root = tmp_path / "proj"
    if which == "memory":
        old, write = p.state / memory.LEGACY_NAME, lambda: memory.add(p, "after the old one", by="codex")
    else:
        old, write = root / ".ccx" / board.LEGACY_NAME, lambda: board.post(root, "codex", "claude", "after the old one")
    _old(old)
    with mock.patch.object(hookbudget, "lock_wait", lambda w: 0.3):
        with pytest.raises(oslock.Busy, match="older ccx"):
            write()
    assert old.exists()                                            # still the older ccx's
    t = threading.Timer(0.4, old.unlink)                           # the older ccx is done: it deletes its own file
    t.start()
    t0 = time.monotonic()
    with mock.patch.object(hookbudget, "lock_wait", lambda w: 5.0):
        write()
    t.join()
    assert 0.3 <= time.monotonic() - t0 < 5


def test_without_os_locks_the_block_runs_and_says_so(tmp_path, capsys):
    """oslock.hold's other way out: a file system that cannot lock (Unlockable) runs the block without a lock, in one
    stderr line and, in a hook, a line in its error log, as the other callers of take() do."""
    def cannot(*a, **k):
        raise oslock.Unlockable("no locks on this file system")

    def fn():
        with oslock.hold(tmp_path / "x.os.lock", 1.0, "the test state"):
            ran.append(1)
        return 0

    ran, p = [], paths()
    with mock.patch.object(oslock, "take", cannot):
        fn()
        assert not hooktimeout.error_log(p).exists()                  # no hook runs: only said
        assert "the test state: no lock here" in capsys.readouterr().err
        hooktimeout.run("turn", fn, p, timeout=2.0)
    assert ran == [1, 1]
    assert "the test state: no lock here" in capsys.readouterr().err
    row, = hooktimeout.recent_errors(p)
    assert (row["cmd"], row["step"], row["type"]) == ("turn", "the test state lock", "Unlockable")


def test_a_lock_is_waited_for_shortly_also_while_a_hook_only_records():
    """The start summary's own process has no time limit (hooktimeout.recording alone): still a hook's short wait."""
    assert hookbudget.lock_wait(10.0) == 10.0
    with hooktimeout.recording("start summary", paths()):
        assert hookbudget.lock_wait(10.0) == hookbudget.HOOK_LOCK_WAIT_S
    assert hookbudget.lock_wait(10.0) == 10.0


def test_a_lock_file_that_cannot_be_opened_runs_the_block_without_a_lock(tmp_path, capsys):
    """The real way take() fails (open raises OSError: a read-only folder, a private path): Unlockable, so hold() runs
    the block without the lock and says so; a memory write still goes through."""
    def refused(*a, **k):
        raise PermissionError(13, "Permission denied")

    p = paths()
    with mock.patch("ccx.oslock.open", refused, create=True):
        with oslock.hold(tmp_path / "x.os.lock", 1.0, "the test state"):
            pass
        memory.add(p, "written without a lock", by="codex")
    assert "no lock here (PermissionError" in capsys.readouterr().err
    assert "written without a lock" in memory._journal(p).read_text(encoding="utf-8")


def test_a_board_an_older_ccx_started_gets_its_lock_file_ignored(tmp_path):
    """A project that only uses say/reply on a board an older ccx started: the new lock file stays out of git, and
    neither a message, a look (`ccx turn`) nor a run's notice changes the project's own .gitignore."""
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    board.post(root, "codex", "claude", "hello")
    gi = root / ".gitignore"
    gi.write_text("".join(x + "\n" for x in board.IGNORES), encoding="utf-8")    # what an older ccx put there
    (root / ".ccx" / board.LOCK_NAME).unlink()
    subprocess.run(["git", "add", ".gitignore"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"],
                   cwd=root, check=True)
    board.post(root, "claude", "codex", "a reply", reply_to=1)
    board.read(root, "codex")
    board.post_run(root, {"run_id": "r1", "to": "codex"}, "started")
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                            capture_output=True, text=True, check=True).stdout
    assert status == ""


def test_reading_a_project_without_a_board_makes_no_lock_file(tmp_path):
    assert board.read(tmp_path, "codex") == []
    assert not (tmp_path / ".ccx").exists()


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


def test_two_busy_memory_locks_leave_time_for_the_rest_of_a_two_second_hook(tmp_path, monkeypatch):
    elapsed = 0.0
    waits = []

    def busy(path, wait, held):
        nonlocal elapsed
        waits.append(wait)
        elapsed += wait
        raise held()

    monkeypatch.setattr(oslock, "take", busy)
    with hookbudget.using(hookbudget.Budget(2.0, clock=lambda: elapsed)):
        for place in (paths(), project.ProjectPaths(tmp_path)):
            with pytest.raises(memory.Busy), memory.locked(place):
                pytest.fail("wrote under a busy lock")
        assert len(waits) == 2 and all(0 < wait <= 0.5 for wait in waits)
        assert hookbudget.time_left() >= 1.0


class TestHooksSkipABusyLock(Env):
    HOOK = {"CCX_HOOK_TIMEOUT_S": "2", "CCX_NO_START_ARCHIVE": "1"}

    def test_session_start_skips_busy_memory_and_shows_it_next_time(self):
        # Exercise real locks and cursor recovery. A hard timeout in an unrelated
        # later step emits the saved hints but not buffered stderr. Test the actual
        # two-second lock budget above, independently of runner load.
        env = {**self.HOOK, "CCX_HOOK_TIMEOUT_S": "10"}
        p = paths()
        project.init(self.work)
        memory.add(p, "hub note one", by="codex")
        memory.add(project.ProjectPaths(self.work), "project line one", by="codex")
        with held(p.state / memory.LOCK_NAME), held(self.work / ".ccx" / memory.LOCK_NAME):
            t0 = time.monotonic()
            r = self.ccx("mem", "delta", "--as", "claude", env=env)
            took = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(took, 15)                            # a busy lock never waits out the old 10 s per step
        self.assertIn(say("hint_mem_busy", p), r.stdout)
        self.assertNotIn("still running", r.stdout)              # that line is about the start-summary process
        self.assertIn(say("hint_project_busy", p), r.stdout)
        self.assertNotIn("hub note one", r.stdout)
        self.assertIn("shared memory notes skipped this time", r.stderr)
        self.assertEqual(r.stderr.count("skipped this time"), 2, r.stderr)
        self.assertEqual(r.stderr.count("for 0.5s"), 2, r.stderr)       # what each lock was waited for, however slow the host is
        self.assertFalse(hooktimeout.log_file(p).exists())   # inside the budget: no os._exit
        rows = [json.loads(x) for x in hooktimeout.error_log(p).read_text(encoding="utf-8").splitlines()]
        self.assertIn("shared memory notes", {x["step"] for x in rows})
        r = self.ccx("mem", "delta", "--as", "claude", env=env)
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


@contextlib.contextmanager
def _busy_routing(p):
    """Another process holds the routing state's lock; every wait for it is short."""
    tr = learn.module(p, "routing")
    with held(tr.state_path().with_name(tr.state_path().name + ".os.lock")), \
            mock.patch.object(hookbudget, "lock_wait", lambda w: 0.2):
        yield


def _rungs(p):
    tr = learn.module(p, "routing")
    return json.loads(tr.state_path().read_text(encoding="utf-8")) if tr.state_path().exists() else None


def test_a_verdict_is_written_even_when_learning_from_it_waits_in_vain():
    """Callers such as `ccx accept` or `ccx undo --wrong` have done their part before the verdict: it is written, the
    answer says the learning is pending (not "nothing was written"), and a later `ccx verify` learns it once."""
    from ccx import ledger, verdicts
    p = paths()
    rid, _ = _run(p)
    with _busy_routing(p):
        out = verdicts.verify(p, rid, True, "looks right")
    assert out["verdict"] is True and "pending" in out["learn_skipped"]
    assert "nothing was written" not in out["learn_skipped"]
    rec = ledger.load_run(p, rid)
    assert rec["verdict"]["ok"] is True and rec.get("learned") is None and rec["learn_pending"]["ok"] is True
    again = verdicts.verify(p, rid, True, "looks right")            # free now: learned this time
    assert again["learned"] and "learn_skipped" not in again
    assert "learn_pending" not in ledger.load_run(p, rid)
    assert verdicts.learn_pending_sweep(p) == []                    # nothing left for the sweep


def test_a_changed_verdict_left_unlearned_is_learned_by_the_sweep_once(tmp_path):
    """The lead turns an auto-learned "right" into "wrong" while the state is busy: the sweep learns the correction
    later, once; the same verdict given again afterwards learns nothing more."""
    from ccx import ledger, verdicts
    p = paths()
    rid, rec = _run(p)
    learn.record_outcomes(p, rec, final_ok=True)                   # what the run taught when it ended
    ledger.write_record(p.runs / rid, {**rec, "learned": "auto"})
    with _busy_routing(p):
        out = verdicts.verify(p, rid, False, "wrong after all", "wrong")
    assert "learn_skipped" in out
    before = _rungs(p)
    assert verdicts.learn_pending_sweep(p) == [rid]
    learned = _rungs(p)
    assert learned != before and ledger.load_run(p, rid)["learned"] == "lead"
    assert verdicts.learn_pending_sweep(p) == []
    assert verdicts.verify(p, rid, False, "wrong after all", "wrong")["learned"] == []
    assert _rungs(p) == learned


def test_one_run_that_cannot_be_learned_does_not_stop_the_others(capsys, monkeypatch):
    from ccx import ledger, verdicts
    p = paths()
    for rid in ("r1", "r2"):
        _run(p, rid)
        with _busy_routing(p):
            verdicts.verify(p, rid, True, "right")
    real = learn.record_outcomes

    def broken(p, record, **kw):
        if record["run_id"] == "r1":
            raise learn.SkillError("the routing skill is damaged")
        return real(p, record, **kw)

    monkeypatch.setattr(learn, "record_outcomes", broken)
    assert verdicts.learn_pending_sweep(p) == ["r2"]
    assert "r1: not learned yet (SkillError)" in capsys.readouterr().err
    assert ledger.load_run(p, "r1").get("learn_pending")
    monkeypatch.setattr(learn, "record_outcomes", real)
    assert verdicts.learn_pending_sweep(p) == ["r1"]


def test_a_new_verdict_over_a_pending_one_decides_from_the_one_before(tmp_path):
    """right (auto) -> wrong (busy, pending) -> right again: as if the unlearned "wrong" never was, nothing to learn."""
    from ccx import ledger, verdicts
    p = paths()
    rid, rec = _run(p)
    learn.record_outcomes(p, rec, final_ok=True)
    ledger.write_record(p.runs / rid, {**rec, "learned": "auto"})
    with _busy_routing(p):
        verdicts.verify(p, rid, False, "wrong", "wrong")
    before = _rungs(p)
    assert verdicts.verify(p, rid, True, "right after all")["learned"] == []
    assert _rungs(p) == before and "learn_pending" not in ledger.load_run(p, rid)
    assert verdicts.learn_pending_sweep(p) == []


def test_the_verify_command_writes_nothing_while_the_state_is_busy():
    """`ccx verify RUN --ok N` has done nothing else yet: a busy state stops it with exit 3, no verdict written."""
    p = paths()
    rid, _ = _run(p)
    before = (p.runs / rid / "run.json").read_bytes()
    out = io.StringIO()
    with _busy_routing(p), contextlib.redirect_stdout(out):
        rc = cli.main(["verify", rid, "--ok", "1"])
    assert rc == 3 and "busy" in json.loads(out.getvalue())["error"]
    assert (p.runs / rid / "run.json").read_bytes() == before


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


# ------------------------------------------------------------------ round 3 of the review
def test_an_old_style_lock_dated_in_the_future_is_not_waited_for(tmp_path):
    """A clock set back or a network drive's clock: an mtime ahead of now is not "younger than 10 s"."""
    p = paths()
    old = _old(p.state / memory.LEGACY_NAME)
    os.utime(old, (time.time() + 3600, time.time() + 3600))
    t0 = time.monotonic()
    with mock.patch.object(hookbudget, "lock_wait", lambda w: 5.0):
        memory.add(p, "not held up", by="codex")
    assert time.monotonic() - t0 < 2 and old.exists()


def test_an_old_style_lock_a_few_seconds_ahead_still_counts_as_held():
    """A network drive's clock a little ahead: within 10 s either way the older ccx's lock is waited for."""
    p = paths()
    old = _old(p.state / memory.LEGACY_NAME)
    os.utime(old, (time.time() + 5, time.time() + 5))
    with mock.patch.object(hookbudget, "lock_wait", lambda w: 0.3):
        with pytest.raises(oslock.Busy, match="older ccx"):
            memory.add(p, "held up", by="codex")
    assert old.exists()


def _pending_run(p, rid="r-pend"):
    from ccx import ledger, verdicts
    _run(p, rid)
    with _busy_routing(p):
        verdicts.verify(p, rid, True, "right")
    assert ledger.load_run(p, rid).get("learn_pending")
    return rid


def _pending_rows(p, rid):
    from ccx import ledger
    return [r for r in ledger.rows(p) if r.get("type") == "learn_pending" and r.get("run_id") == rid]


def test_the_pending_sweep_waits_for_a_verdict_lock_only_briefly_in_a_hook():
    from ccx import verdicts
    p = paths()
    rid = _pending_run(p)
    with held(p.runs / rid / "verdict.lock"), hookbudget.using(hookbudget.Budget(0.4, clock=lambda: 100.0)):
        t0 = time.monotonic()
        assert verdicts.learn_pending_sweep(p) == []
        assert time.monotonic() - t0 < 1.5                     # not the 2 s a command waits
    assert verdicts.learn_pending_sweep(p) == [rid]           # free: learned now


def test_the_pending_sweep_closes_the_mark_of_a_run_that_is_gone():
    import shutil
    from ccx import verdicts
    p = paths()
    rid = _pending_run(p)
    shutil.rmtree(p.runs / rid)
    assert verdicts.learn_pending_sweep(p) == []
    last = _pending_rows(p, rid)[-1]
    assert last["open"] is False and last.get("gone") is True
    n = len(_pending_rows(p, rid))
    verdicts.learn_pending_sweep(p)
    assert len(_pending_rows(p, rid)) == n                    # closed: not tried again


def test_a_broken_pending_sweep_does_not_stop_the_probable_verdicts():
    from ccx import startup_maintenance, verdicts
    p = paths()
    boom = mock.Mock(side_effect=RuntimeError("bad pending record"))
    with mock.patch.object(verdicts, "learn_pending_sweep", boom), \
            mock.patch.object(startup_maintenance, "_claim_upkeep", lambda p: True), \
            mock.patch("ccx.delegate.soft_verdicts", return_value=[]) as soft, \
            mock.patch("ccx.ability.after_verdict"):
        startup_maintenance.maintain(p)
        assert soft.called
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["verify", "--sweep"])
    assert rc == 0 and "recorded" in json.loads(out.getvalue())



class TestLearnSkippedIsPassedOn(AcceptEnv):
    """`ccx q accept`, `ccx q done` and `ccx undo --wrong` with the routing state busy (held by this test process): the
    verdict is written and their answer carries learn_skipped. They wait verdicts.LEARN_WAIT_S for it, not 10 s:
    with 10 s, accept and q done lost the queue lock they write the verdict under (another writer takes it over
    after 10 s) and stopped with "queue lock lost"."""

    def busy(self):
        return held(self.hub / "ccx" / "routing-state.json.os.lock")

    def test_accept(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, record={"route": {"b": 4}})
        with self.busy():
            out = self.accept(q1)
        row = out["accepted"][0]
        self.assertEqual(row["id"], q1)
        self.assertIn("pending", row["learn_skipped"])
        self.assertTrue(self.rec(row["run"])["learn_pending"])

    def test_q_done(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, record={"route": {"b": 4}})
        with self.busy():
            r = self.ccx("q", "done", q1, "--ok", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pending", json.loads(r.stdout)["learn_skipped"][q1])
        self.assertTrue(wq.load(self.work)["items"][q1]["verdict"])

    def test_undo_wrong(self):
        self.repo()
        self.env["FAKE_TOUCH"] = "1"
        r = self.ccx("run", "--to", "codex", "--b", "3", "--mode", "write", "--review", "off", "--check", "exit 0",
                     "change a", env={"FAKE_WRITE": f"{self.work / 'shared.txt'}=changed\n"})
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        run = json.loads(r.stdout)["run_id"]
        with self.busy():
            r = self.ccx("undo", run, "--apply", "--wrong")
        self.assertIn(r.returncode, (0, 2), r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["verdict"], "recorded as wrong (undo --wrong)")
        self.assertIn("pending", out["learn_skipped"])
