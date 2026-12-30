"""#1046: `ccx stop` on a run that is still preparing (its record is on disk, `running`, but no `ccx_pid` / `pid` yet:
those come when the sub-agent starts). That is no sign its ccx is gone: the heartbeat decides, as in the sweep. A live
run is asked to stop (it ends as user_stopped before it starts the sub-agent); a record nothing has touched for
recover.STALE_SEC is still closed. Also the #1045 / #1044 chain end to end: a recorded ccx_pid that an unrelated
process took over -> undo --apply is refused -> `ccx stop` closes the record -> undo --apply works. Hand-written
records and plain Python processes; no real CLI."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, ledger, recover, runners
from ccx import stop as stop_mod
from ccx.config import Paths
from ccx.cliparts import Invocation
from ccx.runners import execute
from ccx.stop import stop

from test_undo_refuses_running_888 import FIRST, env, make_run, text  # noqa: F401  (env is a fixture)

RID = "20261211-120000-r1046"


@pytest.fixture
def hub(tmp_path):
    return Paths(hub=tmp_path / "hub")


def put(p, rid=RID, **fields):
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    ledger.write_record(d, {"run_id": rid, "to": "codex", "state": "running", "attempts": [], "ts": time.time(),
                            "session_id": None, **fields})
    return d


def rows(p, rid):
    return [r for r in ledger.rows(p) if r.get("run_id") == rid and not r.get("type")]


def age(path: Path, seconds: float):
    t = time.time() - seconds
    os.utime(path, (t, t))


def test_a_preparing_run_is_asked_to_stop_not_closed(hub):
    d = put(hub)
    out = stop(hub, RID, wait=1)
    assert out["requested"] is True and out["stopped"] is False and out["state"] == "running"
    assert "preparing" in out["why"] and out["closed_by"] == "its own ccx process"
    assert (d / "stop.request").exists()                              # the run reads it before it starts the sub-agent
    assert ledger.load_run(hub, RID)["state"] == "running"
    assert rows(hub, RID) == [] and not (d / "final.lock").exists()   # nothing closed it, so its own ccx still can


def test_a_stop_of_everything_says_the_same_of_it(hub):
    put(hub)
    row, = stop_mod.stop_all(hub, 0)["stop_unknown"]                  # what the page goes by (apidoes._will_stop, #2055)
    assert (row["requested"], row["stopped"], "host" in row) == (True, False, False) and "preparing" in row["why"]


def test_a_fresh_heartbeat_keeps_an_old_looking_record_alive(hub):
    d = put(hub)
    age(d / "run.json", recover.STALE_SEC + 60)
    (d / "beat").write_text(str(time.time()), encoding="utf-8")
    out = stop(hub, RID, wait=1)
    assert out["requested"] is True and out["state"] == "running"


def test_a_preparing_record_nothing_touched_for_long_is_closed_as_before(hub):
    d = put(hub)
    age(d / "run.json", recover.STALE_SEC + 60)
    out = stop(hub, RID, wait=1)
    assert (out["stopped"], out["state"], out["kind"]) == (True, "stopped", "user_stopped")
    assert "gone" in out["closed_by"]
    assert ledger.load_run(hub, RID)["state"] == "stopped" and len(rows(hub, RID)) == 1


def test_stop_leaves_the_final_claim_of_a_preparing_record_to_its_own_ccx(hub):
    # (that the run really ends as user_stopped is test_stop_preparing_1046_delegate.py)
    d = put(hub)
    out = stop(hub, RID, wait=1)
    assert out["requested"] is True
    assert ledger.claim_final(d, "run")                                # its own ccx can still take the closing


def test_a_record_that_has_a_pid_but_no_ccx_pid_is_still_closed(hub):
    # an old record (before ccx_pid existed): not a preparing run, as before, so the record is still closed. Changed by
    # #1233: its number is no longer ended. Nothing proves it is still the sub-agent (no ccx_pid, no host, no
    # pid_start; it may be anyone's by now), so it is at most named, never ended. No real process is touched
    put(hub, pid=424242, child="python")
    kt = mock.Mock(return_value=True)
    with mock.patch.multiple(stop_mod, kill_tree=kt, end_tree=kt), \
            mock.patch.object(recover, "_same_image", return_value=True):
        out = stop(hub, RID, wait=1)
    assert out["state"] == "stopped" and out["killed"] is False
    kt.assert_not_called()


def test_a_pid_that_shows_up_while_stop_waits_is_not_called_not_started(hub):
    d = put(hub)
    real = ledger.load_run

    def load(p, run_id):                       # the run reached on_start while ccx stop was waiting
        rec = real(p, run_id)
        rec.update(pid=424242, ccx_pid=os.getpid(), host=__import__("socket").gethostname())
        return rec
    with mock.patch.object(stop_mod.ledger, "load_run", side_effect=[real(hub, RID), *[load(hub, RID)] * 50]), \
            mock.patch.object(stop_mod, "kill_tree", return_value=False):
        out = stop(hub, RID, wait=1)
    assert out.get("requested") is True                    # the request is in: exit 0, not a failure
    assert "has not started" not in out.get("why", "") and "ccx process has not closed" in out["why"]
    assert (d / "stop.request").exists()


@pytest.mark.parametrize("there", ["stop.request", "final.lock"])           # the second: closed meanwhile, `ccx stop --abandon`
def test_execute_with_a_stop_request_already_there_starts_nothing(tmp_path, there):
    stop_file = tmp_path / "stop.request"
    (tmp_path / there).write_text("{}", encoding="utf-8")
    inv = Invocation(argv=[sys.executable, "-c", "open(r'%s', 'w').write('started')" % (tmp_path / "ran.txt")],
                     cwd=tmp_path, stdin="")
    with mock.patch.object(subprocess, "Popen") as popen:
        oc, so, se = execute("codex", inv, 30, dict(os.environ), stop_file=stop_file)
    popen.assert_not_called()
    assert (oc.ok, oc.kind) == (False, "user_stopped")
    assert not (tmp_path / "ran.txt").exists()


@pytest.mark.parametrize("there", ["stop.request", "final.lock"])
def test_stop_during_command_preparation_starts_no_process(tmp_path, there):
    def prepare(argv):
        (tmp_path / there).touch()
        return argv

    inv = Invocation(argv=[sys.executable, "-c", "pass"], cwd=tmp_path, stdin="task")
    with mock.patch("ccx.semantic_cli.launch_argv", prepare), \
            mock.patch.object(subprocess, "Popen", side_effect=OSError("must not start")) as popen:
        oc, _, _ = execute("codex", inv, 30, {}, stop_file=tmp_path / "stop.request")
    popen.assert_not_called()
    assert (oc.ok, oc.kind) == (False, "user_stopped")


READ_TASK = "import sys, pathlib; data = sys.stdin.buffer.read(); data and pathlib.Path('sent').write_bytes(data)"


@pytest.mark.parametrize("failure", [PermissionError, RuntimeError])
def test_refused_start_sends_nothing_even_when_the_tree_stop_fails(tmp_path, failure):
    began = []

    def refuse(pid):
        began.append(pid)
        return False

    inv = Invocation(argv=[sys.executable, "-c", READ_TASK], cwd=tmp_path, stdin="task")
    # On a regression, let the outer exception handler's second attempt fall back to killing this very child.
    with mock.patch.object(runners, "_tree_job_new", return_value=(None, "no job")), \
            mock.patch.object(runners, "end_tree", side_effect=[failure("cannot stop tree"), False]):
        oc, _, _ = execute("codex", inv, 30, dict(os.environ), on_start=refuse)
    pid, = began
    assert not runners.pid_alive(pid)
    assert not (tmp_path / "sent").exists()
    assert (oc.ok, oc.kind) == (False, "user_stopped")
    assert failure.__name__ in oc.tree_job


def test_plain_stop_after_registration_before_the_sender_runs(tmp_path):
    import threading
    stop_file, began = tmp_path / "stop.request", []
    start = threading.Thread.start

    def registered(pid):
        began.append(pid)
        return True

    def schedule(thread):
        if began:
            stop_file.touch()
        return start(thread)

    inv = Invocation(argv=[sys.executable, "-c", READ_TASK], cwd=tmp_path, stdin="task")
    with mock.patch.object(threading.Thread, "start", schedule):
        oc, _, _ = execute("codex", inv, 30, dict(os.environ), on_start=registered, stop_file=stop_file)
    pid, = began
    assert stop_file.exists() and not runners.pid_alive(pid)
    assert not (tmp_path / "sent").exists()
    assert (oc.ok, oc.kind) == (False, "user_stopped")


def test_execute_without_a_request_runs_as_before(tmp_path):
    inv = Invocation(argv=[sys.executable, "-c", "print('hi')"], cwd=tmp_path, stdin="")
    oc, so, se = execute("codex", inv, 30, dict(os.environ), stop_file=tmp_path / "stop.request")
    assert oc.kind != "user_stopped"


def test_reused_ccx_pid_then_undo_refused_then_stop_then_undo_works(env, capsys):
    repo, p = env
    stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        make_run(repo, p, FIRST, "running")
        rec = json.loads((p.runs / FIRST / "run.json").read_text(encoding="utf-8"))
        rec.update(ccx_pid=stranger.pid, host=__import__("socket").gethostname(),
                   ccx_start="linux:boot-1:1:7:100", pid=None, child="python")     # 5 parts: a start that can be compared
        ledger.write_record(p.runs / FIRST, rec)
        # the number is alive but is another process than the one recorded: the run's ccx is gone
        with mock.patch.object(runners, "proc_start", return_value="linux:boot-1:1:7:101"):
            # (this refusal depends on `state: running` alone, not on the number: it would come with a live ccx too)
            assert cli.main(["undo", FIRST, "--apply"]) == 2
            refused = json.loads(capsys.readouterr().out)
            assert refused["applied"] is False and refused["running"] == FIRST
            assert text(repo / "mine.py") == f"by {FIRST}\n"
            out = stop(p, FIRST, wait=1)
            assert (out["stopped"], out["state"]) == (True, "stopped") and "gone" in out["closed_by"]
            assert stranger.poll() is None                                          # the stranger was left alone
            assert cli.main(["undo", FIRST, "--apply"]) == 0
            applied = json.loads(capsys.readouterr().out)
        assert applied["applied"] is True
        assert text(repo / "mine.py") == "orig\n"
    finally:
        stranger.kill()
        stranger.wait()
