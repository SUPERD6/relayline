"""`ccx.nested` names the running job this process belongs to, also where the line of parents does not lead to it; where
that stays open it says so and no job starts. A client that was there before the job, or that something older surely
started, is not held back. Windows trees are made up; on Linux and macOS the last tests use real processes."""
import os
import socket
import subprocess
import sys
from unittest import mock

import pytest

from ccx import mcp_jobs, nested, runners
from ccx.config import Paths
from test_reused_parent_number import AGENT, AT, CCX, CODEX, DESKTOP, ME, OLD, SEC, SHELL, UP, begun, job, tree  # noqa: F401
from test_run_names_its_process import RID, hub, put  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(nested.__file__))
INSIDE = f"this AI is doing the ccx job {RID}"
UNCLEAR = f"cannot tell here whether this AI is itself doing the ccx job {RID}"
posix = pytest.mark.skipif(os.name == "nt", reason="sessions and process 1: Linux and macOS")


@pytest.fixture
def windows(tree, monkeypatch):  # noqa: F811
    """A made-up Windows with the job's processes on it."""
    monkeypatch.setattr(nested, "WINDOWS", True)
    monkeypatch.setattr(nested, "LINUX", False)
    monkeypatch.setattr(runners, "CLOCK_BASE_AT_START", runners.clock_base())     # not of a run of tests an hour long (#2009)
    monkeypatch.setattr(runners, "win_starts", dict)
    monkeypatch.setattr(nested, "_session", lambda pid: None)
    monkeypatch.setattr(runners, "pid_alive", lambda pid: pid in (CODEX, CCX))
    monkeypatch.setattr(runners, "ccx_alive", lambda rec: rec.get("ccx_pid", CCX) == CCX)

    def there(parents, starts):
        tree({CODEX: CCX, CCX: DESKTOP, DESKTOP: 4, 4: 0, **parents}, {CODEX: 400, CCX: 399, DESKTOP: 100, 4: 1, **starts})
    return there


def asked(p, **more):
    return nested.inside_job(p, **more) or ""


@pytest.mark.parametrize("parents, starts", [
    ({ME: AGENT, AGENT: OLD}, {ME: 420, AGENT: 410}),
    ({ME: AGENT, AGENT: OLD, OLD: DESKTOP}, {ME: 420, AGENT: 410, OLD: 500}),
    ({ME: OLD}, {ME: 420}),
    ({ME: OLD, OLD: DESKTOP}, {ME: 420, OLD: 421}),
    ({ME: AGENT, AGENT: OLD}, {ME: None, AGENT: None}),
    ({ME: AGENT, AGENT: OLD, OLD: DESKTOP}, {ME: 420, AGENT: None, OLD: 500}),
    ({ME: AGENT, AGENT: OLD}, {ME: 399.5, AGENT: 398}),
    ({ME: AGENT, AGENT: DESKTOP}, {ME: 420, AGENT: None}),
], ids=["gone", "another one's by now", "right above", "a second later", "starts unknown", "one unknown", "too close",
        "an unknown one in between"])
def test_windows_a_line_that_ends_after_the_job_began_is_unclear(hub, windows, parents, starts):  # noqa: F811
    windows(parents, starts)
    job(hub, CODEX, 400, by=begun())
    assert UNCLEAR in asked(hub)
    assert not asked(hub, lasting=True)             # a server that starts now looks again at each job
    put(hub, state="finished")
    assert not asked(hub)


@pytest.mark.parametrize("parents, starts", [
    ({ME: AGENT, AGENT: DESKTOP, DESKTOP: OLD}, {ME: 420, AGENT: 410}),
    ({ME: AGENT, AGENT: OLD}, {ME: 420, AGENT: 300}),
    ({ME: AGENT, AGENT: OLD}, {ME: 300, AGENT: None}),
    ({ME: AGENT, AGENT: SHELL, SHELL: 4}, {ME: 420, AGENT: 410, SHELL: 2}),
], ids=["opened from the desktop", "older client", "older server", "from a service"])
def test_windows_something_older_than_the_job_in_the_line_is_an_answer(hub, windows, parents, starts):  # noqa: F811
    windows(parents, starts)
    job(hub, CODEX, 400, by=begun())
    assert not asked(hub)


def test_windows_only_a_job_that_may_be_at_work_counts(hub, windows):  # noqa: F811
    windows({ME: OLD}, {ME: 420})
    job(hub, 901, 400, ccx=902, by=begun())
    assert not asked(hub)
    job(hub, CODEX, 400, ccx=902, by=begun())       # its ccx was ended, the sub-agent goes on
    assert UNCLEAR in asked(hub)


@pytest.mark.parametrize("back, mine, held", [(0, 396, False), (60, 396, True), (60, 330, False), (60, 350, True)])
def test_windows_a_clock_set_back_since_is_allowed_for(hub, windows, back, mine, held):  # noqa: F811
    windows({ME: OLD}, {ME: mine})
    job(hub, CODEX, 400, by=begun(back))
    assert (UNCLEAR in asked(hub)) is held


@pytest.mark.parametrize("back, parent, held", [(60, 415, True), (0.5, 419.9, False), (60, 350, False)])
def test_windows_so_is_it_for_a_parent(hub, windows, back, parent, held):  # noqa: F811
    windows({ME: OLD, OLD: DESKTOP}, {ME: 420, OLD: parent})
    job(hub, CODEX, 400, by=begun(back))
    assert (UNCLEAR in asked(hub)) is held


def test_windows_a_clock_that_went_back_and_forth_while_this_one_ran(hub, windows, monkeypatch):  # noqa: F811
    windows({ME: OLD}, {ME: 390})
    job(hub, CODEX, 400, by=begun())
    assert not asked(hub)
    monkeypatch.setattr(runners, "CLOCK_BASE_AT_START", runners.clock_base() - 60)
    assert UNCLEAR in asked(hub)


@pytest.mark.parametrize("by", [None, {}, {"clock": None}, {"clock": "1"}, {"clock": float("nan")}])
def test_windows_a_record_that_does_not_tell_its_clock_proves_nothing(hub, windows, by):  # noqa: F811
    windows({ME: OLD}, {ME: 300})
    job(hub, CODEX, 400, by=by)
    assert UNCLEAR in asked(hub)


def test_windows_a_job_this_process_started_is_not_one_it_is_in(hub, windows):  # noqa: F811
    windows({ME: OLD}, {ME: 420})
    mine = {"pid": ME, "start": f"nt:{420 * SEC}", "host": socket.gethostname()}
    job(hub, CODEX, 421, by=mine)
    assert not asked(hub)
    job(hub, CODEX, 421, ccx=ME, ccx_start=420, by=begun())
    assert not asked(hub)
    job(hub, CODEX, 400, by={**mine, "start": f"nt:{390 * SEC}"})
    assert UNCLEAR in asked(hub)                    # another one had this number then


def test_windows_the_list_of_starts_is_asked_first(hub, windows, monkeypatch):  # noqa: F811
    windows({ME: AGENT, AGENT: SHELL, SHELL: 4}, {ME: 420, AGENT: None, SHELL: None})
    job(hub, CODEX, 400, by=begun())
    assert UNCLEAR in asked(hub)
    monkeypatch.setattr(runners, "win_starts", lambda: {AGENT: f"nt:{410 * SEC}", SHELL: f"nt:{2 * SEC}"})
    assert not asked(hub)


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_the_list_of_starts_agrees_with_the_process_itself():
    starts, table = runners.win_starts(), runners._win_table()
    assert starts[ME] == runners.proc_start(ME) and starts[os.getppid()] == runners.proc_start(os.getppid())
    assert len(set(table) & set(starts)) > len(table) * .8


@pytest.mark.skipif(os.name == "nt", reason="not Windows")
def test_elsewhere_there_is_no_such_list():
    assert runners.win_starts() == {}


@pytest.mark.parametrize("spoke", [True, False])
def test_windows_a_job_whose_sub_agent_is_not_named_yet(hub, windows, spoke):  # noqa: F811
    windows({ME: OLD}, {ME: 420})
    put(hub, spoke=spoke, started_by=begun(start=f"nt:{399 * SEC}"))
    assert (UNCLEAR in asked(hub)) is spoke


@pytest.mark.parametrize("a, b, back, before", [
    ("nt:10000000", "nt:40000000", 0, True), ("nt:10000000", "nt:30000000", 0, False),
    ("nt:10000000", "nt:90000000", 7, False),
    ("mac:1.5", "mac:4.0", 0, True), ("mac:1.5", "mac:3.0", 0, False), ("linux:b:1:2:7", "linux:b:1:2:8", 99, True),
    ("linux:b:1:2:7", "linux:b:1:2:7", 0, False), ("linux:b:1:2:7", "linux:c:1:2:8", 0, False),
    ("linux:b:1:2:7", "linux:b:1:3:8", 0, False), ("nt:1", "mac:90000000", 0, False), (None, "nt:90000000", 0, False),
    ("nt:x", "nt:90000000", 0, False), ("nt:", None, 0, False), ("", "", 0, False), (None, None, 0, False)])
def test_what_proves_that_one_process_began_before_another(a, b, back, before):
    assert nested._before(a, b, back) is before


@pytest.fixture
def unix(hub, monkeypatch):  # noqa: F811
    """-> ask(parents, starts, sessions, adopter): a made-up Linux with a job: 1 <- 20 <- CCX <- CODEX."""
    for k in ("CCX_DEPTH", "CCX_ROLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(nested, "WINDOWS", False)
    monkeypatch.setattr(nested, "_start", lambda pid: None)
    monkeypatch.setattr(runners, "pid_alive", lambda pid: True)
    tried = []

    def ask(parents, starts, sessions, adopter=1, system="linux"):
        table = {CODEX: CCX, CCX: 20, 20: 1, 1: 0, **parents}
        at = {CODEX: 400, CCX: 399, 20: 100, 1: 1, **starts}

        def start(pid):
            return f"linux:b:1:2:{at[pid]}" if at.get(pid) else None
        monkeypatch.setattr(nested, "LINUX", system == "linux")
        monkeypatch.setattr(nested, "_parents", lambda: table)
        monkeypatch.setattr(nested, "_own_proc", lambda: ask.own)
        monkeypatch.setattr(runners, "proc_start", start)
        monkeypatch.setattr(nested, "_session", {CODEX: CODEX, **sessions}.get)
        monkeypatch.setattr(nested, "_adopter", lambda: tried.append(1) or adopter)
        put(hub, spoke=True, pid=CODEX, pid_start=start(CODEX), ccx_pid=CCX, ccx_start=start(CCX))
        return asked(hub)
    ask.tried, ask.own = tried, True
    return ask


@pytest.mark.parametrize("parents", [{ME: 1}, {ME: 20}, {ME: AGENT, AGENT: 1}])
def test_unix_the_session_of_the_sub_agent_is_the_job(unix, parents):
    assert unix(parents, {ME: 420, AGENT: 410}, {ME: CODEX, AGENT: CODEX}) == INSIDE


@pytest.mark.parametrize("parents, sessions, adopter, held", [
    ({ME: 1}, {ME: ME}, 1, True),                                       # a session of its own, begun after the job
    ({ME: AGENT, AGENT: 1}, {ME: ME, AGENT: AGENT}, 1, True),
    ({ME: 1}, {ME: None}, 1, True),
    ({ME: 1}, {ME: 20}, 1, False),                                      # a session that was there before the job
    ({ME: 1}, {ME: 1}, 1, False),                                       # the machine's own session
    ({ME: 20}, {ME: ME}, 1, False),                                     # 20 is given no one's children: it started this
    ({ME: 20}, {ME: ME}, 20, True),
    ({ME: 20}, {ME: ME}, None, True),
    ({ME: 0}, {ME: ME}, 1, False),                                      # let in from outside the container
    ({ME: 77}, {ME: ME}, 1, True),                                      # its parent ended while this was read
], ids=["alone", "with a client", "session unknown", "older session", "the first session", "a new tab", "a service manager",
        "not known", "outside", "just gone"])
def test_unix_a_process_begun_after_the_job(unix, parents, sessions, adopter, held):
    assert (UNCLEAR in unix(parents, {ME: 420, AGENT: 410}, sessions, adopter)) is held


def test_unix_only_process_1_is_given_children_on_a_mac(unix):
    assert not unix({ME: 20}, {ME: 420}, {ME: ME}, None, "darwin") and not unix.tried
    assert UNCLEAR in unix({ME: 1}, {ME: 420}, {ME: ME}, None, "darwin")


@pytest.mark.parametrize("starts", [{ME: 398}, {ME: 420, AGENT: 398}, {ME: 398, AGENT: 397, 30: None}])
def test_unix_a_client_older_than_the_job(unix, starts):
    """Also when a process further up belongs to another user, whose start a Mac does not tell."""
    parents = {ME: AGENT, AGENT: 30 if 30 in starts else 1, 30: 1} if AGENT in starts else {ME: 1}
    assert not unix(parents, starts, {ME: ME, AGENT: AGENT, 30: 30}) and not unix.tried


def test_unix_a_number_of_the_job_that_is_another_ones_by_now(unix, hub):  # noqa: F811
    assert not unix({ME: 20}, {ME: 430}, {ME: ME})
    f = hub.runs / RID / "run.json"
    f.write_text(f.read_text(encoding="utf-8").replace("linux:b:1:2:400", "linux:b:1:2:390"), encoding="utf-8")
    table = {ME: CODEX, CODEX: 1, CCX: 20, 20: 1, 1: 0}
    with mock.patch.object(nested, "_parents", lambda: table):
        assert UNCLEAR in asked(hub)


def test_unix_a_process_list_of_another_container(unix, hub, monkeypatch):  # noqa: F811
    """Neither the parents nor the numbers of the record say anything then; the job's folder does."""
    unix.own = False
    assert UNCLEAR in unix({ME: 0}, {ME: 420}, {ME: ME})
    monkeypatch.setattr(runners, "pid_alive", lambda pid: False)
    assert UNCLEAR in asked(hub)
    for f in (hub.runs / RID).iterdir():
        os.utime(f, (0, 0))
    assert not asked(hub)


@pytest.mark.parametrize("session", [0, 1])
@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_unix_no_sub_agent_is_in_the_machines_own_session(unix, session, system):
    """Also where the start of process 1 is not told (macOS)."""
    assert not unix({ME: 1}, {ME: 420, 1: None}, {ME: session}, 1, system)


def test_unix_the_program_that_started_the_job_goes_on(unix):
    assert not unix({CCX: ME, ME: 1}, {ME: 398, CCX: 398}, {ME: ME})


def test_an_unclear_ai_can_still_stop_what_it_started(tmp_path, monkeypatch):
    """`ccx_decide`: only a stop is looked at more leniently, and not when this surely is a sub-agent."""
    looked = []

    def look(p, *, lasting=False):
        looked.append(lasting)
        return None if lasting else UNCLEAR
    monkeypatch.setattr(nested, "inside_job", look)
    jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
    jobs.p, jobs.actor = Paths(hub=tmp_path), "codex"
    monkeypatch.setattr(jobs, "_sweep", lambda: None, raising=False)
    monkeypatch.setattr(jobs, "_waits", lambda i: None, raising=False)
    monkeypatch.setattr(jobs, "_short", lambda i, *record: {"id": i, "state": "stopped"}, raising=False)
    monkeypatch.setattr(jobs, "_record", lambda i: ({"run_id": i}, True), raising=False)
    monkeypatch.setattr(jobs, "_started_here", lambda i, actor: True, raising=False)
    monkeypatch.setattr(jobs, "_ccx", lambda *a: {"stopped": True}, raising=False)
    assert jobs.decide({"id": RID, "decision": "stop"}, None) == {"id": RID, "state": "stopped"}
    for decision in ("accept", "reject"):
        with pytest.raises(mcp_jobs.Rejected, match="^not done: cannot tell"):
            jobs.decide({"id": RID, "decision": decision, "note": "x"}, None)
    with pytest.raises(mcp_jobs.Rejected, match="^no job started: cannot tell"):
        jobs.run({"task": "x"}, None)
    assert looked == [True, False, False, False]


MIDDLE = """import os, subprocess, sys
env = {k: v for k, v in os.environ.items() if k not in ("CCX_DEPTH", "CCX_ROLE")}
subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2], str(os.getpid())], env=env,
                 start_new_session=sys.argv[3] == "own")
"""
SERVER = """import os, sys, time
try:
    while os.getppid() == int(sys.argv[2]): time.sleep(.01)
    from pathlib import Path
    from ccx import nested
    from ccx.config import Paths
    print(nested.inside_job(Paths(hub=Path(sys.argv[1]))), flush=True)
except BaseException as e:
    print("ended with", repr(e), flush=True)
"""


@posix
@pytest.mark.parametrize("session, said", [("the job's", INSIDE), ("own", UNCLEAR)])
def test_real_processes(hub, session, said):  # noqa: F811
    """A job's sub-agent (it waits), what it started and has ended, and what that one started and asks."""
    agent = subprocess.Popen([sys.executable, "-c", f"""import subprocess, sys
sys.stdin.readline()
subprocess.run([sys.executable, "-c", {MIDDLE!r}, {SERVER!r}, {str(hub.hub)!r}, {session!r}], check=True)
sys.stdin.readline()"""], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, start_new_session=True, cwd=ROOT)
    try:
        start = runners.proc_start(agent.pid)
        put(hub, spoke=True, pid=agent.pid, pid_start=start, ccx_pid=os.getpid(), ccx_start=start,
            host=socket.gethostname())
        agent.stdin.write("go\n")
        agent.stdin.flush()
        assert said in agent.stdout.readline()
    finally:
        agent.communicate("end\n", timeout=30)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux")
def test_who_is_given_the_children_of_an_ended_process_is_found_out():
    code = ("import ctypes, os, sys\nctypes.CDLL(None).prctl(36, 1, 0, 0, 0)\nfrom ccx import nested\n"     # a subreaper
            "if os.fork() == 0:\n    print(nested._adopter() == os.getppid(), flush=True)\n    os._exit(0)\nos.wait()")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert out.stdout.split() == ["True"], out.stderr
