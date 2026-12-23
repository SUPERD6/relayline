"""#1634, #1640: a run record that is there and cannot be read must not let `ccx archive` put away a session that may be in
use, and `ccx repair` says what it could not look at. Made-up records in a temp hub; the Codex call is replaced."""
import json
import time
from unittest import mock

import pytest

from ccx import archive, ledger, ledger_repair
from ccx.config import Paths
from ccx.usage import usage_dict
from test_run_record_readers_1566 import FOREVER, age, closed_folder, record_of, refused, write


@pytest.fixture
def hub(tmp_path):
    """Run `old` has finished in session s1; run `new` goes on in it now."""
    p = Paths(tmp_path / "hub")
    for rid, sid in (("old", "s1"), ("other", "s2")):
        rec = {"run_id": rid, "ts": 1, "state": "finished", "to": "codex", "session_id": sid,
               "attempts": [{"agent": "codex", "session_id": sid}]}
        write(p, rid, rec)
        ledger.append(p, rec)
        age(p, rid, "run.json")
    write(p, "new", {"state": "running", "to": "codex", "session_id": "s1", "attempts": []})
    (p.runs / "new" / "beat").write_text(str(time.time()), encoding="utf-8")
    return p


@pytest.fixture
def archived(monkeypatch):
    calls = []
    monkeypatch.setattr(archive, "_codex", lambda what, sid: calls.append((what, sid)) or (True, "ok"))
    return calls


def test_a_session_in_use_is_left_alone_and_the_others_are_archived(hub, archived):
    archive.archive(hub, None, apply=True)
    assert archived == [("archive", "s2")]


@pytest.mark.parametrize("how", ["refused", "closed folder", "damaged", "not an object"])
def test_nothing_is_archived_while_a_run_at_work_cannot_be_read(hub, archived, how):
    f = record_of(hub, "new")
    if how in ("damaged", "not an object"):
        f.write_text("{" if how == "damaged" else "[]", encoding="utf-8")
    block = (refused(f, FOREVER) if how == "refused" else closed_folder(f.parent) if how == "closed folder" else
             mock.patch("ccx.ledger.time.sleep"))
    with block:
        out = archive.archive(hub, None, apply=True)
    assert archived == [] and out["archived"] == 0 and out["failed"] == []
    assert {r["run_id"] for r in out["sessions"]} == {"old", "other"}
    assert all("the record of run new cannot be read" in r["action"] for r in out["sessions"])
    assert out["unreadable_runs"] == ["new"]
    f.write_text(json.dumps({"run_id": "new", "state": "finished", "session_id": "s1", "attempts": []}), encoding="utf-8")
    archive.archive(hub, None, apply=True)              # nothing was settled meanwhile
    assert sorted(archived) == [("archive", "s1"), ("archive", "s2")]


def test_a_record_refused_for_a_moment_is_waited_for(hub, archived):
    with refused(record_of(hub, "new")):
        archive.archive(hub, None, apply=True)
    assert archived == [("archive", "s2")]


def test_a_record_read_on_the_second_look_counts_with_its_session(hub, archived, monkeypatch):
    """No sign of life when it was looked at first (so not "may be at work"), and running all the same."""
    from ccx import recover
    real = recover._look_for_undo
    monkeypatch.setattr(recover, "_look_for_undo",
                        lambda d, patience: (None, False) if d.name == "new" else real(d, patience))
    out = archive.archive(hub, None, apply=True)
    assert archived == [("archive", "s2")] and "unreadable_runs" not in out


def test_an_old_record_that_stays_unreadable_does_not_stop_archiving_for_good(hub, archived):
    age(hub, "new", "run.json", "beat")
    with refused(record_of(hub, "new"), FOREVER):
        out = archive.archive(hub, None, apply=True)
    assert sorted(archived) == [("archive", "s1"), ("archive", "s2")]
    assert out["unreadable_runs"] == ["new"]            # done without knowing it, and said


def test_many_finished_runs_that_cannot_be_read_share_one_wait(hub, archived):
    """The archive lock is held meanwhile; a resume gives up on it after 60 seconds and goes on without."""
    write(hub, "new", {"state": "finished", "attempts": []})
    many = [f"old{n:02}" for n in range(30)]
    for rid in many:
        rec = {"run_id": rid, "ts": 1, "state": "finished", "to": "codex", "session_id": rid,
               "attempts": [{"agent": "codex", "session_id": rid}]}
        write(hub, rid, rec)
        ledger.append(hub, rec)
        age(hub, rid, "run.json")
    with refused({record_of(hub, rid) for rid in many}, FOREVER) as seen:
        out = archive.archive(hub, None, apply=True)
    assert seen.waited < 7 and sorted(archived) == [("archive", "s1"), ("archive", "s2")]
    assert out["unreadable_runs"] == many


def test_what_an_old_failure_row_leaves_open_shares_that_wait_too(hub):
    """A row from before `failed_agents` names no tool: the run's record is asked, under the same lock."""
    many = [f"old{n:02}" for n in range(10)]
    for rid in many:
        write(hub, rid, {"state": "finished", "attempts": [{"agent": "codex", "session_id": rid}]})
    state = archive._ArchiveState(hub)
    state.legacy_failures = {rid: {rid} for rid in many}
    one = ledger.Patience()
    with refused({record_of(hub, rid) for rid in many}, FOREVER) as seen:
        assert all(state.tried(hub, ("dsh", rid), one) for rid in many)       # not known: it is tried again
    assert seen.waited < 4
    assert not state.tried(hub, ("dsh", "old00"), one) and state.tried(hub, ("codex", "old00"), one)


def test_a_run_asked_for_by_name_that_cannot_be_read_is_a_failure(hub, archived):
    with refused(record_of(hub, "other"), FOREVER):
        assert archive.archive(hub, ["other"])["failed"] == []
        out = archive.archive(hub, ["other"], apply=True)
    assert archived == [] and [r["run_id"] for r in out["failed"]] == ["other"]


def test_a_record_with_odd_fields_does_not_stop_the_others(hub, archived):
    write(hub, "new", {"state": "running", "session_id": ["s1"], "attempts": [{"session_id": {}}]})
    write(hub, "old", {"state": "finished", "to": {}, "attempts": [
        {"session_id": "s1"}, {"agent": ["codex"], "session_id": "s3"}, {"agent": "codex", "session_id": ["x"]}]})
    out = archive.archive(hub, None, apply=True)
    assert archived == [("archive", "s2")] and out["failed"] == []


def test_a_finished_run_whose_own_record_cannot_be_read_is_named_and_the_rest_goes_on(hub, archived):
    write(hub, "new", {"state": "finished", "attempts": []})
    with refused(record_of(hub, "old"), FOREVER):
        out = archive.archive(hub, None, apply=True)
    assert archived == [("archive", "s2")]
    assert [r["action"] for r in out["sessions"] if r["run_id"] == "old"] == [ledger.cannot_read("old") + ": left alone"]


# ---- ccx repair

@pytest.fixture
def codex_runs(tmp_path):
    """Three runs of one Codex session, each written with the session's running total, as before the recount."""
    p = Paths(tmp_path / "hub")
    for n, total in enumerate((100, 250, 400), 1):
        rec = {"run_id": f"r{n}", "ts": n, "to": "codex", "attempts": [
            {"agent": "codex", "model": "gpt-6.1-sol", "session_id": "s", "seconds": 1, "ae_usd": 0.1,
             "usage": usage_dict(fresh=total)}]}
        write(p, f"r{n}", rec)
        ledger.append(p, rec)
    return p


def files(p):
    return [f.read_bytes() for f in (p.ledger, *(record_of(p, f"r{n}") for n in (1, 2, 3)))]


def test_repair_sees_a_run_folder_closed_to_this_user(codex_runs):
    p, before = codex_runs, files(codex_runs)
    with closed_folder(p.runs / "r2"):
        dry = ledger_repair.repair(p)
        assert dry["unreadable_runs"] == ["r2"] and "too high" in dry["note"]       # r3 is not charged less for r2
        out = ledger_repair.repair(p, apply=True)
    assert out["applied"] is False and out["unreadable_runs"] == ["r2"] and files(p) == before


def test_repair_does_not_say_nothing_to_fix_when_it_cannot_tell(tmp_path):
    p = Paths(tmp_path / "hub")
    write(p, "r1", {"ts": 1, "attempts": []})
    write(p, "r2", {"ts": 2, "attempts": []})
    with refused(record_of(p, "r1"), FOREVER):
        out = ledger_repair.repair(p, apply=True)
    assert out["applied"] is False and out["locked"] and "nothing to fix" not in out["note"]
    for damaged in ("{", "[]"):
        record_of(p, "r1").write_text(damaged, encoding="utf-8")
        out = ledger_repair.repair(p, apply=True)              # damaged for good: said, and no reason to try again
        assert "locked" not in out and "nothing to fix in the records that can be read" in out["note"]
    record_of(p, "r1").unlink()
    assert ledger_repair.repair(p, apply=True)["note"] == "nothing to fix"


def test_repair_counts_the_bad_ledger_lines_also_when_a_record_stops_it(codex_runs):
    p = codex_runs
    with open(p.ledger, "a", encoding="utf-8") as f:
        f.write("{broken\n")
    with refused(record_of(p, "r2"), FOREVER):
        out = ledger_repair.repair(p, apply=True)
    assert out["locked"] and out["unreadable_lines"] == 1
