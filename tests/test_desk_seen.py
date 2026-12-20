"""#1257: what happened while the person was away. Only isolated hubs and synthetic records; no agent CLI runs.

The person's "last seen" position is kept per machine in the hub (`ccx/desk-seen.json`). `ccx ui --changes` only reads
it; `--seen` (or the page's button) moves it. A heartbeat or a re-written record is not news: only a new piece, a
check that changed, files that changed or a verdict are."""
import json
import os
import time

import pytest

from ccx import cli, desk_seen, ledger, ui
from ccx.config import Paths
from ccx.workbench import Desk
from test_ui_conv import get, post
from test_workbench import _run, _serve


@pytest.fixture
def hub(tmp_path, monkeypatch):
    p = Paths(tmp_path / "hub")
    for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        monkeypatch.setenv(key, str(tmp_path / "fake" / key))
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-one")
    return p


def changes(capsys, *args):
    assert cli.main(["ui", "--changes", *args]) == 0
    return json.loads(capsys.readouterr().out)


def rewrite(p, rid, **fields):
    """Change a run's record the way a later step of the same run would."""
    rec = ledger.load_run(p, rid)
    rec.update(fields)
    ledger.write_record(p.runs / rid, rec)


def seen_file(p):
    return p.state / "desk-seen.json"


def test_nothing_changed_after_seen(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", check={"passed": True})
    first = changes(capsys, "--seen")
    assert first["baseline"] == "none" and first["marked"] is True
    out = changes(capsys)
    assert out["baseline"] == "ok" and out["changes"] == [] and out["total"] == 0


def test_a_check_that_turns_from_passed_to_failed_is_the_only_one_listed(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", check={"passed": True})
    changes(capsys, "--seen")
    rewrite(hub, "one", check={"passed": False})
    out = changes(capsys)
    assert [c["run_id"] for c in out["changes"]] == ["one"] and out["total"] == 1
    item = out["changes"][0]
    assert item["what"] == ["check"]
    assert item["before"] == {"check": "passed"} and item["now"] == {"check": "failed"}
    assert item["open"] == "ccx show one" and item["title"] and item["project"]


def test_news_says_what_it_is_and_to_mark_it_seen_after_showing_it(tmp_path, hub, capsys):
    """A real assistant showed the list, called it "the last 7 days" and never ran --seen (#1307)."""
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    out = changes(capsys)                                # never looked: the note says how to start, for the same list
    assert "next" not in out and "same command with `--seen` added" in out["note"]
    assert "next" not in changes(capsys, "--seen")
    assert "next" not in changes(capsys)                 # nothing new: nothing to mark
    rewrite(hub, "one", check={"passed": False})
    out = changes(capsys)
    assert "since the person last looked" in out["next"] and "at most 7 days back" in out["next"]
    assert "same command with `--seen` added" in out["next"]           # so --project and --days stay as they were
    assert "next" not in changes(capsys, "--seen") and changes(capsys)["changes"] == []


def test_a_heartbeat_or_a_rewritten_record_is_not_news(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "live", state="running", result=None)
    changes(capsys, "--seen")
    before = {r["run_id"]: r["revision"] for r in Desk(hub, None, 7).snapshot()["tasks"]}
    (hub.runs / "live" / "beat").write_text("1", "utf-8")
    rewrite(hub, "live", note="a line the page does not compare", seen_at=time.time())
    after = {r["run_id"]: r["revision"] for r in Desk(hub, None, 7).snapshot()["tasks"]}
    assert before != after                       # the row's revision did move: that alone is not news
    assert changes(capsys)["changes"] == []


def test_a_human_verdict_is_a_decision(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    changes(capsys, "--seen")
    assert cli.main(["verify", "one", "--ok", "1", "--note", "looked"]) == 0
    capsys.readouterr()
    item = changes(capsys)["changes"][0]
    assert item["run_id"] == "one" and "decision" in item["what"]
    assert item["before"]["decision"] != item["now"]["decision"] and item["now"]["decision"] == "accepted"


def test_a_piece_that_appeared_is_new_but_an_old_one_that_came_into_the_window_is_not(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "old", check={"passed": True})
    changes(capsys, "--seen")
    _run(hub, tmp_path / "a", "fresh", ts=time.time() + 5, check={"passed": True})
    _run(hub, tmp_path / "a", "ancient", ts=time.time() - 3600, check={"passed": True})
    out = changes(capsys)
    assert [(c["run_id"], c["what"]) for c in out["changes"]] == [("fresh", ["new"])]


def test_no_record_says_so_and_lists_by_time_without_marking_everything_new(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "older", ts=time.time() - 50)
    _run(hub, tmp_path / "a", "newer", ts=time.time() - 10)
    out = changes(capsys)
    assert out["baseline"] == "none" and "this machine" in out["note"]
    assert [c["run_id"] for c in out["changes"]] == ["newer", "older"]
    assert all(c["what"] == [] for c in out["changes"])
    assert not seen_file(hub).exists()


def test_a_broken_record_is_the_same_as_none_with_a_word_about_it(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one")
    seen_file(hub).parent.mkdir(parents=True, exist_ok=True)
    for broken in (b"{ not json", b"[1, 2]", b'{"hosts": {"machine-one": 5}}', b"\xff\xfe\x00"):
        seen_file(hub).write_bytes(broken)
        out = changes(capsys)
        assert out["baseline"] == "unreadable" and "could not be read" in out["note"], broken
        assert [c["run_id"] for c in out["changes"]] == ["one"] and out["changes"][0]["what"] == []
        assert seen_file(hub).read_bytes() == broken           # reading never repairs it
    out = changes(capsys, "--seen")                              # but a mark writes a good one
    assert out["marked"] is True and changes(capsys)["baseline"] == "ok"


def test_without_seen_the_record_is_never_written(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    changes(capsys)
    assert not seen_file(hub).exists()
    changes(capsys, "--seen")
    f = seen_file(hub)
    content, stamp = f.read_bytes(), f.stat().st_mtime_ns
    rewrite(hub, "one", check={"passed": False})
    time.sleep(0.05)
    changes(capsys)
    changes(capsys, "--days", "3")
    assert f.read_bytes() == content and f.stat().st_mtime_ns == stamp
    assert not list(f.parent.glob("desk-seen*.tmp"))


def test_two_machines_do_not_touch_each_others_position(tmp_path, hub, capsys, monkeypatch):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    changes(capsys, "--seen")
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-two")
    assert changes(capsys)["baseline"] == "none"                 # this machine has not recorded anything
    rewrite(hub, "one", check={"passed": False})
    changes(capsys, "--seen")                                    # machine two moves its own mark ...
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-one")
    out = changes(capsys)                                        # ... machine one still has its old one
    assert [c["run_id"] for c in out["changes"]] == ["one"] and out["changes"][0]["what"] == ["check"]


def test_works_with_no_claude_at_all(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", to="codex", check={"passed": True})
    _run(hub, tmp_path / "b", "two", to="gemini", check={"passed": True})
    changes(capsys, "--seen")
    rewrite(hub, "two", check={"passed": False})
    out = changes(capsys)
    assert [c["run_id"] for c in out["changes"]] == ["two"] and out["changes"][0]["what"] == ["check"]


def test_files_changed_and_an_unreadable_field(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", result={"status": "done", "files_changed": ["a.py"]})
    _run(hub, tmp_path / "b", "two", result={"status": "done", "files_changed": ["a.py"]})
    changes(capsys, "--seen")
    rewrite(hub, "one", result={"status": "done", "files_changed": ["a.py", "b.py"]})
    rewrite(hub, "two", result={"status": "done", "files_changed": 7})        # the wrong type: not "unchanged"
    by_id = {c["run_id"]: c for c in changes(capsys)["changes"]}
    assert by_id["one"]["what"] == ["files"]
    assert by_id["one"]["before"] == {"files": "1 file"} and by_id["one"]["now"] == {"files": "2 files"}
    assert by_id["two"]["what"] == ["unknown"]
    changes(capsys, "--seen")
    assert changes(capsys)["changes"] == []                      # still unreadable, but already seen that way


def test_at_most_ten_items_and_the_total(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "start")
    changes(capsys, "--seen")
    for i in range(13):
        _run(hub, tmp_path / "a", f"r{i}", ts=time.time() + 5 + i)
    out = changes(capsys)
    assert out["baseline"] == "ok" and len(out["changes"]) == 10 and out["total"] == 13


def test_project_scope_and_flag_combinations(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", ts=time.time() - 100, check={"passed": True})
    changes(capsys, "--seen", "--project", str(tmp_path / "a"))   # only a is marked
    out = changes(capsys)
    # b has no record of its own: it counts as looked at when a was, so what it already had is not news
    assert out["baseline"] == "ok" and out["changes"] == []
    _run(hub, tmp_path / "b", "later", ts=time.time() + 5)
    assert [(c["run_id"], c["what"]) for c in changes(capsys)["changes"]] == [("later", ["new"])]
    assert changes(capsys, "--project", str(tmp_path / "a"))["changes"] == []
    assert cli.main(["ui", "--seen"]) == 2                        # --seen alone means nothing
    assert cli.main(["ui", "--changes", "--export", str(tmp_path / "x.html")]) == 2
    assert not (tmp_path / "x.html").exists()


def test_rows_carry_marks_and_nothing_is_marked_before_a_look(tmp_path, hub):
    _run(hub, tmp_path / "a", "one", label='<img src=x onerror="1"> title', check={"passed": True})
    row = Desk(hub, None, 7).snapshot()["tasks"][0]
    assert set(row["marks"]) == {"decision", "check", "files"}
    assert "changed" not in row                                   # nothing seen yet: no tag at all


# --- the page ---

def _seen_post(srv, body, **kw):
    return post(srv, "/api/workbench/seen", body, **kw)


def test_the_page_marks_what_it_showed_and_only_that(tmp_path, hub):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    srv = ui.UI(hub, workbench=True)
    t = _serve(srv)
    try:
        index = get(srv, "/api/workbench")[1]
        assert index["seen"]["state"] == "none" and not any(r.get("changed") for r in index["tasks"])
        assert _seen_post(srv, {"generated": index["generated"]}, origin="https://other.invalid")[0] == 403
        assert _seen_post(srv, {"generated": index["generated"]}, origin=None)[0] == 403
        assert _seen_post(srv, None, raw=b"not json")[0] == 400
        assert not seen_file(hub).exists()
        assert _seen_post(srv, {"generated": index["generated"]})[0] == 200
        rewrite(hub, "one", check={"passed": False})
        index = get(srv, "/api/workbench")[1]
        row = index["tasks"][0]
        assert index["seen"]["state"] == "ok" and row["changed"] == ["check"]
        # a position the page did not show (an older snapshot) is refused and nothing moves
        before = seen_file(hub).read_bytes()
        assert _seen_post(srv, {"generated": index["generated"] - 100}) == (409, {"error": "changed"})
        assert seen_file(hub).read_bytes() == before
        assert _seen_post(srv, {"generated": index["generated"]})[0] == 200
        assert "changed" not in get(srv, "/api/workbench")[1]["tasks"][0]
    finally:
        srv.stop()
        t.join(5)


def test_a_failed_write_says_so_and_keeps_the_tags(tmp_path, hub, monkeypatch):
    from ccx import relay_state
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    srv = ui.UI(hub, workbench=True)
    t = _serve(srv)
    try:
        index = get(srv, "/api/workbench")[1]
        assert _seen_post(srv, {"generated": index["generated"]})[0] == 200
        rewrite(hub, "one", check={"passed": False})
        index = get(srv, "/api/workbench")[1]
        assert index["tasks"][0]["changed"] == ["check"]
        content = seen_file(hub).read_bytes()

        def refuse(*a, **k):
            raise PermissionError("held by another process")
        real = relay_state.atomic_json
        monkeypatch.setattr(relay_state, "atomic_json", refuse)
        assert _seen_post(srv, {"generated": index["generated"]}) == (500, {"error": "seen_write"})
        monkeypatch.setattr(relay_state, "atomic_json", real)
        assert seen_file(hub).read_bytes() == content             # the old position, whole
        assert get(srv, "/api/workbench")[1]["tasks"][0]["changed"] == ["check"]     # and the tag is still there
    finally:
        srv.stop()
        t.join(5)


def test_the_overview_has_no_seen_route(tmp_path, hub):
    _run(hub, tmp_path / "a", "one")
    srv = ui.UI(hub)
    t = _serve(srv)
    try:
        assert _seen_post(srv, {"generated": 1})[0] == 404
    finally:
        srv.stop()
        t.join(5)


def test_the_button_in_one_project_marks_only_that_project(tmp_path, hub):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", check={"passed": True})
    srv = ui.UI(hub, workbench=True)
    t = _serve(srv)
    try:
        index = get(srv, "/api/workbench")[1]
        assert _seen_post(srv, {"generated": index["generated"]})[0] == 200
        rewrite(hub, "one", check={"passed": False})
        rewrite(hub, "two", check={"passed": False})
        index = get(srv, "/api/workbench")[1]
        by = {r["run_id"]: r for r in index["tasks"]}
        assert by["one"]["changed"] == ["check"] and by["two"]["changed"] == ["check"]
        assert _seen_post(srv, {"generated": index["generated"], "project": "0" * 32}) == (409, {"error": "changed"})
        assert _seen_post(srv, {"generated": index["generated"], "project": 5})[0] == 400
        assert _seen_post(srv, {"generated": index["generated"], "project": by["one"]["project"]})[0] == 200
        by = {r["run_id"]: r for r in get(srv, "/api/workbench")[1]["tasks"]}
        assert "changed" not in by["one"] and by["two"]["changed"] == ["check"]
    finally:
        srv.stop()
        t.join(5)


def test_the_open_command_carries_no_other_peoples_words(tmp_path, hub, capsys):
    root = tmp_path / "a folder with spaces"
    _run(hub, root, "one")
    changes(capsys, "--seen")
    from ccx import board
    board.post(root, "codex:1", "all", "@person which?", "x; echo owned")
    board.post(root, "codex:1", "all", "@person again?", "plain-thread")
    out = changes(capsys)
    opens = [c["open"] for c in out["changes"]]
    assert len(opens) == 2 and all("<cwd>" in o and str(root) not in o for o in opens)
    assert not any(";" in o or "owned" in o for o in opens)
    assert any("--thread plain-thread" in o for o in opens)
    assert all(c["cwd"] == str(root) for c in out["changes"])
    assert {c["thread"] for c in out["changes"]} == {"x; echo owned", "plain-thread"}     # as data, for the assistant to fill in


def test_seen_does_not_use_up_what_was_not_listed(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "start")
    assert changes(capsys, "--seen")["marked"] is True
    for i in range(13):
        _run(hub, tmp_path / "a", f"r{i}", ts=time.time() + 5 + i)
    first = changes(capsys, "--seen")
    assert len(first["changes"]) == 10 and first["total"] == 13 and "3 more are not listed" in first["note"]
    shown = {c["run_id"] for c in first["changes"]}
    after = changes(capsys)
    assert after["total"] == 3 and not shown & {c["run_id"] for c in after["changes"]}
    assert all(c["what"] == ["new"] for c in after["changes"])
    assert changes(capsys, "--seen")["marked"] is True and changes(capsys)["total"] == 0


def test_one_damaged_project_record_is_said_not_silently_skipped(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", check={"passed": True})
    changes(capsys, "--seen")
    data = json.loads(seen_file(hub).read_text("utf-8"))
    mine = data["hosts"]["machine-one"]
    index = Desk(hub, None, 7).snapshot()
    key_b = next(r["project"] for r in index["tasks"] if r["run_id"] == "two")
    mine[key_b] = {"at": "x"}
    seen_file(hub).write_text(json.dumps(data), "utf-8")
    rewrite(hub, "two", check={"passed": False})
    out = changes(capsys)
    assert out["baseline"] == "ok" and "damaged record" in out["note"]
    assert Desk(hub, None, 7).snapshot()["seen"] == {"state": "ok", "unreadable": [key_b]}


def test_a_file_that_cannot_be_read_for_now_is_never_replaced(tmp_path, hub, capsys, monkeypatch):
    import pathlib
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    changes(capsys, "--seen")
    content = seen_file(hub).read_bytes()
    real = pathlib.Path.read_text

    def busy(self, *a, **k):
        if self.name == "desk-seen.json":
            raise PermissionError("another process has it open")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", busy)
    assert cli.main(["ui", "--changes", "--seen"]) == 1
    out = json.loads(capsys.readouterr().out)                    # the list is still printed
    assert out["marked"] is False and out["mark_error"] == "PermissionError" and out["changes"]
    monkeypatch.setattr(pathlib.Path, "read_text", real)
    assert seen_file(hub).read_bytes() == content                # other machines' and projects' marks survive


def _eleven_new(hub, tmp_path, capsys):
    """Eleven pieces that are all news and all carry the same title (the runs differ only by id)."""
    _run(hub, tmp_path / "a", "start")
    changes(capsys, "--seen")
    for i in range(11):
        _run(hub, tmp_path / "a", f"r{i:02d}", ts=time.time() + 5 + i)


def test_the_eleventh_piece_can_be_listed_by_asking_for_the_next_page(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    before = seen_file(hub).read_bytes()
    first = changes(capsys)
    assert first["total"] == 11 and len(first["changes"]) == 10
    assert first["more"] is True and first["remaining"] == 1 and first["offset"] == 0 and first["next_offset"] == 10
    assert "1 more" in first["note"] and "--offset 10" in first["note"]
    second = changes(capsys, "--offset", "10")
    assert second["total"] == 11 and len(second["changes"]) == 1
    assert second["more"] is False and second["remaining"] == 0 and second["offset"] == 10
    assert "next_offset" not in second
    ids = [c["run_id"] for c in first["changes"] + second["changes"]]
    assert len(set(ids)) == 11 and set(ids) == {f"r{i:02d}" for i in range(11)}     # same title, still eleven pieces
    assert seen_file(hub).read_bytes() == before                                    # looking at a page moves nothing


def test_no_more_flag_when_everything_fits(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "start")
    changes(capsys, "--seen")
    for i in range(3):
        _run(hub, tmp_path / "a", f"r{i}", ts=time.time() + 5 + i)
    out = changes(capsys)
    assert out["total"] == 3 and out["more"] is False and out["remaining"] == 0 and "next_offset" not in out
    assert "more are not listed" not in out.get("note", "")


def test_limit_sets_the_page_size_and_zero_means_all(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    assert len(changes(capsys, "--limit", "11")["changes"]) == 11
    assert len(changes(capsys, "--limit", "0")["changes"]) == 11
    out = changes(capsys, "--limit", "4", "--offset", "4")
    assert len(out["changes"]) == 4 and out["remaining"] == 3 and out["next_offset"] == 8 and out["more"] is True


def test_seen_marks_only_the_items_this_call_listed(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    out = changes(capsys, "--offset", "10", "--seen")
    assert out["marked"] is True and len(out["changes"]) == 1
    listed = out["changes"][0]["run_id"]
    after = changes(capsys)
    assert after["total"] == 10 and listed not in {c["run_id"] for c in after["changes"]}      # the ten not listed stay news


def test_seen_past_the_end_after_all_news_was_marked(tmp_path, hub, capsys):
    for rid in ("one", "two"):
        _run(hub, tmp_path / "a", rid)
    first = changes(capsys, "--seen")
    assert first["marked"] is True and len(first["changes"]) == 2
    assert changes(capsys)["total"] == 0

    record = seen_file(hub)
    os.utime(record, (1_000_000_000, 1_000_000_000))  # detect even an identical rewrite
    before = record.read_bytes(), record.stat().st_mtime_ns
    for _ in range(2):
        out = changes(capsys, "--offset", "10", "--seen")
        assert out["baseline"] == "ok" and out["total"] == 0 and out["changes"] == []
        assert out["marked"] is False
        assert out["next_offset"] == 0 and "--offset 0" in out["note"]
        assert (record.read_bytes(), record.stat().st_mtime_ns) == before
    assert changes(capsys, "--offset", "0")["total"] == 0


def test_an_empty_page_marks_nothing_even_with_seen(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    out = changes(capsys, "--offset", "50", "--seen")
    assert out["changes"] == [] and out["total"] == 11 and out["more"] is False and out["remaining"] == 0
    assert changes(capsys)["total"] == 11
    assert changes(capsys, "--seen")["marked"] is True                  # the first page, then the leftover one
    assert changes(capsys, "--offset", "10", "--seen")["changes"] == []     # as the hint says; an empty page
    assert changes(capsys)["total"] == 1                                # the leftover one is still news


def test_limit_zero_with_seen_marks_everything(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    out = changes(capsys, "--limit", "0", "--seen")
    assert len(out["changes"]) == 11 and out["marked"] is True
    assert changes(capsys)["total"] == 0


def test_seen_on_the_first_page_still_leaves_the_rest_as_news(tmp_path, hub, capsys):
    _eleven_new(hub, tmp_path, capsys)
    assert changes(capsys, "--seen")["marked"] is True
    after = changes(capsys)
    assert after["total"] == 1 and after["changes"][0]["what"] == ["new"]


def test_the_page_flags_are_checked(tmp_path, hub, capsys, monkeypatch):
    def no_server(*a, **k):
        raise AssertionError("the page must not be served")
    monkeypatch.setattr(ui, "UI", no_server)
    assert cli.main(["ui", "--changes", "--offset", "-1"]) == 2
    assert cli.main(["ui", "--changes", "--limit", "-1"]) == 2
    assert cli.main(["ui", "--offset", "3", "--no-open"]) == 2
    assert cli.main(["ui", "--limit", "3", "--no-open"]) == 2
    assert cli.main(["ui", "--limit", "10", "--no-open"]) == 2          # given, even if it is the default
    assert cli.main(["ui", "--offset", "0", "--no-open"]) == 2
    capsys.readouterr()


def test_without_a_record_the_note_says_seen_leaves_the_rest_as_news(tmp_path, hub, capsys):
    for i in range(11):
        _run(hub, tmp_path / "a", f"r{i:02d}", ts=time.time() - 50 + i)
    out = changes(capsys)
    assert out["baseline"] == "none" and out["total"] == 11 and out["more"] is True and out["next_offset"] == 10
    assert "1 more" in out["note"] and "--offset 10" in out["note"]
    assert "after `--seen`, what was not listed stays as news" in out["note"]
    assert "marks all" not in out["note"] and "#1336" not in out["note"]


def test_seen_on_a_page_of_one_project_leaves_the_other_projects_items_as_news(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "a-start")
    _run(hub, tmp_path / "b", "b-start")
    changes(capsys, "--seen")
    _run(hub, tmp_path / "a", "a-new", ts=time.time() + 5)
    _run(hub, tmp_path / "b", "b-new", ts=time.time() + 6)
    out = changes(capsys, "--limit", "1", "--seen")
    assert len(out["changes"]) == 1 and out["total"] == 2
    listed = out["changes"][0]["run_id"]
    after = changes(capsys)
    assert after["total"] == 1 and after["changes"][0]["run_id"] != listed
    assert after["changes"][0]["what"] == ["new"]


def _eleven(hub, tmp_path):
    """Eleven runs in the last day, r0 the newest and r10 the oldest: the default page lists r0..r9."""
    for i in range(11):
        _run(hub, tmp_path / "a", f"r{i}", ts=time.time() - 100 - i * 100)


def test_seen_with_no_record_marks_only_what_it_listed(tmp_path, hub, capsys):
    """#1336: with no record of the last look, the 11th item was marked seen without ever being listed."""
    _eleven(hub, tmp_path)
    first = changes(capsys, "--seen")
    assert first["baseline"] == "none" and first["total"] == 11 and len(first["changes"]) == 10
    assert first["marked"] is True and "r10" not in {c["run_id"] for c in first["changes"]}
    assert "marks all" not in first["note"] and "after `--seen`, what was not listed stays as news" in first["note"]
    after = changes(capsys)
    assert after["baseline"] == "ok" and after["total"] == 1
    assert [(c["run_id"], c["what"]) for c in after["changes"]] == [("r10", ["new"])]
    assert changes(capsys, "--seen")["marked"] is True and changes(capsys)["total"] == 0


def test_seen_with_a_broken_record_marks_only_what_it_listed(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    seen_file(hub).parent.mkdir(parents=True, exist_ok=True)
    seen_file(hub).write_bytes(b'{"hosts": {"machine-one": 5}}')
    assert changes(capsys)["baseline"] == "unreadable"      # the record is damaged: its contents are not believed
    first = changes(capsys, "--seen")
    assert first["baseline"] == "unreadable" and first["total"] == 11 and len(first["changes"]) == 10
    after = changes(capsys)
    assert after["baseline"] == "ok" and [c["run_id"] for c in after["changes"]] == ["r10"]


def test_seen_on_an_empty_page_with_no_record_writes_nothing(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    out = changes(capsys, "--offset", "50", "--seen")
    assert out["changes"] == [] and out["total"] == 11 and out["marked"] is False
    assert not seen_file(hub).exists() and changes(capsys)["baseline"] == "none"
    broken = b'{"hosts": {"machine-one": 5}}'
    seen_file(hub).parent.mkdir(parents=True, exist_ok=True)
    seen_file(hub).write_bytes(broken)
    out = changes(capsys, "--offset", "50", "--seen")
    assert out["baseline"] == "unreadable" and out["marked"] is False
    assert seen_file(hub).read_bytes() == broken and changes(capsys)["baseline"] == "unreadable"


def test_no_record_note_does_not_contradict_itself(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    note = changes(capsys)["note"]
    assert "nothing is marked as new" in note and "stays as news" in note
    assert "leaves what was not listed as news" not in note


def test_seen_with_no_record_on_a_later_page_marks_only_that_page(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    out = changes(capsys, "--offset", "10", "--seen")
    assert [c["run_id"] for c in out["changes"]] == ["r10"] and out["marked"] is True
    after = changes(capsys)
    assert after["baseline"] == "ok" and after["total"] == 10
    assert sorted(c["run_id"] for c in after["changes"]) == sorted(f"r{i}" for i in range(10))


def test_seen_with_no_record_and_no_limit_marks_everything(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    out = changes(capsys, "--limit", "0", "--seen")
    assert len(out["changes"]) == 11 and out["marked"] is True
    assert changes(capsys)["total"] == 0


def test_seen_with_no_record_and_two_projects_keeps_only_the_unlisted_ones_new(tmp_path, hub, capsys):
    """Project a is newest and wholly on the first page; project b has 11 items, the 4 oldest are not listed."""
    for i in range(3):
        _run(hub, tmp_path / "a", f"a{i}", ts=time.time() - 10 - i)
    for i in range(11):
        _run(hub, tmp_path / "b", f"b{i}", ts=time.time() - 1000 - i * 100)
    first = changes(capsys, "--seen")
    assert first["total"] == 14 and len(first["changes"]) == 10 and first["marked"] is True
    after = changes(capsys)
    assert after["baseline"] == "ok"
    assert sorted(c["run_id"] for c in after["changes"]) == ["b10", "b7", "b8", "b9"]


def test_seen_on_a_project_with_nothing_to_list_still_starts_its_position(tmp_path, hub, capsys):
    """An empty list because there is nothing (not because the page is past the end) still writes the position (now),
    so the first run that comes after counts as new."""
    _run(hub, tmp_path / "b", "other", ts=time.time() - 100)
    (tmp_path / "a" / ".git").mkdir(parents=True)
    out = changes(capsys, "--project", str(tmp_path / "a"), "--seen")
    assert out["baseline"] == "none" and out["total"] == 0 and out["changes"] == [] and out["marked"] is True
    _run(hub, tmp_path / "a", "fresh", ts=time.time() + 5)
    after = changes(capsys, "--project", str(tmp_path / "a"))
    assert after["baseline"] == "ok" and [(c["run_id"], c["what"]) for c in after["changes"]] == [("fresh", ["new"])]


def test_the_note_of_an_unwritten_seen_says_so(tmp_path, hub, capsys):
    _eleven(hub, tmp_path)
    out = changes(capsys, "--offset", "50", "--seen")
    assert out["marked"] is False and "nothing was listed, so nothing was written" in out["note"]
