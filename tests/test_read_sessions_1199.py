"""#1199 step 4: ccx reads a tool's own conversations through its adapter's `sessions` reader. A made-up tool with
its own session format (FAKE below, given to Gemini CLI's adapter, whose own conversations ccx does not read) is
found and read for a handoff, its usage reaches the lead usage and the recent-conversations list, with no edit to
the core; a tool without a reader is said to be unread, never an error or a zero; and with one tool installed
(each of four) the messages name only what is installed."""
from __future__ import annotations

import dataclasses
import io
import json
import os
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from ccx.sessions import Sessions
from vendor_combo import installed

TOOL = "gemini"                 # an adapter without a reader of its own; FAKE is put on it


def _dir() -> Path:
    return Path(os.environ["FAKE_SESSIONS"])


def _find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False):
    here = str(Path(root).resolve()).lower()
    files = sorted(_dir().glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files:
        head = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
        if session and f.stem == session or not session and head["cwd"].lower() == here and f.stem not in exclude:
            return f
    return None


def _read(path):
    d = {"agent": TOOL, "users": [], "final": "", "plan": [], "files": [], "failed": [], "texts": [],
         "session": path.stem, "preference_users": []}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        e = json.loads(line)
        if e["who"] == "person":
            d["users"].append(e["say"])
        else:
            d["final"] = e["say"]
            d["texts"].append(e["say"])
            d["files"] += e.get("edited", [])
    return d


def _events(since, exclude, home=None, skipped=None, unread=None, compressed=False, memo=None):
    out = []
    for f in _dir().glob("*.log"):
        if f.stem in exclude:
            continue
        for line in f.read_text(encoding="utf-8").splitlines()[1:]:
            e = json.loads(line)
            if e["who"] == "tool" and e["t"] >= since:
                out.append({"ts": e["t"], "agent": TOOL, "role": "lead", "session": f.stem, "model": "fake-pro",
                            "usage": {"input_tokens": e["in"], "cached_input_tokens": 0,
                                      "cache_write_tokens": 0, "output_tokens": e["out"]}})
    return out, []


def _stream_floor(stdout):
    """Its stream says `spent IN` lines as it goes: a stopped run spent at least the last one."""
    seen = [int(x.split()[1]) for x in stdout.splitlines() if x.startswith("spent ")]
    return {"input_tokens": seen[-1], "output_tokens": 0} if seen else {}


FAKE = Sessions(find=_find, read=_read, events=_events, session_id=lambda f: f.stem, stream_floor=_stream_floor)


@pytest.fixture
def fake_tool(tmp_path, monkeypatch):
    """Gemini CLI's adapter now names FAKE as its reader; one conversation of it in this folder."""
    from ccx import agents
    d = tmp_path / "fake-sessions"
    d.mkdir()
    monkeypatch.setenv("FAKE_SESSIONS", str(d))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    now = time.time()
    lines = [{"cwd": str(work.resolve())},
             {"who": "person", "say": "please add a retry to the upload"},
             {"who": "tool", "say": "added retry with backoff in upload.py", "edited": ["upload.py"],
              "t": now - 60, "in": 1500, "out": 300}]
    (d / "s-1.log").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    real_get = agents.get
    changed = dataclasses.replace(real_get(TOOL), sessions="test_read_sessions_1199:FAKE")
    monkeypatch.setattr(agents, "get", lambda n: changed if n == TOOL else real_get(n))
    return work


def _cli(*argv) -> str:
    from ccx import cli
    buf = io.StringIO()
    with redirect_stdout(buf):
        cli.main(list(argv))
    return buf.getvalue()


def _both(*argv) -> tuple[int, str]:
    """(exit code, what was printed on stdout and stderr), however the command ends."""
    from contextlib import redirect_stderr
    from ccx import cli
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(list(argv))
    except (ValueError, SystemExit) as e:
        rc, err = (e.code if isinstance(e, SystemExit) else 1), io.StringIO(err.getvalue() + str(e))
    return (rc or 0), out.getvalue() + err.getvalue()


def test_a_handoff_reads_a_new_tools_own_session_through_its_adapter(fake_tool):
    out = _cli("handoff", "--from-transcript", TOOL, "--to", "any", "--print")
    assert "please add a retry to the upload" in out
    assert "added retry with backoff in upload.py" in out
    assert "upload.py" in out


def test_its_usage_reaches_the_lead_usage_and_the_recent_conversations(fake_tool):
    from ccx import context, usage
    from ccx.config import paths
    evs, _ = usage.lead_events(time.time() - 3600, set())
    mine = [e for e in evs if e["agent"] == TOOL]
    assert len(mine) == 1 and mine[0]["usage"]["input_tokens"] == 1500
    rows = [r for r in context.sessions(paths(), hours=1) if r["agent"] == TOOL]
    assert rows and rows[0]["session"] == "s-1" and rows[0]["turns"] == 1


def test_memory_suggestions_read_it_too(fake_tool, monkeypatch):
    from ccx import memsuggest
    from ccx.config import paths
    seen = []
    monkeypatch.setattr(memsuggest, "gather", lambda d, path, limit=8: seen.append(d) or [])
    memsuggest.from_session(paths(), TOOL, Path(os.environ["FAKE_SESSIONS"]) / "s-1.log")
    assert seen and seen[0]["users"] == ["please add a retry to the upload"]      # read by FAKE, not another format


def test_a_stopped_runs_floor_is_read_from_its_own_stream(fake_tool):
    """A stopped run whose conversation cannot be read: the floor comes from the tool's own reader (#1240's
    stream_floor), Claude Code's as before, nothing for a tool without one."""
    from ccx import recover
    assert recover.stream_floor(TOOL, "starting\nspent 900\nspent 1200\n") == {"input_tokens": 1200, "output_tokens": 0}
    assert recover.stream_floor("dsh", "spent 900\n") == {}
    line = json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 7,
                       "cache_read_input_tokens": 50, "output_tokens": 1}}})
    got = recover.stream_floor("claude", line)
    assert got.get("input_tokens") == 7 and got.get("output_tokens") == 0


def test_a_tool_whose_sessions_are_not_read_is_said_so_not_zero(tmp_path):
    from ccx import sessions, trial
    from ccx.config import paths
    assert sessions.of("dsh") is None and sessions.events("dsh", 0, set()) == ([], [])
    got = trial._lead(paths(), "dsh", time.time() - 3600, time.time(), "abc", set())
    assert got["turns"] == 0 and "cannot read" in got["unmeasured"] and "dsh" in got["unmeasured"].lower()


@pytest.mark.parametrize("only", ["claude", "codex", "gemini", "dsh"])
def test_with_one_tool_installed_the_session_messages_name_only_it(tmp_path, monkeypatch, only):
    """`ccx mem suggest` and `ccx handoff --print` without a tool named: never point at a tool that is not there."""
    installed(monkeypatch, (only,))
    monkeypatch.chdir(tmp_path)
    for argv in (("mem", "suggest"), ("handoff", "--to", "any", "--print")):
        rc, text = _both(*argv)
        assert rc != 0, (argv, text)
        for other in ("claude", "codex"):
            if other != only:
                assert other not in text.lower(), (argv, text)
        if only in ("claude", "codex"):
            assert only in text, (argv, text)
        else:
            assert "cannot read" in text, (argv, text)
