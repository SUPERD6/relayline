"""#963: the check's output is read by ccx's own reader threads (no `communicate`, no private `Popen.stdout_thread`).
A normal end and an ordinary timeout give, character for character, what text mode gives; a give-up keeps what had
arrived. Python child processes only; every process a test starts writes its pid and is ended by that pid only."""
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ccx import workspace
from ccx.runners import pid_alive
from ccx.workspace import _Pipe, _run_tree, run_check

# writes each piece as it is (os.write, no newline translation) to fd 1 or 2, then hangs if asked
WRITER = """\
import os, sys, time
pieces = [(1, b"start \\xe4\\xb8\\xad\\xe6\\x96\\x87\\r\\n"), (1, b"cut \\xe4"), (1, b"\\xb8\\xad\\n"),
          (2, b"bad \\xff byte\\r"), (2, b"\\nlone\\rcr\\r\\r\\n"), (1, b"cr|"), (1, b"\\r"), (1, b"\\n|lf"),
          (1, b"\\x1a ctrl-z \\x00 nul"), (2, b"half at the end \\xe4\\xb8")]
for fd, data in pieces:
    os.write(fd, data)
    time.sleep(0.02)                      # separate writes, so separate reads
with open("pid-963.tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace("pid-963.tmp", "pid-963.txt")
if sys.argv[1:] == ["hang"]:
    time.sleep(60)
sys.exit(3)
"""
OUT = "start 中文\ncut 中\ncr|\n|lf\x1a ctrl-z \x00 nul"
ERR = "bad \ufffd byte\nlone\ncr\n\nhalf at the end \ufffd"
KW = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")


BEFORE = [0]                 # reader threads running when the current test began


def readers() -> int:
    return sum(t.name == "ccx-check-pipe" for t in threading.enumerate())


def until(cond, wait: float = 10) -> bool:
    end = time.monotonic() + wait
    while not cond() and time.monotonic() < end:
        time.sleep(0.05)
    return cond()


def recorded(f: Path) -> list[int]:
    return [int(f.read_text())] if f.exists() else []


def clean_up(pids: list[int]) -> None:
    for pid in pids:                           # our own recorded pids, left only if an assertion failed
        if pid_alive(pid):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(pid, 9)


@pytest.fixture
def writer(tmp_path):
    (tmp_path / "w.py").write_text(WRITER, encoding="utf-8", newline="")
    BEFORE[0] = readers()                      # an earlier test's give-up may leave readers draining a held pipe
    yield tmp_path
    clean_up(recorded(tmp_path / "pid-963.txt"))


def test_a_normal_end_gives_what_text_mode_gives(writer):
    args = [sys.executable, "w.py"]
    r = _run_tree(args, timeout=60, cwd=writer, **KW)
    ref = subprocess.run(args, cwd=writer, **KW)             # the standard library's communicate(), as before #963
    assert (r.returncode, r.stdout, r.stderr) == (ref.returncode, ref.stdout, ref.stderr)
    assert (r.returncode, r.stdout, r.stderr) == (3, OUT, ERR)
    assert until(lambda: readers() <= BEFORE[0]), "reader threads left after a normal end"


def test_a_normal_end_through_run_check_logs_the_same_text(writer):
    out = run_check(f'"{sys.executable}" w.py', writer, timeout=60, log_dir=writer)
    assert (out["exit"], out["passed"]) == (3, False), out
    assert Path(out["stdout_path"]).read_bytes() == OUT.encode("utf-8")
    assert Path(out["stderr_path"]).read_bytes() == ERR.encode("utf-8")
    assert out["tail"] == (OUT + ERR)[-800:]


def test_an_ordinary_timeout_keeps_everything_written_and_does_not_give_up(writer):
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        _run_tree([sys.executable, "w.py", "hang"], timeout=10, cwd=writer, **KW)
    e = caught.value
    assert (e.stdout, e.stderr, e.gave_up) == (OUT, ERR, False)
    assert until(lambda: not any(pid_alive(p) for p in recorded(writer / "pid-963.txt")))
    out = run_check(f'"{sys.executable}" w.py hang', writer, timeout=10, log_dir=writer)
    assert out["tail"] == "timed out after 10s", out                      # no "may still be running"
    assert Path(out["stdout_path"]).read_bytes() == OUT.encode("utf-8")


def text_pipe():
    """A pipe whose read end is wrapped as Popen wraps a text-mode pipe (and as run_check asks for it)."""
    r, w = os.pipe()
    return io.TextIOWrapper(open(r, "rb"), encoding="utf-8", errors="replace"), w


@pytest.mark.parametrize(("data", "partial", "complete"), [
    (b"ok \xe4\xb8", "ok ", "ok \ufffd"),             # a character cut at the end is left out, not replaced
    (b"ok\r", "ok\n", "ok\n"),
    (b"a\r\nb\xff c", "a\nb\ufffd c", "a\nb\ufffd c"),
    (b"\xe4\xb8\xad\xe6\x96\x87\xe6", "中文", "中文\ufffd"),
    (b"", "", ""),
])
def test_the_text_a_pipe_gives(data, partial, complete):
    f, w = text_pipe()
    try:
        p = _Pipe(f)
        assert (p.text(data, complete=False), p.text(data, complete=True)) == (partial, complete)
    finally:
        f.close()
        os.close(w)


def test_a_pipe_dropped_before_its_reader_started_is_closed_at_once():
    f, w = text_pipe()
    try:
        _Pipe(f).drop()
        assert f.closed
    finally:
        os.close(w)


def test_a_reader_that_cannot_start_leaves_the_pipe_closed(monkeypatch):
    f, w = text_pipe()
    try:
        p = _Pipe(f)
        monkeypatch.setattr(p.thread, "start", lambda: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
        with pytest.raises(RuntimeError):
            p.start()
        assert f.closed and not p.started
    finally:
        os.close(w)


def test_a_dropped_pipe_keeps_nothing_and_its_reader_closes_it():
    f, w = text_pipe()
    p = _Pipe(f)
    p.start()
    try:
        os.write(w, b"before")
        assert until(lambda: p.chunks)
        assert p.drop() == b"before"
        if os.name == "nt":                   # drained to EOF, nothing kept (what communicate's thread did, unkept)
            os.write(w, b"after" * 800)       # under the pipe's 4 KiB buffer: a broken reader fails, never hangs
            assert not f.closed
            os.close(w)
            w = None
            assert until(lambda: f.closed)    # read to EOF: every "after" byte went through the reader
            assert p.chunks == []
        else:                                 # POSIX: the reader closes it within its poll interval
            assert until(lambda: f.closed, 2)
            with pytest.raises(BrokenPipeError):
                for _ in range(100):
                    os.write(w, b"after" * 1000)
        p.thread.join(5)
        assert not p.thread.is_alive()
    finally:
        if w is not None:
            os.close(w)


def test_a_reader_error_is_raised_and_the_tree_ended(writer, monkeypatch):
    """No traceback from the thread, the pipes closed, the command killed, the error raised by _run_tree."""
    pid_file = writer / "pid-963.txt"

    def failing(fd):
        until(pid_file.exists)                 # the command is running and has written its pid
        raise OSError(5, "injected read error 963")
    hooked = []
    monkeypatch.setattr(workspace, "_read_chunk", failing)
    monkeypatch.setattr(threading, "excepthook", hooked.append)
    t0 = time.monotonic()
    with pytest.raises(OSError, match="injected read error 963"):
        _run_tree([sys.executable, "w.py", "hang"], timeout=40, cwd=writer, **KW)
    assert time.monotonic() - t0 < 20
    assert hooked == []
    assert until(lambda: not any(pid_alive(p) for p in recorded(pid_file))), "the command outlived the error"
    assert until(lambda: readers() <= BEFORE[0])


def test_a_ctrl_c_while_waiting_ends_the_tree_and_is_raised(writer, monkeypatch):
    pid_file = writer / "pid-963.txt"

    def interrupted(proc, pipes, end):
        until(pid_file.exists)
        raise KeyboardInterrupt
    monkeypatch.setattr(workspace, "_wait", interrupted)
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        _run_tree([sys.executable, "w.py", "hang"], timeout=40, cwd=writer, **KW)
    assert time.monotonic() - t0 < 20
    assert until(lambda: not any(pid_alive(p) for p in recorded(pid_file))), "the command outlived the Ctrl-C"
    assert until(lambda: readers() <= BEFORE[0])


def test_a_reader_error_on_stderr_is_raised_while_stdout_is_still_open(writer, monkeypatch):
    """Either reader's error is raised at once, not first a wait on the other pipe (here stdout, held open by the
    hanging command) that would end as a timeout."""
    pid_file = writer / "pid-963.txt"
    made = []

    class Pipe(workspace._Pipe):
        def __init__(self, f, *rest):
            super().__init__(f, *rest)
            self.fd = f.fileno()
            made.append(self)

    def stderr_fails(fd):
        if len(made) == 2 and fd == made[1].fd:
            until(pid_file.exists)
            raise OSError(5, "injected stderr read error 963")
        return os.read(fd, 65536)
    monkeypatch.setattr(workspace, "_Pipe", Pipe)
    monkeypatch.setattr(workspace, "_read_chunk", stderr_fails)
    t0 = time.monotonic()
    with pytest.raises(OSError, match="injected stderr read error 963"):
        _run_tree([sys.executable, "w.py", "hang"], timeout=40, cwd=writer, **KW)
    assert time.monotonic() - t0 < 20, "the error waited for a timeout"
    assert until(lambda: not any(pid_alive(p) for p in recorded(pid_file))), "the command outlived the error"
    assert until(lambda: readers() <= BEFORE[0])


def test_a_ctrl_c_before_the_readers_exist_closes_the_pipes_and_ends_the_tree(writer, monkeypatch):
    """The readers start after the Job Object join (#911): a Ctrl-C before them closes both pipes in the main thread
    (nothing reads them, so the close cannot block) and kills the tree."""
    pid_file = writer / "pid-963.txt"
    seen = []

    def interrupted(f, *rest):
        seen.append(f)
        until(pid_file.exists)                 # the command has written everything (it fits the pipe) and its pid
        raise KeyboardInterrupt
    monkeypatch.setattr(workspace, "_Pipe", interrupted)
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        _run_tree([sys.executable, "w.py", "hang"], timeout=40, cwd=writer, **KW)
    assert time.monotonic() - t0 < 20
    assert len(seen) == 1 and seen[0].closed
    assert until(lambda: not any(pid_alive(p) for p in recorded(pid_file))), "the command outlived the Ctrl-C"
