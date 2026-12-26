"""Claude Code and dsh name the folder of a project's conversations after its path and leave out what is no letter or digit,
so two projects can share one: a conversation counts for the folder it says it was opened in."""
import json
import os
import re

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
    lambda here, away: [said("a")],                                      # does not say where
    lambda here, away: [said("a", away), said("b", here)],               # begun elsewhere, gone on with here
    lambda here, away: [said("a", away)],
    lambda here, away: [said("a", here), said("b", here / "sub")],
], ids=["says nothing", "gone on here", "brought here", "went into a subfolder"])
def test_what_was_found_before_is_still_found(two, tmp_path, records):
    home, here, _ = two
    claude(home, here, "mine", 1000, *records(here, tmp_path / "quite-another-name"))
    assert newest(home, here) == "mine"


def test_a_damaged_record_is_passed_over(two):
    home, here, there = two
    f = claude(home, there, "theirs", 2000, said("b", there))
    f.write_bytes(b'{"cwd": "cut o\n["cwd"]\n' + f.read_bytes())
    assert newest(home, here) is None


def dsh(folder, sid, at):
    name = "--" + re.sub(r"[^A-Za-z0-9_]+", "-", str(folder.resolve())) + "--"
    f = context_share._dsh_sessions.__globals__["dsh_home"]() / "sessions" / name / sid / "session.v4.jsonl.zstd"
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
    opened.clear()
    last = next(f for f in where if "session-2" in f)
    assert found(there, known=last) == "session-2" and opened == []      # looking into one starts a program: not each turn
    assert found(there, since_mtime=3000) is None and opened == []
    for unread in (None, [], ["no record"], ["[]"], ['{"type": "session"}']):
        monkeypatch.setattr(context_share, "dsh_lines", lambda f, got=unread: got)
        assert found(here) == "session-2"                                # cannot be told: as before
