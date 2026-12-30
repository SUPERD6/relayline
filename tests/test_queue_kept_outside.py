"""The lines ccx wrote to a project's queue, kept outside the project (ccx/queuecopy.py): that copy is what counts, a line
that only the project's file has does nothing until `ccx q confirm`. Made-up pieces only, no agent CLI."""
import errno
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, ledger, now, onlyperson, projects, queue as wq, queuecopy, waitcount, waiting, workbench
from ccx.config import paths
from test_ccx import Env

FORGED = [{"ev": "meta", "budget_usd": 500},
          {"ev": "add", "id": "q2", "title": "Extra", "brief": "b", "deps": [], "depth": 0},
          {"ev": "update", "id": "q1", "status": "done", "verdict": True}]


@pytest.fixture
def root(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


def there(root) -> Path:
    return queuecopy.in_project(root)


def kept(root) -> Path:
    return queuecopy.file_for(paths(), root)


def body(root) -> bytes:
    return kept(root).read_bytes().partition(b"\n")[2]


def put(root, *events, end=b"\n") -> None:
    there(root).parent.mkdir(parents=True, exist_ok=True)
    with there(root).open("ab") as f:
        f.write(b"".join(json.dumps({**ev, "ts": 1}).encode() + end for ev in events))


def titles(root) -> list[str]:
    q = wq.load(root)
    return [q["items"][i]["title"] for i in q["order"]]


def waits(root) -> list[tuple]:
    return [(w["id"], w["what"]) for w in wq.to_confirm(root)]


def yes(root, *ids, ok=True):
    return wq.confirm(root, ids, ok=ok, code=wq.confirm(root, ids, ok=ok)["code"])


@pytest.fixture
def begun(root):
    wq.add(root, "One", "b")
    wq.set_budget(root, 1.0)
    return root


# ---- what counts

def test_a_line_ccx_did_not_write_does_nothing_and_is_listed(begun):
    put(begun, *FORGED)
    q = wq.load(begun)
    assert titles(begun) == ["One"] and q["items"]["q1"]["status"] == "todo"
    assert (q["budget_usd"], wq.current_budget(begun)) == (1.0, 1.0)
    assert waits(begun) == [("budget", "budget"), ("q2", "piece"), ("q1", "change")]


def test_a_new_piece_never_gets_the_number_of_one_that_waits(begun):
    put(begun, *FORGED)
    assert wq.add(begun, "Three", "b")["id"] == "q3"
    assert titles(begun) == ["One", "Three"] and len(waits(begun)) == 3


def test_both_files_hold_the_same_and_an_older_ccx_can_go_on_with_the_project_s(begun):
    assert there(begun).read_bytes() == body(begun)
    head = json.loads(kept(begun).read_bytes().partition(b"\n")[0])
    assert (head["ev"], head["fmt"], head["root"]) == ("queue", 1, str(begun.resolve()))
    assert set(head) == {"ev", "fmt", "ccx", "root", "node", "ts"} and head["node"] == begun.stat().st_ino


def test_line_ends_changed_by_another_program_are_no_new_lines(begun):
    there(begun).write_bytes(there(begun).read_bytes().replace(b"\n", b"\r\n"))
    assert waits(begun) == [] and titles(begun) == ["One"]
    wq.add(begun, "Two", "b")
    assert waits(begun) == [] and titles(begun) == ["One", "Two"]


def test_a_line_taken_out_or_changed_in_the_project_still_counts_as_it_was(begun):
    there(begun).write_bytes(there(begun).read_bytes().replace(b'"budget_usd": 1.0', b'"budget_usd": 99'))
    assert wq.load(begun)["budget_usd"] == 1.0 and waits(begun) == [("budget", "budget")]
    there(begun).write_bytes(b"")
    assert titles(begun) == ["One"] and waits(begun) == []
    wq.add(begun, "Two", "b")
    assert there(begun).read_bytes() == body(begun)


def test_damage_in_the_project_s_file_costs_nothing(begun):
    with there(begun).open("ab") as f:
        f.write(b'\xff\xfe{"ev": "add", "id"')
    assert titles(begun) == ["One"] and waits(begun) == [] and wq.current_budget(begun) == 1.0
    wq.add(begun, "Two", "b")
    assert titles(begun) == ["One", "Two"]


def test_the_page_reads_what_counts(begun):
    from ccx import ui
    put(begun, *FORGED)
    rd = ui.Reader(paths())
    pieces = [t["title"] for pr in ui.collect(paths(), begun, rd=rd)["projects"] for tk in pr["tasks"] for t in tk["pieces"]]
    assert pieces == ["One"]


# ---- the queues that were there before

def old_queue(root, *more):
    put(root, {"ev": "add", "id": "q1", "title": "Old", "brief": "b", "deps": []}, {"ev": "meta", "budget_usd": 7}, *more)


def test_an_old_queue_is_taken_over_whole_with_the_next_write(root):
    old_queue(root)
    assert titles(root) == ["Old"] and waits(root) == [] and not queuecopy.begun(paths())       # reading changes nothing
    assert wq.add(root, "New", "b")["id"] == "q2"
    assert titles(root) == ["Old", "New"] and wq.load(root)["budget_usd"] == 7 and waits(root) == []


def test_every_queue_ccx_knows_of_is_taken_over_at_once(root, tmp_path):
    ran, going, listed, unknown = (tmp_path / n for n in ("ran", "going", "listed", "unknown"))
    for r in (ran, going, listed, unknown):
        old_queue(r)
        there(r).write_bytes(there(r).read_bytes().replace(b'"deps": []', b'"deps": [], "depth": 0'))
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    p.ledger.write_text(json.dumps({"run_id": "r1", "cwd": str(ran)}) + "\n", encoding="utf-8")
    (p.runs / "r2").mkdir(parents=True)
    (p.runs / "r2" / "run.json").write_text(json.dumps({"run_id": "r2", "cwd": str(going)}), encoding="utf-8")
    with mock.patch.object(queuecopy.projects, "load", lambda _: {"projects": [{"name": "l", "path": str(listed)}]}):
        wq.add(root, "One", "b")
    assert [ledger.rows(p)[0]["run_id"], *map(waits, (ran, going, listed))] == ["r1", [], [], []]
    assert [titles(r) for r in (ran, going, listed, unknown)] == [["Old"]] * 3 + [[]]
    assert waits(unknown) == [("q1", "piece"), ("budget", "budget")]           # ccx never saw it: the person decides
    yes(unknown)
    assert titles(unknown) == ["Old"] and wq.load(unknown)["budget_usd"] == 7


def test_the_main_checkout_of_a_worktree_a_run_starts_in(root, tmp_path):
    main, tree = tmp_path / "main", tmp_path / "tree"
    old_queue(main)
    tree.mkdir()
    with mock.patch.object(queuecopy, "find_root", lambda d: main if d == tree else None):
        queuecopy.begin(paths(), cwd=tree)
    assert waits(main) == [] and titles(main) == ["Old"]


def test_the_worktrees_in_the_catalog_too(root, tmp_path):
    main, tree = tmp_path / "main", tmp_path / "tree"
    old_queue(main)
    old_queue(tree)
    entry = {"name": "m", "path": str(main), "worktrees": [{"path": str(tree)}]}
    with mock.patch.object(queuecopy.projects, "load", lambda _: {"projects": [entry]}):
        assert tree in {Path(x) for x in queuecopy.projects.by_folder(queuecopy.projects.load(None))}
        wq.add(root, "One", "b")
    assert waits(main) == waits(tree) == []


def test_queues_are_taken_over_before_the_lock_is_held(root, monkeypatch):
    """Reading them all can take longer than the lock lasts."""
    real, held = queuecopy.begin, []
    monkeypatch.setattr(queuecopy, "begin", lambda *a, **kw: held.append(
        (root / ".ccx" / "queue" / "queue.lock").exists()) or real(*a, **kw))
    wq.add(root, "One", "b")
    assert held[0] is False


def test_what_is_written_after_that_does_not_come_in_with_it(root, tmp_path):
    old_queue(root)
    queuecopy.begin(paths(), root)
    put(root, *FORGED)
    assert titles(root) == ["Old"] and len(waits(root)) == 3
    queuecopy.begin(paths(), root)
    assert len(waits(root)) == 3


@pytest.mark.parametrize("where, times", [("away", 1), ("away", 99), ("here", 1), ("here", 99)])
def test_a_sync_during_the_first_write(root, tmp_path, capsys, where, times):
    away = (tmp_path / "away").resolve()
    old_queue(away)
    if where == "here":
        old_queue(root)
    synced = away if where == "away" else root
    read = queuecopy._read
    seen = []

    def sync(f, *args):
        data = read(f, *args)
        if f == there(synced) and len(seen) < times and not queuecopy.begun(paths()):
            seen.append(data.replace(b"Old", b"New") if not seen else data + b"\n")
            f.write_bytes(seen[-1])
        return data

    with mock.patch.object(queuecopy, "_known", return_value={away}), mock.patch.object(queuecopy, "_read", sync), \
            mock.patch.object(queuecopy.time, "sleep"):
        if (where, times) == ("here", 99):
            assert cli.main(["q", "add", "One", "--brief", "b", "--cwd", str(root)]) == 3
            assert "another program keeps writing" in json.loads(capsys.readouterr().out)["error"]
            assert there(root).read_bytes() == seen[-1] and queuecopy.copy_of(paths(), root) is None
            return
        wq.add(root, "One", "b")
    assert titles(root) == (["One"] if where == "away" else ["New", "One"])
    done = json.loads((queuecopy.folder(paths()) / "begun.json").read_text(encoding="utf-8"))
    if times == 1:
        assert titles(away) == ["New" if where == "away" else "Old"] and "not_read" not in done
    else:
        assert done["not_read"] == [str(away)] and queuecopy.copy_of(paths(), away) is None
        assert there(away).read_bytes() == seen[-1]


def test_a_queue_that_cannot_be_read_then_is_left_to_the_person(root, tmp_path):
    away = tmp_path / "away"
    old_queue(away)
    read = queuecopy._read

    def refuse(f, *a):
        if f == there(away.resolve()):
            raise OSError(errno.EIO, "Input/output error")
        return read(f, *a)
    with mock.patch.object(queuecopy, "_known", lambda *_: {away.resolve()}), mock.patch.object(queuecopy, "_read", refuse):
        wq.add(root, "One", "b")
    done = json.loads((queuecopy.folder(paths()) / "begun.json").read_text(encoding="utf-8"))
    assert done["not_read"] == [str(away.resolve())] and waits(away) == [("q1", "piece"), ("budget", "budget")]


@pytest.mark.parametrize("catalog", ["[]", '{"projects": 1}', '{"projects": [1]}'])
def test_a_damaged_record_does_not_stop_it(root, tmp_path, catalog):
    away, other, p = tmp_path / "away", tmp_path / "other", paths()
    old_queue(away)
    old_queue(other)
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    p.ledger.write_text("".join(json.dumps({"run_id": f"r{n}", "cwd": x}) + "\n" for n, x in enumerate(
        [["x"], {"a": 1}, 7, None, str(away)])), encoding="utf-8")
    for name, x in {"left0": {"cwd": ["x"]}, "left1": ["cwd"], "left2": {}, "r0": {"cwd": str(other)}}.items():
        (p.runs / name).mkdir(parents=True)                                     # r0: its row does not say where it was
        (p.runs / name / "run.json").write_text(json.dumps(x), encoding="utf-8")
    projects.store(p).parent.mkdir(parents=True, exist_ok=True)
    projects.store(p).write_text(catalog, encoding="utf-8")
    wq.add(root, "One", "b")
    assert queuecopy.begun(p) and titles(away) == titles(other) == ["Old"] and waits(away) == []


def test_a_record_that_is_being_written_is_waited_for(root, tmp_path, monkeypatch):
    away, p, no = tmp_path / "away", paths(), [2]
    old_queue(away)
    (p.runs / "r1").mkdir(parents=True)
    (p.runs / "r1" / "run.json").write_text(json.dumps({"cwd": str(away)}), encoding="utf-8")
    real = Path.read_text

    def read_text(f, *a, **kw):
        if f.name == "run.json" and no[0]:
            no[0] -= 1
            raise PermissionError(13, "busy")
        return real(f, *a, **kw)
    monkeypatch.setattr(Path, "read_text", read_text)
    wq.add(root, "One", "b")
    assert not no[0] and titles(away) == ["Old"]


def test_its_own_queue_has_to_be_readable_then(root):
    old_queue(root)
    with mock.patch.object(queuecopy, "_known", lambda *_: set()), \
            mock.patch.object(queuecopy, "_read", side_effect=OSError(errno.EIO, "Input/output error")):
        with pytest.raises(OSError):
            queuecopy.begin(paths(), root)
    assert not queuecopy.begun(paths()) and titles(root) == ["Old"]


class TestBeforeAnAgentStarts(Env):
    def test_the_queues_are_taken_over(self):
        old_queue(self.work)
        self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "read", "--force", "look at it")
        assert self.calls() and queuecopy.begun(paths())
        put(self.work, *FORGED)
        assert titles(self.work) == ["Old"] and len(waits(self.work)) == 3

    def test_before_one_that_goes_on_through_a_relay_too(self):
        from ccx import relay
        old_queue(self.work)
        with mock.patch.object(relay, "known_writers", side_effect=InterruptedError), pytest.raises(InterruptedError):
            relay._launch(self.work, "x", "claude", None, None, {}, None, "", [], {})
        assert titles(self.work) == ["Old"] and kept(self.work).exists()


# ---- a crash at any point

def test_written_to_the_copy_and_not_to_the_project(begun):
    before = there(begun).read_bytes()
    wq.add(begun, "Two", "b")
    there(begun).write_bytes(before)                                    # as it was when the power went
    assert titles(begun) == ["One", "Two"] and waits(begun) == []
    assert wq.add(begun, "Three", "b")["id"] == "q3"
    assert there(begun).read_bytes() == body(begun)


def test_half_a_line_in_the_project_after_the_copy_was_written(begun):
    wq.add(begun, "Two", "b")
    whole = there(begun).read_bytes()
    there(begun).write_bytes(whole[:-30])
    assert titles(begun) == ["One", "Two"] and waits(begun) == []
    wq.add(begun, "Three", "b")
    assert titles(begun) == ["One", "Two", "Three"] and waits(begun) == []


def test_half_a_line_in_the_copy(begun):
    """The power went while the copy was written: the project has nothing of it, and what comes next is not lost."""
    whole = body(begun)
    with kept(begun).open("ab") as f:
        f.write(b'{"ev": "add", "id": "q2", "ti')
    assert titles(begun) == ["One"] and there(begun).read_bytes() == whole
    assert wq.add(begun, "Two", "b")["id"] == "q2"
    assert titles(begun) == ["One", "Two"] and waits(begun) == []


def test_the_first_copy_that_was_not_finished_is_no_copy(root):
    old_queue(root)
    with mock.patch.object(queuecopy.os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
        with pytest.raises(OSError):
            wq.add(root, "New", "b")
    assert not queuecopy.begun(paths()) and not list(queuecopy.folder(paths()).glob("*.jsonl"))
    assert titles(root) == ["Old"]
    wq.add(root, "New", "b")
    assert titles(root) == ["Old", "New"]


def refuse(monkeypatch, d, number):
    """Nothing below the folder `d` can be opened for writing."""
    real = open

    def open_(g, m="r", *a, **kw):
        if d in Path(str(g)).parents and any(x in m for x in "wax+"):
            raise OSError(number, os.strerror(number))
        return real(g, m, *a, **kw)
    monkeypatch.setattr("builtins.open", open_)


class Full:
    """A file on a disk with room for `room` bytes more."""
    def __init__(self, fh, room):
        self.fh, self.room = fh, room

    def write(self, data):
        if not self.room[0]:
            raise OSError(errno.ENOSPC, "No space left on device")
        n = self.fh.write(bytes(data[:min(self.room[0], 100)]))
        self.room[0] -= n
        return n

    def __getattr__(self, name):
        return getattr(self.fh, name)


@pytest.mark.parametrize("room", [0, 7, 250, 300, 550, 900, 10 ** 6])
def test_a_full_disk_leaves_all_or_nothing(begun, monkeypatch, room):
    """Titles with no ASCII letter in them, so that most cuts are inside a character."""
    plan = {"tasks": [{"title": "数" * 60, "brief": "据"}, {"title": "表" * 60, "brief": "格"}]}
    before, put_, left = there(begun).read_bytes(), queuecopy._put, [room]
    with monkeypatch.context() as m:
        m.setattr(queuecopy, "_put", lambda fh, data: put_(Full(fh, left), data))
        try:
            wq.add_plan(begun, plan)
        except OSError:
            assert there(begun).read_bytes() == before == body(begun) and titles(begun) == ["One"]
        else:
            assert len(titles(begun)) == 3                                  # the project's file has it with the next write
    if len(titles(begun)) == 1:
        wq.add_plan(begun, plan)
    wq.add(begun, "Last", "b")
    assert titles(begun) == ["One", "数" * 60, "表" * 60, "Last"] and waits(begun) == []
    assert there(begun).read_bytes() == body(begun)


@pytest.mark.parametrize("cut", [1, 2, 3, 40])
def test_a_write_the_power_cut_short_in_the_middle_of_a_character(begun, cut):
    line = json.dumps({"ev": "add", "id": "q2", "title": "数据表格" * 9, "brief": "b", "ts": 1}, ensure_ascii=False)
    with kept(begun).open("ab") as f:
        f.write(line.encode()[:60 + cut])
    assert titles(begun) == ["One"] and wq.current_budget(begun) == 1.0
    assert wq.add(begun, "Two", "b")["id"] == "q2" and titles(begun) == ["One", "Two"]
    assert there(begun).read_bytes() == body(begun)


def test_a_byte_that_is_no_text_in_an_old_queue_costs_one_line(root):
    old_queue(root)
    with there(root).open("ab") as f:
        f.write(b'{"ev": "add", "id": "q2", "title": "\xff", "brief": "b", "deps": [], "ts": 1}\n')
    wq.add(root, "New", "b")
    assert titles(root) == ["Old", "New"] and waits(root) == []


def test_a_project_s_file_that_is_refused_after_the_copy_is_written_later(begun):
    real, seen = queuecopy._put, []

    def once(fh, data):
        seen.append(Path(str(fh.name)))
        if seen[-1] == there(begun):
            raise OSError(errno.EIO, "Input/output error")
        return real(fh, data)
    with mock.patch.object(queuecopy, "_put", once):
        wq.add(begun, "Two", "b")
    assert seen == [kept(begun), there(begun)] and titles(begun) == ["One", "Two"]
    wq.add(begun, "Three", "b")
    assert there(begun).read_bytes() == body(begun)


def test_a_lock_that_is_lost_on_the_way_stops_the_write(begun):
    before, said = there(begun).read_bytes(), iter([None, RuntimeError("lost")])

    def check():
        if e := next(said):
            raise e
    with pytest.raises(RuntimeError, match="lost"):
        queuecopy.append(paths(), begun, [b'{"ev": "update"}'], check)
    assert there(begun).read_bytes() == before == body(begun)


# ---- a folder ccx may not write (a sandbox)

@pytest.mark.parametrize("number", [errno.EACCES, errno.EPERM, errno.EROFS])
def test_from_a_sandbox_a_piece_waits_and_nothing_else_is_written(begun, monkeypatch, number):
    with monkeypatch.context() as m:
        refuse(m, queuecopy.folder(paths()), number)
        assert "ccx q confirm" in wq.add(begun, "From inside", "b")["to_confirm"]
        assert any("ccx q confirm" in w for w in wq.add_plan(begun, {"tasks": [{"brief": "x"}]})["warnings"])
        before = there(begun).read_bytes()
        with pytest.raises(OSError):
            wq.set_budget(begun, 50)
        with pytest.raises(OSError):
            wq.update(begun, "q1", status="done")
        assert there(begun).read_bytes() == before
    assert titles(begun) == ["One"] and waits(begun) == [("q2", "piece"), ("q3", "piece")]
    yes(begun, "q2")
    assert titles(begun) == ["One", "From inside"] and waits(begun) == [("q3", "piece")]


def test_from_a_sandbox_a_queue_that_was_not_taken_over_yet_is_not_judged(root, monkeypatch):
    put(root, FORGED[1])
    before = there(root).read_bytes()
    with monkeypatch.context() as m:
        refuse(m, queuecopy.folder(paths()), errno.EACCES)
        with pytest.raises(OSError):
            wq.update(root, "q2", status="done")
    assert there(root).read_bytes() == before and wq.load(root)["items"]["q2"]["status"] == "todo"


def test_the_same_request_from_a_sandbox_is_one_piece(begun, monkeypatch):
    with monkeypatch.context() as m:
        refuse(m, queuecopy.folder(paths()), errno.EACCES)
        one, two = (wq.add(begun, "Two", "b", request_id="k1") for _ in range(2))
        plan = {"tasks": [{"id": "a", "brief": "x"}]}
        wq.add_plan(begun, plan, request_id="k2")
        assert wq.add_plan(begun, plan, request_id="k2")["already_queued"] == ["q3"]
    assert one["id"] == two["id"] == "q2" and two["already_queued"] and "ccx q confirm" in two["to_confirm"]
    assert waits(begun) == [("q2", "piece"), ("q3", "piece")]


PLAN = {"tasks": [{"id": "a", "brief": "x", "files": ["a.py"]}, {"id": "b", "brief": "y", "deps": ["a"]}]}


def test_a_plan_sent_twice_from_a_sandbox_is_there_once_with_what_waits_for_what(begun, monkeypatch):
    with monkeypatch.context() as m:
        refuse(m, queuecopy.folder(paths()), errno.EACCES)
        first, again = (wq.add_plan(begun, PLAN, request_id="k") for _ in range(2))
        assert first["added"] == again["already_queued"] == ["q2", "q3"] and not again["added"]
        assert any("ccx q confirm" in w for w in again["warnings"])
    yes(begun)
    assert wq.load(begun)["items"]["q3"]["deps"] == ["q2"]
    assert wq.add_plan(begun, PLAN, request_id="k")["already_queued"] == ["q2", "q3"] and titles(begun) == ["One", "x", "y"]


def test_a_piece_of_other_content_is_not_taken_for_the_one_that_was_asked_for(begun, monkeypatch):
    with monkeypatch.context() as m:
        refuse(m, queuecopy.folder(paths()), errno.EACCES)
        wq.add(begun, "Two", "b", request_id="k1", mode="read")
    there(begun).write_bytes(there(begun).read_bytes().replace(b'"mode": "read"', b'"mode": "write"'))
    it = wq.add(begun, "Two", "b", request_id="k1", mode="read")
    assert it["id"] == "q3" and "already_queued" not in it


def test_a_check_typed_in_a_sandbox_counts_as_one_from_a_plan(begun, monkeypatch, capsys):
    from ccx import plan_check
    with monkeypatch.context() as m, mock.patch.object(plan_check, "mark_typed") as mark:
        refuse(m, queuecopy.folder(paths()), errno.EACCES)
        assert "ccx q confirm" in ccx(capsys, "add", "Two", "--check", "true")[1]["to_confirm"]
        assert not mark.called
    with mock.patch.object(plan_check, "mark_typed") as mark:
        ccx(capsys, "add", "Three", "--check", "true")
        assert mark.called


def test_a_line_that_only_names_a_request_keeps_no_piece_out(begun):
    put(begun, {**FORGED[1], "request_id": "k1", "request_digest": "x"})
    assert wq.add(begun, "Two", "b", request_id="k1")["id"] == "q3" and titles(begun) == ["One", "Two"]


def test_one_file_that_is_refused_is_no_sandbox(begun, monkeypatch):
    before = there(begun).read_bytes()
    monkeypatch.setattr(queuecopy, "_settle", mock.Mock(side_effect=PermissionError(13, "in use")))
    with pytest.raises(PermissionError):
        wq.add(begun, "Two", "b")
    assert there(begun).read_bytes() == before


def test_a_copy_that_is_in_use_for_a_moment_is_no_sandbox(begun, monkeypatch):
    real, left = open, [3]

    def open_(f, m="r", *a, **kw):
        if Path(str(f)) == kept(begun) and m == "r+b" and left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use")
        return real(f, m, *a, **kw)
    monkeypatch.setattr("builtins.open", open_)
    monkeypatch.setattr(queuecopy.time, "sleep", lambda s: None)
    assert "to_confirm" not in wq.add(begun, "Two", "b") and titles(begun) == ["One", "Two"]
    left[0] = 1000
    with pytest.raises(PermissionError):
        wq.add(begun, "Three", "b")
    assert titles(begun) == ["One", "Two"] and waits(begun) == []


# ---- another file under the name of the queue

@pytest.mark.parametrize("link", [os.symlink, os.link])
def test_a_link_in_the_place_of_the_queue_file_is_replaced_not_followed(begun, tmp_path, link):
    other = tmp_path / "other"
    for target in (other, kept(begun)):
        other.write_bytes(b"mine\n")
        there(begun).unlink()
        try:
            link(target, there(begun))
        except OSError:
            pytest.skip("no links here")
        wq.set_budget(begun, 2.0)
        assert other.read_bytes() == b"mine\n" and not queuecopy._is_link(there(begun))
        assert set(body(begun).splitlines()) <= set(there(begun).read_bytes().splitlines()) and titles(begun) == ["One"]
        assert body(begun).count(b'"budget_usd": 2.0') == (1 if target == other else 2)


def test_a_second_name_of_the_very_same_file_too(begun, tmp_path):
    other = tmp_path / "other"
    try:
        os.link(there(begun), other)
    except OSError:
        pytest.skip("no links here")
    before = other.read_bytes()
    with pytest.raises(ValueError, match="a link"), open(there(begun), "ab", opener=queuecopy._own_file):
        pass
    wq.set_budget(begun, 2.0)
    assert other.read_bytes() == before and there(begun).read_bytes() == body(begun)


def test_a_link_that_appears_at_the_last_moment_stops_the_write(begun, tmp_path):
    other = tmp_path / "other"
    other.write_bytes(b"mine\n")
    before, settle = body(begun), queuecopy._settle

    def then_link(*a):
        mine = settle(*a)
        there(begun).unlink()
        os.symlink(other, there(begun))
        return mine
    try:
        os.symlink(other, tmp_path / "probe")
    except OSError:
        pytest.skip("no links here")
    with mock.patch.object(queuecopy, "_settle", then_link), \
            pytest.raises(ValueError, match="nothing was written"):
        wq.set_budget(begun, 2.0)
    assert other.read_bytes() == b"mine\n" and body(begun) == before


def test_what_is_set_aside_is_kept_where_the_project_cannot_lead_it(begun, tmp_path):
    put(begun, {**FORGED[0], "budget_usd": 98765432109})       # 500 may be in a time or an id (#1937)
    try:
        os.symlink(kept(begun), there(begun).with_name("set-aside.jsonl"))
    except OSError:
        pytest.skip("no links here")
    yes(begun, ok=False)
    assert waits(begun) == [] and wq.load(begun)["budget_usd"] == 1.0 and b"98765432109" not in kept(begun).read_bytes()


# ---- a folder that is moved, copied or emptied

def test_a_moved_folder_keeps_its_queue_and_what_waits_in_it(begun, tmp_path):
    put(begun, *FORGED)
    away, first = tmp_path / "renamed", kept(begun)
    os.chdir(tmp_path)
    begun.rename(away)
    assert titles(away) == ["One"] and wq.load(away)["budget_usd"] == 1.0 and len(waits(away)) == 3
    wq.add(away, "Three", "b")
    assert titles(away) == ["One", "Three"] and len(waits(away)) == 3 and kept(away).exists() and not first.exists()
    away.rename(begun)                                                         # and back
    assert titles(begun) == ["One", "Three"] and len(waits(begun)) == 3
    wq.add(begun, "Four", "b")
    assert titles(begun) == ["One", "Three", "Four"] and len(waits(begun)) == 3


@pytest.mark.parametrize("bad", [["q1"], {"a": 1}, 7, None])
def test_an_old_line_with_a_bad_id_does_not_stop_a_renamed_folder(begun, tmp_path, bad):
    f, away = kept(begun), tmp_path / "renamed"                                # an older ccx took such lines over
    line = json.dumps({"ev": "add", "id": bad, "title": "x", "ts": 1}).encode() + b"\n"
    there(begun).write_bytes(there(begun).read_bytes() + line)
    f.write_bytes(f.read_bytes() + line)
    os.chdir(tmp_path)
    begun.rename(away)
    seen = queuecopy.look(paths(), away, 0)
    assert seen.was is None and seen.lines == there(away).read_bytes().splitlines()
    assert queuecopy.read_from(paths(), away) == f


def test_a_copy_of_the_folder_is_not_the_same_project(begun, tmp_path):
    copy = tmp_path / "copy"
    shutil.copytree(begun, copy)
    assert titles(copy) == [] and waits(copy) == [("q1", "piece"), ("budget", "budget")] and titles(begun) == ["One"]
    yes(copy)
    wq.set_budget(copy, 500)
    wq.update(copy, "q1", status="done")
    os.chdir(tmp_path)
    shutil.rmtree(copy)
    put(begun, FORGED[1])
    assert wq.load(begun)["budget_usd"] == 1.0 and wq.load(begun)["items"]["q1"]["status"] == "todo"
    begun.rename(tmp_path / "gone")
    third = tmp_path / "third"                                                 # another folder with the lines of a gone one
    shutil.copytree(there(tmp_path / "gone").parent, there(third).parent)
    assert titles(third) == [] and titles(tmp_path / "gone") == ["One"]


def lacking(f):
    f.write_bytes(f.read_bytes().splitlines(keepends=True)[0])                 # the line with the limit is not there


@pytest.mark.parametrize("lose", [lacking, Path.unlink, lambda f: shutil.rmtree(f.parents[1])])
def test_a_moved_folder_whose_file_lacks_a_line_is_asked_about(begun, tmp_path, capsys, lose):
    away, first = tmp_path / "renamed", kept(begun)
    os.chdir(tmp_path)
    begun.rename(away)
    lose(there(away))
    os.chdir(away)
    assert titles(away) == [] and waits(away) == [("moved", "moved")]
    says = wq.to_confirm(away)[0]["says"]
    assert says == {"was": str(begun), "known_by": "number", "missing_lines": 1 if lose is lacking else 2, "pieces": 1,
                    "open": 1, "budget_usd": 1.0, "spent_usd": 0}
    assert "under a new name" in ccx(capsys, "ls")[1] and "may have been renamed" in wq.unfinished_line(away)
    with pytest.raises(ValueError, match="ccx q confirm"):                     # nothing goes on without the limit
        wq.add(away, "Two", "b")
    out = ccx(capsys, "confirm")[1]
    assert "has the number on the disk that" in out["why"] and "lines that ccx wrote to its queue are missing" in out["why"]
    assert ccx(capsys, *out["next"].split()[2:])[0] == 0
    assert titles(away) == ["One"] and wq.load(away)["budget_usd"] == 1.0 and waits(away) == []
    assert not first.exists() and there(away).read_bytes() == body(away)


def test_another_folder_that_only_looks_like_it_begins_its_own(begun, tmp_path):
    away, first = tmp_path / "renamed", kept(begun)
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    yes(away, ok=False)
    assert titles(away) == [] and waits(away) == [("q1", "piece")] and first.exists()
    wq.add(away, "Two", "b")
    assert titles(away) == ["Two"] and waits(away) == [("q1", "piece")]


def test_no_stays_no_whatever_the_folder_is_called_then_and_holds(begun, tmp_path):
    whole = there(begun).read_bytes()
    os.chdir(tmp_path)
    begun.rename(tmp_path / "renamed")
    lacking(there(tmp_path / "renamed"))
    yes(tmp_path / "renamed", ok=False)
    there(tmp_path / "renamed").write_bytes(whole)
    (tmp_path / "renamed").rename(tmp_path / "again")
    assert titles(tmp_path / "again") == [] and waits(tmp_path / "again") == [("q1", "piece"), ("budget", "budget")]


@pytest.mark.parametrize("stop", [1, 2])
def test_a_crash_while_a_queue_moves_with_its_folder(begun, tmp_path, monkeypatch, stop):
    away, calls, real = tmp_path / "renamed", [], os.replace
    os.chdir(tmp_path)
    begun.rename(away)

    def until(a, b):
        if Path(b).parent == queuecopy.folder(paths()):
            calls.append(b)
            if len(calls) == stop:
                raise KeyboardInterrupt
        return real(a, b)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(os, "replace", until)
        wq.set_budget(away, 0.5)
    assert len(list(queuecopy.folder(paths()).glob("*.jsonl"))) == 1
    wq.set_budget(away, 0.5)
    assert titles(away) == ["One"]
    away.rename(begun)                                                         # and back
    assert titles(begun) == ["One"] and wq.load(begun)["budget_usd"] == 0.5 and waits(begun) == []


def test_the_same_folder_is_likelier_than_the_same_lines(begun, tmp_path):
    away, first = tmp_path / "renamed", kept(begun)
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    head = json.dumps({"ev": "queue", "root": str(tmp_path / "nowhere"), "node": 0}).encode()
    (first.parent / f"{'0' * 64}.jsonl").write_bytes(head + b"\n" + there(away).read_bytes())
    assert wq.to_confirm(away)[0]["says"]["was"] == str(begun)


def test_what_was_said_about_a_copy_goes_with_it(begun, tmp_path):
    head, _, rest = kept(begun).read_bytes().partition(b"\n")
    kept(begun).write_bytes(json.dumps({**json.loads(head), "no": [[5, "x"]]}).encode() + b"\n" + rest)
    os.chdir(tmp_path)
    begun.rename(tmp_path / "renamed")
    wq.add(tmp_path / "renamed", "Two", "b")
    assert json.loads(kept(tmp_path / "renamed").read_bytes().partition(b"\n")[0])["no"] == [[5, "x"]]


def test_the_likeliest_of_two_is_asked_about_first_and_then_the_other(begun, tmp_path):
    twin = tmp_path / "twin"
    shutil.copytree(begun, twin)
    yes(twin)
    wq.add(twin, "Two", "b")                                                   # the same first line, more after it
    os.chdir(tmp_path)
    other = tmp_path / "other"
    shutil.copytree(twin, other)
    for d in (begun, twin):
        shutil.rmtree(d)
    lines = there(other).read_bytes().splitlines(keepends=True)
    there(other).write_bytes(b"".join(lines[:-1]))
    asked = []
    for _ in range(2):
        asked.append(wq.to_confirm(other)[0]["says"]["was"])
        yes(other, ok=False)
    assert sorted(asked) == sorted([str(begun), str(twin)]) and asked[0] == str(begun)       # nothing of that one is missing
    assert {w[0] for w in waits(other)} == {"q1", "budget"}


def test_a_folder_from_another_disk_is_asked_about_and_keeps_its_limit(begun, tmp_path):
    away = tmp_path / "other"
    shutil.copytree(begun, away)
    lacking(there(away))
    os.chdir(tmp_path)
    shutil.rmtree(begun)
    assert waits(away) == [("moved", "moved")]
    yes(away)
    assert titles(away) == ["One"] and wq.load(away)["budget_usd"] == 1.0


def test_a_queue_that_never_held_anything_is_not_asked_about(begun, tmp_path):
    there(begun).unlink()
    yes(begun)                                                                 # emptied
    os.chdir(tmp_path)
    begun.rename(tmp_path / "renamed")
    there(tmp_path / "renamed").unlink()
    assert waits(tmp_path / "renamed") == []


def test_a_folder_made_again_under_the_name_is_known_when_it_moves_on(begun, tmp_path):
    os.chdir(tmp_path)
    shutil.copytree(begun, tmp_path / "new")
    shutil.rmtree(begun)
    (tmp_path / "new").rename(begun)
    wq.add(begun, "Two", "b")
    begun.rename(tmp_path / "renamed")
    assert titles(tmp_path / "renamed") == ["One", "Two"]


def other(tmp_path, name="proj-new", title="New") -> Path:
    d = tmp_path / name
    d.mkdir()
    wq.add(d, title, "b")
    return d


def test_a_folder_that_takes_the_name_of_another_brings_its_own_queue(begun, tmp_path):
    new = other(tmp_path)
    os.chdir(tmp_path)
    shutil.rmtree(begun)
    new.rename(begun)
    assert titles(begun) == ["New"] and waits(begun) == [] and wq.load(begun)["budget_usd"] is None
    wq.add(begun, "Two", "b")
    assert titles(begun) == ["New", "Two"] and there(begun).read_bytes() == body(begun)
    old = [f for f in queuecopy.folder(paths()).glob("*.jsonl") if f != kept(begun)]
    assert len(old) == 1 and b'"One"' in old[0].read_bytes()                   # nothing is thrown away


def test_a_queue_the_person_said_no_to_stays_away_under_the_old_name_too(begun, tmp_path):
    away, old = tmp_path / "renamed", there(begun).read_bytes()
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    yes(away, ok=False)
    yes(away, ok=False)                                                        # and its line in the file here
    wq.add(away, "Mine", "b")
    wq.set_budget(away, 7)
    away.rename(begun)
    for title in ("More", "Still more"):
        assert waits(begun) == [] and titles(begun)[0] == "Mine" and wq.load(begun)["budget_usd"] == 7
        wq.add(begun, title, "b")
    there(begun).write_bytes(old)
    assert titles(begun) == ["Mine", "More", "Still more"] and waits(begun) == [("q1", "piece"), ("budget", "budget")]


def test_a_no_holds_when_nothing_else_was_written(begun, tmp_path):
    away = tmp_path / "renamed"
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    yes(away, ok=False)
    away.rename(tmp_path / "third")
    assert titles(tmp_path / "third") == [] and waits(tmp_path / "third") == [("q1", "piece")]
    (tmp_path / "third").rename(begun)                                         # where that queue was: it could be its folder
    assert titles(begun) == [] and waits(begun) == [("moved", "moved")]
    yes(begun, ok=False)
    assert titles(begun) == [] and waits(begun) == [("q1", "piece")]


def test_the_one_that_goes_on_is_the_one_that_is_found_later(begun, tmp_path):
    """Two copies have the number of this folder; the other one is under the name it gets next."""
    away, third = tmp_path / "renamed", tmp_path / "third"
    third.mkdir()
    lines = [{"ev": "queue", "root": str(third), "node": begun.stat().st_ino}, {**FORGED[1], "ts": 1}]
    kept(third).write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    third.rmdir()
    os.chdir(tmp_path)
    begun.rename(away)
    assert waits(away) == [("moved", "moved")] and wq.to_confirm(away)[0]["says"]["others"] == 1
    yes(away)                                                                  # and from then on there is no doubt
    wq.add(away, "Two", "b")
    away.rename(third)
    assert titles(third) == ["One", "Two"] and waits(third) == []


@pytest.mark.parametrize("no_first", [True, False])
def test_an_older_queue_with_the_same_number_does_not_replace_a_newer_one(begun, tmp_path, monkeypatch, no_first):
    """Two disks, the folder of each with the same number, one a copy of the other; their parent folder is renamed."""
    old, new, real = tmp_path / "up" / "old", tmp_path / "up" / "new", queuecopy._node
    monkeypatch.setattr(queuecopy, "_node", lambda d: 7 if real(d) else 0)
    monkeypatch.setattr(queuecopy, "_same", lambda a, b: Path(a) == Path(b))
    for d in (old, new):
        d.mkdir(parents=True)
        wq.add(d, "First", "b")
        if d == new:
            wq.add(d, "Now", "b")
            wq.set_budget(d, 7)
    first = [b"".join(x.splitlines(True)[1:]) for x in (kept(old).read_bytes(), kept(new).read_bytes())]
    os.chdir(tmp_path)
    (tmp_path / "up").rename(tmp_path / "up2")
    here = tmp_path / "up2" / "new"
    lost = first[0] + b"".join(first[1].splitlines(True)[:-1])                  # all of the older one, not the limit
    there(here).write_bytes(lost)
    assert titles(here) == [] and waits(here) == [("moved", "moved")] and wq.to_confirm(here)[0]["says"]["others"] == 1
    if no_first:
        yes(here, ok=False)
        assert titles(here) == [] and waits(here) == [("moved", "moved")]       # the other one is not taken for it, either


def test_the_queue_of_a_deleted_folder_does_not_come_back_with_its_number_and_name(begun, tmp_path, monkeypatch):
    wq.set_budget(begun, None)
    wq.update(begun, "q1", status="done")
    os.chdir(tmp_path)
    begun.rename(tmp_path / "deleted")
    new, real = tmp_path / "new", queuecopy._node
    new.mkdir()
    number = real(tmp_path / "deleted")
    shutil.rmtree(tmp_path / "deleted")
    monkeypatch.setattr(queuecopy, "_node", lambda d: number if real(d) else 0)                # given out again
    assert waits(new) == []
    wq.add(new, "New", "b")
    for d in (begun, new, begun):
        (new if d == begun else begun).rename(d)
        for _ in range(2):
            assert titles(d)[0] == "New" and waits(d) == []
            wq.add(d, "More", "b")


@pytest.mark.parametrize("away", [True, False])
def test_the_same_number_on_another_disk_takes_no_queue_away(begun, tmp_path, monkeypatch, away):
    real = queuecopy._node
    monkeypatch.setattr(queuecopy, "_node", lambda d: 7 if real(d) else 0)
    monkeypatch.setattr(queuecopy, "_same", lambda a, b: Path(a) == Path(b))
    wq.set_budget(begun, None)
    wq.update(begun, "q1", status="done")
    head_of(begun, node=7)
    os.chdir(tmp_path)
    if away:
        begun.rename(tmp_path / "unplugged")
    here = other(tmp_path, "here", "Here")
    if away:
        (tmp_path / "unplugged").rename(begun)
    assert head_of(begun).get("twin", False) is away
    for d in (begun, here, begun, here):
        assert titles(d)[0] == ("One" if d == begun else "Here") and waits(d) == []
        wq.add(d, "More", "b")
    assert "twin" not in head_of(begun) and "twin" not in head_of(here)


@pytest.mark.parametrize("first", [0, 1])
def test_two_folders_that_change_names_keep_their_queues(begun, tmp_path, first):
    new = other(tmp_path)
    os.chdir(tmp_path)
    for a, b in ((begun, tmp_path / "x"), (new, begun), (tmp_path / "x", new)):
        a.rename(b)
    for _ in range(2):
        assert titles(begun)[0] == "New" and titles(new)[0] == "One" and waits(begun) == waits(new) == []
        for d in (begun, new)[::1 if first else -1]:
            wq.add(d, "More", "b")
    assert titles(begun) == ["New", "More", "More"] and titles(new) == ["One", "More", "More"]
    assert wq.load(new)["budget_usd"] == 1.0 and len(list(queuecopy.folder(paths()).glob("*.jsonl"))) == 2


def test_a_new_clone_under_the_old_name(begun, tmp_path, capsys):
    """The old folder goes on under its new name; the clone has no queue and asks nothing when nothing is open."""
    away = tmp_path / "renamed"
    os.chdir(tmp_path)
    begun.rename(away)
    begun.mkdir()
    assert waits(begun) == [("moved", "moved")]                                # it could be the folder, made anew
    assert not queuecopy.read_from(paths(), begun).exists()                    # a page shows nothing of the other one
    os.chdir(begun)
    assert "the folder that was at" in ccx(capsys, "ls")[1]
    out = ccx(capsys, "confirm")[1]
    assert "cannot tell that this is still that one" in out["why"] and "it is another project" in out["else"]
    wq.add(away, "Two", "b")                                                   # now that one is known to be elsewhere
    assert waits(begun) == [] and titles(begun) == [] and titles(away) == ["One", "Two"]
    wq.add(begun, "Clone's", "b")
    assert titles(begun) == ["Clone's"] and titles(away) == ["One", "Two"]


def test_a_folder_put_back_from_a_copy_goes_on(begun, tmp_path):
    os.chdir(tmp_path)
    shutil.copytree(begun, tmp_path / "backup")
    wq.add(begun, "Two", "b")
    begun.rename(tmp_path / "old")                                             # so that its number is not given out again
    shutil.copytree(tmp_path / "backup", begun)
    shutil.rmtree(tmp_path / "old")
    assert titles(begun) == [] and waits(begun) == [("moved", "moved")]        # a line is missing
    assert wq.to_confirm(begun)[0]["says"]["known_by"] == "name"
    yes(begun)
    assert titles(begun) == ["One", "Two"] and waits(begun) == [] and there(begun).read_bytes() == body(begun)
    whole = there(begun).read_bytes()
    begun.rename(tmp_path / "old")
    there(begun).parent.mkdir(parents=True)
    there(begun).write_bytes(whole)
    assert titles(begun) == ["One", "Two"] and waits(begun) == []              # nothing is: no question


def test_a_folder_made_anew_with_nothing_open_is_not_asked_about(begun, tmp_path):
    wq.set_budget(begun, None)
    wq.update(begun, "q1", status="done")
    os.chdir(tmp_path)
    begun.rename(tmp_path / "old")
    begun.mkdir()
    assert waits(begun) == [] and titles(begun) == []
    wq.add(begun, "Two", "b")
    assert titles(begun) == ["Two"]


@pytest.mark.parametrize("number", [lambda d: 0, lambda d, n=iter(range(1, 10 ** 6)): next(n)])
def test_a_disk_without_lasting_numbers(begun, monkeypatch, number):
    monkeypatch.setattr(queuecopy, "_node", number)
    for title in ("Two", "Three"):
        wq.add(begun, title, "b")
    assert titles(begun) == ["One", "Two", "Three"] and waits(begun) == [] and wq.load(begun)["budget_usd"] == 1.0


def test_a_new_queue_keeps_what_was_said_about_other_folders(begun):
    head_of(begun, no=[[5, "x"]])
    there(begun).unlink()
    yes(begun)
    assert titles(begun) == [] and head_of(begun)["no"] == [[5, "x"]]


def head_of(root, /, **new) -> dict:
    head, _, rest = kept(root).read_bytes().partition(b"\n")
    if new:
        kept(root).write_bytes(json.dumps({**json.loads(head), **new}).encode() + b"\n" + rest)
    return {**json.loads(head), **new}


def test_a_queue_begun_where_folders_had_no_number_gets_one(begun):
    head_of(begun, node=0)
    lacking(there(begun))
    assert waits(begun) == [] and wq.load(begun)["budget_usd"] == 1.0
    wq.add(begun, "Two", "b")
    assert head_of(begun)["node"] == begun.stat().st_ino


def test_two_disks_can_give_one_number_to_two_folders(begun, tmp_path, monkeypatch):
    monkeypatch.setattr(queuecopy, "_node", lambda d: 7)
    head_of(begun, node=7)
    (tmp_path / "elsewhere").mkdir()
    assert waits(tmp_path / "elsewhere") == [] and titles(tmp_path / "elsewhere") == [] and titles(begun) == ["One"]


def test_a_whole_old_queue_does_not_take_the_place_of_the_folder_s_own(begun, tmp_path):
    """One ccx knows by the folder's number, but lines are missing; the one that was under this name before is whole."""
    old = there(begun).read_bytes()
    os.chdir(tmp_path)
    begun.rename(tmp_path / "gone")                                            # its number is not given out again
    new = other(tmp_path)
    wq.set_budget(new, 7)
    new.rename(begun)
    there(begun).write_bytes(old)
    says = wq.to_confirm(begun)[0]["says"]
    assert titles(begun) == [] and (says["was"], says["known_by"], says["budget_usd"]) == (str(new), "number", 7)
    with pytest.raises(ValueError, match="ccx q confirm"):
        wq.add(begun, "Two", "b")
    yes(begun)
    assert titles(begun) == ["New"] and wq.load(begun)["budget_usd"] == 7


def test_the_queue_of_an_earlier_folder_with_the_number_does_not_go_first(begun, tmp_path):
    away, d = tmp_path / "renamed", kept(begun).parent
    lines = [{"ev": "queue", "root": str(tmp_path / "x"), "node": begun.stat().st_ino, "twin": True}, {**FORGED[1], "ts": 1}]
    (d / f"{'0' * 64}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    os.chdir(tmp_path)
    begun.rename(away)
    there(away).write_text(json.dumps(lines[1]) + "\n", encoding="utf-8")
    assert titles(away) == [] and wq.to_confirm(away)[0]["says"]["was"] == str(begun)


def test_a_copy_of_a_folder_that_is_gone_is_asked_about_also_when_it_is_whole(begun, tmp_path):
    os.chdir(tmp_path)
    shutil.copytree(begun, tmp_path / "copy")
    shutil.rmtree(begun)
    assert titles(tmp_path / "copy") == [] and wq.to_confirm(tmp_path / "copy")[0]["says"]["known_by"] == "lines"


@pytest.mark.parametrize("both", [False, True])
def test_of_two_queues_that_were_under_one_name_the_person_takes_one(begun, tmp_path, capsys, both):
    wq.set_budget(begun, None)
    wq.update(begun, "q1", status="done")
    first = there(begun).read_bytes()
    os.chdir(tmp_path)
    begun.rename(tmp_path / "old")
    begun.mkdir()
    wq.add(begun, "Now", "b")
    wq.set_budget(begun, 7)
    lines = first + (there(begun).read_bytes() if both else b"")
    begun.rename(tmp_path / "older")
    there(begun).parent.mkdir(parents=True)
    there(begun).write_bytes(lines)                                            # put back from a copy of the first days
    os.chdir(begun)
    assert titles(begun) == [] and wq.to_confirm(begun)[0]["says"]["budget_usd"] == 7
    out = ccx(capsys, "confirm")[1]
    assert "besides this one: 1;" in out["why"] and out["to_confirm"][0]["says"]["others"] == 1
    yes(begun)
    assert titles(begun) == ["Now"] and wq.load(begun)["budget_usd"] == 7


def test_after_a_no_the_next_queue_is_asked_about_as_well(begun, tmp_path):
    wq.set_budget(begun, None)
    wq.update(begun, "q1", status="done")
    first = there(begun).read_bytes()
    os.chdir(tmp_path)
    begun.rename(tmp_path / "old")
    begun.mkdir()
    wq.add(begun, "Now", "b")
    wq.set_budget(begun, 7)
    lines = first + there(begun).read_bytes()
    begun.rename(tmp_path / "older")
    there(begun).parent.mkdir(parents=True)
    there(begun).write_bytes(lines)
    yes(begun, ok=False)
    assert titles(begun) == [] and waits(begun) == [("moved", "moved")]
    says = wq.to_confirm(begun)[0]["says"]
    assert not says.get("others") and not says.get("budget_usd") and not says.get("missing_lines")
    yes(begun, ok=False)
    assert "moved" not in dict(waits(begun))                                    # both refused: a queue of its own
    assert titles(begun) == []


@pytest.mark.parametrize("there_still", [True, False])
def test_a_no_about_a_disk_that_was_away_is_asked_again_when_it_is_back(begun, tmp_path, monkeypatch, there_still):
    real = queuecopy._node
    monkeypatch.setattr(queuecopy, "_node", lambda d: 7 if real(d) else 0)
    monkeypatch.setattr(queuecopy, "_same", lambda a, b: Path(a) == Path(b))
    head_of(begun, node=7)
    os.chdir(tmp_path)
    begun.rename(tmp_path / "unplugged")
    here = tmp_path / "here"
    here.mkdir()
    assert waits(here) == [("moved", "moved")]
    yes(here, ok=False)
    assert waits(here) == []
    (tmp_path / "unplugged").rename(begun)
    if not there_still:
        shutil.rmtree(here)
        assert waits(begun) == [("moved", "moved")]
        yes(begun)
    for _ in range(2):
        assert waits(begun) == [] and titles(begun)[0] == "One" and wq.load(begun)["budget_usd"] == 1.0
        wq.add(begun, "More", "b")


def test_another_spelling_of_the_name_finds_a_marked_copy(begun, tmp_path, monkeypatch):
    head_of(begun, twin=True, root=str(tmp_path / "WORK"))
    os.rename(kept(begun), kept(tmp_path / "WORK"))
    monkeypatch.setattr(queuecopy, "_same", lambda a, b: str(a).lower() == str(b).lower())     # as on a Mac
    monkeypatch.setattr(queuecopy, "_node", lambda d: os.stat(begun).st_ino)
    assert titles(begun) == ["One"] and waits(begun) == []


def test_a_limit_and_a_queue_with_everything_done_are_worth_a_question(begun, tmp_path):
    wq.update(begun, "q1", status="done")
    os.chdir(tmp_path)
    begun.rename(tmp_path / "renamed")
    whole = there(tmp_path / "renamed").read_bytes()
    there(tmp_path / "renamed").unlink()
    assert waits(tmp_path / "renamed") == [("moved", "moved")]                 # the limit is still there
    there(tmp_path / "renamed").write_bytes(whole)
    wq.set_budget(tmp_path / "renamed", None)
    (tmp_path / "renamed").rename(begun)
    lacking(there(begun))
    assert waits(begun) == [("moved", "moved")]                                # it is said to be done, and not here


def test_a_copy_gets_its_name_with_no_other_one_at_it(begun, tmp_path):
    os.chdir(tmp_path)
    with mock.patch.object(queuecopy, "_naming", wraps=queuecopy._naming) as one:
        wq.add(begun, "Two", "b")
        assert not one.called
        begun.rename(tmp_path / "renamed")
        wq.add(tmp_path / "renamed", "Three", "b")
        assert one.called


def test_the_first_event_of_a_copy_is_seen_when_it_comes(root):
    there(root).parent.mkdir(parents=True)
    there(root).write_bytes(b"")
    queuecopy.begin(paths(), root)
    os.utime(queuecopy.folder(paths()), (1, 1))
    assert [one for *_, one in queuecopy._heads(paths())] == [b""]
    wq.add(root, "One", "b")
    os.utime(queuecopy.folder(paths()), (1, 1))
    assert b'"One"' in queuecopy._heads(paths())[0][2]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes with a name")
def test_a_pipe_in_the_place_of_the_queue_file_holds_nothing_up(root):
    there(root).parent.mkdir(parents=True)
    os.mkfifo(there(root))
    real = queuecopy._read

    def read(f, *a):
        assert not f.is_fifo()                                                 # it would wait for ever
        return real(f, *a)
    with mock.patch.object(queuecopy, "_read", read):
        queuecopy.begin(paths(), root)
        wq.add(root, "One", "b")
        assert there(root).is_file() and titles(root) == ["One"] and there(root).read_bytes() == body(root)


def test_a_new_project_whose_queue_file_is_a_link(begun, tmp_path):
    new, target = tmp_path / "new", tmp_path / "target"
    target.write_bytes(b"mine\n")
    there(new).parent.mkdir(parents=True)
    try:
        os.symlink(target, there(new))
    except OSError:
        pytest.skip("no links here")
    wq.add(new, "One", "b")
    assert target.read_bytes() == b"mine\n" and titles(new) == ["One"] and not there(new).is_symlink()


def test_an_answer_about_a_queue_that_changed_does_nothing(begun, tmp_path):
    away = tmp_path / "renamed"
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    was = queuecopy.look(paths(), away).was
    was.lines.pop()
    with pytest.raises(ValueError, match="look again"):
        queuecopy.settle_moved(paths(), away, was, True, b"{}", lambda: None)
    assert waits(away) == [("moved", "moved")]


def test_a_copy_that_cannot_be_read_is_an_error_and_not_left_out(begun, tmp_path, monkeypatch):
    os.chdir(tmp_path)
    begun.rename(tmp_path / "renamed")
    first = kept(begun)
    real = open

    def held(f, *a, **k):
        if Path(f) == first:
            raise PermissionError(errno.EACCES, "in use", str(first))
        return real(f, *a, **k)
    monkeypatch.setattr("builtins.open", held)
    queuecopy._heads_of.clear()
    with pytest.raises(wq.QueueUnreadable, match=first.name):
        wq.load(tmp_path / "renamed", wait=0.1)


def test_only_ccx_s_own_copies_are_looked_at(begun, tmp_path):
    d, head = queuecopy.folder(paths()), kept(begun).read_bytes()
    (d / "queue.jsonl").write_bytes(head)
    (d / f"{'1' * 64}.jsonl").write_bytes(head.replace(b'"ev": "queue"', b'"ev": "other"', 1))
    assert [f for f, _, _ in queuecopy._heads(paths())] == [kept(begun)]


@pytest.mark.parametrize("which", [".ccx", ".ccx/queue"])
def test_a_folder_that_leads_out_of_the_project_is_not_written_through(begun, tmp_path, which):
    other = tmp_path / "other"
    os.rename(begun / which, other)
    try:
        os.symlink(other, begun / which, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    before = {f: f.read_bytes() for f in other.rglob("*") if f.is_file()}
    for write in (lambda: wq.set_budget(begun, 2.0), lambda: wq.add(begun, "Two", "b"), lambda: yes(begun)):
        with pytest.raises(ValueError, match="is a link to another folder"):
            write()
    assert {f: f.read_bytes() for f in other.rglob("*") if f.is_file()} == before
    assert titles(begun) == ["One"] and wq.load(begun)["budget_usd"] == 1.0


@pytest.mark.parametrize("how", ["link", "folder"])
def test_what_is_in_the_way_is_said_on_the_command_line_and_nothing_is_half_done(begun, tmp_path, capsys, how):
    from ccx import queuerules
    wq.update(begun, "q1", run="r0", verdict_run="r1")
    assert wq.settled_run(wq.load(begun)["items"]["q1"]) == "r1"
    if how == "link":
        os.rename(begun / ".ccx", tmp_path / "other")
        try:
            os.symlink(tmp_path / "other", begun / ".ccx", target_is_directory=True)
        except OSError:
            pytest.skip("no links here")
    else:
        there(begun).unlink()
        there(begun).mkdir()
    code, out = ccx(capsys, "add", "Two")
    assert code == 3 and "Nothing was written" in out["error"] and "hint" not in out
    record = {"label": "q:q1", "cwd": str(begun), "run_id": "r1"}
    with pytest.raises(ValueError, match="Nothing was written"):
        queuerules.check_run_verdict(record)                                   # before the verdict on the run is written


def test_a_folder_made_by_someone_else_at_that_moment_is_no_link(tmp_path, monkeypatch):
    real, odd = os.path.realpath, ["\\\\?\\"]           # what Windows puts before a path whose folder appears meanwhile

    def seen(path, **kw):
        return (odd.pop() if odd and str(path).endswith("queue") else "") + real(path, **kw)
    monkeypatch.setattr(os.path, "realpath", seen)
    queuecopy.own_folder(tmp_path)
    assert not odd


def test_a_folder_that_becomes_a_link_at_the_last_moment(begun, tmp_path, monkeypatch):
    real, other = queuecopy.own_folder, tmp_path / "other"
    calls = []

    def swap(root):
        real(root)
        calls.append(1)
        if len(calls) == 1:
            os.rename(begun / ".ccx", other)
            link = begun / ".ccx"
            try:
                os.symlink(other, link, target_is_directory=True)
            except OSError as exc:
                if os.name != "nt" or exc.winerror != 1314:
                    raise
                # Windows without the symbolic link privilege can still redirect a directory.
                import _winapi
                _winapi.CreateJunction(str(other), str(link))
    monkeypatch.setattr(queuecopy, "own_folder", swap)
    before = there(begun).read_bytes()
    try:
        with pytest.raises((ValueError, RuntimeError)):
            wq.set_budget(begun, 2.0)
    except NotImplementedError:
        pytest.skip("no links here")
    assert calls and (begun / ".ccx").samefile(other)
    assert there(begun).read_bytes() == before and wq.load(begun)["budget_usd"] == 1.0


@pytest.mark.parametrize("make", [Path.mkdir, lambda f: os.symlink(f, f), lambda f: os.symlink("nowhere", f)])
def test_something_else_in_the_place_of_the_queue_file(begun, make):
    there(begun).unlink()
    try:
        make(there(begun))
    except OSError:
        pytest.skip("no links here")
    assert titles(begun) == ["One"] and waits(begun) == [("deleted", "deleted")]


@pytest.mark.skipif(os.name == "nt", reason="a lock file that is held cannot be deleted there")
def test_two_writers_whose_lock_in_the_project_was_taken_away(begun):
    """The second one gets in: it still waits for the first, and nothing either wrote is lost."""
    inside, go, out = threading.Event(), threading.Event(), []

    def first():
        with wq._lock(begun) as held:
            inside.set()
            go.wait(5)
            out.append(held())
            wq._append(begun, {"ev": "meta", "note": "first"})
    a = threading.Thread(target=first)
    a.start()
    inside.wait(5)
    (begun / ".ccx" / "queue" / "queue.lock").unlink()
    with mock.patch.object(wq, "_LOCAL", {}):                                  # as another process
        b = threading.Thread(target=wq.set_budget, args=(begun, 3.0))
        b.start()
        b.join(0.5)
        assert b.is_alive() and wq.load(begun)["budget_usd"] == 1.0
        go.set()
        a.join(5)
        b.join(5)
    q = wq.load(begun)
    assert out == [False] and q["budget_usd"] == 3.0 and q["meta"]["note"] == "first" and waits(begun) == []


def test_a_writer_that_waits_too_long_says_so(begun):
    lock = queuecopy.lock_for(paths(), begun)
    with queuecopy.hold(lock, 1, RuntimeError), pytest.raises(wq.LockBusy, match="another ccx is writing"):
        with wq._lock(begun, timeout=0.4):
            pass


def test_a_verdict_reaches_the_piece_when_the_project_s_file_is_gone(begun):
    from ccx import queuerules
    record = {"label": "q:q1", "cwd": str(begun), "run_id": "r1"}
    there(begun).unlink()
    assert queuerules._verdict_queues(record) == [(begun, "q1")]


def test_a_copy_made_in_the_same_tick_is_seen(begun):
    d = queuecopy.folder(paths())
    at = d.stat().st_mtime_ns
    assert len(queuecopy._heads(paths())) == 1
    shutil.copy(kept(begun), d / f"{'0' * 64}.jsonl")
    os.utime(d, ns=(at, at))
    assert len(queuecopy._heads(paths())) == 2


def test_one_folder_by_two_names_has_one_queue(begun, tmp_path, monkeypatch):
    """A disk that takes `Work` and `work` for one name, or a mount: `resolve` does not see it, the folder's number does."""
    real = Path.resolve
    alias = tmp_path / "WORK"
    try:
        os.symlink(begun, alias)
    except OSError:
        pytest.skip("no links here")
    monkeypatch.setattr(Path, "resolve", lambda self, *a: self if self == alias else real(self, *a))
    assert queuecopy.file_for(paths(), alias) != kept(begun)
    assert titles(alias) == ["One"] and wq.load(alias)["budget_usd"] == 1.0
    wq.add(alias, "Two", "b")
    assert titles(begun) == ["One", "Two"] and not queuecopy.file_for(paths(), alias).exists()


def test_a_deleted_queue_file_deletes_nothing(begun, capsys):
    wq.update(begun, "q1", status="failed", cost_usd=0.9)
    shutil.rmtree(there(begun).parent)
    assert titles(begun) == ["One"] and wq.load(begun)["budget_usd"] == 1.0 and wq.spent(wq.load(begun)) == 0.9
    assert waits(begun) == [("deleted", "deleted")] and "ccx q confirm deleted" in ccx(capsys, "ls")[1]
    assert wq.add(begun, "Two", "b")["id"] == "q2"
    assert titles(begun) == ["One", "Two"] and there(begun).read_bytes() == body(begun) and waits(begun) == []


def test_a_deleted_file_without_a_piece_asks_nothing(root):
    wq.set_budget(root, 1.0)
    there(root).unlink()
    assert waits(root) == [] and wq.load(root)["budget_usd"] == 1.0


def test_a_new_queue_after_the_file_was_deleted(begun, capsys, monkeypatch):
    monkeypatch.setattr(onlyperson, "an_ai", lambda: "")            # the person types it, also where an AI runs these tests
    there(begun).unlink()
    out = ccx(capsys, "confirm", "deleted")[1]
    assert out["to_confirm"][0]["says"] == {"pieces": 1, "open": 1, "budget_usd": 1.0, "spent_usd": 0}
    assert ccx(capsys, *out["next"].split()[2:])[0] == 0
    old, = (queuecopy.folder(paths()) / "old").iterdir()
    assert b'"One"' in old.read_bytes() and titles(begun) == [] and wq.load(begun)["budget_usd"] is None
    assert waits(begun) == [] and there(begun).read_bytes() == body(begun)
    assert wq.add(begun, "New", "b")["id"] == "q1" and titles(begun) == ["New"]
    there(begun).unlink()
    out = ccx(capsys, "confirm", "--all", "--ok", "0")[1]
    assert ccx(capsys, *out["next"].split()[2:])[0] == 0
    assert titles(begun) == ["New"] and waits(begun) == [] and there(begun).read_bytes() == body(begun)


# ---- several at once

def test_two_writers_and_a_reader(begun):
    seen, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            seen.append(len(waits(begun)))
    reader = threading.Thread(target=read)
    reader.start()
    writers = [threading.Thread(target=lambda k=k: [wq.add(begun, f"{k}{i}", "b") for i in range(8)]) for k in "ab"]
    for t in writers:
        t.start()
    for t in writers:
        t.join()
    stop.set()
    reader.join()
    assert len(titles(begun)) == 17 and set(seen) == {0} and there(begun).read_bytes() == body(begun)


# ---- ccx q confirm

def ccx(capsys, *args):
    code = cli.main(["q", *args])
    out = capsys.readouterr()
    return code, json.loads(out.out) if out.out.lstrip().startswith("{") else out.out + out.err


def test_the_command_lists_first_and_the_line_it_gives_does_it(begun, capsys):
    put(begun, *FORGED)
    code, out = ccx(capsys, "confirm")
    assert code == 0 and [w["id"] for w in out["to_confirm"]] == ["budget", "q2", "q1"]
    assert out["to_confirm"][1]["title"] == "Extra" and titles(begun) == ["One"]
    code, out = ccx(capsys, "confirm", "2")
    assert ccx(capsys, *out["next"].split()[2:])[0] == 0
    assert titles(begun) == ["One", "Extra"] and [w for w, _ in waits(begun)] == ["budget", "q1"]
    code, out = ccx(capsys, "confirm", "--all", "--ok", "0")
    code, out = ccx(capsys, *out["next"].split()[2:])
    assert code == 0 and [w["id"] for w in out["set_aside"]] == ["budget", "q1"]
    assert waits(begun) == [] and wq.load(begun)["budget_usd"] == 1.0 and there(begun).read_bytes() == body(begun)
    aside = next((queuecopy.folder(paths()) / "set-aside").glob(f"{kept(begun).stem}.*.jsonl")).read_text(encoding="utf-8")
    assert [json.loads(x)["ev"] for x in aside.splitlines()] == ["meta", "update"]
    notes = [json.loads(x).get("confirmed") for x in body(begun).splitlines()]
    assert [n for n in notes if n] == [{"ids": ["q2"], "ok": True, "by": "line"},
                                       {"ids": ["budget", "q1"], "ok": False, "by": "line"}]


def test_a_code_is_for_the_lines_that_were_shown(begun, capsys):
    put(begun, FORGED[1])
    said = ccx(capsys, "confirm")[1]["next"].split()[2:]
    put(begun, {"ev": "update", "id": "q2", "brief": "something else"})
    code, out = ccx(capsys, *said)
    assert code == 1 and "look again" in out["changed"] and titles(begun) == ["One"]
    now = ccx(capsys, "confirm")[1]["next"].split()[-1]
    assert len(now) == 32
    assert "to_confirm" in ccx(capsys, "confirm", "--code", now)[1]            # it has to name what it is for
    assert titles(begun) == ["One"]
    no = ccx(capsys, "confirm", "--all", "--ok", "0")[1]["next"].split()[-1]
    assert ccx(capsys, "confirm", "--all", "--ok", "1", "--code", no)[0] == 1 and titles(begun) == ["One"]


def test_a_piece_with_a_number_that_is_in_use_is_not_taken_over(begun, capsys):
    put(begun, {"ev": "add", "id": "q1", "title": "Instead", "brief": "x", "deps": [], "depth": 0})
    assert waits(begun) == [("q1", "piece")]
    with pytest.raises(ValueError, match="more than one piece of that number"):
        yes(begun)
    assert titles(begun) == ["One"]
    yes(begun, ok=False)
    assert waits(begun) == [] and titles(begun) == ["One"]


def test_what_is_shown_is_what_there_would_be(begun):
    put(begun, {"ev": "add", "id": "q2", "title": "Look", "brief": "b", "mode": "read", "deps": [], "depth": 0},
        {"ev": "update", "id": "q2", "mode": "write"}, {"ev": "update", "id": "q1", "status": "done", "brief": "b"},
        {"ev": "meta", "budget_usd": 3}, {"ev": "meta", "budget_usd": 9})
    piece, change, budget = wq.to_confirm(begun)
    assert piece["says"] == {"brief": "b", "mode": "write"} and piece["title"] == "Look"
    assert change["says"] == {"status": "done"} and budget["says"] == {"budget_usd": 9}
    yes(begun)
    q = wq.load(begun)
    assert (q["items"]["q2"]["mode"], q["items"]["q1"]["status"], q["budget_usd"]) == ("write", "done", 9)


@pytest.mark.parametrize("wrong, said", [
    ({"deps": None}, "deps"), ({"title": 5}, "title"), ({"brief": None}, "brief"), ({"depth": "0"}, "depth"),
    ({"depth": True}, "depth"), ({"deps": ["q7"]}, "q7"), ({"parent": "q2"}, "q2"), ({"status": "odd"}, "status"),
    ({"files": [1]}, "files"), ({"questions": ["x"]}, "questions"), ({"budget_usd": "5"}, "budget_usd"),
    ({"budget_usd": -5}, "budget_usd"), ({"cost_usd": -0.5}, "cost_usd"),
    ({"max_usd": "0.5 dollars"}, "max_usd"), ({"max_usd": -1}, "max_usd"), ({"cap_hit": "x"}, "cap_hit"),
    ({"cap_hit": {"said": 5}}, "cap_hit"), ({"cap_hit": {"said": "s", "usd": "x"}}, "cap_hit"),
    ({"check": 5}, "check"), ({"deps": ["q2"]}, "added after it"),
    ({"questions": [{"id": "q2.1", "question": "?"}]}, "questions"),
    ({"questions": [{"id": "q2.1", "question": "?", "options": [], "answer": 5}]}, "questions"),
    ({"questions": {}}, "questions"), ({"left_branches": ["x"]}, "left_branches"),
    ({"left_branches": [{}]}, "left_branches"),
    ({"left_branches": [{"id": "q2", "status": "failed", "worktree": "/w", "run": 5}]}, "left_branches")])
def test_a_line_that_would_stop_the_queue_s_commands_is_not_taken_over(begun, wrong, said):
    put(begun, {**FORGED[1], **wrong})
    assert said in str(wq.to_confirm(begun)[0]["says"]) or said in ("title", "q7", "q2", "status", "added after it")
    before = body(begun)
    with pytest.raises(ValueError, match=f"q2 cannot be taken over.*{said}"):
        yes(begun)
    assert body(begun) == before and titles(begun) == ["One"]
    yes(begun, ok=False)
    assert waits(begun) == []


def test_every_field_that_ccx_itself_writes_can_be_taken_over(begun):
    left = {"id": "q2", "status": "failed", "branch": None, "worktree": "/w", "run": None, "why": None, "previous": True}
    put(begun, {**FORGED[1], "deps": ["q1"], "parent": "q1", "left_branches": [left], "budget_usd": 2, "minutes": 5,
                "max_usd": 0.5, "cap_hit": {"said": "used up", "day": False, "usd": 1.5},
                "check": {"changed_only": ["a.py"]}, "worktree": None, "questions": [
                    {"id": "q2.1", "question": "?", "options": ["a"], "answer": "a"},
                    {"id": "q2.2", "question": "?", "options": []}]})
    yes(begun)
    assert titles(begun) == ["One", "Extra"] and wq.unfinished(wq.load(begun)) == [left]


def test_a_circle_is_not_taken_over(begun):
    put(begun, {**FORGED[1], "deps": ["q3"]}, {**FORGED[1], "id": "q3", "deps": ["q2"]})
    with pytest.raises(ValueError, match="added after it .q3."):
        yes(begun)
    assert titles(begun) == ["One"]


def test_a_change_or_a_limit_that_makes_no_sense_neither(begun):
    put(begun, {"ev": "update", "id": "q1", "files": "a.py"}, {"ev": "meta", "budget_usd": "5"})
    for one, said in (("q1", "files"), ("budget", "amount")):
        with pytest.raises(ValueError, match=said):
            yes(begun, one)
    assert wq.load(begun)["budget_usd"] == 1.0


def test_a_change_to_a_piece_of_an_old_ccx_is_judged_by_what_it_changes(root):
    old_queue(root)                                                            # its piece has no `depth`
    wq.set_budget(root, 1.0)
    put(root, {"ev": "update", "id": "q1", "mode": "read"})
    yes(root, "q1")
    assert wq.load(root)["items"]["q1"]["mode"] == "read"


def test_a_piece_and_the_one_it_waits_for_go_together(begun):
    put(begun, FORGED[1], {**FORGED[1], "id": "q3", "deps": ["q2"]})
    with pytest.raises(ValueError, match="take that one over first"):
        yes(begun, "q3")
    yes(begun)
    assert titles(begun) == ["One", "Extra", "Extra"]


def test_two_pieces_of_one_number_are_not_taken_over(begun):
    put(begun, {**FORGED[1], "mode": "read"}, FORGED[1])
    with pytest.raises(ValueError, match="more than one piece of that number"):
        yes(begun)
    assert titles(begun) == ["One"]


def test_one_set_aside_the_other_still_waits(begun):
    put(begun, FORGED[1], {**FORGED[1], "id": "q3"})
    yes(begun, "q2", ok=False)
    assert waits(begun) == [("q3", "piece")] and titles(begun) == ["One"]


def test_a_line_nested_without_end_stops_nothing(begun, capsys):
    deep = "[" * 600 + "]" * 600
    with there(begun).open("ab") as f:
        f.write(f'{{"ev": "add", "id": "q900", "ts": 1, "title": "x", "junk": {deep}}}\n'.encode())
    put(begun, FORGED[1])
    assert waits(begun) == [("q2", "piece")] and ccx(capsys, "ls")[0] == ccx(capsys, "confirm")[0] == 0
    assert "ccx q confirm" in wq.unfinished_line(begun)
    yes(begun, ok=False)
    assert waits(begun) == [] and wq.add(begun, "Two", "b")["id"] == "q2"


def test_lines_that_stay_in_a_file_that_is_in_use_are_said(begun):
    put(begun, FORGED[1])
    code = wq.confirm(begun, [], ok=False)["code"]
    real = queuecopy._replace

    def busy(f, data):
        if f == there(begun):
            raise PermissionError(13, "in use")
        real(f, data)
    with mock.patch.object(queuecopy, "_replace", busy):
        assert "still in it" in wq.confirm(begun, [], ok=False, code=code)["note"]
    assert waits(begun) == [("q2", "piece")] and "note" not in yes(begun, ok=False)


def test_half_a_character_stops_nothing(begun, capsys):
    there(begun).open("ab").write(b'{"ev": "add", "id": "q2", "title": "\\ud800", "brief": "b", "deps": [], "ts": 1}\n')
    put(begun, {**FORGED[1], "id": "q3"})
    assert waits(begun) == [("q3", "piece")] and ccx(capsys, "confirm")[0] == 0 and ccx(capsys, "ls", "--long")[0] == 0


def test_what_cannot_be_seen_is_shown_as_its_number(begun):
    put(begun, {**FORGED[1], "title": "a\u202eb\u200b", "brief": "好\n\x1b[2K", "files": ["x\u2066"]})
    row = wq.to_confirm(begun)[0]
    assert (row["title"], row["says"]["brief"]) == ("a\\u202eb\\u200b", "好\n\\u001b[2K")
    assert row["says"]["files"] == ["x\\u2066"]


def test_a_new_title_is_shown_beside_the_old_one(begun):
    put(begun, {"ev": "update", "id": "q1", "title": "Other"})
    assert wq.to_confirm(begun) == [{"id": "q1", "what": "change", "title": "One", "says": {"title": "Other"}}]


def test_a_number_out_of_line_moves_no_number(begun):
    put(begun, {**FORGED[1], "id": "q999999"}, {**FORGED[1], "id": "q1000000"})
    assert waits(begun) == [("q999999", "piece")] and wq.add(begun, "Two", "b")["id"] == "q2"


def test_the_start_of_a_session_says_it(begun):
    queuecopy.begin(paths())
    assert "ccx q confirm" not in wq.unfinished_line(begun)
    put(begun, *FORGED)
    assert "ccx q confirm" in wq.unfinished_line(begun)


def test_a_file_that_is_held_at_the_second_look_stops_no_handoff(begun, monkeypatch):
    monkeypatch.setattr(wq, "to_confirm", mock.Mock(side_effect=wq.QueueUnreadable("held")))
    assert "One" not in wq.unfinished_line(begun) and wq.unfinished_line(begun)


def test_the_start_of_a_session_says_it_when_nothing_else_is_open(root):
    wq.set_budget(root, 1.0)
    put(root, FORGED[1])
    assert "ccx q confirm" in wq.unfinished_line(root)


def test_not_from_a_job_of_ccx(begun, capsys, monkeypatch):
    put(begun, *FORGED)
    monkeypatch.setenv("CCX_ROLE", "subagent")
    code, out = ccx(capsys, "confirm")
    assert code == 3 and "only the person or the lead" in out["error"]
    said = wq.confirm(begun, ())["code"]
    assert ccx(capsys, "confirm", "--all", "--code", said)[0] == 3 and titles(begun) == ["One"]


def test_what_is_no_piece_or_would_do_nothing_is_not_asked_about(begun):
    put(begun, {"ev": "add", "id": "../x", "title": "a"}, {"ev": "update", "id": "q77", "status": "done"},
        {"ev": "meta", "title": "b"}, {"ev": "queue", "fmt": 1}, {"ev": "nothing"})
    assert waits(begun) == [] and titles(begun) == ["One"]


def test_q_ls_says_it_in_a_line_and_with_long_in_fields(begun, capsys):
    assert "confirm" not in ccx(capsys, "ls")[1]
    put(begun, *FORGED)
    assert "to confirm: budget, q2, q1" in ccx(capsys, "ls")[1] and "to confirm:" in ccx(capsys, "tree")[1]
    assert [w["id"] for w in ccx(capsys, "ls", "--long")[1]["to_confirm"]["items"]] == ["budget", "q2", "q1"]


def test_nothing_of_it_is_started(begun, capsys):
    put(begun, *FORGED)
    q = wq.load(begun)
    assert [x["id"] for x in wq.ready(q)] == ["q1"]


def test_the_line_it_gives_names_the_folder_it_is_about(begun, tmp_path, capsys):
    import shlex
    put(begun, FORGED[1])
    os.chdir(tmp_path)
    out = ccx(capsys, "confirm", "--cwd", str(begun))[1]
    assert f'--cwd "{begun}"' in out["next"] and f'--cwd "{begun}"' in out["else"]
    assert ccx(capsys, *shlex.split(out["next"].replace("\\", "/"))[2:])[0] == 0 and titles(begun) == ["One", "Extra"]


# ---- told where the person looks

def asks(root=None):
    rows, bad = waiting.asks(paths(), root)
    assert bad == 0
    return [x for x in rows if x["kind"] == "queue"]


def test_what_waits_is_in_the_one_list_with_the_line_to_type(begun, capsys):
    before = waitcount.recount(paths())[0]
    assert asks() == asks(begun) == []
    put(begun, *FORGED[:2])
    [row] = asks()
    assert asks(begun) == [row] and row["need"] == "queue_lines" and row["title"] == "budget, q2 Extra"
    assert row["cmd"] == f'ccx q confirm --cwd "{begun}"' and row["root"] == begun
    assert cli.main(["q", "confirm", "--cwd", str(begun)]) == 0
    assert len(json.loads(capsys.readouterr().out)["to_confirm"]) == 2 and asks()
    assert waitcount.recount(paths())[0] == before + 1
    card = now.render(now.collect(paths(), begun, offline=True), True)
    assert "budget, q2 Extra" in card and row["cmd"] in card
    yes(begun)
    assert asks() == [] and waitcount.recount(paths())[0] == before


def test_a_queue_nobody_can_read_is_counted_once(begun):
    f = queuecopy.file_for(paths(), begun)
    f.rename(f.with_name("kept"))
    f.mkdir()
    assert waiting.asks(paths()) == waiting.asks(paths(), begun) == ([], 1)
    assert waiting.asks(paths(), None, (), {f}) == waiting.asks(paths(), begun, (), {f}) == ([], 0)


def test_a_queue_a_page_read_the_last_time_only_is_still_counted(begun):
    f, run = queuecopy.file_for(paths(), begun), paths().runs / "r1"
    f.rename(f.with_name("kept"))
    f.mkdir()
    run.mkdir(parents=True)
    ledger.write_record(run, {"run_id": "r1", "cwd": str(begun), "to": "codex", "mode": "read", "state": "finished",
                              "ts": time.time(), "ok": True, "result": {"status": "done"}, "attempts": []})
    desk = workbench.Desk(paths(), None, 7)
    assert desk.snapshot()["incomplete"] == 1 and f in desk.reader.shut
    os.utime(run / "run.json", (1, 1))                                         # the page looks no longer at its folder
    assert desk.snapshot()["incomplete"] == 1 == workbench.Desk(paths(), None, 7).snapshot()["incomplete"]


def test_a_copy_of_the_wrong_form_hides_no_other(begun, monkeypatch):
    put(begun, FORGED[1])
    other = begun.parent / "other"
    other.mkdir()
    wq.add(other, "One", "b")
    put(other, FORGED[1])
    real = queuecopy.look

    def look(p, root, *a, **k):
        if root == other:
            raise TypeError("a number where a list goes")
        return real(p, root, *a, **k)
    monkeypatch.setattr(queuecopy, "look", look)
    rows, bad = waiting.asks(paths())
    assert [x["root"] for x in rows] == [begun] and bad == 1


def test_a_queue_that_may_be_of_a_moved_folder_is_told_there(begun, tmp_path):
    away = tmp_path / "renamed"
    os.chdir(tmp_path)
    begun.rename(away)
    lacking(there(away))
    [row] = asks(away)
    assert row["need"] == "queue_moved" and str(begun) in row["title"] and str(away) in row["cmd"]


def test_a_deleted_file_waits_for_nobody_and_another_project_s_queue_is_not_told_here(begun, tmp_path):
    put(begun, FORGED[1])
    mine = tmp_path / "mine"
    mine.mkdir()
    assert asks(mine) == [] and len(asks()) == 1
    there(begun).unlink()
    assert waits(begun) == [("deleted", "deleted")] and asks() == []


def test_a_project_in_the_catalog_that_came_with_a_queue_is_told(begun, tmp_path):
    came = tmp_path / "came"
    came.mkdir()
    put(came, FORGED[1])
    projects.save(paths(), {"projects": [{"path": str(came), "name": "came"}]})
    assert [x["root"] for x in asks()] == [came]


def test_a_project_that_never_had_a_queue_is_not_asked_about(begun, tmp_path, monkeypatch):
    """Its folder can have the number on the disk that a deleted one had."""
    new, number = tmp_path / "new", queuecopy._node(begun)
    os.chdir(tmp_path)
    shutil.rmtree(begun)
    new.mkdir()
    projects.save(paths(), {"projects": [{"path": str(new), "name": "new"}]})
    monkeypatch.setattr(queuecopy, "_node", lambda r: number if Path(r) == new else 0)
    assert waits(new) == [("moved", "moved")] and asks() == []


@pytest.mark.parametrize("main, own", [(True, False), (True, True), (False, False)])
def test_a_worktree_is_told_only_when_ccx_q_goes_by_its_own_queue(root, tmp_path, main, own, capsys):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)
    tree = tmp_path / "tree"
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "i")
    git("worktree", "add", "-q", str(tree))
    for folder, there_is in ((root, main), (tree, own)):
        (folder / ".ccx").mkdir()
        if there_is:
            (folder / ".ccx" / "context.md").write_text("x", encoding="utf-8")
    queuecopy.begin(paths())
    put(tree, FORGED[1])
    projects.save(paths(), {"projects": [{"path": str(tree), "name": "tree"}]})
    told = own or not main
    assert [x["root"] for x in asks()] == [x["root"] for x in asks(tree)] == [tree] * told
    assert bool(ccx(capsys, "confirm", "--cwd", str(tree))[1]["to_confirm"]) == told           # what the line shows


def test_a_copy_that_is_refused_hides_no_other(begun, tmp_path, monkeypatch):
    put(begun, FORGED[1])
    other_one, real = kept(other(tmp_path)), queuecopy._first
    calls = []

    def first(f, wait):
        if f == other_one:
            calls.append(f)
            raise PermissionError("in use")
        return real(f, wait)
    monkeypatch.setattr(queuecopy, "_first", first)
    rows, bad = waiting.asks(paths())
    assert [x["root"] for x in rows] == [begun] and bad == 1 and calls


def test_a_settled_queue_is_not_in_the_next_start_s_count(begun, capsys):
    put(begun, FORGED[1])
    before = waitcount.waiting_count(paths())[0]
    ccx(capsys, *ccx(capsys, "confirm", "--all")[1]["next"].split()[2:])
    assert waits(begun) == [] and waitcount.waiting_count(paths())[0] == before - 1


def test_a_queue_that_cannot_be_read_is_counted_and_hides_no_other(begun, tmp_path, monkeypatch):
    put(begun, FORGED[1])
    real = wq.to_confirm
    other_one = other(tmp_path)
    monkeypatch.setattr(wq, "to_confirm", lambda r, wait: refuse_one() if r == other_one else real(r, wait))

    def refuse_one():
        raise PermissionError("in use")
    rows, bad = waiting.asks(paths())
    assert [x["root"] for x in rows] == [begun] and bad == 1


@pytest.mark.skipif(os.name == "nt", reason="no such name on Windows")
@pytest.mark.parametrize("name", ['odd "$(x)" name', "my\u3000project", "ends\\", "two\\\\of them"])
def test_a_folder_whose_name_cannot_be_copied_safely_gets_no_line_to_type(begun, tmp_path, name):
    odd = tmp_path / name
    odd.mkdir()
    put(odd, FORGED[1])
    [row] = asks(odd)
    assert row["cmd"] is None and row["need"] == "queue_other"
