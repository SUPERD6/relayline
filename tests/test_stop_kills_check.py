"""#828: `ccx stop` ends a running acceptance check (and the baseline comparison) with its whole process tree, and the
stopped check carries no verdict (`passed: null`, `stopped: true`). Python and shell stand-ins only; every process a
test cleans up is one whose pid it recorded itself."""
import functools
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_stopped_receipt_848 import stopped

from ccx import automerge, check_baseline, ledger, ui, ways
from ccx.check_shell import find_bash
from ccx.commands.memory import session_runs
from ccx.config import Paths
from ccx.delegate import compact, human_summary, recap, stop_check_state
from ccx.runners import pid_alive
from ccx.workspace import run_check

# the check and a child of its own; both pids are written once the output before the stop is flushed
TREE = """\
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print("before-stop-828b", flush=True)
with open("pids-828b.tmp", "w") as f:
    f.write(f"{os.getpid()} {child.pid}")
os.replace("pids-828b.tmp", "pids-828b.txt")
time.sleep(60)
"""

# a grandchild whose parent has exited, still in the check's process group
ORPHAN = """\
import os, subprocess, sys, time
mid = ("import subprocess, sys;"
       "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
       "open('orphan-828b.txt', 'w').write(str(g.pid))")
subprocess.run([sys.executable, "-c", mid], check=True)
orphan = open("orphan-828b.txt").read()
with open("pids-828b.tmp", "w") as f:
    f.write(f"{os.getpid()} {orphan}")
os.replace("pids-828b.tmp", "pids-828b.txt")
time.sleep(60)
"""

# fails at once in the work tree; in the baseline's clean copy it records its pid and hangs
BASELINE_HANGS = """\
import os, sys, time
if "baseline-tree-" not in os.getcwd():
    sys.exit(1)
with open(sys.argv[1] + ".tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(60)
"""

STOPPED = {"cmd": "x", "exit": -1, "passed": None, "stopped": True, "seconds": 1.0,
           "tail": "stopped by `ccx stop` after 1s: no verdict"}


def stop_when(ready: Path, stop_file: Path):
    """Write the stop file once `ready` exists; `at` gets the moment it was written."""
    at: list[float] = []

    def go():
        end = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        if ready.exists():
            at.append(time.monotonic())
            stop_file.write_text("{}", encoding="utf-8")
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, at


def recorded(f: Path) -> list[int]:
    return [int(x) for x in f.read_text().split()] if f.exists() else []


def still_alive(pids: list[int], wait: float = 10) -> list[int]:
    end = time.monotonic() + wait
    while any(pid_alive(p) for p in pids) and time.monotonic() < end:
        time.sleep(0.1)
    return [p for p in pids if pid_alive(p)]


def clean_up(pids: list[int]) -> None:
    for pid in pids:                           # our own recorded pids, left only if an assertion failed
        if pid_alive(pid):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(pid, 9)


@functools.lru_cache(maxsize=None)
def nested_job_unavailable() -> str:
    """Why this machine cannot put a process in a new Job Object (nested under whatever job runs the tests), "" if it
    can (#911). Plain ctypes, independent of ccx's own code, so a failure here is the machine, not the change."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        job = k.CreateJobObjectW(None, None)
        if not job:
            return f"CreateJobObjectW failed (winerror {ctypes.get_last_error()})"
        try:
            h = k.OpenProcess(0x0101, False, child.pid)          # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            if not h:
                return f"OpenProcess failed (winerror {ctypes.get_last_error()})"
            try:
                if not k.AssignProcessToJobObject(job, h):
                    return f"AssignProcessToJobObject failed (winerror {ctypes.get_last_error()})"
            finally:
                k.CloseHandle(h)
            return ""
        finally:
            k.TerminateJobObject(job, 1)
            k.CloseHandle(job)
    finally:
        child.kill()                             # our own child, by its Popen handle
        child.wait(10)


@pytest.fixture
def windows_job():
    """The tests that need ccx's Windows Job Object to work (#911). On a machine that cannot make one they fail under
    CI (so windows-latest proves the job path, rather than quietly testing the fallback) and are skipped elsewhere."""
    if os.name != "nt":
        return
    why = nested_job_unavailable()
    if why:
        if os.environ.get("CI"):
            pytest.fail(f"CI must be able to make a Windows Job Object: {why}")
        pytest.skip(f"this machine cannot make a nested Windows Job Object: {why}")


LINUX = sys.platform.startswith("linux")


@functools.lru_cache(maxsize=None)
def proc_scan_unavailable() -> str:
    """Why this machine's /proc cannot be read as this process's own pid namespace, "" if it can (#959). Plain os
    calls, independent of ccx's own code, so a failure here is the machine, not the change."""
    me = str(os.getpid())
    try:
        if os.readlink("/proc/self") != me:
            return f"/proc/self is {os.readlink('/proc/self')}, not {me}"
        with open("/proc/self/status", encoding="utf-8", errors="replace") as f:
            ns = [line.split()[1:] for line in f if line.startswith("NSpid:")]
        if ns != [[me]]:
            return f"NSpid is {ns}"
        fd = os.open("/proc/self", os.O_RDONLY | os.O_DIRECTORY)
        try:
            e = os.open("environ", os.O_RDONLY, dir_fd=fd)
            os.read(e, 1)
            os.close(e)
        finally:
            os.close(fd)
    except (OSError, AttributeError) as e:
        return f"{type(e).__name__}: {e}"
    return ""


@pytest.fixture
def linux_proc_scan():
    """The tests that need ccx's Linux report of what a check left running (#959). Linux only; on a machine whose
    /proc cannot be read as ours they fail under CI (so the Ubuntu runner proves the report, rather than quietly
    testing the fallback) and are skipped elsewhere."""
    if not LINUX:
        pytest.skip("the report of processes left running is Linux only (#959)")
    why = proc_scan_unavailable()
    if why:
        if os.environ.get("CI"):
            pytest.fail(f"CI must be able to read /proc as its own: {why}")
        pytest.skip(f"this machine's /proc cannot be read as ours: {why}")


def stop_a_running_check(cmd: str, cwd: Path) -> tuple[dict, float, list[int]]:
    stop_file, ready = cwd / "stop.request", cwd / "pids-828b.txt"
    t, at = stop_when(ready, stop_file)
    try:
        out = run_check(cmd, cwd, timeout=40, log_dir=cwd, stop_file=stop_file)
        returned = time.monotonic()
        t.join(5)
        assert at, "the check never got going"
        pids = recorded(ready)
        assert still_alive(pids) == [], "processes left after the stop"
        return out, returned - at[0], pids
    finally:
        clean_up(recorded(ready))


def assert_interrupted(out: dict) -> None:
    assert (out["passed"], out["stopped"], out["exit"]) == (None, True, -1), out
    assert "stopped by `ccx stop`" in out["tail"] and "no verdict" in out["tail"]
    assert "started" not in out and "status" not in out and "broken" not in out


def test_a_stop_ends_the_running_check_and_its_whole_tree(tmp_path):
    (tmp_path / "tree.py").write_text(TREE, encoding="utf-8", newline="")
    out, after_stop, pids = stop_a_running_check(f'"{sys.executable}" tree.py', tmp_path)
    assert after_stop < 8, after_stop
    assert len(set(pids)) == 2
    assert_interrupted(out)
    assert "before-stop-828b" in Path(out["stdout_path"]).read_text(encoding="utf-8")     # output so far is kept


def test_a_stop_before_the_check_starts_runs_nothing(tmp_path):
    (tmp_path / "mark.py").write_text("open('ran-828b', 'w').close()\n", encoding="utf-8")
    (tmp_path / "stop.request").write_text("{}", encoding="utf-8")
    out = run_check(f'"{sys.executable}" mark.py', tmp_path, log_dir=tmp_path, stop_file=tmp_path / "stop.request")
    assert (out["passed"], out["stopped"], out["started"], out["exit"]) == (None, True, False, -1), out
    assert "stopped by `ccx stop`" in out["tail"]
    assert not (tmp_path / "ran-828b").exists(), "the command was started after the stop"


@pytest.mark.parametrize(("body", "timeout"), [
    ("print('fine')\n", 30),
    ("import sys\nprint('bad')\nsys.exit(3)\n", 30),
    ("import time\ntime.sleep(30)\n", 2),
])
def test_without_a_stop_the_result_is_what_it_was(tmp_path, body, timeout):
    (tmp_path / "c.py").write_text(body, encoding="utf-8")
    cmd = f'"{sys.executable}" c.py'
    before = run_check(cmd, tmp_path, timeout=timeout)
    watched = run_check(cmd, tmp_path, timeout=timeout, stop_file=tmp_path / "stop.request")
    for out in (before, watched):
        out.pop("seconds")
    assert watched == before
    assert "stopped" not in watched


@pytest.mark.skipif(os.name != "nt", reason="the Git Bash route exists on Windows only")
def test_a_stop_ends_a_check_run_through_git_bash(tmp_path):
    if not find_bash(dict(os.environ)):
        pytest.skip("Git Bash not found")
    (tmp_path / "tree.py").write_text(TREE, encoding="utf-8", newline="")
    cmd = f'export X828B=1; "{Path(sys.executable).as_posix()}" tree.py'
    out, after_stop, _ = stop_a_running_check(cmd, tmp_path)
    assert after_stop < 8, after_stop
    assert_interrupted(out)


def test_a_stop_ends_an_orphan_in_the_checks_process_group(tmp_path, windows_job):
    # Windows: taskkill /T cannot find an orphan whose parent has exited; the check's Job Object ends it (#911)
    (tmp_path / "orphan.py").write_text(ORPHAN, encoding="utf-8", newline="")
    out, after_stop, pids = stop_a_running_check(f'"{sys.executable}" orphan.py', tmp_path)
    assert after_stop < 8, after_stop
    assert len(set(pids)) == 2
    assert_interrupted(out)


def checks_in(tmp_path: Path, script: str):
    """A clean Git tree holding `chk.py`, and a Checks with the baseline comparison on."""
    repo, run_dir = tmp_path / "repo", tmp_path / "run"
    repo.mkdir()
    run_dir.mkdir()
    (repo / "chk.py").write_text(script, encoding="utf-8", newline="")
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q"], ["add", "chk.py"], ["commit", "-qm", "init"]):
        subprocess.run([*g, *args], cwd=repo, check=True)
    record: dict = {}
    checks = check_baseline.Checks({"defaults": {"check_timeout_sec": 40}, "check": {"baseline": "on_fail"}}, repo,
                                   run_dir, record, run_check, enabled=True, stop_file=run_dir / "stop.request")
    return repo, run_dir, record, checks


def test_a_stopped_check_gets_no_baseline_run(tmp_path):
    repo, run_dir, record, checks = checks_in(tmp_path, "print('ok')\n")
    (run_dir / "stop.request").write_text("{}", encoding="utf-8")
    out = checks(f'"{sys.executable}" chk.py')
    assert (out["passed"], out["stopped"]) == (None, True)
    assert len(record["checks"]) == 1 and "check_baseline" not in record and "baseline_comparison" not in out


def test_a_stop_during_the_baseline_leaves_it_unknown(tmp_path):
    ready = tmp_path / "baseline-ready-828b"
    repo, run_dir, record, checks = checks_in(tmp_path, BASELINE_HANGS)
    t, at = stop_when(ready, run_dir / "stop.request")
    try:
        out = checks(f'"{sys.executable}" chk.py "{ready}"')
        returned = time.monotonic()
        t.join(5)
        assert at, "the baseline never got going"
        assert returned - at[0] < 15
        assert still_alive(recorded(ready)) == []
        assert out["passed"] is False and out["baseline_comparison"] == "Unknown"     # the main check did fail
        base = record["check_baseline"]
        assert base["status"] == "Unknown" and base["check"]["stopped"] is True
        assert "ccx stop" in base["reason"] or "cleanup_path" in base
    finally:
        clean_up(recorded(ready))


def test_the_receipt_says_interrupted_not_failed():
    rec = stopped(dict(STOPPED))
    res = compact(rec)
    assert (res["check"]["passed"], res["check"]["stopped"], res["check"]["exit"]) == (None, True, -1)
    assert stop_check_state(rec) == "interrupted, no result"
    assert "the acceptance check was interrupted" in res["hint"] and "failed" not in res["hint"]
    assert "ccx resume" in res["hint"]
    assert "acceptance check: interrupted, no result" in human_summary(rec, res)[0]
    never = stopped({**STOPPED, "started": False})
    assert stop_check_state(never) == "not run"
    assert "no acceptance check had run" in compact(never)["hint"]
    assert compact(never)["check"]["started"] is False
    assert ui.check_view(STOPPED)["stopped"] is True and ui.check_view(STOPPED)["passed"] is None


def test_the_ledger_and_autonomy_do_not_call_a_stopped_check_failed(tmp_path):
    p = Paths(tmp_path)
    run_id = "20261205-000000-828b"
    rec = {**stopped(dict(STOPPED)), "run_id": run_id, "ts": time.time(), "cwd": str(tmp_path)}
    rec["attempts"] = [{**a, "agent": "codex", "seconds": 1.0} for a in rec["attempts"]]   # what a ledger row reads
    ledger.append(p, rec)
    row = [r for r in ledger.rows(p) if r.get("run_id") == run_id and not r.get("type")][0]
    assert row["check"]["passed"] is None and row["check"]["stopped"] is True
    d = p.runs / run_id
    d.mkdir(parents=True)
    ledger.write_record(d, rec)
    why = automerge.merge(p, run_id, {"level": "L2", "auto_merge": True}, {})["why_not"]
    assert any("check was stopped" in w for w in why), why
    assert "the check failed" not in why


# A process that keeps the check's pipes open and that the tree kill misses: its parent has exited (enough on
# Windows, where the check's Job Object still ends it, #911) and, for POSIX, it is in a session of its own (#959).
# It prints before it writes its pid file, so once the file is there the line is in the pipe.
HOLDER_LEAF = """\
import os, time
print("leaf-911-started", flush=True)
with open("leaf-828b.tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace("leaf-828b.tmp", "leaf-828b.pid")
time.sleep(60)
"""
HOLDER_MID = """\
import subprocess, sys
subprocess.Popen([sys.executable, "leaf.py"], start_new_session=True)   # ignored on Windows
"""
HOLDER_CHECK = """\
import os, subprocess, sys, time
print("check-963-started", flush=True)
subprocess.run([sys.executable, "mid.py"], check=True)
while not os.path.exists("leaf-828b.pid"):
    time.sleep(0.05)
with open("pids-828b.tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace("pids-828b.tmp", "pids-828b.txt")
time.sleep(60)
"""
# ccx's side in an interpreter of its own: it has to return in time and then exit, a pipe still being read.
# "nojob" makes ccx's Windows Job Object unavailable, so the fallback (today's kill) is what runs
CALLER = """\
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
if sys.argv[3] == "nojob":
    import ccx.runners
    ccx.runners._tree_job_new = lambda: (None, "made unavailable by the test")
from ccx.workspace import run_check
stop = Path("stop.request") if sys.argv[2] == "stop" else None
out = run_check(f'"{sys.executable}" check.py', Path.cwd(), timeout=40 if stop else 10, stop_file=stop,
                log_dir=Path.cwd())
Path("result.json").write_text(json.dumps({"out": out, "returned": time.time()}), encoding="utf-8")
"""
HINT = "some of its processes may still be running"


def holder_files(tmp_path: Path) -> None:
    for name, body in (("leaf.py", HOLDER_LEAF), ("mid.py", HOLDER_MID), ("check.py", HOLDER_CHECK),
                       ("caller.py", CALLER)):
        (tmp_path / name).write_text(body, encoding="utf-8", newline="")


def stdout_of(out: dict) -> str:
    return Path(out["stdout_path"]).read_text(encoding="utf-8") if out.get("stdout_path") else ""


@pytest.mark.parametrize("job", ["job", "nojob"])
@pytest.mark.parametrize("how", ["stop", "timeout"])
def test_a_process_holding_the_pipes_does_not_delay_the_return(tmp_path, how, job, request):
    if job == "nojob" and os.name != "nt" and not LINUX:
        pytest.skip("the fallback is made by replacing _tree_job_new, which does something on Windows and Linux only")
    ended = os.name == "nt" and job == "job"     # the job ends the orphan; else it is missed (fallback, POSIX #959)
    reported = LINUX and job == "job"            # Linux does not end it either, but says so (#959)
    if ended:
        request.getfixturevalue("windows_job")
    if reported:
        request.getfixturevalue("linux_proc_scan")
    holder_files(tmp_path)
    ready, leaf = tmp_path / "pids-828b.txt", tmp_path / "leaf-828b.pid"
    root = str(Path(__file__).resolve().parents[1])
    started = time.time()
    caller = subprocess.Popen([sys.executable, "caller.py", root, how, job], cwd=tmp_path, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while not ready.exists() and time.time() < started + 30:
            time.sleep(0.05)
        assert ready.exists(), "the check never got going"
        asked = time.time()
        if how == "stop":
            (tmp_path / "stop.request").write_text("{}", encoding="utf-8")
        caller.wait(timeout=40)                  # the leaf holds the pipes for 60 s
        assert caller.returncode == 0
        result = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
        out = result["out"]
        if how == "stop":
            assert result["returned"] - asked < 20, result["returned"] - asked
            assert (out["passed"], out["stopped"], out["exit"]) == (None, True, -1), out
        else:
            assert result["returned"] - started < 35, result["returned"] - started
            assert (out["passed"], out["exit"]) == (False, -1), out
        # what the check and the leaf printed is kept, also when ccx gave up on the held pipes (#963)
        assert "check-963-started" in stdout_of(out) and "leaf-911-started" in stdout_of(out), stdout_of(out)
        if ended:
            assert still_alive(recorded(leaf)) == [], "the orphan outlived the check"
            assert HINT not in out["tail"], out["tail"]
            if how == "timeout":
                assert out["tail"] == "timed out after 10s", out["tail"]
            assert "tree_job" not in out, out
        elif reported:
            (pid,) = recorded(leaf)
            assert pid_alive(pid), "ccx must not end what it reports (#959)"
            said = ("at least 1 process it started is still running (ccx did not end it; pids and start times under "
                    "tree_job in this check's record)")
            assert out["tail"].endswith("; " + said) and HINT not in out["tail"], out["tail"]
            if how == "timeout":
                assert out["tail"] == f"timed out after 10s; {said}", out["tail"]
            assert str(pid) not in out["tail"], out["tail"]                       # pids only in the run record
            assert f"pid {pid} started " in out["tree_job"] and "comm=python" in out["tree_job"], out
            assert len(re.findall(r"pid \d+", out["tree_job"])) == 1, out
        else:
            assert HINT in out["tail"], out["tail"]
            if how == "timeout":
                assert out["tail"] == f"timed out after 10s; {HINT}", out["tail"]
        if job == "nojob":
            assert out["tree_job"] == "unavailable (made unavailable by the test)", out
    finally:
        clean_up(recorded(ready) + recorded(leaf))
        if caller.poll() is None:
            caller.kill()


@pytest.mark.skipif(os.name != "nt", reason="the Git Bash route exists on Windows only")
def test_an_orphan_in_a_git_bash_check_is_ended(tmp_path, windows_job):
    """Git Bash lets every child leave a job that allows it (#911): the check's job must not allow breakaway."""
    if not find_bash(dict(os.environ)):
        pytest.skip("Git Bash not found")
    holder_files(tmp_path)
    ready, leaf = tmp_path / "pids-828b.txt", tmp_path / "leaf-828b.pid"
    try:
        t0 = time.monotonic()
        out = run_check(f'export X911=1; "{Path(sys.executable).as_posix()}" check.py', tmp_path, timeout=10,
                        log_dir=tmp_path)
        assert time.monotonic() - t0 < 25
        assert ready.exists() and leaf.exists(), out
        assert (out["passed"], out["exit"], out["tail"]) == (False, -1, "timed out after 10s"), out
        assert still_alive(recorded(leaf) + recorded(ready)) == [], "processes left after the timeout"
        assert "leaf-911-started" in stdout_of(out)
    finally:
        clean_up(recorded(ready) + recorded(leaf))


# A check that ends normally and leaves a background process behind: its parent has exited and its output goes to
# DEVNULL, so it does not hold the check's pipes (one that does is waited for until the timeout, then ended)
BG_MID = """\
import os, subprocess, sys
bg = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
with open("bg-911.tmp", "w") as f:
    f.write(str(bg.pid))
os.replace("bg-911.tmp", "bg-911.pid")
"""
BG_CHECK = """\
import subprocess, sys
subprocess.run([sys.executable, "bgmid.py"], check=True)
print("check-911-done", flush=True)
"""


def test_a_background_process_outlives_a_check_that_ended_normally(tmp_path):
    """No kill-on-close: what a passing check leaves running (a dev server, a build daemon) keeps running (#911)."""
    (tmp_path / "bg.py").write_text(BG_CHECK, encoding="utf-8", newline="")
    (tmp_path / "bgmid.py").write_text(BG_MID, encoding="utf-8", newline="")
    bg = tmp_path / "bg-911.pid"
    try:
        out = run_check(f'"{sys.executable}" bg.py', tmp_path, timeout=30)
        assert out["passed"] is True, out
        assert out["seconds"] < 20, out
        time.sleep(1)
        assert recorded(bg) and all(pid_alive(p) for p in recorded(bg)), "the background process was ended"
    finally:
        clean_up(recorded(bg))


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects only")
def test_ccx_can_make_a_tree_job_here(windows_job):
    """ccx's own job helpers work where the plain ctypes check in `windows_job` does (#911)."""
    from ccx import runners
    job, why = runners._tree_job_new()
    assert job and why == "", why
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert runners._tree_job_add(job, child.pid) == ""
        runners._tree_job_end(job)
        assert child.wait(timeout=10) is not None                   # ended through the job
    finally:
        runners._tree_job_close(job)
        if child.poll() is None:
            child.kill()


def test_the_recap_line_says_interrupted_not_failed():
    for chk, said in ((STOPPED, "check=interrupted (no result)"),
                      ({**STOPPED, "started": False}, "check=not-run (stopped)")):
        rec = stopped(dict(chk))
        line = recap(rec, compact(rec))
        assert said in line and "check=failed" not in line and "exit -1" not in line, line


def test_a_stop_before_the_baseline_starts_makes_no_clone(tmp_path, monkeypatch):
    (tmp_path / "stop.request").write_text("{}", encoding="utf-8")
    calls: list = []
    monkeypatch.setattr(check_baseline, "_git", lambda *a: calls.append(a) or "")
    start = {"status": "ready", "repo": str(tmp_path / "repo"), "head": "x", "relative_cwd": ".", "git_options": {}}
    out = check_baseline.run_baseline(start, "cmd", tmp_path, 5, lambda *a, **k: calls.append("run"),
                                      stop_file=tmp_path / "stop.request")
    assert out["status"] == "Unknown" and "ccx stop" in out["reason"] and "check" not in out, out
    assert calls == [] and not list(tmp_path.glob("baseline-tree-*"))


def test_memory_and_ways_do_not_call_a_stopped_check_failed(tmp_path):
    p = Paths(tmp_path)
    run_id = "20261205-000001-828b"
    rec = {**stopped(dict(STOPPED)), "run_id": run_id, "ts": time.time(), "cwd": str(tmp_path),
           "lead_session": "lead-828b"}
    rec["attempts"] = [{**a, "agent": "codex", "seconds": 1.0} for a in rec["attempts"]]
    ledger.append(p, rec)
    d = p.runs / run_id
    d.mkdir(parents=True)
    ledger.write_record(d, rec)
    line = session_runs(p, "lead-828b")
    assert "check stopped (no result)" in line and "FAILED" not in line, line
    assert ways._check_words(STOPPED) == "check stopped (no result)"
    assert ways._check_words({"passed": False, "exit": 3}) == "check FAILED (exit 3)"
    assert ways._check_words({"passed": True}) == "check passed"
    assert ways._check_words(None) == "no check command"
