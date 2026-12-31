"""#1566: every reader of runs/<id>/run.json goes through ccx/ledger.py, and "there but unreadable" is never taken for
"missing" or "not running". Windows refuses to open the file for the moment its run replaces it: that is played here by
Path.read_text raising PermissionError a few times. Real git in a temp folder, a temp hub; no real CLI."""
from __future__ import annotations

import ast
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from _own_sleep import own_sleep

from ccx import agents, cli, learn, ledger, ledger_repair, needsyou, pipeline, relay_lock, review, review_task, tokenflow, ui, ways, workspace
from ccx.commands import delegation
from ccx.config import Paths
from ccx.delegate import Request
from ccx.review_task import assigned_task
from ccx.usage import usage_dict
from ccx.workspace import undo
from test_ui import put_run
from test_undo_refuses_running_888 import FIRST, SECOND, chain_untouched, env, make_run, text, untouched  # noqa: F401

CCX = Path(__file__).resolve().parent.parent / "ccx"
OLD = time.time() - 3600
FOREVER = 10 ** 9


@contextmanager
def refused(path: Path | set, times: int = 2):
    """Opening `path` (or any of a set) is refused `times` times, then works. Yields what happened: opens asked for,
    seconds this thread waited."""
    paths = path if isinstance(path, set) else {path}
    seen = SimpleNamespace(opens=0, waited=0.0)
    read = Path.read_text

    def read_text(self, *a, **kw):
        if self in paths:
            seen.opens += 1
            if seen.opens <= times:
                raise PermissionError(13, "being replaced", str(self))
        return read(self, *a, **kw)

    def sleep(s):
        seen.waited += s
    with mock.patch.object(Path, "read_text", read_text), mock.patch("ccx.ledger.time.sleep", own_sleep(sleep)):
        yield seen


@contextmanager
def closed_folder(d: Path):
    """The folder is there, but nothing in it can be opened or asked for its date (another user's, no permission)."""
    stat, read = Path.stat, Path.read_text

    def no(real):
        def call(self, *a, **kw):
            if self.parent == d:
                raise PermissionError(13, "no permission", str(self))
            return real(self, *a, **kw)
        return call
    with (mock.patch.object(Path, "stat", no(stat)), mock.patch.object(Path, "read_text", no(read)),
          mock.patch("ccx.ledger.time.sleep", own_sleep(lambda s: None))):
        yield


def record_of(p: Paths, rid: str) -> Path:
    return p.runs / rid / "run.json"


def age(p: Paths, rid: str, *names: str) -> None:
    for n in names:
        os.utime(p.runs / rid / n, (OLD, OLD))


def write(p: Paths, rid: str, rec: dict) -> Path:
    f = record_of(p, rid)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"run_id": rid, **rec}), encoding="utf-8")
    return f


# ---- undo: what cannot be read blocks it ---------------------------------------------------------------------------
@pytest.mark.parametrize("who", [FIRST, SECOND])
def test_a_running_record_refused_for_a_moment_still_blocks_undo(env, who):
    repo, p = env
    make_run(repo, p, FIRST, "running" if who == FIRST else "finished")
    if who == SECOND:
        make_run(repo, p, SECOND, "running", prev=FIRST)
    with refused(record_of(p, who)):
        out = undo(p, FIRST, apply=True)
    assert out["running"] == who and out["applied"] is False
    assert untouched(repo, p) if who == FIRST else chain_untouched(repo, p)


@pytest.mark.parametrize("who", [FIRST, SECOND])
def test_a_recent_record_that_stays_unreadable_blocks_undo_and_is_named(env, capsys, who):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    if who == SECOND:
        make_run(repo, p, SECOND, "running", prev=FIRST)
    with refused(record_of(p, who), FOREVER) as seen:
        assert cli.main(["undo", FIRST, "--apply"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["applied"] is False and out["unreadable"] == who and "running" not in out      # not known to be running
    assert out["refused"].startswith("not applied, nothing was changed: ")
    assert f"the record of run {who}" in out["refused"] and "cannot be read" in out["refused"]
    assert f"`ccx undo {FIRST} --apply`" in out["refused"] and "10 minutes" in out["refused"]      # the way out
    assert untouched(repo, p) if who == FIRST else chain_untouched(repo, p)
    assert seen.waited < 8


def test_the_dry_run_says_that_apply_would_be_refused(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "finished", prev=FIRST)
    with refused(record_of(p, SECOND), FOREVER):
        out = undo(p, FIRST)
    assert f"the record of run {SECOND}" in out["apply_blocked"] and out["applied"] is False


def test_a_damaged_record_blocks_only_while_its_run_gives_a_sign_of_life(env):
    """ccx replaces the file whole, so a cut one is no passing moment: only a fresh heartbeat says a run is at work."""
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    f = write(p, SECOND, {})
    f.write_text('{"run_id": "', encoding="utf-8")
    (f.parent / "beat").write_text("1", encoding="utf-8")
    assert undo(p, FIRST, apply=True)["unreadable"] == SECOND
    assert text(repo / "mine.py") == f"by {FIRST}\n"
    age(p, SECOND, "beat")
    assert undo(p, FIRST, apply=True)["applied"] is True


def test_an_old_record_that_stays_unreadable_does_not_block_every_undo(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    other = write(p, "20261101-100000-old1", {"state": "finished"})
    age(p, other.parent.name, "run.json")
    with refused(other, FOREVER) as seen:
        assert undo(p, FIRST, apply=True)["applied"] is True
    assert seen.waited < 1                                      # nobody writes it: not worth the long wait


def test_a_closed_run_folder_blocks_only_while_something_in_it_changes(env):
    """Neither the record nor the heartbeat can be asked: the folder's own date decides, so it is not in the way of
    every project's undo for good."""
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    d = write(p, SECOND, {"state": "running"}).parent
    with closed_folder(d):
        out = undo(p, FIRST, apply=True)
        assert out["applied"] is False and out["unreadable"] == SECOND and untouched(repo, p)
        assert "in that run's folder changed within the last 10 minutes" in out["refused"]      # what was seen, no more
        os.utime(d, (OLD, OLD))
        assert undo(p, FIRST, apply=True)["applied"] is True


@pytest.mark.parametrize("ahead,blocks", [(5, True), (24 * 3600, False)])
@pytest.mark.parametrize("locked", [True, False])
def test_a_date_far_in_the_future_is_no_sign_of_life(env, ahead, blocks, locked):
    """The clock was put back: such a date would count as recent for as long as it was ahead."""
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    f = write(p, SECOND, {})
    (f.parent / "beat").write_text("1", encoding="utf-8")
    if not locked:
        f.write_text("{", encoding="utf-8")
    for x in (f, f.parent / "beat"):
        os.utime(x, (time.time() + ahead,) * 2)
    with refused(f, FOREVER if locked else 0):
        assert undo(p, FIRST, apply=True)["applied"] is not blocks


def test_a_running_run_whose_chain_cannot_be_followed_blocks(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    link = write(p, "20261211-100003-link", {"state": "finished", "resumed_from": FIRST})
    last = write(p, "20261211-100004-last", {"state": "running", "resumed_from": link.parent.name})
    link.write_text("{", encoding="utf-8")
    out = undo(p, FIRST, apply=True)
    assert out["applied"] is False and out["running"] == last.parent.name and out["unreadable"] == link.parent.name
    assert f"`ccx stop {last.parent.name}`" in out["refused"] and link.parent.name in out["refused"]
    assert untouched(repo, p)


def test_a_run_known_to_be_running_is_named_before_an_unreadable_one(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    for rid in ("20261211-000000-aaaa", "20261211-235959-zzzz"):
        (write(p, rid, {}).parent / "beat").write_text("1", encoding="utf-8")
        record_of(p, rid).write_text("{", encoding="utf-8")
    out = undo(p, FIRST, apply=True)
    assert out["running"] == SECOND and "unreadable" not in out


def test_the_pages_undo_button_reads_it_after_the_moment_and_refuses_when_it_stays(env):
    repo, p = env
    make_run(repo, p, FIRST, "finished")
    make_run(repo, p, SECOND, "running", prev=FIRST)
    with refused(record_of(p, SECOND)), pytest.raises(LookupError, match=f"run {SECOND} goes on from this one"):
        ui.undo_preview(p, FIRST)
    for who in (FIRST, SECOND):
        with refused(record_of(p, who), FOREVER), pytest.raises(LookupError) as e:
            ui.undo_preview(p, FIRST)
        assert f"the record of run {who}" in str(e.value) and "cannot be read" in str(e.value)


# ---- the task a review judges against ------------------------------------------------------------------------------
@pytest.fixture
def chain(tmp_path):
    """r0 has the task; r1 went on from it; the review is of r1's fix round, whose own brief is the review's issues."""
    p = Paths(tmp_path / "hub")
    write(p, "r0", {"user_task": "what the person asked"})
    (p.runs / "r0" / "brief.md").write_text("change x to 2", encoding="utf-8")
    write(p, "r1", {"resumed_from": "r0"})
    return p, Request(to="codex", brief="the issues", resume_run="r1", review_round=1, cwd=tmp_path, review="on")


def test_the_review_finds_the_first_runs_task_after_the_moment(chain):
    p, fix = chain
    with refused(record_of(p, "r1")):
        assert review_task.task_for_review(p, fix) == "change x to 2"
    with refused(record_of(p, "r1")):
        assert assigned_task(p, fix, {}) == ("what the person asked", "user_task (resumed run.json)")


def test_a_review_whose_task_cannot_be_found_says_so_to_the_reviewer_and_in_its_result(chain, tmp_path, monkeypatch):
    p, fix = chain
    record_of(p, "r1").write_text('{"resumed_from": "r', encoding="utf-8")
    asked = []

    def answer(req, p):
        asked.append(req.brief)
        return {"run_id": "rev", "ok": True, "agent": "claude", "attempts": [{"agent": "claude", "model": "haiku"}],
                "result": {"status": "done", "summary": "REVIEW: pass"}}
    monkeypatch.setattr(agents, "find_bin", lambda a: a == "claude")
    monkeypatch.setattr(review, "changes", lambda *a: (["a.py"], "+x = 2"))
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "check": {"cmd": "python a.py", "passed": True}}
    review.review_run(fix, p, {"review": {"mode": "read", "by": {"codex": "claude:haiku:low"}}}, rec, tmp_path, tmp_path,
                      run_agent=answer)
    assert "the record of run r1 cannot be read" in asked[0] and "the issues" in asked[0]
    assert any("run r1 cannot be read" in n for n in rec["review"]["notes"])


def test_the_test_reviews_source_label_names_the_unreadable_record(chain):
    p, fix = chain
    record_of(p, "r1").write_text("{", encoding="utf-8")
    task, source = assigned_task(p, fix, {})
    assert task == "the issues" and "run r1 cannot be read" in source


# ---- other readers: read again after the moment --------------------------------------------------------------------
def test_who_is_good_at_what_counts_a_run_refused_for_a_moment(tmp_path):
    p = Paths(tmp_path / "hub")
    put_run(p.hub, "one", tmp_path)
    with refused(record_of(p, "one")):
        assert [x["run_id"] for x in ways._records(p, 0)] == ["one"]


def test_a_relay_sees_the_live_writer_after_the_moment(tmp_path):
    p = Paths(tmp_path / "hub")
    other = os.getpid() + 1
    f = write(p, "one", {"cwd": str(tmp_path), "state": "running", "pid": other})
    with mock.patch("ccx.relay_lock.paths", return_value=p), mock.patch("ccx.relay_lock.pid_alive", return_value=True):
        with refused(f):
            assert relay_lock.known_writers(tmp_path)["known_live_writers"] == [{"run": "one", "pid": other}]
        with refused(f, FOREVER):
            assert relay_lock.known_writers(tmp_path)["unreadable_records"] == 1


def test_a_pipelines_undo_list_follows_the_chain_after_the_moment(tmp_path):
    p = Paths(tmp_path / "hub")
    write(p, "a", {})
    f = write(p, "b", {"resumed_from": "a"})
    (f.parent / "undo.json").write_text(json.dumps({"chain_from": "a"}), encoding="utf-8")
    out = {"stages": [{"stage": "build", "run_id": "a"}, {"stage": "build", "run_id": "b"}]}
    with refused(f):
        assert pipeline._undo_order(p, out) == (["ccx undo b --apply"], [])


def test_the_codex_recount_does_not_pass_over_a_record_refused_for_a_moment(tmp_path):
    p = Paths(tmp_path / "hub")
    f = write(p, "one", {"ts": 1})
    with refused(f) as seen:
        ledger_repair.repair(p)
    assert seen.opens == 3


def test_the_table_of_who_is_good_at_what_says_how_many_records_it_left_out(tmp_path, monkeypatch, capsys):
    p = Paths(tmp_path / "hub")
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    put_run(p.hub, "one", tmp_path)
    put_run(p.hub, "two", tmp_path)
    assert cli.main(["way", "--stats"]) == 0
    assert "unreadable" not in json.loads(capsys.readouterr().out)
    record_of(p, "two").write_text("{", encoding="utf-8")
    assert cli.main(["way", "--stats"]) == 0
    assert json.loads(capsys.readouterr().out)["unreadable"] == ["two"]


def test_the_ability_table_says_how_many_records_it_could_not_read(tmp_path, monkeypatch, capsys):
    p = Paths(tmp_path / "hub")
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    ledger.append(p, put_run(p.hub, "one", tmp_path))
    with refused(record_of(p, "one"), FOREVER):
        assert cli.main(["ability", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["unreadable"] == ["one"]
        assert cli.main(["ability"]) == 0
        assert "1 run record(s) cannot be read now" in capsys.readouterr().out
    assert cli.main(["ability", "--json"]) == 0
    assert "unreadable" not in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("name", ["run.json", "undo.json"])
def test_a_pipelines_receipt_says_when_its_undo_list_could_not_be_worked_out(tmp_path, name):
    p = Paths(tmp_path / "hub")
    write(p, "a", {})
    f = write(p, "b", {"resumed_from": "a"})
    (f.parent / "undo.json").write_text(json.dumps({"chain_from": "a"}), encoding="utf-8")
    out = {"pipeline": "w1", "preset": "x", "cwd": str(tmp_path), "check": None, "state": "failed", "stopped_at": "review",
           "why": "issues", "stages": [{"stage": "build", "run_id": r, "who": "codex", "headline": "DONE", "usd": 0}
                                       for r in ("a", "b")]}
    rs = {"stages": {}, "seats": {}}
    with mock.patch.object(pipeline, "_spent", return_value={"usd": 0, "unknown": 0}):
        assert "undo_unclear" not in pipeline._finish(p, dict(out), rs, tmp_path / "w1", None)
        (f.parent / name).write_text("{", encoding="utf-8")
        got = pipeline._finish(p, dict(out), rs, tmp_path / "w1", None)
    assert got["undo"] == ["ccx undo b --apply", "ccx undo a --apply"]
    assert "run b" in got["undo_unclear"] and "cannot be read" in got["undo_unclear"]
    assert got["undo_unclear"] in got["next"] and any(got["undo_unclear"] in x for x in pipeline.receipt_lines(got))


# ---- one look over many records has one wait, not one a record ------------------------------------------------------
MANY = 20


def _undo(p, tmp_path):
    from ccx.workspace import undo_blocked_by
    assert undo_blocked_by(p, "none")[2]


def _relay(p, tmp_path):
    with mock.patch("ccx.relay_lock.paths", return_value=p):
        assert relay_lock.known_writers(tmp_path)["unreadable_records"] == MANY


def _backfill(p, tmp_path):
    with mock.patch.object(learn, "module", lambda *_: SimpleNamespace(
            _Lock=lambda _p: contextlib.nullcontext(), state_path=lambda: p.hub / "s", load_state=lambda: {},
            save_state=lambda st: None)):
        learn.backfill_kinds(p)


def _task_resume(p, tmp_path):
    task = SimpleNamespace(plan={"steps": [{"n": 1, "title": "t", "status": "todo"}]}, dir=tmp_path, save=lambda: None)
    with (mock.patch.object(delegation, "paths", return_value=p), mock.patch.dict(os.environ),
          mock.patch.object(learn, "module", return_value=SimpleNamespace(Task=lambda *_: task, render_brief=lambda t: "where it stood"))):
        assert delegation.cmd_task(SimpleNamespace(task_cmd="resume", task="x", cwd=str(tmp_path))) == 0


def _tokens(p, tmp_path):
    flow = tokenflow.Flow(p)
    for _ in range(20):                                         # the page asks again every few seconds
        flow.tokens(ledger.rows(p), period="all")


@pytest.mark.parametrize("look", [
    _undo, _relay, _backfill, _task_resume, _tokens, lambda p, _: ledger_repair.repair(p), lambda p, _: ways.track(p),
    lambda p, _: pipeline._undo_order(p, {"stages": [{"stage": "build", "run_id": f"r{n}"} for n in range(MANY)]})],
    ids=["undo", "relay", "backfill", "task-resume", "tokens", "repair", "ways", "pipeline"])
def test_many_locked_records_are_waited_for_once_not_each(tmp_path, look):
    p = Paths(tmp_path / "hub")
    for n in range(MANY):
        ledger.append(p, put_run(p.hub, f"r{n}", tmp_path, resume_chain=1))
        (p.runs / f"r{n}" / "undo.json").write_text('{"chain_from": "x"}', encoding="utf-8")
    with refused({record_of(p, f"r{n}") for n in range(MANY)}, FOREVER) as seen:
        look(p, tmp_path)
    assert 0 < seen.waited <= 3.1 + 2 * MANY * 0.05             # after the 3 seconds each look asks once more


def test_records_that_stay_locked_do_not_hide_one_that_is_being_replaced(tmp_path):
    p, patience = Paths(tmp_path / "hub"), ledger.Patience(0.1)
    stuck, live = write(p, "stuck", {"n": 1}), write(p, "live", {"n": 2})
    with refused(stuck, FOREVER):
        assert ledger.look_record(stuck, patience=patience) == (None, ledger.REFUSED) and patience.left == 0
    with refused(live, 1):
        assert ledger.look_record(live, patience=patience)[0]["n"] == 2


def test_repair_writes_nothing_while_a_run_of_the_session_is_locked(tmp_path):
    p = Paths(tmp_path / "hub")
    for n, total in enumerate((100, 250, 400), 1):
        rec = {"run_id": f"r{n}", "ts": n, "to": "codex", "attempts": [
            {"agent": "codex", "model": "gpt-6.1-sol", "session_id": "s", "seconds": 1, "ae_usd": 0.1,
             "usage": usage_dict(fresh=total)}]}
        write(p, f"r{n}", rec)
        ledger.append(p, rec)
    with p.ledger.open("a", encoding="utf-8") as f:
        f.write("null\n")
    files = [p.ledger, *(record_of(p, f"r{n}") for n in (1, 2, 3))]
    before = [f.read_bytes() for f in files]
    with refused(record_of(p, "r2"), FOREVER):
        assert ledger_repair.repair(p)["unreadable_runs"] == ["r2"]
        out = ledger_repair.repair(p, apply=True)
    assert out["applied"] is False and out["unreadable_runs"] == ["r2"] and "locked" in out["note"]
    assert out["unreadable_lines"] == 1
    assert [f.read_bytes() for f in files] == before
    out = ledger_repair.repair(p, apply=True)
    assert out["applied"] and "unreadable_runs" not in out
    assert json.loads(record_of(p, "r3").read_text(encoding="utf-8"))["attempts"][0]["usage"] == usage_dict(fresh=150)


def test_the_kind_backfill_is_not_marked_done_while_a_record_is_locked(tmp_path, capsys):
    p, saved = Paths(tmp_path / "hub"), []
    write(p, "r1", {"run_id": "r1", "learned": True, "route": {"b": 2, "kind": "code"},
                    "attempts": [{"agent": "codex", "model": "m", "effort": "low"}]})
    routing = SimpleNamespace(_Lock=lambda _p: contextlib.nullcontext(), state_path=lambda: p.hub / "s",
                              load_state=lambda: {"counts": {"codex:m:low": 1}}, save_state=saved.append)
    with mock.patch.object(learn, "module", lambda *_: routing):
        with refused(record_of(p, "r1"), FOREVER), mock.patch("ccx.commands.install.paths", return_value=p):
            assert cli.main(["doctor", "--backfill-kinds"]) == 0
        assert "r1" in capsys.readouterr().out and saved == []
        assert learn.backfill_kinds(p)["added"] == 1 and saved


def test_a_kind_backfill_that_is_done_says_so_whatever_record_is_locked(tmp_path):
    p = Paths(tmp_path / "hub")
    f = write(p, "r1", {"run_id": "r1"})
    routing = SimpleNamespace(_Lock=lambda _p: contextlib.nullcontext(), state_path=lambda: p.hub / "s",
                              load_state=lambda: {"kind_backfill": {"added": 5}}, save_state=None)
    with mock.patch.object(learn, "module", lambda *_: routing), refused(f, FOREVER) as seen:
        out = learn.backfill_kinds(p)
    assert out["already"] and out["added"] == 5 and "unreadable_runs" not in out and seen.opens == 0


@pytest.mark.parametrize("damaged", [None, b"{half", b"\xff\xfe{", b"[1]"], ids=["locked", "half", "not UTF-8", "a list"])
def test_task_resume_does_not_say_never_delegated_of_a_record_it_cannot_read(tmp_path, capsys, damaged):
    p = Paths(tmp_path / "hub")
    f = write(p, "r1", {"run_id": "r1", "task": "x", "step": 1, "session_id": "s", "to": "codex"})
    if damaged:
        f.write_bytes(damaged)
    with contextlib.nullcontext() if damaged else refused(f, FOREVER):
        _task_resume(p, tmp_path)
    out = json.loads(capsys.readouterr().out)
    assert out["delegated_before"] is None and out["unreadable_runs"] == ["r1"] and "not known" in out["why"]


# ---- the page ------------------------------------------------------------------------------------------------------
def test_the_page_reader_waits_a_moment_only_when_it_has_no_copy(tmp_path):
    p = Paths(tmp_path / "hub")
    f = write(p, "one", {"n": 1})
    rd = ui.Reader(p)
    with refused(f) as seen:
        assert rd.json_file(f)["n"] == 1 and seen.opens == 3
    write(p, "one", {"n": 22})
    with refused(f, FOREVER) as seen:
        assert rd.json_file(f)["n"] == 1 and seen.waited == 0          # the last good copy, at once
    assert rd.json_file(f)["n"] == 22


def test_the_run_list_reads_again_what_was_locked_once(tmp_path):
    p = Paths(tmp_path / "hub")
    put_run(p.hub, "one", tmp_path, state="running", result=None, ok=False)
    rd = ui.Reader(p)
    assert ui.runs_view(rd)["runs"][0]["running"]
    put_run(p.hub, "one", tmp_path)                                    # it ended, and nothing is written to it any more
    with refused(record_of(p, "one"), FOREVER):
        assert ui.runs_view(rd)["runs"][0]["running"]                  # what is known of it
    assert not ui.runs_view(rd)["runs"][0]["running"]


def test_what_waits_is_counted_again_when_a_record_was_locked_once(tmp_path):
    p = Paths(tmp_path / "hub")
    put_run(p.hub, "one", tmp_path, state="running", result=None, ok=False)
    rd = ui.Reader(p)
    assert not needsyou.waiting_runs(p, rd=rd)
    put_run(p.hub, "one", tmp_path, ok=False, result={"status": "blocked", "summary": "x"})
    with refused(record_of(p, "one"), FOREVER):
        needsyou.waiting_runs(p, rd=rd)
    assert list(needsyou.waiting_runs(p, rd=rd)) == ["one"]


def test_a_file_that_stays_locked_costs_the_page_one_short_wait_not_one_a_poll(tmp_path):
    p = Paths(tmp_path / "hub")
    f = write(p, "one", {})
    rd = ui.Reader(p)
    with refused(f, FOREVER) as seen:
        for _ in range(50):
            assert rd.json_file(f) is None
        assert 0 < seen.waited <= 0.5


def test_a_run_page_and_its_decision_card_do_not_say_there_is_no_such_run(tmp_path):
    p = Paths(tmp_path / "hub")
    put_run(p.hub, "one", tmp_path)
    with refused(record_of(p, "one")):
        assert ui.judge(p, "one")["run_id"] == "one"
    with refused(record_of(p, "one")):
        assert ui.full_run(ui.Reader(p), "one")["run_id"] == "one"
    record_of(p, "one").write_text("{", encoding="utf-8")
    for ask in (lambda: ui.judge(p, "one"), lambda: ui.full_run(ui.Reader(p), "one")):
        with pytest.raises(FileNotFoundError, match="the record of run one cannot be read"):
            ask()
        with closed_folder(p.runs / "one"), pytest.raises(FileNotFoundError, match="the record of run one cannot be read"):
            ask()
    with pytest.raises(FileNotFoundError, match="no ccx run 'gone'"):
        ui.judge(p, "gone")


def test_the_run_list_says_how_many_records_it_could_not_read(tmp_path):
    p = Paths(tmp_path / "hub")
    put_run(p.hub, "one", tmp_path)
    put_run(p.hub, "two", tmp_path)
    assert ui.runs_view(ui.Reader(p))["unreadable"] == 0
    record_of(p, "two").write_text("{", encoding="utf-8")
    out = ui.runs_view(ui.Reader(p))
    assert out["unreadable"] == 1 and [r["run_id"] for r in out["runs"]] == ["one"]
    assert "RUNLIST.unreadable" in (ui.STATIC / "app.js").read_text(encoding="utf-8")


def test_a_finished_command_with_an_unreadable_record_is_not_called_one_without_a_record(tmp_path):
    p = Paths(tmp_path / "hub")
    write(p, "one", {}).write_text("{", encoding="utf-8")
    f = p.state / "ui-actions" / "chat-x.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"state": "finished", "exit": 0, "run_id": "one"}), encoding="utf-8")
    out = ui.chat_result(ui.Reader(p), "x")
    assert "the record of run one cannot be read" in out["error"] and "without a run record" not in out["error"]
    assert out["href"] == "/runs/one"
    with closed(record_of(p, "one")):
        locked = ui.chat_result(ui.Reader(p), "x")
        assert "cannot be read" in locked["error"] and locked.get("retryable")
    write(p, "one", {"kind": "refused", "error": "already running"})
    recovered = ui.chat_result(ui.Reader(p), "x")
    assert recovered.get("delegated") is False and recovered["reason"] == "already running"
    assert not recovered.get("retryable") and not recovered.get("href")


@contextlib.contextmanager
def closed(f: Path):
    """`f` as it is in a run folder closed to this user, where `exists` says no since Python 3.14."""
    stat, exists = Path.stat, Path.exists

    def refuse(self, *a, **k):
        if self == f:
            raise PermissionError(13, "Permission denied", str(self))
        return stat(self, *a, **k)
    with mock.patch.object(Path, "stat", refuse), \
            mock.patch.object(Path, "exists", lambda self, *a, **k: self != f and exists(self, *a, **k)):
        yield


# ---- where tokens go -----------------------------------------------------------------------------------------------
def kids_of(p: Paths) -> dict:
    data = tokenflow.Flow(p).tokens(ledger.rows(p), period="all")
    return {r["run_id"]: r for t in data["tasks"] for r in t["runs"]}


@pytest.fixture
def two_runs(tmp_path):
    """b went on from a; its record holds the children's running totals, so b's own part is the growth: 100 of 1100."""
    p = Paths(tmp_path / "hub")
    for rid, total, more in (("a", 1000, {}), ("b", 1100, {"resumed_from": "a"})):
        ledger.append(p, put_run(p.hub, rid, tmp_path, task="t", **more,
                                 codex_children={"kid": {"input": total, "cached": 0, "output": 0}}))
    return p


@pytest.mark.parametrize("rid", ["a", "b"])
def test_child_tokens_are_read_after_the_moment(two_runs, rid):
    with refused(record_of(two_runs, rid)):
        runs = kids_of(two_runs)
    assert (runs["a"]["children_tokens"]["total"], runs["b"]["children_tokens"]["total"]) == (1000, 100)
    assert not runs["a"]["children_unknown"] and not runs["b"]["children_unknown"]


def test_child_tokens_that_cannot_be_read_are_unknown_not_a_wrong_number(two_runs):
    record_of(two_runs, "a").write_text("{", encoding="utf-8")
    runs = kids_of(two_runs)
    assert runs["a"]["children_unknown"] is True
    assert runs["b"]["children_unknown"] is True and runs["b"]["children_tokens"]["total"] == 0       # not 1100
    js = (ui.STATIC / "app.js").read_text(encoding="utf-8")
    assert "r.children_unknown" in js and 't("tok_kids_unknown")' in js


def test_child_tokens_of_a_run_in_a_closed_folder_are_unknown(two_runs):
    with closed(record_of(two_runs, "a")):
        assert kids_of(two_runs)["a"]["children_unknown"] is True


# ---- one reader: nothing slower, and nobody goes around it ---------------------------------------------------------
def test_a_readable_record_is_opened_once_and_never_waited_for(tmp_path):
    p = Paths(tmp_path / "hub")
    f = write(p, "one", {})
    with refused(f, 0) as seen, mock.patch.object(Path, "stat", side_effect=AssertionError("an extra stat")):
        assert ledger.look_record(f) == ({"run_id": "one"}, None)
    assert (seen.opens, seen.waited) == (1, 0)


@pytest.mark.parametrize("junk", ["", "{", "[1, 2]", "[" * 100000], ids=["empty", "cut", "list", "deep"])
def test_the_reader_tells_missing_from_damaged_from_refused(tmp_path, junk):
    p = Paths(tmp_path / "hub")
    assert ledger.look_record(record_of(p, "gone")) == (None, ledger.MISSING)
    f = write(p, "one", {})
    with refused(f, FOREVER):
        assert ledger.look_record(f) == (None, ledger.REFUSED)
    f.write_text(junk, encoding="utf-8")
    assert ledger.look_record(f) == (None, ledger.DAMAGED)


def test_the_one_time_backfill_leaves_no_run_out(env, monkeypatch):
    _, p = env
    f = write(p, "r1", {"route": {"b": 1.0}, "mode": "write", "learned": True, "attempts": [
        {"agent": "codex", "model": "m", "effort": "low"}]})
    state = {"counts": {"codex:m:low": 1}}
    monkeypatch.setattr(learn, "module", lambda *_: SimpleNamespace(
        _Lock=lambda _p: contextlib.nullcontext(), state_path=lambda: p.hub / "state.json",
        load_state=lambda: state, save_state=lambda st: None))
    with refused(f):
        assert learn.backfill_kinds(p)["runs"] == 1


def test_a_task_goes_on_from_its_last_run(env):
    _, p = env
    f = write(p, "r1", {"task": "t", "step": 1})
    with refused(f):
        assert [r["run_id"] for r in delegation._run_records(p, [])] == ["r1"]


# (module, function) that parses run.json, or a path it is given that may be one, and why that is all right
ALLOWED = {
    ("viewreader.py", "json_file"): "reads any JSON file; run.json is handed to ledger.look_record first (tested above)",
}
READERS = {"read_record", "look_record", "load_run"}
PARSERS = {"loads", "load", "loads_deep_safe", "loads_line"}      # json's two, and ccx's own around them


def _named(call: ast.Call) -> str:
    return getattr(call.func, "attr", getattr(call.func, "id", ""))


def _touches(node: ast.AST, names: set[str]) -> bool:
    """Does the expression hold a run.json path: the literal, or a name that holds one? Asking whether the file is
    there, or how old, gives no path."""
    if isinstance(node, ast.Call) and _named(node) in ("exists", "is_file", "stat"):
        return False
    return ((isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.split("/")[-1] == "run.json")
            or (isinstance(node, ast.Name) and node.id in names)
            or any(_touches(n, names) for n in ast.iter_child_nodes(node)))


def _holders(fn: ast.AST, names: set[str]) -> set[str]:
    """The names in `fn` that a run.json path, or its text, is given to (a record from ledger's readers is neither)."""
    names = set(names)
    while True:
        more = set()
        for n in ast.walk(fn):
            pairs = ([(t, n.value) for t in n.targets] if isinstance(n, ast.Assign)
                     else [(n.target, n.value)] if isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value
                     else [(n.target, n.iter)] if isinstance(n, (ast.For, ast.comprehension))
                     else [(n.optional_vars, n.context_expr)] if isinstance(n, ast.withitem) and n.optional_vars else [])
            for target, value in pairs:
                calls = {_named(c) for c in ast.walk(value) if isinstance(c, ast.Call)}
                if not calls & (READERS | PARSERS | {"json_file"}) and _touches(value, names):
                    more |= {t.id for t in ast.walk(target) if isinstance(t, ast.Name)}
        if more <= names:
            return names
        names |= more


def _parses(fn: ast.AST, names: set[str], parsers: set[str]) -> bool:
    names = _holders(fn, names)
    return any(isinstance(c, ast.Call) and _named(c) in parsers and any(_touches(a, names) for a in c.args)
               for c in ast.walk(fn))


def _functions(tree: ast.AST) -> list:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _parsers_in(tree: ast.AST) -> set[str]:
    """PARSERS, with the names a module gives them (`from json import loads as x`)."""
    return PARSERS | {a.asname for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                      for a in n.names if a.name in PARSERS and a.asname}


def file_parsers(source: str) -> set[str]:
    """The functions of a module that parse the file they are given: whoever hands them a run.json parses it."""
    tree = ast.parse(source)
    parsers = _parsers_in(tree)                                 # once: it reads the whole module
    return {f.name for f in _functions(tree) if _parses(f, {a.arg for a in f.args.args} - {"self"}, parsers)
            and any(isinstance(n, ast.Attribute) and n.attr in ("read_text", "read_bytes", "open") for n in ast.walk(f))}


def direct_parsers(source: str, elsewhere: set[str] = frozenset()) -> list[str]:
    """The functions of a module that parse a run.json themselves, also through a function that parses the file it is
    given: one of the same module, or one of another (`elsewhere`, by name only)."""
    tree, own = ast.parse(source), file_parsers(source)
    # json_file reads any file, so its callers are not at fault: it is reported itself, and must be in ALLOWED
    here = {f.name for f in _functions(tree)}                   # a function of its own by that name is the one it calls
    parsers = (_parsers_in(tree) | own | elsewhere - here) - {"json_file"}
    return sorted({f.name for f in _functions(tree) if _parses(f, set(), parsers)} | own & {"json_file"})


def test_nobody_parses_a_run_record_without_the_reader_in_ledger():
    sources = {f.relative_to(CCX).as_posix(): f.read_text(encoding="utf-8") for f in CCX.rglob("*.py")
               if f.name != "ledger.py"}
    elsewhere = set().union(*map(file_parsers, sources.values()))
    found = {(name, fn) for name, src in sources.items() for fn in direct_parsers(src, elsewhere)}
    assert found - set(ALLOWED) == set(), "read run.json with ledger.look_record / read_record / load_run"
    assert set(ALLOWED) - found == set(), "no longer needed in ALLOWED: take it out"


@pytest.mark.parametrize("body,caught", [
    ('return json.loads((p.runs / r / "run.json").read_text(encoding="utf-8"))', True),
    ('f = d / "run.json"\n    with open(f) as fh:\n        return json.load(fh)', True),
    ('for f in p.runs.glob("*/run.json"):\n        raw = f.read_text()\n        x = json.loads(raw)', True),
    ('return helper(d / "run.json")', True),
    ('return [helper(f) for f in p.runs.glob("*/run.json")]', True),
    ('return loads_deep_safe((d / "run.json").read_text())', True),
    ('return config.loads_deep_safe((d / "run.json").read_text())', True),
    ('return loads((d / "run.json").read_text())', True),
    ('return parse((d / "run.json").read_text())', True),
    ('return ui._read_json(d / "run.json")', True),
    ('return _read_json(d / "run.json")', True),
    ('return ui._read_json(d / "undo.json")', False),
    ('return helper(d / "undo.json")', False),
    ('rec, why = ledger.look_record(d / "run.json")\n    return json.loads(rec["text"])', False),
])
def test_the_guard_sees_the_usual_ways_around(body, caught):
    source = ("from json import loads, loads as parse\n\n\ndef helper(f):\n    return json.loads(f.read_text())\n\n\n"
              f"def reader(p, d, r):\n    {body}\n")
    assert ("reader" in direct_parsers(source, {"_read_json"})) is caught


def test_what_another_thread_waits_is_not_counted(tmp_path):
    """#1943: a thread of another test that is still there waits all the time."""
    f, done, naps = tmp_path / "run.json", threading.Event(), []

    def other():
        while not done.is_set():
            time.sleep(0.001)
            naps.append(1)
    t = threading.Thread(target=other, daemon=True)
    t.start()
    try:
        with refused(f) as seen:
            before, until = len(naps), time.monotonic() + 30
            while len(naps) < before + 20 and time.monotonic() < until:
                pass
            time.sleep(5)
        assert seen.waited == 5 and len(naps) >= before + 20
    finally:
        done.set()
        t.join(30)


def test_what_subprocess_waits_for_a_program_is_not_counted(tmp_path):
    """One that has said all it has to say, and ends a moment later."""
    with refused(tmp_path / "run.json") as seen:
        r = subprocess.run([sys.executable, "-c", "import os, time; os.close(1); os.close(2); time.sleep(0.5)"], capture_output=True, timeout=60)
    assert r.returncode == 0 and seen.waited == 0
