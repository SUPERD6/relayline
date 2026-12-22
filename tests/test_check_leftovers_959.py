"""#959: on Linux, a check's processes that moved to a session or process group of their own outlive a timeout or a
stop (kill_tree only reaches the check's process group). ccx does not end them (the maintainer chose "report only"):
it says how many are left in the check's `tail`, and names them (pid, start time, comm) only in the check's record
(`tree_job`: run.json, a relay record file, the `q accept` ledger event), never in what ccx prints or prompts. Pure
tests stand in for /proc and run everywhere; the real ones are Linux only. Every process a test starts writes its pid
and is ended by that pid or by its own Popen handle, never by name."""
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_stop_kills_check import LINUX, clean_up, linux_proc_scan, recorded, stop_when  # noqa: F401 — the fixture

from ccx import runners
from ccx.runners import CHECK_TREE_VAR, pid_alive
from ccx.workspace import _left_hint, run_check


def mark(token="tok", start=100, pgrp=50):
    m = runners._TreeMark()
    m.token, m.start, m.pgrp = token, start, pgrp
    return m


def stat(pid, comm, start, pgrp=1):
    """A /proc/<pid>/stat line: field 5 (the 3rd after the comm) is the process group, field 22 (the 20th) the start
    time."""
    return f"{pid} ({comm}) S 1 {pgrp} 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 {start} 1 1 1".encode()


class FakeProc:
    """/proc as a dict {pid: (stat bytes, environ bytes) or an exception to raise}. Each open gives a real fd on the
    null device (closed by the code under test), so nothing closes a stranger's fd."""

    def __init__(self, monkeypatch, procs):
        self.procs, self.fds = procs, {}
        monkeypatch.setattr(runners, "_proc_pids", lambda: list(self.procs))
        monkeypatch.setattr(runners, "_proc_open", self.open)
        monkeypatch.setattr(runners, "_proc_read", self.read)

    def open(self, pid):
        if isinstance(self.procs.get(pid), FileNotFoundError):
            raise self.procs[pid]
        fd = os.open(os.devnull, os.O_RDONLY)
        self.fds[fd] = pid
        return fd

    def read(self, fd, name):
        got = self.procs[self.fds[fd]]
        if isinstance(got, Exception):
            raise got
        if callable(got):
            got = got()
        return got[0] if name == "stat" else got[1]


def env(*items):
    return b"\0".join(x.encode() for x in items) + b"\0"


# ---- pure: everywhere ----

@pytest.mark.parametrize(("environ", "found"), [
    (env("A=1", f"{CHECK_TREE_VAR}=tok", "B=2"), True),
    (env(f"{CHECK_TREE_VAR}=outer:tok"), True),                 # appended inside another ccx's check
    (env(f"{CHECK_TREE_VAR}=tok:inner"), True),
    (env(f"{CHECK_TREE_VAR}=other"), False),
    (env(f"{CHECK_TREE_VAR}=tokx"), False),                     # a whole item only, never a substring
    (env(f"X{CHECK_TREE_VAR}=tok"), False),
    (env("A=tok"), False),
    (b"", False),
    (f"{CHECK_TREE_VAR}=\xff:tok".encode("latin-1"), True),   # a byte that is not ASCII in another token
])
def test_which_environment_carries_the_token(environ, found):
    assert runners._carries(environ, "tok") is found


def test_the_stat_fields_are_read_after_the_last_parenthesis():
    assert runners._stat_fields(stat(7, "a) (b", 4242, pgrp=9)) == ("a) (b", 9, 4242)
    assert runners._stat_fields(stat(7, "x" * 15, 1)) == ("x" * 15, 1, 1)


def test_the_token_goes_into_a_copy_of_the_environment():
    outer = os.environ.get(CHECK_TREE_VAR)      # set when these tests run inside another ccx's check: fine
    m = mark()
    given = {"PATH": "p"}
    out = runners._tree_job_env(m, given)
    assert out == {"PATH": "p", CHECK_TREE_VAR: "tok"} and given == {"PATH": "p"}
    assert runners._tree_job_env(m, {CHECK_TREE_VAR: "outer"})[CHECK_TREE_VAR] == "outer:tok"
    assert runners._tree_job_env(None, given) is None and runners._tree_job_env(object(), given) is None
    assert os.environ.get(CHECK_TREE_VAR) == outer                  # ccx's own environment is never changed


def test_the_look_finds_only_this_checks_processes(monkeypatch):
    me = os.getpid()
    FakeProc(monkeypatch, {
        me: (stat(me, "ccx", 500), env(f"{CHECK_TREE_VAR}=tok")),    # ccx itself: never listed
        11: (stat(11, "leaf", 150), env(f"{CHECK_TREE_VAR}=tok")),
        12: (stat(12, "older", 99), env(f"{CHECK_TREE_VAR}=tok")),    # started before the check's root
        13: (stat(13, "same", 100), env(f"{CHECK_TREE_VAR}=outer:tok")),  # same tick as the root: kept
        14: (stat(14, "other", 200), env(f"{CHECK_TREE_VAR}=other")),
        15: PermissionError("another user's"),
        16: FileNotFoundError("gone"),
        17: (b"garbage", env(f"{CHECK_TREE_VAR}=tok")),
        18: (stat(18, "killed", 150, pgrp=50), env(f"{CHECK_TREE_VAR}=tok")),  # in the group the kill reached
        19: (stat(19, "moved", 150, pgrp=51), env(f"{CHECK_TREE_VAR}=tok")),   # left it: listed
    })
    left, why = runners._tree_left(mark())
    assert why == "" and sorted(left) == [(11, 150, "leaf"), (13, 100, "same"), (19, 150, "moved")]
    m = mark()
    m.start = m.pgrp = None                                     # root unknown: nothing left out by start or group
    assert sorted(p for p, _, _ in runners._tree_left(m)[0]) == [11, 12, 13, 18, 19]


@pytest.mark.serial
def test_a_look_that_hangs_gives_up_in_time(monkeypatch):
    release = threading.Event()

    def stuck():
        release.wait(30)
        return stat(22, "late", 300), env(f"{CHECK_TREE_VAR}=tok")
    FakeProc(monkeypatch, {21: (stat(21, "early", 200), env(f"{CHECK_TREE_VAR}=tok")), 22: stuck,
                           23: (stat(23, "after", 200), env(f"{CHECK_TREE_VAR}=tok"))})
    try:
        t0 = time.monotonic()
        left, why = runners._tree_left(mark(), wait=0.5)
        assert time.monotonic() - t0 < 3
        assert (left, why) == ([(21, 200, "early")], "did not finish within 0.5s")
        scan = [t for t in threading.enumerate() if t.name == "ccx-check-scan"]
        assert scan and all(t.daemon for t in scan)             # a stuck read never keeps ccx from exiting
    finally:
        release.set()
        for t in threading.enumerate():                         # done before the fake /proc is taken away
            if t.name == "ccx-check-scan":
                t.join(5)
    assert left == [(21, 200, "early")]                         # what it finds afterwards is dropped


def test_a_look_whose_thread_cannot_start_is_unfinished(monkeypatch):
    def no_thread(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(threading.Thread, "start", no_thread)
    assert runners._tree_left(mark()) == ([], "could not start (no thread: RuntimeError)")


def test_a_look_that_fails_says_with_what(monkeypatch):
    monkeypatch.setattr(runners, "_proc_pids", lambda: 1 / 0)
    assert runners._tree_left(mark()) == ([], "stopped on an error (ZeroDivisionError)")


def test_the_run_record_names_them_and_the_tail_never_does(monkeypatch):
    left = [(1000 + i, 100 + i, f"p{i}") for i in range(12)]
    monkeypatch.setattr(runners, "_tree_left", lambda job: (list(left), ""))
    monkeypatch.setattr(runners, "_boot", lambda: (1_700_000_000, 100))
    count, note = runners._tree_job_left(mark(), "timeout")
    assert count == (12, True)
    assert note.startswith("still running after the timeout, not ended by ccx (may include processes this check "
                           "did not start, and a pid may have been reused since: check the start time and name before "
                           "ending any): pid 1000 started 2023-11-14T22:13:21Z comm=p0, pid 1001 ")
    assert len(re.findall(r"pid \d+", note)) == 10 and note.endswith("comm=p9 (+2 more)")
    monkeypatch.setattr(runners, "_tree_left", lambda job: ([], "did not finish within 2s"))
    assert runners._tree_job_left(mark(), "stop") == (
        (0, False), "the look for processes it started that are still running did not finish within 2s")
    monkeypatch.setattr(runners, "_boot", lambda: ())
    monkeypatch.setattr(runners, "_tree_left", lambda job: ([(5, 1, "x")], ""))
    assert runners._tree_job_left(mark(), "stop")[1].endswith("): pid 5 comm=x")      # start time unknown: left out
    assert runners._tree_job_left(None, "stop") == (None, "")
    monkeypatch.setattr(runners, "_tree_left", lambda job: 1 / 0)
    assert runners._tree_job_left(mark(), "stop") == (                                # no count: the tail as before
        None, "the look for processes it started that are still running failed (ZeroDivisionError)")


@pytest.mark.parametrize(("left", "gave_up", "said"), [
    ((1, True), False, "; at least 1 process it started is still running (ccx did not end it; pids and start times "
                       "under tree_job in this check's record)"),
    ((3, True), True, "; at least 3 processes it started are still running (ccx did not end them; pids and start "
                      "times under tree_job in this check's record)"),
    ((2, False), False, "; at least 2 processes it started are still running (ccx did not end them; pids and start "
                        "times under tree_job in this check's record)"),
    ((0, False), True, "; ccx could not finish checking for processes it started (see tree_job in this check's "
                       "record)"),
    ((0, True), True, "; some of its processes may still be running"),       # found none, yet a pipe is held
    ((0, True), False, ""),
    (None, True, "; some of its processes may still be running"),            # no report here: as before (#963)
    (None, False, ""),
])
def test_what_the_tail_says(left, gave_up, said):
    assert _left_hint(SimpleNamespace(tree_left=left, gave_up=gave_up)) == said


def test_the_hooks_do_nothing_with_a_mark(monkeypatch):
    monkeypatch.setattr(runners, "_start_of", lambda pid: 77)
    m = mark()
    assert runners._tree_job_add(m, 123) == "" and (m.start, m.pgrp) == (77, 123)   # never a reason (poll is Windows)
    assert runners._tree_job_end(m) is None and runners._tree_job_close(m) is None


def test_linux_makes_a_mark_only_when_proc_is_ours(monkeypatch):
    monkeypatch.setattr(runners, "_linux", lambda: True)
    monkeypatch.setattr(runners, "_proc_scan_unavailable", lambda: "")
    job, why = runners._tree_job_new()
    assert isinstance(job, runners._TreeMark) and why == "" and re.fullmatch(r"[0-9a-f]{32}", job.token)
    assert job.token != runners._tree_job_new()[0].token                          # a new token for every check
    monkeypatch.setattr(runners, "_proc_scan_unavailable", lambda: "no /proc")
    assert runners._tree_job_new() == (None, "no /proc")


@pytest.mark.skipif(os.name == "nt", reason="Windows makes a Job Object")
def test_other_posix_systems_make_nothing(monkeypatch):
    monkeypatch.setattr(runners, "_linux", lambda: False)                         # e.g. macOS: as before
    assert runners._tree_job_new() == (None, "")


def test_a_failing_probe_is_a_reason_not_an_error(monkeypatch):
    monkeypatch.setattr(runners, "_PROC_SCAN", None)
    monkeypatch.setattr(runners, "_probe_proc", lambda: 1 / 0)
    assert runners._proc_scan_unavailable() == "ZeroDivisionError: division by zero"


@pytest.mark.skipif(not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd,
                    reason="the probe stops earlier where dir_fd is missing")
@pytest.mark.parametrize(("link", "status", "said"), [
    ("1", "NSpid:\t{me}\n", "/proc/self is 1, not this process"),                    # another namespace's /proc
    ("{me}", "NSpid:\t5\t{me}\n", "NSpid is ['5', '{me}'], not just {me}"),          # an ancestor's, same number
    ("{me}", "Name:\tx\n", "NSpid is missing, not just {me}"),                       # Linux before 4.1
])
def test_the_probe_refuses_a_proc_that_is_not_ours(monkeypatch, link, status, said):
    me = str(os.getpid())
    monkeypatch.setattr(runners, "_proc_self", lambda: (link.format(me=me), status.format(me=me)))
    assert said.format(me=me) in runners._probe_proc()


# ---- real processes: Linux only ----

def wait_for(f: Path, wait: float = 30) -> bool:
    end = time.monotonic() + wait
    while not f.exists() and time.monotonic() < end:
        time.sleep(0.05)
    return f.exists()


# a check whose child starts a leaf in a session of its own (output to the null device, so it holds no pipe) and
# exits; the check then records the leaf's pid and hangs
LEAF_CHECK = """\
import os, subprocess, sys, time
subprocess.run([sys.executable, "-c", (
    "import os, subprocess, sys;"
    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True,"
    " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL);"
    "open('leaf-959.tmp', 'w').write(str(p.pid)); os.replace('leaf-959.tmp', 'leaf-959.pid')")], check=True)
print("check-959-started", flush=True)
time.sleep(60)
"""


def leaf_check(d: Path) -> str:
    d.mkdir(parents=True, exist_ok=True)
    (d / "c.py").write_text(LEAF_CHECK, encoding="utf-8", newline="")
    return f'"{sys.executable}" c.py'


def listed(out: dict) -> list[int]:
    return [int(x) for x in re.findall(r"pid (\d+)", out.get("tree_job", ""))]


@pytest.mark.skipif(not LINUX, reason="Linux only (#959)")
def test_a_leaf_that_holds_no_pipe_is_reported_after_a_timeout(tmp_path, linux_proc_scan):
    """Today's gap: a process left running that holds no pipe got no word at all."""
    leaf = tmp_path / "leaf-959.pid"
    try:
        out = run_check(leaf_check(tmp_path), tmp_path, timeout=4, log_dir=tmp_path)
        (pid,) = recorded(leaf)
        assert pid_alive(pid), "ccx must not end what it reports"
        assert out["tail"] == ("timed out after 4s; at least 1 process it started is still running (ccx did not end "
                               "it; pids and start times under tree_job in this check's record)"), out
        assert listed(out) == [pid] and "check-959-started" in Path(out["stdout_path"]).read_text(encoding="utf-8")
        assert out["seconds"] < 12, out
    finally:
        clean_up(recorded(leaf))


@pytest.mark.skipif(not LINUX, reason="Linux only (#959)")
def test_gnu_timeout_and_its_command_are_reported_after_a_stop(tmp_path, linux_proc_scan):
    """GNU timeout puts itself in a process group of its own (unless --foreground), so a stop misses it and its
    command even while their parents are alive."""
    tmo = shutil.which("timeout")
    if not tmo:
        pytest.skip("GNU timeout not found")
    (tmp_path / "t.py").write_text(
        "import os, time\nprint('leaf-959-started', flush=True)\n"
        "open('pids-959.tmp', 'w').write(f'{os.getpid()} {os.getppid()}')\nos.replace('pids-959.tmp', 'pids-959.txt')\n"
        "time.sleep(60)\n", encoding="utf-8", newline="")
    ready, stop_file = tmp_path / "pids-959.txt", tmp_path / "stop.request"
    t, at = stop_when(ready, stop_file)
    try:
        # `; true`: the shell must not exec timeout in its own place (a session leader cannot leave its group)
        out = run_check(f'"{tmo}" 50 "{sys.executable}" t.py; true', tmp_path, timeout=40, log_dir=tmp_path,
                        stop_file=stop_file)
        t.join(5)
        assert at, "the check never got going"
        leaf, parent = recorded(ready)
        assert (out["passed"], out["stopped"]) == (None, True), out
        assert out["tail"].endswith("; at least 2 processes it started are still running (ccx did not end them; "
                                    "pids and start times under tree_job in this check's record)"), out["tail"]
        assert sorted(listed(out)) == sorted([leaf, parent]) and "comm=timeout" in out["tree_job"], out
        assert pid_alive(leaf) and pid_alive(parent)
    finally:
        clean_up(recorded(ready))


@pytest.mark.skipif(not LINUX, reason="Linux only (#959)")
def test_two_checks_at_once_each_report_only_their_own(tmp_path, linux_proc_scan):
    """Two real run_check calls in one process (as `ccx ui` may run them): neither lists the other's leaf (one that
    started after the other check's root is left out by the token alone), and neither token reaches os.environ.
    `given == before` only guards the caller's mapping (run_check copies it before the token goes in)."""
    outer = os.environ.get(CHECK_TREE_VAR)      # set when these tests run inside another ccx's check: fine
    given = dict(os.environ)
    before = dict(given)
    outs: dict[str, dict] = {}

    def go(name, timeout):
        d = tmp_path / name
        outs[name] = run_check(leaf_check(d), d, timeout=timeout, log_dir=d, env=given)
    threads = [threading.Thread(target=go, args=("a", 4)), threading.Thread(target=go, args=("b", 8))]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(40)
        (a,), (b,) = recorded(tmp_path / "a" / "leaf-959.pid"), recorded(tmp_path / "b" / "leaf-959.pid")
        assert listed(outs["a"]) == [a] and listed(outs["b"]) == [b], outs
        assert pid_alive(a) and pid_alive(b)
        assert os.environ.get(CHECK_TREE_VAR) == outer and given == before
    finally:
        clean_up(recorded(tmp_path / "a" / "leaf-959.pid") + recorded(tmp_path / "b" / "leaf-959.pid"))


# a check that ends normally and leaves a process in a session of its own, holding no pipe
BG_CHECK = """\
import os, subprocess, sys
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open("bg-959.tmp", "w").write(str(p.pid))
os.replace("bg-959.tmp", "bg-959.pid")
"""


@pytest.mark.skipif(not LINUX, reason="Linux only (#959)")
@pytest.mark.serial
def test_others_processes_are_not_listed_and_a_normal_end_reports_nothing(tmp_path, linux_proc_scan):
    """Not listed: processes of this test in sessions of their own, without a token or with another check's, and
    what an earlier check that ended normally left running (it carries that check's token). Those started before the
    timed-out check are left out by their start time alone; `plain_late` and `other_late` start while it runs, so
    they pass that step and only the token leaves them out. The normal end has no report (`tree_job`)."""
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    other_env = {**os.environ, CHECK_TREE_VAR: "0" * 32}
    mine = [subprocess.Popen(sleep, start_new_session=True, **quiet),
            subprocess.Popen(sleep, start_new_session=True, env=other_env, **quiet)]
    bg_dir, now, leaf = tmp_path / "bg", tmp_path / "now", tmp_path / "now" / "leaf-959.pid"
    bg_dir.mkdir()
    (bg_dir / "bg.py").write_text(BG_CHECK, encoding="utf-8", newline="")
    outs: dict[str, dict] = {}
    timeout = 8
    t = None
    try:
        first = run_check(f'"{sys.executable}" bg.py', bg_dir, timeout=30)
        assert first["passed"] is True and "tree_job" not in first, first
        (bg,) = recorded(bg_dir / "bg-959.pid")
        t = threading.Thread(target=lambda: outs.update(out=run_check(leaf_check(now), now, timeout=timeout)))
        t0 = time.monotonic()
        t.start()
        assert wait_for(leaf, timeout - 2), "the check never got going"
        mine += [subprocess.Popen(sleep, start_new_session=True, **quiet),               # plain_late
                 subprocess.Popen(sleep, start_new_session=True, env=other_env, **quiet)]  # other_late
        started_late = time.monotonic() - t0
        t.join(40)
        assert not t.is_alive(), "the check did not end"
        assert started_late < timeout - 1, f"too slow to start them before the look ({started_late:.1f}s)"
        (pid,) = recorded(leaf)
        assert listed(outs["out"]) == [pid], outs
        assert all(pid_alive(x) for x in [p.pid for p in mine] + [bg, pid])
    finally:
        if t is not None:                           # its check first, so the leaf it records is there to end
            t.join(40)
        for p in mine:                              # our own children, by their Popen handles
            p.kill()
            p.wait(10)
        clean_up(recorded(bg_dir / "bg-959.pid") + recorded(leaf))
