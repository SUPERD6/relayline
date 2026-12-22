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
