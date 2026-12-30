"""A small state file that cannot be read is moved aside, not written over, and every write replaces the file whole:
what routing learned, the memory cursors, the long-conversation hints."""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from _own_sleep import own_sleep

from ccx import context, hooktimeout, learn, memory, oslock, project, tailread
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
        assert context.hint(p, "claude", {"session_id": "s1", "transcript_path": str(talk), "prompt": "hi"})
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


def refuse(times, real, error=PermissionError("in use")):
    """`real`, refused the first `times` times (inf: for as long as it is tried): Windows, while another process has the file open."""
    left = [times]

    def call(*a, **k):
        if left[0] > 0:
            left[0] -= 1
            raise error
        return real(*a, **k)
    return call


def fails(f, error, use):
    since = time.monotonic()
    _fails(f, error, use)
    assert time.monotonic() - since < 5           # it gives up: half a second, and what a slow machine adds


def _fails(f, error, use):
    if f.name == "cursors.json" and isinstance(error, PermissionError):
        return use()            # in use: not worth losing the notes that are about to be shown
    with pytest.raises(type(error)):
        use()


def test_notes_are_shown_while_the_cursor_file_is_in_use(hub, monkeypatch):
    memory.add(hub, "use tabs", by="codex")
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", lambda s: None)
        m.setattr(os, "replace", refuse(float("inf"), None))
        assert [e["text"] for e in memory.delta(hub, "claude")] == ["use tabs"]
    assert [e["text"] for e in memory.delta(hub, "claude")] == ["use tabs"]       # not counted, so once more
    assert memory.delta(hub, "claude") == []


def test_doctor_hears_of_a_file_damaged_in_a_hook(hub):
    f, use, _ = _cursors(hub)
    f.write_text(BAD, encoding="utf-8")
    hooktimeout.run("mem delta", lambda: use() and 0, hub, 5)
    assert [(e["type"], e["step"]) for e in hooktimeout.recent_errors(hub)] == [("Damaged", "cursors.json kept aside")]


def test_a_project_ignores_what_was_kept_aside(tmp_path):
    project.init(tmp_path)
    assert ".ccx/cursors.json.*" in (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("bad", [BAD, "[1, 2]"])
def test_the_kind_backfill_says_that_the_file_is_damaged(hub, bad):
    f = hub.state / "routing-state.json"
    f.write_text(bad, encoding="utf-8")
    assert learn.backfill_kinds(hub).get("bad_state")
    assert f.read_text(encoding="utf-8") == bad


@pytest.mark.parametrize("error", [OSError("disk full"), PermissionError("in use")])
def test_a_write_that_fails_says_so_and_leaves_the_old_file(place, monkeypatch, error):
    """A hint that could not be counted is not shown either: it would come back every turn."""
    f, use, module = place
    before = b'{"counts": {}, "other": 7}'
    f.write_bytes(before)
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", lambda s: None)
        m.setattr(module.os, "replace", refuse(float("inf"), None, error))
        fails(f, error, use)
    assert f.read_bytes() == before and not leftovers(f) and not aside(f)


@pytest.mark.parametrize("call", ["replace", "rename"])
def test_a_file_in_use_for_a_moment_is_waited_for(place, monkeypatch, call):
    f, use, module = place
    f.write_text(BAD, encoding="utf-8")
    waited = []
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", own_sleep(waited.append))
        m.setattr(module.os, call, refuse(2, getattr(os, call)))
        use()
    assert json.loads(f.read_text(encoding="utf-8")) and len(aside(f)) == 1 and not leftovers(f)
    assert sum(waited) < 1                  # a hook has 2 seconds


def test_a_damaged_file_that_cannot_be_moved_is_not_written_over(place, monkeypatch):
    f, use, module = place
    f.write_text(BAD, encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", lambda s: None)
        m.setattr(module.os, "rename", refuse(float("inf"), None))
        fails(f, PermissionError(), use)
    assert f.read_text(encoding="utf-8") == BAD and not aside(f) and not leftovers(f)


def test_an_unreadable_file_is_not_written_over(place, monkeypatch):
    f, use, _ = place
    f.write_text('{"counts": {}, "other": 7}', encoding="utf-8")
    real = Path.read_text

    def read(self, *a, **k):
        if self == f:
            raise PermissionError("in use")
        return real(self, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(time, "sleep", lambda s: None)
        m.setattr(Path, "read_text", read)
        with pytest.raises(PermissionError):
            use()
    assert json.loads(f.read_text(encoding="utf-8"))["other"] == 7 and not aside(f)


def test_reading_alone_moves_nothing(hub):
    """Readers hold no lock: only a writer may move a damaged file, and a read-only command still gets its defaults."""
    routing, _, tr = _routing(hub)
    cursors = _cursors(hub)[0]
    for f in (routing, cursors):
        f.write_text(BAD, encoding="utf-8")
    assert tr.load_state()["counts"] == {} and memory.load_cursors(hub) == {}
    assert routing.read_text(encoding="utf-8") == cursors.read_text(encoding="utf-8") == BAD


def test_a_killed_writers_temporary_file_is_swept(place):
    f, use, _ = place
    child = subprocess.Popen([sys.executable, "-c", ""])
    child.wait()
    old = f.with_name(f"{f.name}.{child.pid}.tmp")
    old.write_text("{", encoding="utf-8")
    os.utime(old, (1, 1))
    use()
    assert not leftovers(f)


def test_a_file_seen_half_written_is_read_again(place, monkeypatch):
    """An older ccx still writes in place: a reader can meet an empty file for a moment."""
    f, use, _ = place
    f.write_text("", encoding="utf-8")
    monkeypatch.setattr(time, "sleep", own_sleep(lambda s: f.write_text('{"counts": {}, "other": 7}', encoding="utf-8")))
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
