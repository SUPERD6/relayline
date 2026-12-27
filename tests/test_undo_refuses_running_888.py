"""#888: `ccx undo <run> --apply` is refused while the run, or a run that goes on from it, is running (as the page's Undo
button has always been). Nothing is looked at or touched before the refusal; the dry run still works and says what
--apply would meet; `ccx stop` is the way out, also for a record whose ccx process is gone. Real git in a temp folder, a
temp hub, hand-written run records; no real CLI."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import cli, filemoves, ledger, ui
from ccx.config import Paths
from ccx.runners import proc_start
from ccx.stop import stop
from ccx.workspace import chain_snapshot, mark_run_end, undo, undo_blocked_by, undo_snapshot

FIRST, SECOND = "20261211-100001-r888a", "20261211-100002-r888b"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def put(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def text(path):
    return Path(path).read_text(encoding="utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    put(repo / "mine.py", "orig\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    return repo, Paths(hub=tmp_path / "hub")


def make_run(repo, p, rid, state, prev=None, ccx_pid=None):
    """One write run as delegate leaves it: the snapshot, the work, the end record when it is not running."""
    d = p.runs / rid
    d.mkdir(parents=True)
    rec = {"run_id": rid, "to": "codex", "attempts": [], "ts": time.time(), "state": state, "mode": "write",
           "result": {"status": "done", "files_changed": []}, **({"resumed_from": prev} if prev else {})}
    if ccx_pid:
        rec.update(ccx_pid=ccx_pid, host=socket.gethostname())
    snap = chain_snapshot(p, rec, repo, prev) if prev else undo_snapshot(repo)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    put(repo / "mine.py", f"by {rid}\n")
    put(repo / f"new_{rid[-1]}.py", "new\n")
    if state != "running":
        mark_run_end(d, repo)
    ledger.write_record(d, rec)


def set_state(p, rid, state):
    d = p.runs / rid
    rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
    rec["state"] = state
    ledger.write_record(d, rec)
    if state != "running":
        mark_run_end(d, Path(json.loads((d / "undo.json").read_text(encoding="utf-8"))["repo"]))


def untouched(repo, p, rid=FIRST):
    """Not a file moved or put back, no copy, no record of an undo."""
    return (text(repo / "mine.py") == f"by {rid}\n" and (repo / f"new_{rid[-1]}.py").exists()
            and not (repo / ".ccx" / "undo").exists() and not (p.runs / rid / "undone.json").exists())


def chain_untouched(repo, p):
    """The same for FIRST with SECOND going on from it: SECOND's version of mine.py, both new files still there."""
    return (text(repo / "mine.py") == f"by {SECOND}\n" and (repo / "new_a.py").exists() and (repo / "new_b.py").exists()
            and not (repo / ".ccx" / "undo").exists() and not (p.runs / FIRST / "undone.json").exists())


def run_cli(*argv):
    return cli.main(["undo", *argv])


# ---- the run itself is running -------------------------------------------------------------------------------------
def test_apply_on_a_running_run_is_refused_and_no_file_is_touched(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    assert run_cli(FIRST, "--apply") == 2                          # "not done", as the other refusals of ccx undo
    out = json.loads(capsys.readouterr().out)
    assert out["applied"] is False and out["running"] == FIRST
    assert out["refused"].startswith("not applied, nothing was changed: ")
    assert f"`ccx stop {FIRST}`" in out["refused"] and f"`ccx undo {FIRST} --apply`" in out["refused"]
    assert untouched(repo, p)
    assert not [e for e in ledger.rows(p) if e.get("type") == "undo"]


def test_the_refusal_comes_through_the_function_too(env):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    out = undo(p, FIRST, apply=True)
    assert out["refused"] and out["applied"] is False
    assert untouched(repo, p)


def test_apply_with_wrong_is_refused_and_records_no_verdict(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    assert run_cli(FIRST, "--apply", "--wrong") == 2
    assert json.loads(capsys.readouterr().out)["refused"]
    assert untouched(repo, p)
    assert "verdict" not in json.loads((p.runs / FIRST / "run.json").read_text(encoding="utf-8"))


def test_apply_with_piece_is_refused_before_the_plan_is_read(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    assert run_cli(FIRST, "--apply", "--piece", "p1") == 2         # not the "no merge plan" error: running comes first
    assert "ccx stop" in json.loads(capsys.readouterr().out)["refused"]
    assert untouched(repo, p)


def test_apply_when_the_run_has_no_changes_yet_is_refused_too(env):
    repo, p = env
    d = p.runs / FIRST
    d.mkdir(parents=True)
    (d / "undo.json").write_text(json.dumps(undo_snapshot(repo)), encoding="utf-8")
    ledger.write_record(d, {"run_id": FIRST, "state": "running", "mode": "write", "ts": time.time()})
    assert undo(p, FIRST, apply=True)["refused"]
    assert not (d / "undone.json").exists()                        # "nothing to undo" would have written one
    assert not (repo / ".ccx" / "undo").exists() and text(repo / "mine.py") == "orig\n"


# ---- a run that goes on from it is running -------------------------------------------------------------------------
def test_apply_while_a_resume_runs_is_refused_and_names_the_resume_to_stop(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    assert run_cli(FIRST, "--apply") == 2
    out = json.loads(capsys.readouterr().out)
    assert out["running"] == SECOND
    assert f"run {SECOND}, which goes on from run {FIRST}" in out["refused"]
    assert f"`ccx stop {SECOND}`" in out["refused"] and f"`ccx undo {FIRST} --apply`" in out["refused"]
    assert chain_untouched(repo, p)


def test_a_running_resume_found_by_the_snapshots_chain_from_alone(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    rec = json.loads((p.runs / SECOND / "run.json").read_text(encoding="utf-8"))
    rec.pop("resumed_from")                                         # a review fix round: only undo.json says so
    ledger.write_record(p.runs / SECOND, rec)
    assert json.loads((p.runs / SECOND / "undo.json").read_text(encoding="utf-8"))["chain_from"] == FIRST
    assert undo(p, FIRST, apply=True)["running"] == SECOND
    assert chain_untouched(repo, p)


def test_a_finished_resume_does_not_block_and_the_chain_is_undone_as_before(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "finished", prev=FIRST)
    out = undo(p, SECOND, apply=True)
    assert out["applied"] is True and "refused" not in out
    assert text(repo / "mine.py") == "orig\n"


def test_the_preview_of_the_first_run_is_blocked_by_the_resume_and_free_when_it_has_ended(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    assert f"`ccx stop {SECOND}`" in undo(p, FIRST)["apply_blocked"]
    set_state(p, SECOND, "finished")
    assert "apply_blocked" not in undo(p, FIRST)
    assert undo(p, FIRST, apply=True)["applied"] is True


# ---- the refusal comes before the snapshot is read ----------------------------------------------------------------
@pytest.mark.parametrize("snap", [None, "{", "[]"], ids=["missing", "cut", "list"])
def test_a_running_run_is_refused_even_when_its_snapshot_is_missing_or_bad(env, snap):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    if snap is None:
        (p.runs / FIRST / "undo.json").unlink()            # a read-only or worktree run has none
    else:
        (p.runs / FIRST / "undo.json").write_text(snap, encoding="utf-8")
    out = undo(p, FIRST, apply=True)                       # not FileNotFoundError / ValueError from reading it
    assert out["refused"] and out["applied"] is False
    assert untouched(repo, p)


# ---- when it is over, undo works as it did ------------------------------------------------------------------------
def test_after_it_has_ended_apply_puts_everything_back(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    assert run_cli(FIRST, "--apply") == 2
    capsys.readouterr()
    set_state(p, FIRST, "finished")
    assert run_cli(FIRST, "--apply") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["applied"] is True and "refused" not in out and "apply_blocked" not in out
    assert text(repo / "mine.py") == "orig\n" and not (repo / "new_a.py").exists()
    assert (p.runs / FIRST / "undone.json").exists()


# ---- the dry run --------------------------------------------------------------------------------------------------
def test_the_preview_works_and_says_what_apply_would_meet(env, capsys):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    assert run_cli(FIRST) == 0                                      # a dry run changes nothing: exit 0 as always
    out = json.loads(capsys.readouterr().out)
    assert out["restore"] == ["mine.py"] and out["move_aside"] == ["new_a.py"] and out["applied"] is False
    assert out["apply_blocked"].startswith("--apply is refused now: run " + FIRST + " is still running")
    assert f"`ccx stop {FIRST}`" in out["apply_blocked"] and "refused" not in out
    assert untouched(repo, p)


def test_the_preview_of_a_run_with_a_running_resume_says_so(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    out = undo(p, FIRST)
    assert f"`ccx stop {SECOND}`" in out["apply_blocked"]


def test_the_preview_of_a_finished_run_has_no_such_line(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    assert "apply_blocked" not in undo(p, FIRST)


# ---- the way out: a record that says running although its process is gone ------------------------------------------
def test_ccx_stop_closes_a_dead_runs_record_and_then_undo_works(env, capsys):
    repo, p = env
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    make_run(repo, p, FIRST, "running", ccx_pid=dead.pid)
    assert run_cli(FIRST, "--apply") == 2
    msg = json.loads(capsys.readouterr().out)["refused"]
    assert f"`ccx stop {FIRST}`" in msg and "a crash" in msg         # the way out is in the sentence
    closed = stop(p, FIRST, wait=1)
    assert closed["stopped"] is True and closed["state"] == "stopped"
    assert run_cli(FIRST, "--apply") == 0
    assert json.loads(capsys.readouterr().out)["applied"] is True
    assert text(repo / "mine.py") == "orig\n"


def test_ccx_stop_on_a_dead_resume_unblocks_the_first_run(env):
    repo, p = env
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST, ccx_pid=dead.pid)
    blocked = undo(p, FIRST, apply=True)
    assert blocked["running"] == SECOND
    assert chain_untouched(repo, p)
    stop(p, SECOND, wait=1)
    assert undo(p, FIRST, apply=True)["applied"] is True


# ---- records that cannot be read never make the check fail --------------------------------------------------------
@pytest.mark.parametrize("junk", ["", "{", "[1, 2]", "[" * 100000], ids=["empty", "cut", "list", "deep"])
def test_an_unreadable_run_json_means_not_running(env, junk):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    (p.runs / FIRST / "run.json").write_text(junk, encoding="utf-8")
    assert undo_blocked_by(p, FIRST) is None            # (later steps of undo reading a "deep" record: not this issue)
    if junk != "[" * 100000:
        assert "refused" not in undo(p, FIRST, apply=True)


def test_an_unreadable_neighbour_record_is_skipped(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    other = p.runs / "20261211-100009-junk"
    other.mkdir()
    (other / "run.json").write_text("{", encoding="utf-8")
    assert undo(p, FIRST, apply=True)["applied"] is True


# ---- a run that is over, and its agent is not -----------------------------------------------------------------------
@pytest.fixture
def agent():
    """One that goes on by itself after its run ended."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL)
    yield proc
    proc.kill()
    proc.wait()


def leaves(p, rid, proc):
    d = p.runs / rid
    rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
    ledger.write_record(d, {**rec, "cwd": json.loads((d / "undo.json").read_text(encoding="utf-8"))["repo"], "host": socket.gethostname(),
                            "agent_running": [{"pid": proc.pid, "name": "codex", "started": "", "start": proc_start(proc.pid)}]})


@pytest.mark.parametrize("last", [FIRST, SECOND])
def test_an_agent_that_outlived_its_run_may_write_it_all_again(env, agent, last):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "finished", prev=FIRST)
    leaves(p, last, agent)
    out = undo(p, FIRST, apply=True)
    assert out["refused"].startswith(f"not applied, nothing was changed: run {last} is over, but its agent itself still runs") and f"codex ({agent.pid})" in out["refused"], out
    assert f"`ccx undo {FIRST} --apply` again" in out["refused"] and chain_untouched(repo, p)
    with pytest.raises(LookupError, match=str(agent.pid) if last == FIRST else "or its agent still is"):
        ui.undo_preview(p, FIRST)
    agent.kill()
    agent.wait()
    assert undo(p, FIRST, apply=True)["applied"] is True and text(repo / "mine.py") == "orig\n"


def test_nor_is_an_undo_taken_back_beside_it(env, agent):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    assert (out := undo(p, FIRST, apply=True))["applied"] is True
    filemoves.note_undo(p, FIRST, out, repo)
    make_run(repo, p, today := time.strftime("%Y%m%d-%H%M%S-r888b"), "finished")
    leaves(p, today, agent)
    with pytest.raises(filemoves.Busy, match=f"codex \\({agent.pid}\\)"):
        filemoves.bring_back(p, FIRST)
    assert text(repo / "mine.py") == f"by {today}\n" and not (repo / "new_a.py").exists()


# ---- the page: same judgment, same words --------------------------------------------------------------------------
def test_the_page_still_refuses_with_its_own_words(env):
    repo, p = env
    make_run(repo, p, FIRST, "running")
    with pytest.raises(LookupError) as e:
        ui.undo_preview(p, FIRST)
    assert str(e.value) == "this run is running again: undo it after it has finished"


def test_the_page_still_names_the_running_resume(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    with pytest.raises(LookupError) as e:
        ui.undo_preview(p, FIRST)
    assert str(e.value) == f"run {SECOND} goes on from this one and is running, or its agent still is: undo after it has finished"
