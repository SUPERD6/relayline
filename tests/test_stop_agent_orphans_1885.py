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
from unittest import mock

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


def gone(folder):
    """Nothing holds a file in it: Windows then lets it be deleted (tried for 2 s: a process may be on its way out)."""
    end = time.monotonic() + 2
    while True:
        try:
            return shutil.rmtree(folder)
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.1)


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
    kw = {"timeout": 15} if how == "timeout" else {"watch": look, "watch_every": 0.1}
    if "stop" in how or how == "killed first":
        kw["stop_file"] = stop
    oc, took = go(work, pipe, "hang", on_start=started.append, **kw)
    assert ready.exists(), "the orphan never got going"
    assert took < 45, took
    assert (oc.ok, oc.kind) == (False, {"timeout": "timeout", "cap": "max_usd"}.get(how, "user_stopped")), oc
    assert oc.tree_job == ""
    assert still_alive(recorded(work / "orphan.pid")) == [], "a program it started is still running"
    gone(work)                                                  # nothing holds its files


def test_nothing_outlives_a_stop_first_seen_while_the_result_is_read(work, windows_job, monkeypatch):  # noqa: F811
    """#2330: on Windows ccx had already let go of what the agent started."""
    body = (work / "agent.py").read_text(encoding="utf-8")
    (work / "agent.py").write_text(body.replace('if sys.argv[2] == "hang":\n    time.sleep(90)', "sys.exit(3)"), encoding="utf-8", newline="")
    stop, read = work.parent / "stop.request", runners.read_back

    def read_and_stop(*a):
        assert still_alive(recorded(work / "orphan.pid")), "it was gone before the stop"
        stop.write_text("{}", encoding="utf-8")
        return read(*a)
    monkeypatch.setattr(runners, "read_back", read_and_stop)
    oc, _ = go(work, "nopipe", "end", stop_file=stop)
    assert (oc.ok, oc.kind, oc.exit_code) == (False, "user_stopped", 3), oc
    assert still_alive(recorded(work / "orphan.pid")) == [], "a program it started is still running"
    gone(work)


def test_ctrl_c_in_ccx_ends_it_too(work, windows_job):  # noqa: F811
    def line(text):
        if "thread.started" in text:
            end = time.monotonic() + 30
            while not (work / "ready").exists() and time.monotonic() < end:
                time.sleep(0.02)
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        go(work, "nopipe", "hang", on_line=line)
    assert (work / "ready").exists() and still_alive(recorded(work / "orphan.pid")) == []


def test_ctrl_c_while_it_is_still_starting_ends_it(work, windows_job):  # noqa: F811
    started = []

    def begun(pid):
        started.append(pid)
        raise KeyboardInterrupt
    with mock.patch.object(runners, "end_tree", side_effect=runners.end_tree) as end, pytest.raises(KeyboardInterrupt):
        go(work, "nopipe", "hang", on_start=begun)
    end.assert_called_once_with(started[0], mock.ANY)
    assert not pid_alive(started[0])


def test_what_it_left_on_purpose_outlives_a_normal_end(work, windows_job):  # noqa: F811
    oc, took = go(work, "nopipe", "end")
    assert (oc.ok, oc.tree_job) == (True, ""), oc
    time.sleep(1)
    assert recorded(work / "orphan.pid") and all(pid_alive(p) for p in recorded(work / "orphan.pid"))


def test_without_a_job_it_is_stopped_as_before_and_says_why(work, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(runners, "os", _Nt())                             # any system: only the choice of the job is asked
        m.setattr(runners, "_tree_job_new", lambda: (None, "none here"))
        job = runners._AgentJob()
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
    trees = []

    class Proc:
        pid = 1

        def __init__(self, rc):
            self.poll = lambda: rc
    for rc, why in ((None, "refused"), (0, "")):                     # one that had already ended is no failure
        job = runners._AgentJob()
        job.add(Proc(rc))
        job.end(lambda: trees.append(1))
        job.close()
        assert (job.job, job.why) == (None, why)
    assert closed == ["handle", "handle"] and trees == [1, 1]         # the process tree is still ended


@pytest.mark.parametrize("fails", [KeyboardInterrupt, PermissionError])
def test_the_job_is_ended_also_when_the_tree_kill_fails(monkeypatch, fails):
    """A second Ctrl-C while taskkill runs, or a root process that is just exiting."""
    ended = []
    monkeypatch.setattr(runners, "os", _Nt())
    monkeypatch.setattr(runners, "_tree_job_new", lambda: ("handle", ""))
    monkeypatch.setattr(runners, "_tree_job_hold", lambda job: {})
    monkeypatch.setattr(runners, "_tree_job_end", ended.append)

    def tree():
        raise fails("now")
    job = runners._AgentJob()
    if fails is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            job.end(tree)
    else:
        job.end(tree)
        assert "PermissionError" in job.why
    assert ended == ["handle"]


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects only")
def test_a_process_that_does_not_go_is_named(monkeypatch, windows_job):  # noqa: F811
    monkeypatch.setattr(runners, "JOB_END_SEC", 0.3)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL)
    job = runners._AgentJob()
    try:
        job.add(child)
        with mock.patch.object(runners, "_tree_job_end"):                      # it goes on
            job.end()
        assert str(child.pid) in job.why and "not gone after 0.3 s" in job.why, job.why
        job.end()
        assert child.wait(10) is not None
    finally:
        job.close()
        if child.poll() is None:
            child.kill()


CLI = """\
import runpy, sys
if "--version" in sys.argv:
    print("codex-cli 0.164.0"); sys.exit()
sys.argv = ["agent.py", "nopipe", "hang"]
runpy.run_path("agent.py", run_name="__main__")
"""
CCX = [sys.executable, str(ROOT / "ccx.py")]
RUN = ["--from", "user", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read", "--force",
       "--review", "off", "look at agent.py"]


def ccx_env(work, **more):
    (work / "cli.py").write_text(CLI, encoding="utf-8", newline="")
    return {**os.environ, "CCX_CODEX_BIN": str(work / "cli.py"), "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py"), **more}


def ask(work, env, *args):
    return subprocess.run([*CCX, *args], cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                          stdin=subprocess.DEVNULL)


@pytest.mark.skipif(os.name != "nt", reason="elsewhere a `--bg` delegation has a session of its own and goes on")
def test_a_background_delegation_it_began_ends_with_it_and_its_record_is_closed(work, windows_job):  # noqa: F811
    env, outer = ccx_env(work), work / "outer.py"
    outer.write_text("import json, subprocess, sys, time\nsys.stdin.read()\n"
                     "print(json.dumps({'type': 'thread.started', 'thread_id': 't-1885'}), flush=True)\n"
                     "got = subprocess.run(json.loads(sys.argv[1]), stdin=subprocess.DEVNULL, capture_output=True)\n"
                     "open('bg.json', 'wb').write(got.stdout)\ntime.sleep(90)\n", encoding="utf-8", newline="")

    def told():
        return (work / "bg.json").exists() and b"run_id" in (work / "bg.json").read_bytes()
    inv = Invocation(argv=[sys.executable, str(outer), json.dumps([*CCX, "run", "--bg", *RUN])], stdin="x", cwd=work)
    oc, _, _ = execute("codex", inv, 60, env, watch_every=0.2,
                       watch=lambda: ("max_usd", "reached") if (work / "ready").exists() and told() else None)
    assert (oc.kind, oc.tree_job) == ("max_usd", ""), (oc, (work / "bg.json").read_bytes())
    assert still_alive(recorded(work / "orphan.pid")) == []
    rid = json.loads((work / "bg.json").read_text(encoding="utf-8"))["run_id"]
    got = ask(work, env, "show", rid, "--wait", "40")
    assert '"interrupted"' in got.stdout, got.stdout + got.stderr


def test_ccx_stop_leaves_nothing_in_the_folder(work, windows_job):  # noqa: F811
    """The whole way: a real `ccx run`, stopped by `ccx stop` from another process."""
    env = ccx_env(work, CCX_RUN_ID="20261224-000000-1885")
    with open(work.parent / "run.out", "wb") as out:
        run = subprocess.Popen([*CCX, "run", *RUN], cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    try:
        end = time.monotonic() + 60
        while not (work / "ready").exists() and run.poll() is None and time.monotonic() < end:
            time.sleep(0.1)
        said = (work.parent / "run.out").read_text(encoding="utf-8", errors="replace")
        assert (work / "ready").exists(), said
        got = ask(work, env, "stop", env["CCX_RUN_ID"])
        assert got.returncode == 0 and json.loads(got.stdout)["stopped"] is True, got.stdout + got.stderr
        run.wait(30)
        assert still_alive(recorded(work / "orphan.pid")) == [], "a program it started is still running"
        gone(work)
    finally:
        if run.poll() is None:
            run.kill()
        for pid in noted(work / "orphan.pid"):
            kill_tree(pid)
