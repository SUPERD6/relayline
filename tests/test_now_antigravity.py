"""ccx now lists Antigravity conversations opened in this workspace, from Antigravity's own summary index (read only)."""
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from ccx.agents import now_sessions

COLS = ("conversation_id TEXT, title TEXT, last_modified_time TEXT, workspace_uris TEXT, killed INTEGER, "
        "not_fully_idle INTEGER, parent_conversation_id TEXT")


def _index(store, rows):
    d = Path(os.environ["CCX_AGY_HOME"]) / store
    d.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(d / "conversation_summaries.db")
    con.execute(f"CREATE TABLE conversation_summaries ({COLS})")
    con.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def _when(seconds_ago):
    # the index's own form: space, 7 fraction digits, +00:00
    t = datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc)
    return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond:06d}1+00:00"


def _uri(folder):
    s = Path(folder).resolve().as_posix()
    return f'["file:///{s.lstrip("/")}"]'


def test_lists_this_workspace_only_newest_and_skips_children(tmp_path):
    here, other = tmp_path / "repo", tmp_path / "elsewhere"
    here.mkdir(), other.mkdir()
    _index("antigravity-cli", [
        ("aaaa1111-main", "", _when(60), _uri(here), 0, 0, ""),
        ("bbbb2222-busy", "", _when(30), _uri(here), 0, 1, None),
        ("cccc3333-kid", "", _when(10), _uri(here), 0, 0, "aaaa1111-main"),
        ("dddd4444-away", "", _when(10), _uri(other), 0, 0, ""),
        ("eeee5555-old", "", _when(3 * 86400), _uri(here), 0, 0, ""),
    ])
    _index("antigravity", [("aaaa1111-main", "", _when(5), _uri(here), 1, 0, "")])   # the app saw it later
    got = now_sessions._antigravity([here.resolve()], time.time(), excluded=set())
    assert set(got) == {"aaaa1111-main", "bbbb2222-busy"}
    assert got["aaaa1111-main"][1] == "stopped" and got["bbbb2222-busy"][1] == "busy"
    assert time.time() - got["aaaa1111-main"][0] < 30
    assert now_sessions._antigravity([here.resolve()], time.time(), excluded={"bbbb2222-busy"}).keys() == {"aaaa1111-main"}


def test_card_rows_say_edits_are_not_read(tmp_path):
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    _index("antigravity-cli", [("ffff6666-row", "", _when(20), _uri(here), 0, 0, "")])
    rows, incomplete = now_sessions.collect(here, here, time.time(), set())
    agy = [r for r in rows if r["worker"] == "antigravity"]
    assert "antigravity" not in incomplete
    assert len(agy) == 1 and agy[0]["facts"]["edit_call"] is None
    assert agy[0]["status"] == "not linked, idle"
    from ccx import now
    assert "edits not read" in now._line(agy[0])


def test_an_unreadable_index_marks_only_antigravity_incomplete(tmp_path):
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    d = Path(os.environ["CCX_AGY_HOME"]) / "antigravity-cli"
    d.mkdir(parents=True)
    (d / "conversation_summaries.db").write_bytes(b"not a database")
    rows, incomplete = now_sessions.collect(here, here, time.time(), set())
    assert "antigravity" in incomplete
    assert not [r for r in rows if r["worker"] == "antigravity"]


def test_no_index_is_quiet(tmp_path):
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    rows, incomplete = now_sessions.collect(here, here, time.time(), set())
    assert "antigravity" not in incomplete and rows == []


def test_the_short_card_does_not_say_no_edits_for_antigravity(tmp_path):
    from ccx import now
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    _index("antigravity-cli", [("ffff7777-row", "", _when(20), _uri(here), 1, 0, "")])
    rows, _ = now_sessions.collect(here, here, time.time(), set())
    line = now._session_summary(rows)
    assert "no edit call seen" not in line and "1 with edits not read" in line and "(1 stopped)" in line


def test_a_bad_row_hides_only_itself(tmp_path):
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    _index("antigravity-cli", [("good0001", "", _when(20), _uri(here), 0, 0, ""),
                               ("bad-time", "", None, _uri(here), 0, 0, ""),
                               ("bad-uris", "", _when(20), "null", 0, 0, ""),
                               ("bad id!", "", _when(20), _uri(here), 0, 0, "")])
    rows, incomplete = now_sessions.collect(here, here, time.time(), set())
    assert [r["session_id"] for r in rows if r["worker"] == "antigravity"] == ["good0001"]
    assert "antigravity" in incomplete


def test_encoded_paths_match_and_other_hosts_do_not(tmp_path):
    here = tmp_path / "my repo 项目"
    here.mkdir()
    s = here.resolve().as_posix()
    from urllib.parse import quote
    enc = "file:///" + quote(s.lstrip("/"), safe="/")
    if s[1:2] == ":":                                   # how the desktop app writes a drive: file:///d%3A/...
        enc = "file:///" + s[0].lower() + "%3A" + quote(s[2:], safe="/")
    _index("antigravity", [("enc00001", "", _when(20), f'["{enc}/"]', 0, 0, ""),
                           ("share001", "", _when(20), f'["file://server/{quote(s.lstrip("/"), safe="/")}"]', 0, 0, "")])
    got = now_sessions._antigravity([here.resolve()], time.time(), set())
    assert set(got) == {"enc00001"}


def test_reading_a_wal_index_writes_nothing_next_to_it(tmp_path):
    here = tmp_path / "repo"
    here.mkdir()
    d = Path(os.environ["CCX_AGY_HOME"]) / "antigravity-cli"
    d.mkdir(parents=True)
    con = sqlite3.connect(d / "conversation_summaries.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(f"CREATE TABLE conversation_summaries ({COLS})")
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)",
                ("wal00001", "", _when(20), _uri(here), 0, 0, ""))
    con.commit()
    con.close()
    before = sorted(x.name for x in d.iterdir())
    assert before == ["conversation_summaries.db"]
    assert set(now_sessions._antigravity([here.resolve()], time.time(), set())) == {"wal00001"}
    assert sorted(x.name for x in d.iterdir()) == before


def test_a_broken_store_hides_only_itself(tmp_path):
    here = tmp_path / "repo"
    (here / ".git").mkdir(parents=True)
    _index("antigravity-cli", [("cli00001", "", _when(20), _uri(here), 0, 0, "")])
    d = Path(os.environ["CCX_AGY_HOME"]) / "antigravity"
    d.mkdir(parents=True)
    (d / "conversation_summaries.db").write_bytes(b"not a database")
    rows, incomplete = now_sessions.collect(here, here, time.time(), set())
    assert [r["session_id"] for r in rows if r["worker"] == "antigravity"] == ["cli00001"]
    assert "antigravity" in incomplete


def test_an_index_being_written_shows_its_pending_rows(tmp_path):
    here = tmp_path / "repo"
    here.mkdir()
    d = Path(os.environ["CCX_AGY_HOME"]) / "antigravity-cli"
    d.mkdir(parents=True)
    w = sqlite3.connect(d / "conversation_summaries.db")
    try:
        w.execute("PRAGMA journal_mode=WAL")
        w.execute("PRAGMA wal_autocheckpoint=0")
        w.execute(f"CREATE TABLE conversation_summaries ({COLS})")
        w.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)",
                  ("live0001", "", _when(20), _uri(here), 0, 1, ""))
        w.commit()                                       # in -wal only, the writer still open
        assert (d / "conversation_summaries.db-wal").stat().st_size > 0
        got = now_sessions._antigravity([here.resolve()], time.time(), set())
        assert got.keys() == {"live0001"} and got["live0001"][1] == "busy"
    finally:
        w.close()


def test_bad_rows_of_other_workspaces_are_not_counted(tmp_path):
    here, other = tmp_path / "repo", tmp_path / "other"
    here.mkdir(), other.mkdir()
    _index("antigravity-cli", [("ok000001", "", _when(20), _uri(here), 0, 0, ""),
                               ("old-bad1", "", "yesterday-ish", _uri(other), 0, 0, ""),
                               ("ipv6-bad", "", _when(20), '["file://[abc/x"]', 0, 0, "")])
    bad = []
    assert now_sessions._antigravity([here.resolve()], time.time(), set(), bad).keys() == {"ok000001"}
    assert bad == []
