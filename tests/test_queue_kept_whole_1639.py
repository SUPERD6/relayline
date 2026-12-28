"""#1639, #1632, #1633: a queue file or a lock that another program holds for a moment (Windows) must not leave half a
plan behind, turn finished work into a failure, or cost a live `ccx q run` its lock. The refusals are played by the
file calls raising PermissionError; made-up tasks and runs only, no agent CLI."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from _own_sleep import own_sleep

from ccx import holds, queue as wq
from ccx.commands import workqueue
from ccx.config import paths
from ccx.fixrounds import FIX_ROUND_STEP

DENIED = PermissionError(13, "in use")
PLAN = {"tasks": [{"id": "a", "brief": "x"}, {"id": "b", "brief": "y", "deps": ["a"]}, {"id": "c", "brief": "z"}]}
SPLIT = [{"title": "P1", "brief": "one", "deps": []}, {"title": "P2", "brief": "two", "deps": [0]}]


class Clock:
    """Waiting takes no time here, but the clock moves on by what was waited."""
    real, ahead = staticmethod(time.monotonic), 0.0

    def sleep(self, s):
        self.ahead += s

    def now(self):
        return self.real() + self.ahead


CLOCK = Clock()


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "monotonic", CLOCK.now)
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    work = tmp_path / "work"
    work.mkdir()
    wq.add(work, "One", "Keep me", minutes=5)
    return work


@contextmanager
def refused(name, read=True, write=True, after=0, times=10 ** 9):
    """`times` tries to open the file `name` that way are refused, once `after` of them went through. The queue file is
    two: the one in the project and ccx's own copy of it."""
    n, opened, text, raw = SimpleNamespace(left=after, no=times), open, Path.read_text, Path.read_bytes

    def deny(f):
        f = Path(str(f))
        if f.name != name and not (name == "queue.jsonl" and f.parent.name == "queues" and f.suffix == ".jsonl"):
            return
        if n.left > 0:
            n.left -= 1
        elif n.no > 0:
            n.no -= 1
            raise DENIED

    def open_(f, mode="r", *a, **kw):
        if (read and "r" in mode) or (write and any(m in mode for m in "aw+")):
            deny(f)
        return opened(f, mode, *a, **kw)

    def read_text(self, *a, **kw):
        if read:
            deny(self)
        return text(self, *a, **kw)

    def read_bytes(self):
        if read:
            deny(self)
        return raw(self)
    with mock.patch("builtins.open", open_), mock.patch.object(Path, "read_text", read_text), \
            mock.patch.object(Path, "read_bytes", read_bytes), mock.patch("time.sleep", own_sleep(CLOCK.sleep)):
        yield


def items(root):
    return wq.load(root)["items"]


# ---- #1639: a plan or a split is in as a whole or not at all

@pytest.mark.parametrize("after", [0, 1, 2])
def test_a_plan_whose_write_is_refused_leaves_nothing_behind(root, after):
    with refused("queue.jsonl", read=False, after=after):
        try:
            wq.add_plan(root, PLAN)
        except PermissionError:
            assert list(items(root)) == ["q1"]
    if len(items(root)) == 1:
        wq.add_plan(root, PLAN)                         # the second try after an error adds it once
    assert [it["title"] for it in items(root).values()] == ["One", "x", "y", "z"]


def test_a_named_plan_whose_write_is_refused_is_added_whole_the_next_time(root):
    with refused("queue.jsonl", read=False), pytest.raises(PermissionError):
        wq.add_plan(root, PLAN, request_id="plan-1")
    assert list(items(root)) == ["q1"]
    first = wq.add_plan(root, PLAN, request_id="plan-1")
    assert first["added"] == ["q2", "q3", "q4"] and "already_queued" not in first
    with mock.patch.object(wq, "_append_many") as write:
        assert wq.add_plan(root, PLAN, request_id="plan-1")["already_queued"] == first["added"]
    assert not write.called and list(items(root)) == ["q1", *first["added"]]


def test_a_plan_is_one_write_and_keeps_its_ids_and_dependencies(root):
    with mock.patch.object(wq, "_append_many", wraps=wq._append_many) as write:
        out = wq.add_plan(root, {"tasks": [{"id": "b", "brief": "y", "deps": ["a", "q1"]}, {"id": "a", "brief": "x"}]})
    assert write.call_count == 1
    assert out == {"added": ["q3", "q2"], "ids": {"b": "q3", "a": "q2"}}
    assert items(root)["q3"]["deps"] == ["q2", "q1"]


@pytest.mark.parametrize("after", [0, 1, 2])
def test_a_split_whose_write_is_refused_leaves_nothing_behind(root, after):
    parent = items(root)["q1"]
    with refused("queue.jsonl", read=False, after=after):
        try:
            wq.add_split(root, parent, SPLIT)
        except PermissionError:
            assert list(items(root)) == ["q1"] and items(root)["q1"]["status"] == "todo"
    if len(items(root)) == 1:
        wq.add_split(root, parent, SPLIT)
    got = items(root)
    assert list(got) == ["q1", "q2", "q3"] and got["q1"]["status"] == "split" and got["q3"]["deps"] == ["q2"]
    assert [got[i]["depth"] for i in ("q2", "q3")] == [1, 1] and got["q2"]["parent"] == "q1"


# ---- #1632: the queue is out of reach after the run ended

def _run_of(root, p, answer, ok=True, attempts=()):
    """A stand-in for delegate.run: writes the finished record as the real one does, then returns it."""
    def run(req, _p):
        rec = {"run_id": req.run_id, "label": req.label, "cwd": str(root), "to": "codex", "agent": "codex", "tier": None, "ok": ok,
               "kind": "ok" if ok else "error", "state": "finished", "ts": time.time(), "attempts": list(attempts), "mode": "read",
               "result": answer, "session_id": "s-1"}
        d = p.runs / req.run_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return rec
    return run


def _one(root, monkeypatch, answer, deny, got=None, attempts=()):
    p, inside = paths(), []
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))
    real = _run_of(root, p, answer, attempts=attempts)

    def run(req, q):
        rec = real(req, q)
        block = deny()
        block.__enter__()                               # from the moment the run has ended
        inside.append(block)
        return rec
    monkeypatch.setattr(workqueue, "run", run)
    try:
        return workqueue._one(items(root)["q1"], root, "claude", p, {}, got=got)
    finally:
        for block in inside:
            block.__exit__(None, None, None)


@contextmanager
def _busy_lock(times=10 ** 9):
    real, left = wq._lock, [times]

    @contextmanager
    def lock(*a, **kw):
        if left[0] > 0:
            left[0] -= 1
            raise wq.LockBusy("queue lock still busy")
        with real(*a, **kw) as held:
            yield held
    with mock.patch.object(wq, "_lock", lock), mock.patch("time.sleep", own_sleep(CLOCK.sleep)):
        yield


# out of reach from then on, or for a few tries of the queue code (one read asks 61 times) and free again after that
FOR_GOOD = {"read": lambda: refused("queue.jsonl"), "write": lambda: refused("queue.jsonl", read=False),
            "lock": _busy_lock}
FOR_A_WHILE = {"read": lambda: refused("queue.jsonl", times=200), "lock": lambda: _busy_lock(3),
               "write": lambda: refused("queue.jsonl", read=False, times=25)}       # 2 s apart: 50 s
for_good = pytest.mark.parametrize("deny", FOR_GOOD.values(), ids=FOR_GOOD)
for_a_while = pytest.mark.parametrize("deny", FOR_A_WHILE.values(), ids=FOR_A_WHILE)
answers = pytest.mark.parametrize("answer", [
    {"status": "done", "summary": "all of it"},
    {"status": "blocked", "summary": "SPLIT: two parts", "next_step": json.dumps(SPLIT)}], ids=["done", "split"])


@for_a_while
@answers
def test_a_finished_run_is_written_down_once_the_queue_is_free_again(root, monkeypatch, answer, deny):
    row = _one(root, monkeypatch, answer, deny)
    got = items(root)
    assert "not_recorded" not in row and got["q1"]["live"] is None and not got["q1"].get("failures")
    if answer["status"] == "done":
        assert (got["q1"]["status"], got["q1"]["run"]) == ("done", row["run"])
    else:
        assert got["q1"]["status"] == "split" and row["split_into"] == ["q2", "q3"] == list(got)[1:]


@for_good
@answers
def test_a_finished_run_is_not_a_failure_when_the_queue_is_out_of_reach(root, monkeypatch, answer, deny):
    got = {}
    row = _one(root, monkeypatch, answer, deny, got)
    it = items(root)["q1"]
    assert not it.get("failures") and it["status"] == "doing" and it["live"] == row["run"]
    assert list(items(root)) == ["q1"]
    assert row["status"] == "doing" and row["not_recorded"] and "ccx q resume" in row["next"]
    assert got["stop"]["stopped"] == "queue out of reach" and got["rec"]["run_id"] == row["run"]
    assert [r["run_id"] for r in workqueue.item_runs(paths(), root, it)] == [row["run"]]


def test_a_limit_the_run_hit_is_named_too(root, monkeypatch):
    got = {}
    _one(root, monkeypatch, {"status": "done", "summary": "ok"}, FOR_GOOD["write"], got, [{"kind": "quota"}])
    assert "ccx q resume" in got["stop"]["ask"] and "a run hit a quota/auth limit" in got["stop"]["ask"]


def test_a_result_for_another_task_keeps_its_run_and_cost_through_a_refusal(root, monkeypatch):
    p, blocks = paths(), []
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))
    real = _run_of(root, p, None)

    def run(req, q):
        rec = {**real(req, q), "kind": "stale_receipt", "attempts": [{"agent": "codex", "ae_usd": 0.5}]}
        blocks.append(refused("queue.jsonl", read=False, times=3))
        blocks[0].__enter__()
        return rec
    monkeypatch.setattr(workqueue, "run", run)
    try:
        workqueue._one(items(root)["q1"], root, "claude", p, {})
    finally:
        blocks[0].__exit__(None, None, None)
    it = items(root)["q1"]
    assert it["status"] == "todo" and it["run"] and it["cost_usd"] == 0.5


@pytest.mark.parametrize("stop", [workqueue.DispatchStopped, holds.Held])            # held: #1656
def test_a_stopped_piece_that_cannot_be_put_back_says_so(root, monkeypatch, stop):
    block = refused("queue.jsonl")
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))

    def run(req, q):
        block.__enter__()
        raise stop("stopped by ccx stop")
    monkeypatch.setattr(workqueue, "run", run)
    try:
        row = workqueue._one(items(root)["q1"], root, "claude", paths(), {})
    finally:
        block.__exit__(None, None, None)
    assert row["skipped"] == "stopped by ccx stop" and row["not_recorded"] and "ccx q resume" in row["next"]


def test_resume_takes_the_finished_run_and_runs_nothing_again(root, monkeypatch, capsys):
    row = _one(root, monkeypatch, {"status": "done", "summary": "all of it"}, FOR_GOOD["read"])
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("the finished work was started again"))
    from ccx import cli
    monkeypatch.chdir(root)
    assert cli.main(["q", "resume"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [(r["run"], r["restored"]) for r in out["results"]] == [(row["run"], "finished")]
    it = items(root)["q1"]
    assert it["status"] == "done" and it["run"] == row["run"] and not it.get("failures")


def test_resume_leaves_a_piece_whose_run_it_cannot_read(root, monkeypatch, capsys):
    row = _one(root, monkeypatch, {"status": "done", "summary": "all of it"}, FOR_GOOD["read"])
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("the finished work was started again"))
    from ccx import cli
    monkeypatch.chdir(root)
    with refused("run.json"):
        assert cli.main(["q", "resume"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["results"][0]["id"] == "q1" and row["run"] in out["results"][0]["skipped"]
    assert "only once you see this piece's work in the project folder itself" in out["results"][0]["skipped"]
    assert items(root)["q1"]["status"] == "doing" and items(root)["q1"]["live"] == row["run"]
    with refused("run.json"):
        assert cli.main(["q", "done", "q1", "--ok", "0"]) == 0          # the way out it names works
    assert items(root)["q1"]["status"] == "failed"


@for_good
def test_a_piece_that_could_not_be_started_has_not_failed(root, monkeypatch, deny):
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("started without its row in the queue"))
    it = items(root)["q1"]
    with deny():
        row = workqueue._one(it, root, "claude", paths(), {})
    assert row["skipped"] and "status" not in row
    assert items(root)["q1"]["status"] == "todo" and not items(root)["q1"].get("failures")


def test_resume_finds_a_run_named_long_before_its_row_was_written(root, monkeypatch):
    """The run's folder is named first; the row waits for the lock and takes its time from then."""
    p, started = paths(), time.time()
    rid = time.strftime("%Y%m%d-%H%M%S", time.localtime(started - 60)) + "-0001"
    wq.update(root, "q1", status="doing", live=rid)
    _run_of(root, p, {"status": "done", "summary": "ok"})(SimpleNamespace(run_id=rid, label="q:q1"), p)
    assert [r["run_id"] for r in workqueue.item_runs(p, root, items(root)["q1"])] == [rid]


def test_resume_leaves_to_a_person_what_no_other_try_can_settle(root, monkeypatch, capsys):
    p, rid = paths(), time.strftime("%Y%m%d-%H%M%S") + "-0001"
    wq.update(root, "q1", status="doing", live=rid)
    rec = _run_of(root, p, {"status": "done", "summary": "ok"}, ok=False)(SimpleNamespace(run_id=rid, label="q:q1"), p)
    (p.runs / rid / "run.json").write_text(json.dumps({**rec, "kind": "check_baseline_failed"}), encoding="utf-8")
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("the finished work was started again"))
    from ccx import cli
    monkeypatch.chdir(root)
    assert cli.main(["q", "resume"]) == 0
    row = json.loads(capsys.readouterr().out)["results"][0]
    assert (row["status"], row["run"], row["restored"]) == ("blocked", rid, "decide")
    assert items(root)["q1"]["status"] == "blocked" and not items(root)["q1"].get("failures")


def test_resume_leaves_a_piece_whose_fix_round_it_cannot_read(root, monkeypatch, capsys):
    p = paths()
    now = time.strftime("%Y%m%d-%H%M%S")
    first, fix = f"{now}-0001", f"{now}-0002"
    wq.update(root, "q1", status="doing", live=first)
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])
    rec = run(SimpleNamespace(run_id=first, label="q:q1"), p)
    (p.runs / first / "run.json").write_text(json.dumps({**rec, "ok": False, "kind": "review_issues"}), encoding="utf-8")
    run(SimpleNamespace(run_id=fix, label="q:q1"), p)
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("the finished work was started again"))
    from ccx import cli
    monkeypatch.chdir(root)
    real = Path.read_text

    def read_text(self, *a, **kw):
        if self.parent.name == fix:
            raise DENIED
        return real(self, *a, **kw)
    with mock.patch.object(Path, "read_text", read_text), mock.patch("time.sleep", own_sleep(CLOCK.sleep)):
        assert cli.main(["q", "resume"]) == 0
    assert fix in json.loads(capsys.readouterr().out)["results"][0]["skipped"]
    assert items(root)["q1"]["status"] == "doing"
    record = p.runs / fix / "run.json"
    saved = record.rename(record.with_suffix(".saved"))
    assert cli.main(["q", "resume"]) == 0
    assert items(root)["q1"]["live"] == first and items(root)["q1"]["cost_unknown"]
    saved.rename(record)
    for _ in range(2):
        assert cli.main(["q", "resume"]) == 0
        it = items(root)["q1"]
        assert it["status"] == "done" and it["run"] == fix
        assert it["cost_usd"] == 0.22 and not it.get("cost_unknown")


@pytest.mark.parametrize("scenario", ["ordinary", "recovery", "moved"])
def test_a_model_refusal_to_fix_needs_a_named_retry(root, monkeypatch, scenario):
    """The review ended. A missing queue write must not restart the job."""
    from ccx import cli, ledger
    monkeypatch.chdir(root)
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))
    p, sent = paths(), []
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])

    def reviewed(req, hub):
        sent.append(req.run_id)
        rec = run(req, hub)
        if len(sent) == 1:
            rec.update(ok=False, kind="review_issues", model_allowlist={"step": FIX_ROUND_STEP, "action": "stop"})
            ledger.write_record(p.runs / req.run_id, rec)
        return rec

    monkeypatch.setattr(workqueue, "run", reviewed)
    if scenario == "ordinary":
        cli.main(["q", "run"])
    else:
        first = ledger.new_run_id(p)
        wq.update(root, "q1", status="doing", live=first)
        reviewed(SimpleNamespace(run_id=first, label="q:q1"), p)
        if scenario == "moved":
            wq.update(root, "q1", pending_cost=first, pending_fixes=[ledger.new_run_id(p)],
                      cost_unknown=True, prior_cost_unknown=False)
    first, = sent
    for _ in range(2):
        cli.main(["q", "resume"])
        it = items(root)["q1"]
        assert sent == [first]
        assert it["status"] == "failed" and it["run"] == first and not it.get("live")
        assert it["failures"] == 1 and len(it["tries"]) == 1
        assert it["cost_usd"] == 0.11 and not it.get("cost_unknown") and not it.get("pending_fixes")
    assert cli.main(["q", "run", "--retry", "q1", "--force", "--reason", "model available"]) == 0
    it = items(root)["q1"]
    assert len(sent) == 2 and sent[-1] != first and it["run"] == sent[-1]
    assert it["status"] == "done" and it["cost_usd"] == 0.22


@pytest.mark.parametrize("gate", [
    {"model_allowlist": {"step": "attempt 1", "action": "stop"}},
    {"model_allowlist": {"step": FIX_ROUND_STEP, "action": "change"}},
    {"model_allowlist_earlier": [{"step": FIX_ROUND_STEP, "action": "stop"}]},
])
def test_other_model_decisions_keep_the_ordinary_review_retry(root, gate):
    from ccx import nod
    rec = {"state": "finished", "kind": "review_issues", "ok": False, "run_id": "one", **gate}
    fields = nod.after(None, items(root)["q1"], rec, "failed", None, {})
    assert fields["status"] == "todo" and fields["failures"] == 1


@pytest.mark.parametrize("already_waiting", [False, True])
@pytest.mark.parametrize("refusal", [
    {"worktree_changed": True, "fix_round_not_started": "branch switched"},
    {"max_usd": {"stopped_before": "fix round", "cap": 0.10, "spent": 0.11}},
    {"model_allowlist": {"step": FIX_ROUND_STEP, "action": "stop"}, "stop_requested": True},
], ids=["branch", "cap", "allowlist"])
def test_refused_fix_does_not_wait_for_unrelated_receipts(root, monkeypatch, already_waiting, refusal):
    from ccx import cli, ledger
    monkeypatch.chdir(root)
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("started a second worker"))
    p = paths()
    first, other = ledger.new_run_id(p), ledger.new_run_id(p)
    wq.update(root, "q1", status="doing", live=first, cost_usd=0.04)
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])
    rec = run(SimpleNamespace(run_id=first, label="q:q1"), p)
    ledger.write_record(p.runs / first, {**rec, "ok": False, "kind": "review_issues", **refusal})
    run(SimpleNamespace(run_id=other, label="q:q2"), p)
    unrelated = p.runs / other / "run.json"
    read = ledger.read_record

    def read_record(path, *args, **kw):
        if path == unrelated:
            raise DENIED
        return read(path, *args, **kw)

    monkeypatch.setattr(ledger, "read_record", read_record)
    if already_waiting:  # a previous resume saw the refused file, which has since moved away
        wq.update(root, "q1", pending_cost=first, pending_fixes=[other], cost_unknown=True, prior_cost_unknown=False)
        unrelated.rename(unrelated.with_suffix(".saved"))
    for _ in range(2):
        assert cli.main(["q", "resume"]) == 0
        it = items(root)["q1"]
        assert it["status"] == "blocked" and it["run"] == first
        assert it["cost_usd"] == 0.15 and not it.get("cost_unknown")
        assert not it.get("live") and not it.get("pending_fixes")
        if "max_usd" in refusal:
            assert it["why"] == wq.STOPPED and it["cap_hit"]["usd"] > 0


@pytest.mark.parametrize("refusal", [
    {"model_allowlist_earlier": [{"step": FIX_ROUND_STEP}]},
    {"repo_settings_not_compared": "read failed"},
    {"session_id": None},
])
def test_a_fix_refusal_drops_only_guesses_about_other_records(root, refusal):
    from ccx import ledger
    p = paths()
    first, fix, missing = (ledger.new_run_id(p) for _ in range(3))
    parent = {"run_id": first, "label": "q:q1", "cwd": str(root), "state": "finished",
              "kind": "review_issues", "session_id": "s", **refusal}
    ledger.write_record(p.runs / first, parent)
    # Unlike the missing file, this receipt identifies its owner even with the checkout redirected.
    ledger.write_record(p.runs / fix, {"run_id": fix, "label": "q:q1", "queue_dispatch_id": first, "cwd": str(root.parent)})
    it = {**items(root)["q1"], "live": first, "pending_cost": first, "pending_fixes": [fix, missing]}
    unread = []
    workqueue.item_runs(p, root, it, unread)
    assert unread == [fix]


@pytest.mark.parametrize("bad", [7, [], ["missing"], "../missing"])
@pytest.mark.parametrize("finish", ["owned", "elsewhere", "another-link"])
@pytest.mark.parametrize("round_field", [True, False])
def test_recovery_waits_for_the_owner_of_a_damaged_legacy_fix(root, monkeypatch, bad, finish, round_field):
    from ccx import cli, ledger
    monkeypatch.chdir(root)
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("started a second worker"))
    p = paths()
    first, fix = ledger.new_run_id(p), ledger.new_run_id(p)
    wq.update(root, "q1", status="doing", live=first)
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])
    parent = run(SimpleNamespace(run_id=first, label="q:q1"), p)
    ledger.write_record(p.runs / first, {**parent, "ok": False, "kind": "review_issues", "ts": 1})
    child = {**parent, "run_id": fix, "review_round": 1, "resumed_from": bad, "ts": 2,
             "attempts": [{"ae_usd": 0.23}]}
    if not round_field:
        child.pop("review_round")
    ledger.write_record(p.runs / fix, child)
    # Neither a later lead resume nor an unrelated standalone success fixes this review.
    for link in ({}, {"resumed_from": first}):
        other = ledger.new_run_id(p)
        ledger.write_record(p.runs / other, {**parent, "run_id": other, "review_round": 0, "ts": 3, **link})
    for _ in range(2):
        assert cli.main(["q", "resume"]) == 0
        it = items(root)["q1"]
        assert it.get("live") == first and it["pending_fixes"] == [fix] and it["cost_unknown"]
        assert not it.get("cost_usd") and not it.get("failures")
    if finish == "another-link":
        child["resumed_from"] = "another"
    else:
        child["queue_dispatch_id"] = first if finish == "owned" else "another"
    ledger.write_record(p.runs / fix, child)
    unread = []
    runs = workqueue.item_runs(p, root, items(root)["q1"], unread)
    assert not unread and [r["run_id"] for r in runs] == ([first, fix] if finish == "owned" else [first])
    if finish == "owned":
        for _ in range(2):
            assert cli.main(["q", "resume"]) == 0
            it = items(root)["q1"]
            assert not it.get("pending_cost") and it["cost_usd"] == 0.34 and it["run"] == fix


def test_recovery_does_not_settle_an_unowned_fix_by_position(root):
    from ccx import ledger
    p = paths()
    first, fix, other = (ledger.new_run_id(p) for _ in range(3))
    wq.update(root, "q1", status="doing", live=first)
    common = {"label": "q:q1", "cwd": str(root), "state": "finished", "mode": "read", "kind": "ok"}
    ledger.write_record(p.runs / first, {**common, "ts": 1, "run_id": first, "kind": "review_issues"})
    ledger.write_record(p.runs / fix, {**common, "ts": 2, "run_id": fix, "resumed_from": []})
    ledger.write_record(p.runs / other, {**common, "ts": 3, "run_id": other})
    unread = []
    current = workqueue.item_runs(p, root, items(root)["q1"], unread)
    assert unread == [fix] and [row["run_id"] for row in current] == [first]
    # Now the only candidate we waited for proves to be another dispatch's.
    # The unattached success was never a candidate and cannot take its place.
    wq.update(root, "q1", pending_cost=first, pending_fixes=unread, cost_unknown=True)
    ledger.write_record(p.runs / fix, {**common, "ts": 2, "run_id": fix, "queue_dispatch_id": "elsewhere"})
    unread = []
    current = workqueue.item_runs(p, root, items(root)["q1"], unread)
    assert not unread and [row["run_id"] for row in current] == [first]


@pytest.mark.parametrize("other_gone", [False, True])
@pytest.mark.parametrize("route, linked", [
    ("ordinary", True), ("legacy", True), ("stopped", False), ("late", True), ("late", False)])
def test_a_confirmed_fix_no_longer_waits_for_an_unrelated_refused_file(root, monkeypatch, other_gone, route, linked):
    from ccx import cli, ledger
    monkeypatch.chdir(root)
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("started a second worker"))
    p = paths()
    first, fix, other = (ledger.new_run_id(p) for _ in range(3))
    wq.update(root, "q1", status="doing", live=first)
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])
    rec = run(SimpleNamespace(run_id=first, label="q:q1"), p)
    if route == "late":
        # latereview._fix can fail to attach the result after the worker ran.
        rec.update(review={"late": True, "verdict": "issues"}, fix_round_not_started="link write failed")
    elif route == "stopped":
        # A stop or a person's verdict can follow a paid fix. The list had only ruled out another step.
        rec.update(stop_requested=True, verdict={"ok": False}, model_allowlist={"step": "attempt 1"})
    elif route == "legacy":
        rec.pop("session_id")  # an absent field is not an explicit null
    ledger.write_record(p.runs / first, {**rec, "ok": False, "kind": "review_issues"})
    rec = run(SimpleNamespace(run_id=fix, label="q:q1"), p)
    if linked:  # before link_fix succeeds the raw receipt has only the dispatch id and its own spend
        rec.update(review_of=first, cost_chain={"runs": [first, fix], "ae_usd": 0.22})
    ledger.write_record(p.runs / fix, {**rec, "queue_dispatch_id": first})
    run(SimpleNamespace(run_id=other, label="q:q2"), p)
    denied, read = {fix, other}, ledger.read_record

    def read_record(path, *args, **kw):
        if path.parent.name in denied and path.name == "run.json":
            raise DENIED
        return read(path, *args, **kw)

    monkeypatch.setattr(ledger, "read_record", read_record)
    assert cli.main(["q", "resume"]) == 0
    assert items(root)["q1"]["live"] == first and items(root)["q1"]["cost_unknown"]
    denied.remove(fix)
    if other_gone:
        (p.runs / other / "run.json").rename(p.runs / other / "run.saved")
    for _ in range(2):
        assert cli.main(["q", "resume"]) == 0
        it = items(root)["q1"]
        assert it["status"] == "done" and it["run"] == fix
        assert it["cost_usd"] == 0.22 and not it.get("cost_unknown")


@pytest.mark.parametrize("link", ["review_of", "resumed_from", "queue_dispatch_id"])
def test_a_fix_waits_for_its_dispatch_without_delaying_other_pieces(root, monkeypatch, link):
    from ccx import cli
    monkeypatch.chdir(root)
    monkeypatch.setattr(workqueue, "run", lambda *a: pytest.fail("started a second worker"))
    p = paths()
    now = time.strftime("%Y%m%d-%H%M%S")
    first, fix, other = f"{now}-ffff", f"{now}-0001", f"{now}-0002"
    wq.add(root, "Two", "Independent", minutes=5)
    wq.update(root, "q1", status="doing", live=first)
    wq.update(root, "q2", status="doing", live=other)
    run = _run_of(root, p, {"status": "done", "summary": "ok"}, attempts=[{"ae_usd": 0.11}])
    rec = run(SimpleNamespace(run_id=fix, label="q:q1"), p)
    record = p.runs / fix / "run.json"
    record.write_text(json.dumps({**rec, link: first}), encoding="utf-8")
    run(SimpleNamespace(run_id=other, label="q:q2"), p)
    assert cli.main(["q", "resume"]) == 0
    assert items(root)["q1"]["cost_unknown"] and items(root)["q1"]["live"] == first
    assert items(root)["q2"]["status"] == "done" and not items(root)["q2"].get("cost_unknown")
    saved = record.rename(record.with_suffix(".saved"))
    rec = run(SimpleNamespace(run_id=first, label="q:q1"), p)
    (p.runs / first / "run.json").write_text(json.dumps({**rec, "ok": False, "kind": "review_issues"}), encoding="utf-8")
    assert cli.main(["q", "resume"]) == 0
    assert items(root)["q1"]["cost_unknown"] and items(root)["q1"]["live"] == first
    saved.rename(record)
    for _ in range(2):
        assert cli.main(["q", "resume"]) == 0
        it = items(root)["q1"]
        assert it["status"] == "done" and it["run"] == fix and it["cost_usd"] == 0.22
        assert bool(it.get("cost_unknown")) == (link == "review_of")  # no chain total on that old review


@pytest.mark.parametrize("args", [[], ["--lanes", "1"]], ids=["refill", "lanes"])
def test_a_whole_q_run_says_how_its_piece_goes_on(root, monkeypatch, capsys, args):
    """The queue stays out of reach until the command ends: its rows are lost, the way on is not."""
    p, block = paths(), refused("queue.jsonl")
    monkeypatch.setattr(workqueue, "resolve", lambda *a: ({"to": "codex"}, {}))
    real = _run_of(root, p, {"status": "done", "summary": "ok"})

    def run(req, q):
        rec = real(req, q)
        block.__enter__()
        return rec
    monkeypatch.setattr(workqueue, "run", run)
    from ccx import cli
    monkeypatch.chdir(root)
    try:
        assert cli.main(["q", "run", *args]) == 3
    finally:
        block.__exit__(None, None, None)
    assert "ccx q resume" in json.loads(capsys.readouterr().out)["error"]
    assert items(root)["q1"]["status"] == "doing" and workqueue.runner(root) is None


def test_the_end_of_a_q_run_names_a_piece_it_could_not_write_down(root, monkeypatch):
    wq.update(root, "q1", status="doing", live="r1")
    out, _ = workqueue._finish(root, [{"id": "q1", "status": "doing", "run": "r1", "not_recorded": "x"}], None)
    assert out["next"].startswith("q1: how it ended was not written to the queue; `ccx q resume`")


# ---- #1633: a lock that cannot be read is not a lock nobody holds

def _lock_file(root, text):
    f = wq.qdir(root) / workqueue.RUNNER
    f.write_text(text, encoding="utf-8")
    return f


def test_a_live_lock_that_cannot_be_read_keeps_the_second_runner_out(root, capsys):
    f = _lock_file(root, json.dumps({"pid": os.getpid(), "started": time.time()}))
    with refused("run.lock"):
        assert workqueue._run(SimpleNamespace(bg=False, q_cmd="run"), root) == 2
        assert workqueue._run(SimpleNamespace(bg=True, q_cmd="run"), root) == 2
        from ccx.workbench_actions import _queue_busy
        assert _queue_busy(root)
        assert "cannot be read" in workqueue.compact_ls(root, wq.load(root), False)
    assert f.exists()
    answers = capsys.readouterr().out
    assert answers.count("cannot be read") == 2 and "None" not in answers


def test_a_left_over_lock_that_cannot_be_removed_starts_nothing(root):
    f = _lock_file(root, '{"pid": 0}')
    with mock.patch.object(Path, "unlink", side_effect=DENIED):
        assert "cannot be removed" in workqueue._claim(root)["unknown"]
    assert f.exists()


def test_a_lock_refused_for_a_moment_is_read_after_all(root):
    f = _lock_file(root, json.dumps({"pid": os.getpid()}))
    real, tries = Path.read_text, []

    def read_text(self, *a, **kw):
        if self == f and len(tries) < 3:
            tries.append(1)
            raise DENIED
        return real(self, *a, **kw)
    with mock.patch.object(Path, "read_text", read_text):
        assert workqueue.runner(root)["pid"] == os.getpid()


def test_a_lock_just_made_and_still_empty_is_held(root):
    f = _lock_file(root, "")
    real, looks = time.sleep, []

    def sleep(s):                                       # its owner writes who it is a moment later
        looks.append(s)
        if len(looks) == 2:
            f.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        real(0)
    with mock.patch("time.sleep", own_sleep(sleep)):
        assert workqueue._claim(root)["pid"] == os.getpid()
    assert f.exists()


@pytest.mark.parametrize("text", ["", "{", "[]", '{"pid": 0}'])
def test_a_lock_that_names_no_living_process_is_taken_over(root, text):
    _lock_file(root, text)
    with mock.patch("time.sleep", own_sleep(CLOCK.sleep)):
        assert workqueue._claim(root) is None
        assert workqueue.runner(root)["pid"] == os.getpid()
        workqueue._release(root)
    assert workqueue.runner(root) is None


def test_a_release_outlasts_a_short_refusal(root):
    assert workqueue._claim(root) is None
    with refused("run.lock"), mock.patch("time.sleep", own_sleep(CLOCK.sleep)):
        workqueue._release(root)                        # refused all along: left, never raised
    f = wq.qdir(root) / workqueue.RUNNER
    assert f.exists()
    real, tries = Path.read_text, []

    def read_text(self, *a, **kw):
        if self == f and len(tries) < 2:
            tries.append(1)
            raise DENIED
        return real(self, *a, **kw)
    with mock.patch.object(Path, "read_text", read_text):
        workqueue._release(root)
    assert not f.exists()
