"""#1199 step 4, part c: the page, the skill statistics, setup's cold start, the model swap and the fixed words ask the
adapters, not the names of two tools. Each test has at least one group with no Claude Code and, where a third tool
is needed, gives Gemini CLI's adapter the made-up reader of test_read_sessions_1199 (plus the fields this PR adds:
a field the code does not know yet is left out, so a test of the old code fails on what it says, not on a TypeError)."""
from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path

import pytest

import test_read_sessions_1199 as F
from ccx import agents
from ccx.config import load_config, paths
from ccx.sessions import Sessions
from vendor_combo import installed

TOOL = F.TOOL                    # gemini: an adapter with no reader of its own


def _fake(**extra) -> Sessions:
    """F.FAKE plus fields of Sessions this tree has (a newer field is skipped when the tree has not got it)."""
    have = Sessions.__dataclass_fields__
    return dataclasses.replace(F.FAKE, **{k: v for k, v in extra.items() if k in have})


def _give(monkeypatch, sessions: Sessions | None, **fields) -> None:
    """Gemini CLI's adapter gets `sessions` (a reader made in this module) and `fields` (e.g. can_lead=True)."""
    real = agents.get
    changed = dataclasses.replace(real(TOOL), sessions="test_ui_rest_1199:READER" if sessions else None, **fields)
    monkeypatch.setitem(globals(), "READER", sessions)
    monkeypatch.setattr(agents, "get", lambda n: changed if n == TOOL else real(n))


# ---------------------------------------------------------------- the page: who can lead
def test_the_switch_lead_panel_follows_the_tools_that_can_lead(tmp_path, monkeypatch):
    """No Claude Code here: Codex leads, a third tool that can lead gets its button, and a handoff to it counts as
    the lead (the page used to know three names)."""
    from ccx import project, ui
    installed(monkeypatch, ("codex", TOOL))
    _give(monkeypatch, None, can_lead=True)
    root = tmp_path / "proj"
    root.mkdir()
    project.handoff(root, "codex", TOOL, "done: x")
    sw = ui.lead_switch(ui.Reader(paths()), root, [])
    assert sw["current"] == TOOL
    assert [b["handoff"]["to"] for b in sw["ctl"]] == ["codex"]
    root2 = tmp_path / "proj2"
    root2.mkdir()
    project.handoff(root2, TOOL, "codex", "done: y")
    sw = ui.lead_switch(ui.Reader(paths()), root2, [])
    assert sw["current"] == "codex" and [b["handoff"]["to"] for b in sw["ctl"]] == [TOOL]
    assert sw["ctl"][0]["label"] == f"b_cont_{TOOL}"
    served = json.loads(ui._static("strings.json"))                           # no string of its own: made from its label
    assert served["en"]["b_cont_gemini"] == "Continue with Gemini CLI" and "b_cont_codex" in served["en"]


def test_the_switch_lead_buttons_of_the_usual_leads_keep_their_strings(tmp_path, monkeypatch):
    from ccx import project, ui
    assert ui._static("strings.json") == (Path(ui.__file__).parent / "ui_static" / "strings.json").read_bytes()
    installed(monkeypatch, ("claude", "codex", "dsh"))
    root = tmp_path / "p"
    root.mkdir()
    project.handoff(root, "codex", "claude", "x")
    sw = ui.lead_switch(ui.Reader(paths()), root, [])
    assert [b["label"] for b in sw["ctl"]] == ["b_cont_codex", "b_cont_dsh"]


# ---------------------------------------------------------------- the page: its own sessions
def test_a_run_on_a_third_tool_is_followed_in_that_tools_own_file(tmp_path, monkeypatch):
    """The page found a running run's conversation only under Codex's and Claude Code's folders."""
    from ccx import ui
    f = tmp_path / "s-9.log"
    f.write_text("x", encoding="utf-8")
    seen = {}

    def session_file(session, home=None):
        seen["id"] = session
        return f if session == "s-9" else None
    _give(monkeypatch, _fake(session_file=session_file))
    rd = ui.Reader(paths())
    assert ui._session_file(rd, TOOL, "s-9") == f and seen["id"] == "s-9"
    assert ui._session_file(rd, TOOL, "s-0") is None


def test_the_lead_of_a_session_is_named_for_a_third_tool(tmp_path, monkeypatch):
    from ccx import ui
    f = tmp_path / "s-9.log"
    f.write_text("x", encoding="utf-8")
    _give(monkeypatch, _fake(session_file=lambda s, home=None: f if s == "s-9" else None), can_lead=True)
    rd = ui.Reader(paths())
    assert ui._lead_of_session(rd, "s-9", "user")["agent"] == TOOL             # found in its own file, caller unknown
    assert ui._lead_of_session(rd, "s-0", TOOL)["agent"] == TOOL               # file gone: still the caller's name
    assert ui._lead_of_session(ui.Reader(paths()), "s-0", "user")["agent"] is None
    assert ui._lead_of_session(ui.Reader(paths()), "s-0", "dsh")["agent"] is None   # dsh: no reader, as before


def test_the_handoff_button_reads_a_third_leads_conversation(tmp_path, monkeypatch):
    """`ccx handoff --by <tool>` from the page adds --from-transcript when that tool's file for the folder is there."""
    from ccx import ui
    monkeypatch.chdir(tmp_path)
    work = tmp_path / "w"
    work.mkdir()
    (tmp_path / "fake").mkdir()
    monkeypatch.setenv("FAKE_SESSIONS", str(tmp_path / "fake"))
    (tmp_path / "fake" / "s-1.log").write_text(json.dumps({"cwd": str(work.resolve())}) + "\n", encoding="utf-8")
    _give(monkeypatch, _fake(), can_lead=True)
    argv, f = ui.handoff_argv(paths(), ["ccx", "handoff", "--to", "codex", "--by", TOOL, "--cwd", str(work)], TOOL)
    assert f and "--from-transcript" in argv and argv[argv.index("--from-transcript") + 1] == TOOL
    argv, f = ui.handoff_argv(paths(), ["ccx", "handoff", "--to", "codex", "--by", "dsh", "--cwd", str(work)], "dsh")
    assert f is None and "--from-transcript" not in argv                       # dsh: no reader, said by not adding it


# ---------------------------------------------------------------- the model swap
def test_a_model_the_account_lacks_is_swapped_for_every_tool(monkeypatch):
    """_usable asked "is it one of codex, claude, gemini, dsh": Antigravity (and any later tool) never got the swap."""
    from ccx import learn, plan
    monkeypatch.setattr(learn, "is_unavailable", lambda p, a, m: a == "antigravity" and m == "big")
    monkeypatch.setattr(learn, "substitute", lambda p, a, m, e, allow=None: ("small", "low"))
    spec = plan._rung_spec("antigravity:big:high")
    spec["tier"] = "T2"
    got = plan._usable(paths(), spec)
    assert got["model"] == "small" and got["substituted_for"] == "antigravity:big:high" and got["tier"] == "T2"
    same = plan._rung_spec("antigravity:fine:high")
    assert plan._usable(paths(), same) is same


# ---------------------------------------------------------------- setup's cold start
def test_setup_cold_start_names_only_the_installed_tools_that_are_read(monkeypatch):
    """Codex and Gemini installed: the hint no longer sends the person to Claude Code's sessions."""
    from ccx import setup
    installed(monkeypatch, ("codex", TOOL))
    _give(monkeypatch, _fake())
    said = []
    w = type("W", (), {"yes": True, "quick": False, "interactive": False, "say": lambda self, m: said.append(m)})()
    setup.cold_start(w, None)
    assert "--from-transcript codex|gemini`" in said[0] and "claude" not in said[0]
    installed(monkeypatch, ("claude", "codex"))
    said.clear()
    setup.cold_start(w, None)
    assert "--from-transcript claude|codex`" in said[0]


def test_setup_cold_start_reads_every_tools_recent_sessions(tmp_path, monkeypatch):
    """No Claude Code or Codex sessions: a third tool's recent conversation (its reader's own list) is offered."""
    from ccx import setup
    mine = tmp_path / "s-5.log"
    mine.write_text("x", encoding="utf-8")
    now = time.time()
    _give(monkeypatch, _fake(recent=lambda since, home=None: [(now - 10, mine)] if now - 10 >= since else []))
    assert setup.recent_sessions(days=3, now=now) == [(TOOL, mine)]
    assert setup.recent_sessions(days=0.00001, now=now + 5000) == []


# ---------------------------------------------------------------- skill statistics
def _skill_dir(tmp_path: Path) -> Path:
    sk = tmp_path / "skills" / "my-skill"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: my-skill\ndescription: does a thing\n---\nbody\n", encoding="utf-8")
    return tmp_path / "skills"


def test_skill_stats_count_a_third_tools_loads(tmp_path, monkeypatch):
    from ccx import skillstats
    now = time.time()
    _give(monkeypatch, _fake(skill_loads=lambda home, since: [("my-skill", now - 5)]))
    installed(monkeypatch, ("codex", TOOL))
    empty = tmp_path / "none"
    s = skillstats.stats([_skill_dir(tmp_path)], empty, empty, days=7, now=now)
    row = next(r for r in s["used"] if r["skill"] == "my-skill")
    assert row[TOOL] == 1 and row["claude"] == 0 and row["codex"] == 0
    text = skillstats.render(s)
    assert "gemini" in text.splitlines()[2] and "Gemini CLI" in text.splitlines()[0]


def test_skill_stats_say_which_installed_tool_they_cannot_read(tmp_path, monkeypatch):
    """Not read is said, never a row of zeros that looks measured. Claude Code and Codex alone: no such line."""
    from ccx import skillstats
    empty, lib = tmp_path / "none", _skill_dir(tmp_path)
    installed(monkeypatch, ("codex", "claude", TOOL))
    s = skillstats.stats([lib], empty, empty, days=7)
    assert s["not_read"] == [TOOL] and "cannot read" in skillstats.render(s) and "Gemini CLI" in skillstats.render(s)
    installed(monkeypatch, ("codex", "claude"))
    s = skillstats.stats([lib], empty, empty, days=7)
    assert "not_read" not in s and "cannot read" not in skillstats.render(s)


# ---------------------------------------------------------------- words that named tools by hand
def test_who_hands_off_is_asked_with_the_tools_that_can_lead(monkeypatch):
    """It said "--by claude|codex|gemini": Gemini CLI cannot lead, dsh can."""
    import argparse
    from ccx.commands import memory
    installed(monkeypatch, ("codex",))                          # no lead tool around: the caller is a person
    with pytest.raises(ValueError) as e:
        memory.cmd_handoff(argparse.Namespace(by=None, from_transcript=None, cwd=None, print=False, to="codex",
                                              file=None, text=[], session=None, max_chars=1000, no_model=True,
                                              next=False))
    assert "--by claude|codex|dsh" in str(e.value) and "gemini" not in str(e.value)


def test_the_board_and_memory_texts_list_the_tools_that_can_lead(monkeypatch):
    from ccx import board, sync
    real = agents.get
    monkeypatch.setattr(agents, "get", lambda n: dataclasses.replace(real(n), can_lead=True) if n == TOOL else real(n))
    assert "ccx peek claude|codex|deepseek`" in sync.shared_line()        # it has no `context` reader (#1667)
    assert "ccx say --to claude|codex|deepseek|gemini|all" in board.rules()
    assert "ccx peek claude|codex|deepseek`" in board.rules()


def test_the_board_and_memory_texts_are_as_they_were_for_the_usual_tools():
    from ccx import board, sync
    assert "`ccx peek claude|codex|deepseek` 看" in sync.shared_line()
    assert board.rules() == board.RULES and "ccx say --to claude|codex|deepseek|all" in board.RULES


# ---------------------------------------------------------------- ability rows
def test_ability_names_pass_a_third_tools_vendor_through_and_keep_the_old_spellings():
    """The alias table only folds the old spellings of the seed file's keys; a tool added later keeps its adapter's
    vendor as it is, so nothing is merged into another tool's row (this passes before this PR too: it pins why the
    table stays as it is)."""
    from ccx import ability
    assert [ability._vendor(v) for v in ("anthropic", "openai", "google", "dsh")] == ["claude", "codex", "gemini",
                                                                                   "deepseek"]
    assert ability._vendor("acme") == "acme"


def test_skill_stats_with_claude_and_codex_only_read_as_they_always_did(tmp_path, monkeypatch):
    """Pinned (this passes before the PR too): the same two columns in the same order, the same header, no extra key."""
    from ccx import skillstats
    installed(monkeypatch, ("claude", "codex"))
    empty = tmp_path / "none"
    s = skillstats.stats([_skill_dir(tmp_path)], empty, empty, days=7)
    assert "not_read" not in s and list(s["unused"][0]) == ["skill", "claude", "codex", "last", "listing_tokens_est"]
    lines = skillstats.render(s).splitlines()
    assert lines[0] == "Shared skills loaded in the last 7 days (Claude Code / Codex session files):"
    assert lines[2] == "  skill     claude  codex  last"
