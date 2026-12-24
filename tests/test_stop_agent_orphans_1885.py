"""#1885: whatever stops a sub-agent also ends a program it started whose parent has already exited. `taskkill /T` follows
parent links and misses that one on Windows; the Job Object of #911 does not. Elsewhere the process group reaches it.
A sub-agent that ends by itself leaves what it started running. Stand-ins only; no real CLI, no tokens."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _own_procs import noted
from test_ccx import FAKES, ROOT
from test_stop_kills_check import clean_up, recorded, still_alive, windows_job  # noqa: F401 — a fixture

from ccx import runners
from ccx.cliparts import Invocation
from ccx.runners import execute, kill_tree, pid_alive

# holds a file in the folder open, and the sub-agent's output pipe when it is given it
ORPHAN = """\
import os, time
held = open("held.txt", "w")
with open("orphan.tmp", "w") as f:
    f.write(str(os.getpid()))
os.replace("orphan.tmp", "orphan.pid")
time.sleep(90)
"""
MID = """\
import subprocess, sys
out = None if sys.argv[1] == "pipe" else subprocess.DEVNULL
subprocess.Popen([sys.executable, "orphan.py"], stdin=subprocess.DEVNULL, stdout=out, stderr=out)
"""
AGENT = """\
import json, os, subprocess, sys, time
sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "t-1885"}), flush=True)
subprocess.run([sys.executable, "mid.py", sys.argv[1]], check=True)
while not os.path.exists("orphan.pid"):
    time.sleep(0.02)
open("ready", "w").close()
if sys.argv[2] == "hang":
    time.sleep(90)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                  "text": json.dumps({"status": "done", "summary": "ok"})}}), flush=True)
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}), flush=True)
"""


@pytest.fixture
def work(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    for name, body in (("orphan.py", ORPHAN), ("mid.py", MID), ("agent.py", AGENT)):
        (d / name).write_text(body, encoding="utf-8", newline="")
    yield d
    clean_up(d / "orphan.pid")


def go(work, pipe, then, timeout=60, **kw):
    inv = Invocation(argv=[sys.executable, "agent.py", pipe, then], stdin="x", cwd=work)
    t0 = time.monotonic()
    oc, _, _ = execute("codex", inv, timeout, dict(os.environ), **kw)
    return oc, time.monotonic() - t0


@pytest.mark.parametrize("pipe", ["pipe", "nopipe"])
@pytest.mark.parametrize("how", ["stop", "timeout", "cap", "killed first"])
def test_nothing_it_started_outlives_a_stop(work, windows_job, how, pipe):  # noqa: F811
    stop, ready, started = work.parent / "stop.request", work / "ready", []

    def look():                     # asked every 0.1 s: a cap reached, or a person's `ccx stop`, once the orphan is there
        if not ready.exists():
            return None
        if how == "cap":
            return "max_usd", "reached"
        stop.write_text("{}", encoding="utf-8")
        if how == "killed first":               # `ccx stop` in its own process ends the tree before this one looks
            kill_tree(started[0])
        return None
    kw = {"timeout": 8} if how == "timeout" else {"watch": look, "watch_every": 0.1}
    if "stop" in how or how == "killed first":
        kw["stop_file"] = stop
    oc, took = go(work, pipe, "hang", on_start=started.append, **kw)
    assert ready.exists(), "the orphan never got going"
    assert took < 30, took
    assert (oc.ok, oc.kind) == (False, {"timeout": "timeout", "cap": "max_usd"}.get(how, "user_stopped")), oc
    assert oc.tree_job == ""
    assert still_alive(recorded(work / "orphan.pid")) == [], "a program it started is still running"
    shutil.rmtree(work)                                                  # nothing holds its files


def test_ctrl_c_in_ccx_ends_it_too(work, windows_job):  # noqa: F811
    def line(text):
        if "thread.started" in text:
            while not (work / "ready").exists():
                time.sleep(0.02)
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        go(work, "nopipe", "hang", on_line=line)
    assert still_alive(recorded(work / "orphan.pid")) == []


def test_what_it_left_on_purpose_outlives_a_normal_end(work, windows_job):  # noqa: F811
    oc, took = go(work, "nopipe", "end")
    assert (oc.ok, oc.tree_job) == (True, ""), oc
    time.sleep(1)
    assert recorded(work / "orphan.pid") and all(pid_alive(p) for p in recorded(work / "orphan.pid"))


def test_without_a_job_it_is_stopped_as_before_and_says_why(work, monkeypatch):
    monkeypatch.setattr(runners, "os", _Nt())                       # any system: only the choice of the job is asked
    monkeypatch.setattr(runners, "_tree_job_new", lambda: (None, "none here"))
    job = runners._AgentJob()
    monkeypatch.undo()
    monkeypatch.setattr(runners, "_AgentJob", lambda: job)
    oc, took = go(work, "nopipe", "hang", timeout=4)
    assert (oc.kind, oc.tree_job) == ("timeout", "none here"), oc
    assert took < 30


class _Nt:
    name = "nt"

    def __getattr__(self, name):
        return getattr(os, name)


def test_a_job_that_cannot_be_joined_is_closed_and_named(monkeypatch):
    closed = []
    monkeypatch.setattr(runners, "os", _Nt())
    monkeypatch.setattr(runners, "_tree_job_new", lambda: ("handle", ""))
    monkeypatch.setattr(runners, "_tree_job_add", lambda job, pid: "refused")
    monkeypatch.setattr(runners, "_tree_job_close", closed.append)
    monkeypatch.setattr(runners, "_tree_job_end", lambda job: pytest.fail("an unjoined job is not ended"))

    class Proc:
        pid = 1

        def __init__(self, rc):
            self.poll = lambda: rc
    for rc, why in ((None, "refused"), (0, "")):                     # one that had already ended is no failure
        job = runners._AgentJob()
        job.add(Proc(rc))
        job.end()
        job.close()
        assert (job.job, job.why) == (None, why)
    assert closed == ["handle", "handle"]


def test_ccx_stop_leaves_nothing_in_the_folder(work, windows_job):  # noqa: F811
    """The whole way: a real `ccx run`, stopped by `ccx stop` from another process."""
    env = {**os.environ, "CCX_CODEX_BIN": str(work / "cli.py"), "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py"),
           "CCX_RUN_ID": "20261224-000000-1885"}
    (work / "cli.py").write_text(
        "import runpy, sys\nif '--version' in sys.argv:\n    print('codex-cli 0.164.0'); sys.exit()\n"
        "sys.argv = ['agent.py', 'nopipe', 'hang']\nrunpy.run_path('agent.py', run_name='__main__')\n",
        encoding="utf-8", newline="")
    ccx = [sys.executable, str(ROOT / "ccx.py")]
    with open(work.parent / "run.out", "wb") as out:
        run = subprocess.Popen([*ccx, "run", "--from", "user", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                                "--mode", "read", "--force", "--review", "off", "look at agent.py"], cwd=work, env=env,
                               stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    try:
        end = time.monotonic() + 60
        while not (work / "ready").exists() and run.poll() is None and time.monotonic() < end:
            time.sleep(0.1)
        said = (work.parent / "run.out").read_text(encoding="utf-8", errors="replace")
        assert (work / "ready").exists(), said
        got = subprocess.run([*ccx, "stop", env["CCX_RUN_ID"]], cwd=work, env=env, capture_output=True, text=True,
                             encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)
        assert got.returncode == 0 and json.loads(got.stdout)["stopped"] is True, got.stdout + got.stderr
        run.wait(30)
        assert still_alive(recorded(work / "orphan.pid")) == [], "a program it started is still running"
    finally:
        if run.poll() is None:
            run.kill()
        for pid in noted(work / "orphan.pid"):
            kill_tree(pid)
