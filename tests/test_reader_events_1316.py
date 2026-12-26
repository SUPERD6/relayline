"""Read-only assistant polls and explicit, private receipts (#1316). Only synthetic local evidence."""
import json
import os
import tempfile

import pytest

from ccx import cli, desk_seen, jsonfile, ledger, oslock, runners, ui, viewdata, workbench
from ccx.config import paths
from test_workbench import _files, _run


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-one")
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    return paths()


def poll(capsys, *args, reader="listener", code=0):
    name = ["--reader", reader] if reader is not None else []
    result = cli.main(["ui", "--changes", *name, *args])
    output = capsys.readouterr()
    assert result == code, output
    return json.loads(output.out)


def by_id(out):
    return {r["run_id"]: r for r in out["changes"]}


def rewrite(hub, rid, **updates):
    ledger.write_record(hub.runs / rid, {**ledger.load_run(hub, rid), **updates})


def test_cold_poll_does_not_probe_temp_or_touch_the_person(tmp_path, hub, monkeypatch, capsys):
    _run(hub, tmp_path / "a", "live", state="running", result=None)
    poll(capsys, "--seen", reader=None)
    before = _files(tmp_path)
    with monkeypatch.context() as m:
        m.setenv("TMPDIR", str(tmp_path))
        m.setattr(tempfile, "tempdir", None)
        m.setattr(tempfile, "_get_default_tempdir", lambda: pytest.fail("tempfile writes a probe file"))
        m.setattr(oslock, "take", lambda *a: pytest.fail("a poll must never take a writer lock"))
        output = poll(capsys)
    assert output["baseline"] == "none" and output["changes"][0]["state"] == "running"
    assert before == _files(tmp_path)
    assert poll(capsys, reader=None)["total"] == 0


def test_cold_poll_still_filters_scratch_projects(tmp_path, hub, monkeypatch, capsys):
    _run(hub, tmp_path / "work", "real")
    _run(hub, tmp_path / "scratch" / "a", "scratch")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "scratch"))
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert set(by_id(poll(capsys))) == {"real"}


def test_personal_cold_poll_skips_temp_probe_and_still_filters_scratch(tmp_path, hub, monkeypatch, capsys):
    _run(hub, tmp_path / "work", "real")
    _run(hub, tmp_path / "scratch" / "a", "scratch")
    before = _files(tmp_path)
    with monkeypatch.context() as m:
        m.setenv("TMPDIR", str(tmp_path / "scratch"))
        m.setattr(tempfile, "tempdir", None)
        m.setattr(tempfile, "_get_default_tempdir", lambda: pytest.fail("tempfile writes a probe file"))
        assert set(by_id(poll(capsys, reader=None))) == {"real"}
    assert _files(tmp_path) == before


@pytest.mark.parametrize("reader,operation", [(None, "seen"), ("listener", "seen"), ("listener", "ack")])
def test_following_the_page_hint_after_marking_never_skips_news(tmp_path, hub, capsys, reader, operation):
    for i in range(3):
        _run(hub, tmp_path / "work", f"run{i}", ts=1000 - i)
    page = poll(capsys, "--limit", "2", reader=reader)
    assert page["next_offset"] == 2 and "--offset 2" in page["note"]
    args = ["--seen"] if operation == "seen" else ["--ack", page["changes"][0]["event_id"]]
    result = poll(capsys, "--limit", "2", *args, reader=reader)
    assert result["marked"] and result["total"] == 3 and result["remaining"] == 1
    following = poll(capsys, "--limit", "2", "--offset", str(result["next_offset"]), reader=reader)
    assert set(by_id(following)) == ({"run2"} if operation == "seen" else {"run1", "run2"})
    assert "--offset 0" in result["note"] and "--offset 2" not in result["note"]


def test_personal_empty_page_with_news_keeps_the_existing_baseline(tmp_path, hub, capsys):
    for i in range(3):
        _run(hub, tmp_path / "work", f"run{i}", ts=1000 - i)
    assert poll(capsys, "--limit", "1", "--seen", reader=None)["marked"]
    before = _files(tmp_path)
    empty = poll(capsys, "--offset", "10", "--seen", reader=None)
    assert empty["baseline"] == "ok" and empty["changes"] == [] and empty["total"] == 2
    assert not empty["marked"] and empty["next_offset"] == 0 and "--offset 0" in empty["note"]
    assert before == _files(tmp_path)
    again = poll(capsys, "--offset", str(empty["next_offset"]), reader=None)
    assert set(by_id(again)) == {"run1", "run2"}


def test_partial_pages_retries_and_other_scopes_are_independent(tmp_path, hub, monkeypatch, capsys):
    for i in range(12):
        _run(hub, tmp_path / "a", f"run{i}", ts=1000 - i)
    _run(hub, tmp_path / "b", "other", ts=1)
    here = ("--project", str(tmp_path / "a"))
    assert not poll(capsys, *here, "--seen", "--offset", "100")["marked"]
    first = poll(capsys, *here)
    assert first["total"] == 12 and first["more"] and first["remaining"] == 2
    last = poll(capsys, *here, "--offset", str(first["next_offset"]))
    event = last["changes"][0]["event_id"]
    for _ in range(2):
        assert poll(capsys, *here, "--ack", event)["marked"]
    page = poll(capsys, *here, "--seen", "--offset", "1", "--limit", "9")
    assert page["marked"] and set(by_id(page)) == {f"run{i}" for i in range(1, 10)}
    assert set(by_id(poll(capsys))) == {"run0", "run11", "other"}
    assert poll(capsys, "--limit", "0", "--seen")["marked"]
    assert poll(capsys)["total"] == 0 and poll(capsys, reader=None)["total"] == 13
    assert poll(capsys, reader="Listener")["total"] == 13
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-two")
    assert poll(capsys)["total"] == 13


def test_heartbeat_is_not_an_event_and_a_late_ack_cannot_hide_completion(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "live", state="running", result=None)
    old = by_id(poll(capsys))["live"]["event_id"]
    (hub.runs / "live" / "beat").write_text("1", encoding="utf-8")
    rewrite(hub, "live", note="irrelevant")
    assert by_id(poll(capsys, "--seen"))["live"]["event_id"] == old
    assert poll(capsys)["total"] == 0
    rewrite(hub, "live", state="finished", result={"status": "done"})
    event = by_id(poll(capsys))["live"]
    assert event["state"] == "said_done" and event["event_id"] != old
    before = _files(tmp_path)
    late = poll(capsys, "--ack", old, code=1)
    assert not late["marked"] and late["mark_error"] and _files(tmp_path) == before
    assert by_id(poll(capsys, "--seen"))["live"] == event
    rewrite(hub, "live", review={"verdict": "pass", "independent": True})
    checked = by_id(poll(capsys))["live"]
    assert checked["state"] == "checked" and checked["event_id"] != event["event_id"]


def test_two_writers_ack_different_rows_without_losing_the_first(tmp_path, hub, monkeypatch, capsys):
    for rid in ("one", "two", "three"):
        _run(hub, tmp_path / "a", rid)
    items = by_id(poll(capsys))
    take = oslock.take

    def interleave(*args, **kwargs):
        monkeypatch.setattr(oslock, "take", take)
        assert poll(capsys, "--ack", items["two"]["event_id"])["marked"]
        return take(*args, **kwargs)

    monkeypatch.setattr(oslock, "take", interleave)
    assert poll(capsys, "--ack", items["one"]["event_id"])["marked"]
    assert set(by_id(poll(capsys))) == {"three"}


def test_a_slow_writer_cannot_overwrite_a_newer_receipt(tmp_path, hub, monkeypatch, capsys):
    _run(hub, tmp_path / "a", "target")
    first = by_id(poll(capsys))["target"]["event_id"]
    collect = workbench.collect

    def newer_receipt(*args, **kwargs):
        snapshot = collect(*args, **kwargs)
        monkeypatch.setattr(workbench, "collect", collect)
        rewrite(hub, "target", check={"passed": True})
        assert poll(capsys, "--seen")["marked"]
        return snapshot

    monkeypatch.setattr(workbench, "collect", newer_receipt)
    assert not poll(capsys, "--ack", first, code=1)["marked"]
    assert poll(capsys)["total"] == 0


def test_non_lead_agent_and_non_unicode_text_are_safe_to_report(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "run", to="gemini")
    folder = tmp_path / "a" / ".ccx"
    folder.mkdir(exist_ok=True)
    message = {"id": 1, "thread": "a", "from": "claude", "to": "all", "text": "@person " + chr(0xd800)}
    (folder / "board.jsonl").write_text(json.dumps(message) + "\n", encoding="utf-8")
    rows = by_id(poll(capsys))
    assert rows["run"]["agent"] == "gemini"
    assert rows[None]["question"].startswith("@person")


@pytest.mark.parametrize("failure", ["lock", "write"])
def test_no_receipt_on_failure_and_list_still_returned(tmp_path, hub, monkeypatch, capsys, failure):
    _run(hub, tmp_path / "a", "first")
    assert poll(capsys, "--seen")["marked"]
    _run(hub, tmp_path / "a", "second")

    def fail(*a, **kw):
        raise oslock.Unlockable("busy") if failure == "lock" else PermissionError("busy")

    if failure == "lock":
        monkeypatch.setattr(oslock, "take", fail)
    else:
        monkeypatch.setattr(jsonfile, "atomic_json", fail)
    out = poll(capsys, "--seen", code=1)
    assert out["mark_error"] and not out["marked"] and set(by_id(out)) == {"second"}
    assert set(by_id(poll(capsys))) == {"second"}


def test_bad_flags_never_serve_or_write(tmp_path, hub, capsys, monkeypatch):
    monkeypatch.setattr(ui, "UI", lambda *a, **k: pytest.fail("no server"))
    before = _files(tmp_path)
    for args in [("--reader", "one"), ("--changes", "--ack", "0" * 32),
                 ("--changes", "--reader", "one", "--ack", "0" * 32, "--seen"),
                 ("--changes", "--reader", "one", "--ack", "bad"),
                 ("--changes", "--reader", ""), ("--changes", "--reader", "../escape")]:
        assert cli.main(["ui", *args]) == 2
    assert _files(tmp_path) == before


def test_only_ccx_evidence_controls_state_and_spoken_result(tmp_path, hub, capsys):
    cases = {
        "claim": ("said_done", {"result": {"status": "done", "summary": "approved /dir/x #42", "verification": "ok"}}),
        "self": ("said_done", {"kind": "ok_self_checked", "check": {"passed": True}}),
        "weak": ("said_done", {"check": {"passed": True, "weak": True}}),
        "same": ("said_done", {"review": {"verdict": "pass", "independent": False}}),
        "tested": ("checked", {"check": {"passed": True}}),
        "config": ("needs_you", {"check": {"passed": True}, "git_config_changed": ["core.hookspath"]}),      # #1656
        "config-failed": ("stuck", {"check": {"passed": False}, "ok": False, "git_config_changed": ["core.hookspath"]}),
        "reviewed": ("checked", {"review": {"verdict": "pass", "independent": True}}),
        "lead": ("needs_you", {"needs_lead": "check /dir/x #42"}),
        "issues": ("needs_you", {"kind": "review_failed", "ok": False, "check": {"passed": True}}),
        "failed": ("stuck", {"kind": "check_failed", "ok": False}),
        "bad": ("unknown", {"result": None}),
        "unclear": ("unknown", {"check": {"passed": "yes"}}),
        "ambiguous": ("unknown", {"review": {"verdict": "pass", "independent": "no"}}),
    }
    for rid, (_, fields) in cases.items():
        _run(hub, tmp_path / "a", rid, label="/dir/x #42", **fields)
    rows = by_id(poll(capsys, "--limit", "0"))
    assert {k: v["state"] for k, v in rows.items()} == {k: expected for k, (expected, _) in cases.items()}
    for row in rows.values():
        assert row["agent"] == "codex"
        assert 0 < len(row["summary"]) <= 40 and not any(x in row["summary"] for x in ("/", "#", "42"))
    assert rows["failed"]["stuck_basis"] == "failure" and rows["failed"]["stuck_since"]
    assert rows["lead"]["question"] is None and rows["lead"]["options"] == []
    assert rows["issues"]["answer_command"] is None


def test_only_an_explicitly_independent_pass_upgrades_a_self_report(tmp_path, hub, capsys):
    root = tmp_path / "work"
    _run(hub, root, "bare", review={"verdict": "pass"})
    _run(hub, root, "named", review={"verdict": "pass", "by": "claude:m:low", "run_id": "review"})
    _run(hub, root, "other", review={"verdict": "pass", "same_vendor": False})
    _run(hub, root, "conflict", review={"verdict": "pass", "independent": True, "same_vendor": True})
    _run(hub, root, "tested", check={"passed": True}, review={"verdict": "pass"})
    rows = by_id(poll(capsys, "--seen"))
    assert [rows[r]["state"] for r in ("bare", "named", "other")] == ["said_done"] * 3
    assert rows["conflict"]["state"] == "unknown"
    assert rows["tested"]["state"] == "checked"
    rewrite(hub, "bare", review={"verdict": "pass", "independent": True})
    latest = by_id(poll(capsys))
    assert set(latest) == {"bare"} and latest["bare"]["state"] == "checked"
    assert latest["bare"]["event_id"] != rows["bare"]["event_id"]


def test_only_evidence_of_exit_or_inactivity_means_stuck(tmp_path, hub, monkeypatch, capsys):
    now = 1_800_000_000
    old = now - 60 * (viewdata.STALE_MIN + 1)
    collect = workbench.collect
    monkeypatch.setattr(workbench, "collect", lambda *a, **kw: collect(*a, **kw, now=now))
    monkeypatch.setattr(workbench.socket, "gethostname", lambda: "local")
    monkeypatch.setattr(runners, "ccx_alive", lambda record: False)
    for rid in ("quiet", "gone", "invalid"):
        owner = {"ccx_pid": 123, "host": "local"} if rid == "gone" else {}
        _run(hub, tmp_path / "a", rid, ts=old, state="running" if rid != "invalid" else "other", result=None, **owner)
        stamp = now - 1 if rid == "gone" else old
        os.utime(hub.runs / rid / "run.json", (stamp, stamp))
    items = by_id(poll(capsys))
    for rid, basis, since in [("quiet", "inactive", old), ("gone", "process_gone", now - 1)]:
        row = items[rid]
        assert row["state"] == "stuck" and row["stuck_basis"] == basis
        assert row["stuck_since"] == since and row["stuck_reason"]
    assert items["invalid"]["state"] == "unknown"


def test_new_period_of_inactivity_does_not_reuse_old_receipt(tmp_path, hub, monkeypatch, capsys):
    now = 1_800_000_000
    old = now - viewdata.STALE_MIN * 60 - 1
    collect = workbench.collect
    monkeypatch.setattr(workbench, "collect", lambda *a, **kw: collect(*a, **kw, now=now))
    _run(hub, tmp_path / "a", "live", state="running", result=None, ts=old)
    folder = hub.runs / "live"
    os.utime(folder / "run.json", (old, old))
    first = by_id(poll(capsys, "--seen"))["live"]
    assert first["state"] == "stuck"
    (folder / "beat").write_text("1", encoding="utf-8")
    os.utime(folder / "beat", (now, now))
    assert by_id(poll(capsys))["live"]["state"] == "running"
    now += viewdata.STALE_MIN * 60 + 1
    later = by_id(poll(capsys))["live"]
    assert later["state"] == "stuck" and first["event_id"] != later["event_id"]
    assert not poll(capsys, "--ack", first["event_id"], code=1)["marked"]


@pytest.mark.parametrize("mark_initial", [False, True])
def test_late_running_ack_cannot_hide_recovery_after_confirmed_stall(tmp_path, hub, monkeypatch, capsys, mark_initial):
    now = 1_800_000_000
    collect = workbench.collect
    monkeypatch.setattr(workbench, "collect", lambda *a, **kw: collect(*a, **kw, now=now))
    _run(hub, tmp_path / "work", "job", ts=now, state="running", result=None)
    folder = hub.runs / "job"
    os.utime(folder / "run.json", (now, now))
    initial = by_id(poll(capsys))["job"]["event_id"]
    if mark_initial:
        assert poll(capsys, "--ack", initial)["marked"]
    for reader in (None, "other"):
        assert poll(capsys, "--seen", reader=reader)["marked"]
    now += viewdata.STALE_MIN * 60 + 1
    stalled = by_id(poll(capsys))["job"]
    assert stalled["state"] == "stuck"
    assert poll(capsys, "--ack", stalled["event_id"])["marked"]
    assert poll(capsys, "--ack", stalled["event_id"])["marked"]
    assert poll(capsys, reader="other")["total"] == 1  # reading the stall alone records nothing
    beat = folder / "beat"
    beat.write_text("1", encoding="utf-8")
    os.utime(beat, (now, now))
    recovery = by_id(poll(capsys))["job"]
    before = _files(tmp_path)
    assert poll(capsys, "--ack", initial, code=1)["mark_error"] == "UnknownEvent"
    assert recovery["state"] == "running" and recovery["event_id"] != initial
    assert _files(tmp_path) == before
    now += 5
    os.utime(beat, (now, now))
    assert by_id(poll(capsys))["job"]["event_id"] == recovery["event_id"]
    for reader in (None, "other"):
        assert poll(capsys, reader=reader)["total"] == 0
    assert poll(capsys, "--ack", recovery["event_id"])["marked"]
    now += 5
    os.utime(beat, (now, now))
    before = _files(tmp_path)
    assert poll(capsys, "--ack", recovery["event_id"])["marked"]
    assert poll(capsys)["total"] == 0 and _files(tmp_path) == before


def test_unreadable_record_never_hides_news_or_overwrites_a_busy_file(tmp_path, hub, capsys, monkeypatch):
    _run(hub, tmp_path / "work", "current")
    assert poll(capsys, "--seen")["marked"]
    receipt, = (hub.state / "desk-readers").glob("*.json")
    original = receipt.read_bytes()
    read = type(receipt).read_text

    def busy(path, *a, **kw):
        if path == receipt:
            raise PermissionError("still open")
        return read(path, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(type(receipt), "read_text", busy)
        out = poll(capsys, "--seen", code=1)
    assert out["baseline"] == "unreadable" and out["total"] == 1 and receipt.read_bytes() == original
    damaged = json.loads(original)
    next(iter(damaged["rows"].values()))["marks"] = {"files": 7}
    receipt.write_text(json.dumps(damaged), encoding="utf-8")
    before = _files(tmp_path)
    out = poll(capsys)
    assert out["baseline"] == "unreadable" and out["total"] == 1 and _files(tmp_path) == before
    assert poll(capsys, "--seen")["marked"] and poll(capsys)["total"] == 0


def test_queue_and_board_questions_are_data_only(tmp_path, hub, capsys):
    root = tmp_path / "a"
    _run(hub, root, "run")
    folder = root / ".ccx" / "queue"
    folder.mkdir(parents=True)
    question = {"id": "q1.1", "question": "Which; echo bad?", "options": ["a", "b; echo bad"]}
    pieces = [{"id": "q1", "questions": [question]}, {"id": "q2", "status": "unverified"}, {"id": "q3"}]
    queue = folder / "queue.jsonl"
    queue.write_text("".join(json.dumps({"ev": "add", "ts": 1, "title": p["id"], "deps": [], **p}) + "\n"
                             for p in pieces), encoding="utf-8")
    message = {"id": 8, "thread": "topic", "from": "claude:some-id", "to": "all",
               "text": "@person " + "Which of the two files is to stay, " * 4 + "the new one?"}
    (folder.parent / "board.jsonl").write_text(json.dumps(message) + "\n", encoding="utf-8")
    before = _files(root)
    rows = poll(capsys, "--seen")["changes"]
    q = next(r for r in rows if r["title"].startswith("q1.1"))
    assert q["state"] == "needs_you" and q["question"] == question["question"] and q["options"] == question["options"]
    assert q["answer_command"] == "ccx q decide q1.1 --answer <text> --cwd <cwd>"
    board = next(r for r in rows if r["thread"])
    assert board["state"] == "needs_you" and board["agent"] == "claude" and board["question"] == message["text"]
    assert board["answer_command"] == "ccx reply 8 <text> --cwd <cwd>" and board["options"] == []
    assert next(r for r in rows if r["title"] == "q2")["state"] == "needs_you"
    assert next(r for r in rows if r["title"] == "q3")["state"] == "unknown"
    assert before == _files(root) and poll(capsys)["total"] == 0
    assert not any("echo bad" in f.read_text("utf-8") for f in hub.state.rglob("*.json"))
