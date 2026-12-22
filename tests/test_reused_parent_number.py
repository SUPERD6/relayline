"""Windows goes on naming a process's parent by its number after that parent ended, and gives the number to a new process
in time. When that is a job ccx just started, `ccx.nested` must not take it for the parent of the AI that asks: that AI
could then start no job until the first one ended. An AI that is inside a job stays held back. Trees and starts made up."""
import os
import socket
import subprocess
import sys

import pytest

from ccx import nested, runners
from test_run_names_its_process import RID, hub, put  # noqa: F401 (hub: a fixture)

SEC = 10 ** 7                                       # a Windows start counts units of 100 ns
AGENT, SHELL, DESKTOP, OLD = 401, 402, 403, 404     # this process <- the agent's program <- a shell <- the desktop <- ended
CODEX, CCX = 501, 502                               # a job's sub-agent and the ccx that started it


@pytest.fixture
def tree(monkeypatch):
    """-> set(parents, starts in seconds): the processes of a made-up Windows machine. `starts`: None = refused."""
    for k in ("CCX_DEPTH", "CCX_ROLE"):
        monkeypatch.delenv(k, raising=False)

    def set_(parents, starts):
        def start(pid):
            at = starts.get(pid)
            return None if at is None else f"nt:{int(at * SEC)}"
        monkeypatch.setattr(nested, "_parents", lambda: dict(parents))
        monkeypatch.setattr(nested, "_start", start)
        monkeypatch.setattr(runners, "proc_start", start)
    return set_


ME = os.getpid()
UP = {ME: AGENT, AGENT: SHELL, SHELL: DESKTOP, DESKTOP: OLD}
AT = {DESKTOP: 100, SHELL: 200, AGENT: 300, ME: 310}


def job(p, pid, start, ccx=CCX, ccx_start=399):
    put(p, spoke=True, host=socket.gethostname(), pid=pid, pid_start=start and f"nt:{int(start * SEC)}", ccx_pid=ccx,
        ccx_start=f"nt:{int(ccx_start * SEC)}")


@pytest.mark.parametrize("reused", ["the sub-agent", "its ccx", "the parent of its ccx"])
def test_a_job_that_got_the_number_of_an_ended_parent_is_not_above(hub, tree, reused):  # noqa: F811
    codex, own, above = {"the sub-agent": (OLD, CCX, 600), "its ccx": (CODEX, OLD, 600),
                         "the parent of its ccx": (CODEX, CCX, OLD)}[reused]
    tree({**UP, codex: own, own: above, above: ME}, {**AT, codex: 400, own: 399, above: 398})
    job(hub, codex, 400, ccx=own)
    assert list(nested.ancestors()) == [AGENT, SHELL, DESKTOP]
    assert nested.inside_job(hub) is None


def test_neither_is_a_job_whose_record_kept_that_number_and_whose_process_ended(hub, tree):  # noqa: F811
    tree(UP, AT)
    job(hub, OLD, 400)
    assert nested.inside_job(hub) is None


@pytest.mark.parametrize("missing", [None, "record", "agent", "me"])
def test_the_ai_of_a_job_is_held_back_also_when_a_start_is_not_known(hub, tree, missing):  # noqa: F811
    at = {**AT, CODEX: 290, CCX: 280, AGENT: None if missing == "agent" else 300, ME: None if missing == "me" else 310}
    tree({**UP, AGENT: CODEX, CODEX: CCX, CCX: SHELL}, at)
    job(hub, CODEX, None if missing == "record" else 290, ccx_start=280)
    assert RID in nested.inside_job(hub)


@pytest.mark.parametrize("back", [0, 1.5])
def test_a_clock_set_back_a_little_does_not_let_it_go(hub, tree, back):  # noqa: F811
    tree({**UP, AGENT: CODEX, CODEX: CCX, CCX: SHELL}, {**AT, CCX: 280, CODEX: 300 + back})
    job(hub, CODEX, 300 + back, ccx_start=280)
    assert RID in nested.inside_job(hub)


def test_a_started_by_of_another_process_with_that_number_is_not_above(hub, tree, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runners, "pid_alive", lambda pid: True)
    tree({**UP, OLD: ME}, {**AT, OLD: 400})
    put(hub, spoke=True, started_by={"pid": OLD, "start": f"nt:{400 * SEC}", "host": socket.gethostname()})
    assert nested.inside_job(hub) is None


@pytest.mark.parametrize("start", ["nt:", "nt:x", "x", 5, ["nt:1"]])
def test_a_damaged_start_in_a_record_is_no_proof(start):
    assert not nested._began_after(start, "nt:1") and not nested._began_after("nt:99999999999", start)


def test_the_real_tree_names_the_process_that_started_this_one():
    code = "import json; from ccx import nested; print(json.dumps(list(nested.ancestors())))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=os.path.dirname(os.path.dirname(nested.__file__))).stdout
    assert str(os.getpid()) in out
