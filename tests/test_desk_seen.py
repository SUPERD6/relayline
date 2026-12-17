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
    changes(capsys, "--seen")
    for i in range(13):
        _run(hub, tmp_path / "a", f"r{i}", ts=time.time() + 5 + i)
    out = changes(capsys)
    assert len(out["changes"]) == 10 and out["total"] == 13


def test_project_scope_and_flag_combinations(tmp_path, hub, capsys):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    _run(hub, tmp_path / "b", "two", check={"passed": True})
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


def test_rows_carry_marks_and_text_from_others_stays_data(tmp_path, hub):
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


def test_a_failed_write_says_so_and_keeps_the_tags(tmp_path, hub):
    _run(hub, tmp_path / "a", "one", check={"passed": True})
    srv = ui.UI(hub, workbench=True)
    t = _serve(srv)
    try:
        index = get(srv, "/api/workbench")[1]
        assert _seen_post(srv, {"generated": index["generated"]})[0] == 200
        rewrite(hub, "one", check={"passed": False})
        index = get(srv, "/api/workbench")[1]
        seen_file(hub).unlink()
        os.mkdir(seen_file(hub))                                  # a folder where the file goes: the write fails
        status, body = _seen_post(srv, {"generated": index["generated"]})
        assert status == 500 and body["error"] == "seen_write"
        os.rmdir(seen_file(hub))
        index = get(srv, "/api/workbench")[1]
        assert index["seen"]["state"] == "none"                   # nothing was lost or half written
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
