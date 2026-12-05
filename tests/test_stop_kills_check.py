"""#828: `ccx stop` ends a running acceptance check (and the baseline comparison) with its whole process tree, and the
stopped check carries no verdict (`passed: null`, `stopped: true`). Python and shell stand-ins only; every process a
test cleans up is one whose pid it recorded itself."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_stopped_receipt_848 import stopped

from ccx import autonomy, check_baseline, ledger, ui
from ccx.check_shell import find_bash
from ccx.config import Paths
from ccx.delegate import compact, human_summary, stop_check_state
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


@pytest.mark.skipif(os.name == "nt", reason="known limit: taskkill /T cannot find an orphan whose parent has exited "
                                            "(a Windows Job Object is a follow-up)")
def test_a_stop_ends_an_orphan_in_the_checks_process_group(tmp_path):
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
    why = autonomy.merge(p, run_id, {"level": "L2", "auto_merge": True}, {})["why_not"]
    assert any("check was stopped" in w for w in why), why
    assert "the check failed" not in why
