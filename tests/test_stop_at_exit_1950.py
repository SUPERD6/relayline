"""#1950: execute sees the stop request when it reaps the sub-agent, before the watcher gets a turn."""
import contextlib
import io
import os
import signal
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ccx import runners
from ccx.cliparts import Invocation


def at_exit(path):
    """The watcher misses the file, even on a slow machine. The thread running execute sees it as usual."""
    owner = threading.current_thread()
    return SimpleNamespace(exists=lambda: threading.current_thread() is owner and path.exists(), parent=path.parent)


@pytest.mark.parametrize("platform, stop, reused, should_end", [
    ("posix", "exit", False, True),
    ("posix", "pid_check", False, True),  # an interrupted ownership check has not yet stopped anything
    ("posix", "interrupt", False, True),  # Ctrl+C during cleanup must propagate without a second stop
    ("posix", "answer", False, True),    # a result already completed is still handed back
    ("posix", "watcher", False, True),   # stop exactly once even when the watcher got there first
    ("posix", None, False, False),       # an ordinary exit leaves its programs running
    ("posix", "exit", True, False),      # the reaped leader's number already belongs to somebody else
    ("nt", "exit", False, False),        # use the job, never taskkill a reaped pid
])
def test_stop_at_wait_targets_only_the_subagents_group(tmp_path, monkeypatch, platform, stop, reused, should_end):
    request = tmp_path / "stop.request"
    completed = stop in (None, "answer")
    answer = b'{"type":"item.completed","item":{"type":"agent_message","text":"{}"}}' if completed else b""
    proc = Mock(pid=1950, returncode=None, stdin=io.BytesIO(), stdout=io.BytesIO(answer), stderr=io.BytesIO())
    proc.poll.side_effect = lambda: proc.returncode
    jobs, groups, ended = [], [], threading.Event()

    def end_tree(pid, reap=None):
        groups.append(pid)
        ended.set()
        if stop == "interrupt":
            raise KeyboardInterrupt
        return True

    def wait():
        if stop:
            request.touch()
        if stop == "watcher":
            assert ended.wait(5)
        proc.returncode = 0 if completed else 1
        return proc.returncode

    proc.wait.side_effect = wait
    monkeypatch.setattr(runners.subprocess, "Popen", lambda *a, **kw: proc)
    monkeypatch.setattr(runners, "os", SimpleNamespace(name=platform, linesep=os.linesep))
    alive = Mock(side_effect=[KeyboardInterrupt, reused]) if stop == "pid_check" else lambda pid: reused
    monkeypatch.setattr(runners, "pid_alive", alive)
    monkeypatch.setattr(runners, "look_under", lambda pid: ({}, True, {}))
    monkeypatch.setattr(runners, "still_at_work", lambda *a, **kw: ([], True))
    monkeypatch.setattr(runners, "_tree_job_new", lambda: ("job", ""))
    monkeypatch.setattr(runners, "_tree_job_add", lambda job, pid: "")
    monkeypatch.setattr(runners, "_tree_job_hold", lambda job: {})
    monkeypatch.setattr(runners, "_tree_job_close", lambda job: None)
    monkeypatch.setattr(runners, "_tree_job_end", jobs.append)
    monkeypatch.setattr(runners, "end_tree", end_tree)
    monkeypatch.setattr(runners, "kill_tree", end_tree)
    inv = Invocation(argv=[sys.executable], stdin="", cwd=tmp_path)
    file = request if stop == "watcher" else at_exit(request)
    with pytest.raises(KeyboardInterrupt) if stop in ("interrupt", "pid_check") else contextlib.nullcontext():
        oc, _, _ = runners.execute("codex", inv, 60, {}, stop_file=file, watch_every=0.05)
        assert (oc.ok, oc.kind == "user_stopped") == (completed, not completed)
    assert groups == ([proc.pid] if should_end else [])
    assert jobs == (["job"] if platform == "nt" else [])
    proc.kill.assert_not_called()


@pytest.fixture
def group(tmp_path, monkeypatch):
    """Exercise the real end_tree, with the OS and the group behind it replaced even on POSIX."""
    proc = Mock(pid=1950, returncode=None, stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO())
    proc.poll.side_effect = lambda: proc.returncode
    request = tmp_path / "stop.request"
    inv = Invocation(argv=[sys.executable], stdin="", cwd=tmp_path)
    term, force = [], []

    def run():
        return runners.execute("codex", inv, 60, {}, stop_file=at_exit(request))[0]

    def reap():
        proc.returncode = 1
        return 1

    def stop_and_exit():
        request.touch()
        return reap()

    def killpg(pid, sig):
        if sig:
            assert sig == signal.SIGTERM
            term.append(pid)

    proc.wait.side_effect = stop_and_exit
    monkeypatch.setattr(runners.subprocess, "Popen", lambda *a, **kw: proc)
    monkeypatch.setattr(runners, "os", SimpleNamespace(name="posix", linesep=os.linesep, killpg=killpg))
    monkeypatch.setattr(runners, "pid_alive", lambda pid: False)
    monkeypatch.setattr(runners, "kill_tree", force.append)
    monkeypatch.setattr(runners, "look_under", lambda pid: ({}, True, {}))
    monkeypatch.setattr(runners, "still_at_work", lambda *a, **kw: ([], True))
    monkeypatch.setattr(runners, "END_GRACE_SEC", 0)
    return SimpleNamespace(run=run, proc=proc, request=request, reap=reap, term=term, force=force)


@pytest.mark.parametrize("where", ["term", "grace", "probe", "force"])
def test_interrupted_signals_still_force_the_group_once(group, monkeypatch, where):
    send = runners.os.killpg
    interrupted = False

    def signal_group(pid, sig):
        nonlocal interrupted
        send(pid, sig)
        if not interrupted and where == ("term" if sig else "probe"):
            interrupted = True
            raise KeyboardInterrupt(where)

    def force(pid):
        group.force.append(pid)
        if where == "force":
            raise KeyboardInterrupt(where)
        return True

    monkeypatch.setattr(runners.os, "killpg", signal_group)
    monkeypatch.setattr(runners, "kill_tree", force)
    if where == "grace":
        monkeypatch.setattr(runners, "END_GRACE_SEC", 3)
        monkeypatch.setattr(runners, "time", SimpleNamespace(monotonic=lambda: 0,
                                                            sleep=Mock(side_effect=KeyboardInterrupt(where))))
    with pytest.raises(KeyboardInterrupt, match=where):
        group.run()
    assert group.term == group.force == [group.proc.pid]
    group.proc.kill.assert_not_called()


@pytest.mark.parametrize("reused", [False, True])
def test_ctrl_c_during_wait_then_again_while_checking_the_pid(group, monkeypatch, reused):
    def wait():
        group.reap()
        raise KeyboardInterrupt("wait")

    group.proc.wait.side_effect = wait
    checks = []

    def alive(pid):
        checks.append(pid)
        if len(checks) == 1:
            raise KeyboardInterrupt("checking")
        return reused

    monkeypatch.setattr(runners, "pid_alive", alive)
    with pytest.raises(KeyboardInterrupt):
        group.run()
    assert len(checks) >= 2
    assert group.term == group.force == ([] if reused else [group.proc.pid])
    group.proc.kill.assert_not_called()


def test_reused_pid_is_not_forced_after_term(group, monkeypatch):
    monkeypatch.setattr(runners, "pid_alive", lambda pid: bool(group.term))
    assert group.run().kind == "user_stopped"
    assert group.term == [group.proc.pid] and group.force == []
    group.proc.kill.assert_not_called()


def test_agent_reaped_during_term_is_not_confused_with_its_successor(group, monkeypatch):
    def wait():
        raise KeyboardInterrupt("wait")   # the leader is still running

    def send(pid, sig):
        if sig:
            group.term.append(pid)
            group.reap()                  # the other thread reaps it just as SIGTERM arrives
            raise KeyboardInterrupt("term")

    group.proc.wait.side_effect = wait
    monkeypatch.setattr(runners.os, "killpg", send)
    monkeypatch.setattr(runners, "pid_alive", lambda pid: True)
    with pytest.raises(KeyboardInterrupt):
        group.run()
    assert group.term == [group.proc.pid] and group.force == []
    group.proc.kill.assert_not_called()


def test_no_signal_after_the_group_was_seen_gone(group, monkeypatch):
    def send(pid, sig):
        if sig:
            group.term.append(pid)
            raise ProcessLookupError

    monkeypatch.setattr(runners.os, "killpg", send)
    assert group.run().kind == "user_stopped"
    assert group.term == [group.proc.pid] and group.force == []
    group.proc.kill.assert_not_called()


@pytest.mark.parametrize("reused", [False, True])
def test_stop_first_seen_while_reading_the_result(group, monkeypatch, reused):
    read = runners.read_back
    group.proc.wait.side_effect = group.reap

    def read_and_stop(*args):
        group.request.touch()
        return read(*args)

    monkeypatch.setattr(runners, "read_back", read_and_stop)
    monkeypatch.setattr(runners, "pid_alive", lambda pid: reused)
    assert group.run().kind == "user_stopped"
    assert group.term == group.force == ([] if reused else [group.proc.pid])
    group.proc.kill.assert_not_called()


@pytest.mark.parametrize("answer, stop, should_end", [
    (False, True, True),
    (True, True, False),                 # a result already completed is still handed back, and what it left stays
    (False, False, False),               # it failed by itself: nothing is ended
])
def test_windows_ends_what_is_left_for_a_stop_first_seen_while_reading_the_result(group, monkeypatch, answer, stop, should_end):
    """#2330: the job was closed before the result was read, so nothing could reach those programs any more."""
    read, at = runners.read_back, []
    group.proc.wait.side_effect = group.reap
    if answer:
        group.proc.stdout = io.BytesIO(b'{"type":"item.completed","item":{"type":"agent_message","text":"{}"}}')
        group.proc.wait.side_effect = lambda: setattr(group.proc, "returncode", 0) or 0

    def read_and_stop(*args):
        at.append("read")
        if stop:
            group.request.touch()
        return read(*args)

    monkeypatch.setattr(runners, "os", SimpleNamespace(name="nt", linesep=os.linesep))
    monkeypatch.setattr(runners, "read_back", read_and_stop)
    monkeypatch.setattr(runners, "_tree_job_new", lambda: ("job", ""))
    monkeypatch.setattr(runners, "_tree_job_add", lambda job, pid: "")
    monkeypatch.setattr(runners, "_tree_job_hold", lambda job: {})
    monkeypatch.setattr(runners, "_tree_job_end", lambda job: at.append("end"))
    monkeypatch.setattr(runners, "_tree_job_close", lambda job: at.append("close"))
    assert (group.run().kind == "user_stopped") == should_end
    assert at == ["read", *(["end"] if should_end else []), "close"]
    assert group.term == group.force == []                                  # never by the number of one that has ended
    group.proc.kill.assert_not_called()


def test_windows_lets_go_of_the_job_when_reading_the_result_breaks_off(group, monkeypatch):
    at = []
    group.proc.wait.side_effect = group.reap
    monkeypatch.setattr(runners, "os", SimpleNamespace(name="nt", linesep=os.linesep))
    monkeypatch.setattr(runners, "read_back", Mock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(runners, "_tree_job_new", lambda: ("job", ""))
    monkeypatch.setattr(runners, "_tree_job_add", lambda job, pid: "")
    monkeypatch.setattr(runners, "_tree_job_hold", lambda job: {})
    monkeypatch.setattr(runners, "_tree_job_end", lambda job: at.append("end"))
    monkeypatch.setattr(runners, "_tree_job_close", lambda job: at.append("close"))
    with pytest.raises(KeyboardInterrupt):
        group.run()
    assert at == ["end", "close"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups only")
def test_program_in_the_group_is_gone_even_when_the_leader_exits_itself(tmp_path):
    agent = """\
import subprocess, sys
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
Path("child.pid").write_text(str(child.pid))
Path("stop.request").touch()
sys.exit(1)
"""
    inv = Invocation(argv=[sys.executable, "-c", agent], stdin="", cwd=tmp_path)
    started = []
    record = tmp_path / "child.pid"
    try:
        oc, _, err = runners.execute("codex", inv, 30, dict(os.environ), on_start=started.append,
                                     stop_file=at_exit(tmp_path / "stop.request"))
        assert (oc.kind, oc.exit_code) == ("user_stopped", 1), err
        pid = int(record.read_text())
        deadline = time.monotonic() + 5
        while runners.pid_alive(pid) and not runners.unreaped(pid):
            assert time.monotonic() < deadline, f"child {pid} is still running"
            time.sleep(0.05)
    finally:
        if started and record.exists():
            pid = int(record.read_text())
            with contextlib.suppress(ProcessLookupError):
                if os.getpgid(pid) == started[0]:
                    os.kill(pid, signal.SIGKILL)
