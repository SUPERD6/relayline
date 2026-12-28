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
    return SimpleNamespace(exists=lambda: threading.current_thread() is owner and path.exists())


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
