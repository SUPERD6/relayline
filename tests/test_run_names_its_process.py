"""A run's record says which ccx process started it (`started_by`) from its first write on; `ccx_pid` and `pid` come
with the sub-agent, in a write that Windows can refuse. Only `ccx.nested` goes by it: the sweep and `ccx stop` decide as
before. Fake CLI, temp hub, processes and times made up: nothing is ended, nothing waits."""
import os
import socket
import subprocess
import sys
import time
from unittest import mock

import pytest

from ccx import delegate, lead, ledger, nested, recover, runners
from ccx import stop as stop_mod
from ccx.config import Paths
from test_beat_while_preparing_1050 import Beat1050

RID = time.strftime("%Y%m%d") + "-120000-name"


def by(pid, **more):
    return {"pid": pid, "start": runners.proc_start(pid), "host": socket.gethostname(), **more}


class TestFirstWrite(Beat1050):
    def test_a_refused_write_of_the_sub_agents_number_leaves_the_run_with_its_process(self):
        write, on_disk, asked = ledger.write_record, [], []

        def held(run_dir, record):
            if record.get("state") == "running" and record.get("pid") and not on_disk:
                on_disk.append(ledger.read_record(run_dir / "run.json"))       # what others read from now on
                with mock.patch.object(nested, "ancestors", lambda: {os.getpid(): (None, False)}), mock.patch.dict(os.environ):
                    os.environ.pop("CCX_DEPTH", None)
                    asked.append(nested.inside_job(Paths(self.hub)))           # as the sub-agent's MCP server asks
                raise PermissionError(13, "held by another program")
            return write(run_dir, record)
        with self.patched(), mock.patch.object(ledger, "write_record", held):
            who = lead.behind()
            rec = delegate.run(self.request(), Paths(self.hub))
        self.assertEqual(self.record(rec["run_id"])["state"], "finished")
        named = on_disk[0]["started_by"]
        self.assertAlmostEqual(named.pop("clock"), runners.clock_base(), delta=1)
        self.assertEqual(named, by(os.getpid(), **who))                         # and who started it
        self.assertNotIn("ccx_pid", on_disk[0])
        self.assertIn(rec["run_id"], asked[0] or "")


    def test_a_clock_set_back_since_ccx_started_shows_in_its_first_write(self):
        """A `ccx batch` starts its later jobs long after itself, and its own start is what they are compared with."""
        with self.patched(), mock.patch.object(delegate, "CLOCK_BASE_AT_START", runners.clock_base() + 60):
            rec = delegate.run(self.request(), Paths(self.hub))
        self.assertGreater(self.record(rec["run_id"])["started_by"]["clock"], runners.clock_base() + 50)


def test_the_clock_base_is_the_same_in_another_process():
    out = subprocess.run([sys.executable, "-c", "from ccx import runners; print(runners.clock_base())"], check=True,
                         capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(nested.__file__))).stdout
    assert abs(float(out) - runners.clock_base()) < 0.5


@pytest.fixture
def hub(tmp_path):
    return Paths(hub=tmp_path / "hub")


@pytest.fixture(scope="module")
def dead():
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    return proc.pid


def put(p, age=0.0, spoke=False, **fields):
    d = p.runs / RID
    d.mkdir(parents=True, exist_ok=True)
    ledger.write_record(d, {"run_id": RID, "to": "codex", "state": "running", "attempts": [], "ts": time.time(),
                            "session_id": None, **fields})
    for name in ["beat"] + ["events.0.log"] * spoke:
        (d / name).write_text("x", encoding="utf-8")
    for f in d.iterdir():
        os.utime(f, (time.time() - age,) * 2)


@pytest.fixture
def top(monkeypatch):
    """This process, with only its parent above it."""
    for k in ("CCX_DEPTH", "CCX_ROLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(nested, "ancestors", lambda: {os.getppid(): (None, False)})


def test_a_sub_agent_whose_number_was_not_written_is_known_by_its_ccx(hub, top):
    put(hub, started_by=by(os.getppid()))
    assert RID in nested.inside_job(hub)


def test_another_ccx_at_work_or_another_machines_is_not_it(hub, top):
    put(hub, started_by=by(os.getpid()), spoke=True)            # alive, and not above this process
    assert nested.inside_job(hub) is None
    put(hub, started_by=by(os.getppid(), host="another-machine"), spoke=True)
    assert nested.inside_job(hub) is None


def other(start, at):
    """A start as another process, or one in another pid namespace, would have it."""
    parts = start.split(":")
    parts[at] = str(int("".join(c for c in parts[at] if c.isdigit()) or 0) + 1)
    return ":".join(parts)


def test_a_reused_number_is_not_it(hub, top):
    start = runners.proc_start(os.getppid())
    if not start:
        pytest.skip("process starts are not readable here")
    put(hub, started_by=by(os.getppid(), start=other(start, -1)))
    assert nested.inside_job(hub) is None
    put(hub, started_by=by(os.getppid(), start=other(start, -1)), spoke=True)       # the ccx that had it is gone
    assert "cannot tell" in nested.inside_job(hub)


def test_another_container_counts_only_while_a_sub_agent_of_it_may_work(hub, top):
    start = runners.proc_start(os.getpid())
    if not str(start).startswith("linux:"):
        pytest.skip("pid namespaces are read on Linux only")
    there = by(os.getppid(), start=other(start, 2), host="container-a")
    put(hub, started_by=there)
    assert nested.inside_job(hub) is None and nested.inside_job(hub, lasting=True) is None
    put(hub, started_by=there, spoke=True)
    assert "another container" in nested.inside_job(hub) and nested.inside_job(hub, lasting=True) is None
    put(hub, started_by=there, spoke=True, age=nested.QUIET + 60)
    assert nested.inside_job(hub) is None


@pytest.mark.parametrize("pid", ["abc", None, 0, True, 2 ** 70])
def test_a_damaged_number_is_an_answer_not_an_error(hub, top, pid):
    put(hub, started_by={**by(os.getppid()), "pid": pid}, spoke=True)
    assert "cannot tell" in nested.inside_job(hub) and nested.inside_job(hub, lasting=True) is None


def test_with_its_ccx_gone_nobody_can_tell_once_a_sub_agent_has_spoken(hub, top, dead):
    gone = {"pid": dead, "start": None, "host": socket.gethostname()}
    put(hub, started_by=gone)
    assert nested.inside_job(hub) is None               # it broke off while it prepared: there is no sub-agent
    put(hub, started_by=gone, spoke=True)
    assert "cannot tell" in nested.inside_job(hub) and nested.inside_job(hub, lasting=True) is None
    put(hub, started_by=gone, spoke=True, age=nested.QUIET + 60)
    assert nested.inside_job(hub) is None


def test_a_record_that_names_its_sub_agent_or_an_older_one_is_read_as_before(hub, top, dead):
    put(hub, started_by=by(os.getppid()), ccx_pid=dead, pid=dead, host=socket.gethostname(), spoke=True)
    assert nested.inside_job(hub) is None
    put(hub, spoke=True)
    assert nested.inside_job(hub) is None


@pytest.mark.parametrize("alive", [True, False])
@pytest.mark.parametrize("host", [None, "another-machine"])
def test_the_sweep_goes_by_the_heartbeat_until_a_sub_agent_is_named(hub, dead, alive, host):
    who = {**by(os.getppid() if alive else dead), **({"host": host} if host else {})}
    put(hub, started_by=who)
    assert recover.sweep(hub) == []
    put(hub, started_by=who, age=recover.STALE_SEC + 60)
    assert recover.sweep(hub) == [RID] and ledger.load_run(hub, RID)["state"] == "interrupted"


@pytest.mark.parametrize("alive", [True, False])
@pytest.mark.parametrize("host", [None, "another-machine"])
def test_stop_goes_by_the_heartbeat_until_a_sub_agent_is_named(hub, dead, alive, host):
    who = {**by(os.getppid() if alive else dead), **({"host": host} if host else {})}
    put(hub, started_by=who)
    kill = mock.Mock()
    with mock.patch.multiple(stop_mod, kill_tree=kill, end_tree=kill):
        out = stop_mod.stop(hub, RID, wait=0)
        assert out["requested"] and not out["stopped"] and "preparing" in out["why"]
        put(hub, started_by=who, age=recover.STALE_SEC + 60)
        assert stop_mod.stop(hub, RID, wait=0)["state"] == "stopped"
        kill.assert_not_called()
