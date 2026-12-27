"""Claude Code and dsh name the folder of a project's conversations after its path and leave out what is no letter or digit,
so two projects can share one: a conversation counts for the folder it says it was opened in."""
import json
import os
import re
import time

import pytest

from ccx import context_share, transcript

NAMES = ("项目甲", "项目乙")          # the same number of characters outside ASCII: one name for both


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    here, there = (tmp_path / n for n in NAMES)
    here.mkdir()
    there.mkdir()
    return tmp_path / "home", here, there


def claude(home, folder, sid, at, *records):
    d = home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder.resolve()))
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sid}.jsonl"
    f.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8", newline="")
    os.utime(f, (at, at))
    return f


def said(text, cwd=None):
    return {"type": "user", "message": {"content": text}, **({"cwd": str(cwd)} if cwd else {})}


def newest(home, folder, **kw):
    f = transcript.find_session("claude", folder, set(), claude_home=home, **kw)
    return f and f.stem


def test_the_other_projects_conversation_is_not_this_ones(two):
    home, here, there = two
    claude(home, here, "mine", 1000, {"type": "summary"}, said("a", here))
    claude(home, there, "theirs", 2000, {"type": "summary"}, said("b", there))
    assert (newest(home, here), newest(home, there)) == ("mine", "theirs")
    assert newest(home, here, session="theirs") == "theirs"              # named by the person


def test_none_of_its_own_is_none(two):
    home, here, there = two
    claude(home, there, "theirs", 2000, said("b", there))
    assert newest(home, here) is None


@pytest.mark.parametrize("records", [
    lambda here, away: [said("a", away), said("b", here)],               # begun elsewhere, gone on with here
    lambda here, away: [said("a", away)],
    lambda here, away: [said("a", here), said("b", here / "sub")],
    lambda here, away: [said("a", "no\0folder"), said("b", ["x"]), said("c", here)],
], ids=["gone on here", "brought here", "went into a subfolder", "no folder's name"])
def test_what_was_found_before_is_still_found(two, tmp_path, records):
    home, here, _ = two
    claude(home, here, "mine", 1000, *records(here, tmp_path / "quite-another-name"))
    assert newest(home, here) == "mine"


@pytest.mark.parametrize("records", [lambda gone: [said("a")], lambda gone: [said("a", gone)]], ids=["says nothing", "the folder is gone"])
def test_one_that_may_be_another_projects_is_taken_only_by_its_name(two, records):
    home, here, _ = two
    claude(home, here, "whose", 2000, *records(here.with_name("项目丙")))
    assert newest(home, here) is None and newest(home, here, session="whose") == "whose"
    claude(home, here, "mine", 1000, said("a", here))
    assert newest(home, here) == "mine"


def test_a_folder_that_is_gone_keeps_its_own(two):
    home, here, _ = two
    claude(home, here, "mine", 1000, said("a", here))
    here.rmdir()
    assert newest(home, here) == "mine"


def test_a_damaged_record_is_passed_over(two):
    home, here, there = two
    f = claude(home, there, "theirs", 2000, said("b", there))
    f.write_bytes(b'{"cwd": "cut o\n["cwd"]\n' + f.read_bytes())
    assert newest(home, here) is None


def dsh(folder, sid, at):
    """The file's path as ccx lists it: on Windows it has the prefix for long paths."""
    from ccx.agents.dsh import _long, dsh_home
    name = "--" + re.sub(r"[^A-Za-z0-9_]+", "-", str(folder.resolve())) + "--"
    f = _long(dsh_home() / "sessions") / name / sid / "session.v4.jsonl.zstd"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"")
    os.utime(f, (at, at))
    return f


def test_dsh_says_it_in_its_first_line(two, monkeypatch):
    _, here, there = two
    where = {str(dsh(here, "session-1", 1000)): here, str(dsh(there, "session-2", 2000)): there}
    opened = []

    def lines(f):
        opened.append(f.parent.name)
        return [json.dumps({"type": "session", "id": f.parent.name, "cwd": str(where[str(f)])})]
    monkeypatch.setattr(context_share, "dsh_lines", lines)

    def found(folder, **kw):
        f = context_share.find("dsh", folder, **kw)
        return f and f.parent.name
    assert (found(here), found(there)) == ("session-1", "session-2")
    assert found(here, session="session-2") == "session-2"
    away = here.parent / "quite-another-name"
    away.mkdir()
    for moved, got in ((away, "session-2"), (here.with_name("项目丙"), "session-1")):       # brought here; a folder that is gone
        where[next(f for f in where if "session-2" in f)] = moved
        assert found(here) == got and found(here, session="session-2") == "session-2"
    opened.clear()
    assert found(there, since_mtime=3000) is None and opened == []
    for unread in (None, [], ["no record"], ["[]"], ['{"type": "session"}']):
        monkeypatch.setattr(context_share, "dsh_lines", lambda f, got=unread: got)
        assert found(here) is None and found(here, session="session-2") == "session-2"       # cannot be told


def test_a_turn_does_not_look_into_it_again(two, monkeypatch):
    """To read a dsh file starts a program, and the hook of a turn has two seconds."""
    from ccx.config import Paths
    home, here, there = two
    now = time.time()
    f = dsh(there, "session-2", now)
    opened = []

    def lines(path):
        opened.append(path)
        return [json.dumps({"type": "session", "cwd": str(there)}), json.dumps(
            {"type": "user/message", "time": int(now * 1000), "data": {"content": [{"type": "text", "text": "their words"}]}})]
    monkeypatch.setattr(context_share, "dsh_lines", lines)
    cursor = here / ".ccx" / "seen" / "others.claude.json"
    cursor.parent.mkdir(parents=True)
    cursor.write_text(json.dumps({"deepseek": {"file": str(f), "mtime": 1, "ts": 1}}), encoding="utf-8")     # an earlier ccx took it

    def turn(folder, later=None):
        return context_share.turn_delta(Paths(home), folder, "claude", others=["deepseek"], later=later)
    assert (turn(here), len(opened)) == ("", 1)
    os.utime(f, (now + 5, now + 5))                                      # it is still being written to
    assert (turn(here), len(opened)) == ("", 1)
    later = []
    assert "their words" in turn(there, later)
    [step() for step in later]
    opened.clear()
    assert (turn(there), opened) == ("", [])


def test_what_an_earlier_ccx_took_for_this_projects_is_looked_at_again(two, monkeypatch):
    from ccx.config import Paths
    home, here, _ = two
    now = time.time()
    f = dsh(here, "session-2", now)
    monkeypatch.setattr(context_share, "dsh_lines", lambda path: [json.dumps({"type": "session", "cwd": str(here.with_name("项目丙"))}), json.dumps(
        {"type": "user/message", "time": int(now * 1000), "data": {"content": [{"type": "text", "text": "their words"}]}})])
    cursor = here / ".ccx" / "seen" / "others.claude.json"
    cursor.parent.mkdir(parents=True)
    cursor.write_text(json.dumps({"deepseek": {"places": {str(f): True}}}), encoding="utf-8")
    assert context_share.turn_delta(Paths(home), here, "claude", others=["deepseek"]) == ""


def test_a_turn_that_is_cut_short_keeps_what_it_found_out(two, monkeypatch):
    from ccx.config import Paths
    home, here, there = two
    now = time.time()
    newest_first = [dsh(there, f"session-{n}", now - n) for n in (1, 2, 3)]
    opened = []

    def lines(path):
        opened.append(path)
        if len(opened) % 2 == 0:
            raise KeyboardInterrupt                                      # the hook's time is up in the middle of the second
        return [json.dumps({"type": "session", "cwd": str(there)})]
    monkeypatch.setattr(context_share, "dsh_lines", lines)
    big = here / "codex.jsonl"
    big.write_text("", encoding="utf-8")
    find = context_share.find
    monkeypatch.setattr(context_share, "find", lambda agent, *a, **kw: big if agent == "codex" else find(agent, *a, **kw))
    monkeypatch.setattr(context_share, "_new_events", lambda agent, f, seen, since, at, save: save({"off": 8}) or ([], {"off": 9}))
    cursor, was = here / ".ccx" / "seen" / "others.claude.json", {"file": "an older one", "mtime": 5, "ts": 6}
    cursor.parent.mkdir(parents=True)
    cursor.write_text(json.dumps({"deepseek": was, "other": {"ts": 7}}), encoding="utf-8")

    def turn():
        return context_share.turn_delta(Paths(home), here, "claude", others=["codex", "deepseek"])
    for _ in newest_first[1:]:
        with pytest.raises(KeyboardInterrupt):
            turn()
        kept = json.loads(cursor.read_text(encoding="utf-8"))
        assert kept["deepseek"].pop("opened") and kept == {"deepseek": was, "other": {"ts": 7}, "codex": {"off": 8}}
    assert turn() == ""
    assert opened == [newest_first[i] for i in (0, 1, 1, 2, 2)]


def test_one_that_does_not_say_is_looked_at_again_once_it_was_written_to(two, monkeypatch):
    _, here, _ = two
    f, opened, places = dsh(here, "session-1", 1000), [], {}
    monkeypatch.setattr(context_share, "dsh_lines", lambda path: opened.append(path))
    for at, times in ((1000, 1), (1000, 1), (2000, 2)):
        os.utime(f, (at, at))
        assert context_share.find("dsh", here, places=places) is None and len(opened) == times


def test_one_that_was_brought_here_is_looked_at_once(two, monkeypatch):
    _, here, _ = two
    f, opened, places = dsh(here, "session-1", 1000), [], {}
    monkeypatch.setattr(context_share, "dsh_lines", lambda path: opened.append(path) or [json.dumps({"cwd": str(here / "away")})])
    for at in (1000, 2000):
        os.utime(f, (at, at))
        assert context_share.find("dsh", here, places=places) == f and len(opened) == 1


def test_the_other_projects_conversations_are_not_counted_as_the_persons_here(two, monkeypatch):
    from ccx import closing
    home, here, there = two
    monkeypatch.setattr("ccx.config.claude_home", lambda: home)
    claude(home, here, "mine", 1000, said("a", here))
    claude(home, there, "theirs", 2000, said("b", there))
    monkeypatch.setattr(closing.archive, "finished_runs", lambda p: [])
    rows, _ = closing._chats(None, here, [], set())
    assert [r["count"] for r in rows if (r["tool"], r["whose"]) == ("claude", "you")] == [1]


def test_an_old_conversation_is_not_opened_for_a_turn(two):
    home, here, _ = two
    claude(home, here, "mine", 1000, said("a", here))
    assert (newest(home, here, since_mtime=999), newest(home, here, since_mtime=1001)) == ("mine", None)
