"""#1537: a `codex exec` run started from the Codex desktop app carries the app's originator; only `source: exec` tells
it from the person's own session. The readers that list the person's sessions leave it out."""
import json
import os
import time

import pytest

from ccx import ui, usage
from ccx.agents import sessions_codex
from ccx.agents.rollout_codex import codex_headless

DESKTOP = {"originator": "Codex Desktop"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(home))
    day = home / "sessions" / time.strftime("%Y") / time.strftime("%m") / time.strftime("%d")
    day.mkdir(parents=True)
    for sid, meta in (("mine", {**DESKTOP, "source": "vscode"}), ("from-the-app", {**DESKTOP, "source": "exec"}),
                      ("from-a-terminal", {"originator": "codex_exec", "source": "exec"}),
                      ("child", {**DESKTOP, "source": {"subagent": {"thread_spawn": {"parent_thread_id": "mine"}}}}),
                      ("review", {**DESKTOP, "source": {"subagent": "review"}})):
        (day / f"rollout-x-{sid}.jsonl").write_text(json.dumps(
            {"type": "session_meta", "payload": {"id": sid, "cwd": str(tmp_path), **meta}}) + "\n", encoding="utf-8")
        os.utime(day / f"rollout-x-{sid}.jsonl")
    return home


READERS = {
    "ccx send --list": lambda home, since: [t["thread"] for t in usage.codex_threads(home=home)],
    "ccx ui": lambda home, since: [x["session"] for x in ui._codex_leads(since, set())],
    "recent sessions": lambda home, since: [f.stem.removeprefix("rollout-x-")
                                            for _, f in sessions_codex._recent(since, home)],
}


@pytest.mark.parametrize("reader", READERS)
def test_only_the_persons_own_session_is_listed(home, reader):
    assert READERS[reader](home, time.time() - 600) == ["mine"]


@pytest.mark.parametrize("source", [None, "vscode", "cli", 7, ["exec"], {}, {"subagent": {"other": "exec"}}])
def test_any_other_source_is_not_a_headless_run(source):
    assert codex_headless({**DESKTOP, "source": source}) is False


def test_a_header_without_a_source_goes_by_its_originator():
    assert codex_headless({"originator": "codex_exec"}) is True
    assert codex_headless(DESKTOP) is False
    assert codex_headless({}) is False


def test_an_automatic_board_target_is_the_person_even_when_a_child_is_newer(home):
    from ccx.commands.board import _codex_thread
    mine, = home.rglob("rollout-x-mine.jsonl")
    os.utime(mine, (time.time() - 60,) * 2)
    assert _codex_thread(home.parent, None) == "mine"
    assert _codex_thread(home.parent, "chosen") == "chosen"


def test_no_automatic_board_target_when_only_background_threads_remain(home):
    from ccx.commands.board import _codex_thread
    mine, = home.rglob("rollout-x-mine.jsonl")
    mine.unlink()
    with pytest.raises(ValueError, match="no recent"):
        _codex_thread(home.parent, None)
