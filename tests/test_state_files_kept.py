"""A small state file that cannot be read is moved aside, not written over, and every write replaces the file whole:
what routing learned, the memory cursors, the long-conversation hints."""
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

from ccx import context, memory, oslock, tailread
from ccx.config import Paths
from test_context import transcript

ROUTING = Path(__file__).parents[1] / "skills" / "task-routing" / "scripts" / "task_routing.py"
BAD = '{"counts": {"codex:x:low": 41}, "outco'          # cut off in the middle


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.delenv("TASK_ROUTING_HOME", raising=False)
    monkeypatch.delenv("CCX_DEPTH", raising=False)
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    return p


def _routing(p):
    spec = importlib.util.spec_from_file_location("routing_kept", ROUTING)
    tr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tr)

    def use():
        state = tr.load_state()
        state["counts"]["new"] = 1
        tr.save_state(state)
        return state
    return p.state / "routing-state.json", use, tr


def _cursors(p):
    def use():
        c = memory.load_cursors(p)
        c["claude"] = 3
        memory._save_cursors(p, c)
        return c
    return p.state / "cursors.json", use, tailread


def _hints(p):
    talk = transcript(p.hub / "t.jsonl", 40, 400_000)

    def use():
        assert context.hint(p, "claude", {"session_id": "s1", "transcript_path": str(talk)})
    return p.state / "context-hints.json", use, tailread


@pytest.fixture(params=[_routing, _cursors, _hints])
def place(request, hub):
    """(the state file, read it and write it back, the module that writes it)"""
    return request.param(hub)


def aside(f):
    return sorted(f.parent.glob(f.name + ".bad-*"))


def leftovers(f):
    return [x.name for x in f.parent.iterdir() if x.name.startswith(f.name) and x.name.endswith(".tmp")]


@pytest.mark.parametrize("bad", [BAD.encode(), b"", b"[1, 2]", b"\xff\xfe{}"])
def test_a_file_that_is_not_a_json_object_is_kept(place, capsys, bad):
    f, use, _ = place
    f.write_bytes(bad)
    use()
    kept, = aside(f)
    assert kept.read_bytes() == bad
    assert json.loads(f.read_text(encoding="utf-8"))
    said = capsys.readouterr()
    assert kept.name in said.err and not said.out


def test_two_bad_files_in_one_second_are_both_kept(place, monkeypatch):
    f, use, _ = place
    monkeypatch.setattr(time, "strftime", lambda *a: "20261222T000000")
    for bad in ("one", "two"):
        f.write_text(bad, encoding="utf-8")
        use()
    assert sorted(x.read_text(encoding="utf-8") for x in aside(f)) == ["one", "two"]


def test_a_missing_file_is_simply_empty(place, capsys):
    f, use, _ = place
    use()
    assert json.loads(f.read_text(encoding="utf-8")) and not aside(f)
    assert not capsys.readouterr().err


def test_a_write_that_fails_leaves_the_old_file(place, monkeypatch):
    f, use, module = place
    before = b'{"counts": {}, "other": 7}'
    f.write_bytes(before)

    def fail(*a):
        raise OSError("disk full")
    monkeypatch.setattr(module.os, "replace", fail)
    try:
        use()
    except OSError:
        pass                    # routing says so to its caller; the two hook files go on
    monkeypatch.undo()
    assert f.read_bytes() == before and not leftovers(f) and not aside(f)


def test_a_file_that_can_be_neither_read_nor_moved_is_not_written_over(place, monkeypatch):
    f, use, module = place
    f.write_text(BAD, encoding="utf-8")

    def held(*a, **k):
        raise PermissionError("in use")
    monkeypatch.setattr(module.os, "rename", held)
    try:
        use()
    except (OSError, AssertionError):
        pass                    # an error, or no hint this turn
    assert f.read_text(encoding="utf-8") == BAD and not aside(f)


def test_a_file_seen_half_written_is_read_again(place, monkeypatch):
    """An older ccx still writes in place: a reader can meet an empty file for a moment."""
    f, use, _ = place
    f.write_text("", encoding="utf-8")
    monkeypatch.setattr(time, "sleep", lambda s: f.write_text('{"counts": {}, "other": 7}', encoding="utf-8"))
    use()
    assert json.loads(f.read_text(encoding="utf-8"))["other"] == 7 and not aside(f)


def test_only_the_latest_conversations_keep_their_hint_count(hub):
    f, use, _ = _hints(hub)
    old = {f"c{i}": 30 for i in range(context.HINTS_KEEP + 20)}
    f.write_text(json.dumps({"s1": 5, **old, context.SHOWN: {**dict.fromkeys(old, 2), "gone": 4}}), encoding="utf-8")
    use()                       # s1 was the oldest entry: now it is the latest
    saved = json.loads(f.read_text(encoding="utf-8"))
    shown = saved.pop(context.SHOWN)
    assert len(saved) == context.HINTS_KEEP and saved["s1"] == 40 and "c0" not in saved and "c119" in saved
    assert shown.keys() == saved.keys()


def test_a_busy_hint_lock_skips_the_write_without_waiting(hub):
    f, use, _ = _hints(hub)
    f.write_text('{"other": 7}', encoding="utf-8")
    lock = oslock.take(f.with_suffix(".lock"), 0, TimeoutError)
    try:
        start = time.monotonic()
        use()                   # the hint itself still comes
        assert time.monotonic() - start < 1
    finally:
        oslock.let_go(lock)
    assert json.loads(f.read_text(encoding="utf-8")) == {"other": 7}
    use()
    assert json.loads(f.read_text(encoding="utf-8"))["s1"] == 40


def test_without_file_locks_the_hint_is_still_written(hub, monkeypatch):
    f, use, _ = _hints(hub)

    def refused(*a):
        raise oslock.Unlockable("no locks here")
    monkeypatch.setattr(oslock, "take", refused)
    use()
    assert json.loads(f.read_text(encoding="utf-8"))["s1"] == 40
