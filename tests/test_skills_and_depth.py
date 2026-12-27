"""[claude_subagent] skills = true reaches a Claude write run, and a run that may delegate again (defaults.max_depth) is not
told that it may not."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

from ccx import nested  # noqa: E402
from ccx.agents.claude_start import claude_slim_flags  # noqa: E402
from ccx.config import Paths, load_config  # noqa: E402
from ccx.prompts import CONTINUE, CONTINUE_SLIM, HAND_ON_LEAD, NO_HAND_ON, PROMPT, PROMPT_SLIM, hand_on  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402

FULL = {"model": "sonnet", "effort": "medium"}        # not a lean rung
OPEN = "[defaults]\nmax_depth = {}\n"


def shipped() -> dict:
    return load_config()["claude_subagent"]


def tools(cfg: dict, mode: str = "write", **kw) -> list[str] | None:
    argv = claude_slim_flags({"claude_subagent": cfg}, mode, **kw)
    return argv[argv.index("--tools") + 1].split(",") if "--tools" in argv else None


def test_with_skills_on_a_write_run_has_the_skill_tool():
    own = shipped()
    assert own["skills"] is True and "Skill" not in own["tools_write"]
    assert tools(own) == [*own["tools_write"].split(","), "Skill"]
    assert tools(own, agent_tool=True)[-2:] == ["Agent", "Skill"]
    assert tools({**own, "tools_write": "Read, Skill"}) == ["Read", " Skill"]                  # named already: not twice
    assert tools({**own, "tools_write": ""}) is None                                          # all tools, Skill among them


def test_where_there_are_no_skills_the_list_stays():
    own = shipped()
    off = claude_slim_flags({"claude_subagent": {**own, "skills": False}}, "write")
    assert off[off.index("--tools") + 1] == own["tools_write"] and "--disable-slash-commands" in off
    assert tools(own, no_skills=True) == own["tools_write"].split(",")
    assert tools(own, "read") == own["tools_read"].split(",")


def test_what_a_run_starts_claude_with():
    def got(mode="write", **kw):
        argv = B.capture("claude", mode, **kw)["argv"]
        return argv, argv[argv.index("--tools") + 1].split(",")
    argv, named = got(req_kw=FULL)
    assert "Skill" in named and "--disable-slash-commands" not in argv
    # not allowed beforehand: a skill that gives itself tools or hooks is then refused
    assert "Skill" not in argv[argv.index("--allowed-tools") + 1]
    assert "Skill" not in got("read", req_kw=FULL)[1]
    argv, named = got(req_kw=FULL, subagent={"clean": True})
    assert "Skill" not in named and "--disable-slash-commands" in argv
    assert "Skill" not in got(req_kw={**FULL, "allow_subagents": False})[1]                    # a skill can start one
    argv, named = got()                                                                       # the lean rung
    assert "Skill" not in named and "--disable-slash-commands" in argv
    argv, named = got(req_kw=FULL, tiers_extra="[claude_subagent]\nskills = false\n")
    assert "Skill" not in named and "--disable-slash-commands" in argv


@pytest.mark.parametrize("text", [PROMPT, PROMPT_SLIM, CONTINUE, CONTINUE_SLIM])
def test_the_rule_is_there_once_and_only_where_it_is_allowed(text):
    assert hand_on(text, None) == text
    none = hand_on(text, 0)            # a session that goes on may have been told before that it may
    assert none.count(NO_HAND_ON) == 1 and "ccx run`" not in none and (none == text) == (NO_HAND_ON in text)
    one, two = hand_on(text, 1), hand_on(text, 2)
    for said, left in ((one, "one more level"), (two, "2 more levels")):
        assert NO_HAND_ON not in said and said.count("only with `ccx run`") == said.count(left) == 1
    assert "may not hand it on" in one and "may not hand it on" not in two
    cut = NO_HAND_ON if NO_HAND_ON in text else "{mode_text}"
    before, after = text.split(cut)
    assert one.startswith(before) and one.endswith(after)                                      # all the rest is as it was


@pytest.mark.parametrize("to", ["claude", "codex"])
def test_a_run_is_told_what_the_setting_allows(to):
    def said(deep=None, env=None, mode="write", **kw):
        return B.capture(to, mode, tiers_extra=OPEN.format(deep) if deep else "", env_extra=env, req_kw=kw)["prompt"]
    as_shipped = said()
    assert NO_HAND_ON in as_shipped and "ccx run`" not in as_shipped
    assert said(1) == as_shipped
    assert "one more level" in said(2) and NO_HAND_ON not in said(2)
    assert "2 more levels" in said(3) and "one more level" in said(3, {"CCX_DEPTH": "1"})
    assert said(2, {"CCX_DEPTH": "1"}) == as_shipped                                          # that was the last one
    # a read run could start one that writes; --no-subagents: nobody else
    assert NO_HAND_ON in said(2, mode="read") and NO_HAND_ON in said(2, allow_subagents=False)


def test_the_note_about_the_leads_context_does_not_take_it_back(monkeypatch):
    from ccx import context_share
    monkeypatch.setattr(context_share, "wanted", lambda *a: True)
    monkeypatch.setattr(context_share, "for_run", lambda *a, **k: ("SHARED", {"source": "test"}))
    assert HAND_ON_LEAD in B.capture("codex", "write", tiers_extra=OPEN.format(2))["prompt"]
    closed = B.capture("codex", "write")["prompt"]
    assert "you are the implementer" in closed and HAND_ON_LEAD not in closed


@pytest.mark.parametrize("deep, env, left", [(1, None, None), (2, None, 1), (3, "1", 1), (2, "1", 0), (1, "4", None)])
def test_levels_left(monkeypatch, deep, env, left):
    monkeypatch.delenv("CCX_DEPTH", raising=False)
    if env:
        monkeypatch.setenv("CCX_DEPTH", env)
    assert nested.levels_below({"defaults": {"max_depth": deep}}) == left
    assert nested.levels_below({}) is None


class TestASessionThatGoesOn(AdapterEnv):
    def test_the_next_task_in_it_takes_the_permission_back(self):
        """The first task was told that it may hand parts on; a stricter one in the same session has to say no."""
        tiers = Paths(self.hub).user_tiers
        tiers.parent.mkdir(parents=True, exist_ok=True)

        def next_prompt(*flags):
            self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--review", "off", "--context", "off", *flags,
                   "fix a.py", env={"CCX_LEAD_SESSION": "one-lead"})
            return self.calls()[-1]["prompt"]
        tiers.write_text(OPEN.format(2), encoding="utf-8")
        assert "same session" not in (first := next_prompt("--mode", "write")) and "one more level" in first
        for stricter in (("--mode", "write", "--no-subagents"), ("--mode", "read")):
            now = next_prompt(*stricter)
            assert "same session" in now and NO_HAND_ON in now and "ccx run`" not in now
        assert "same session" in (again := next_prompt("--mode", "write")) and "one more level" in again     # by its own words
        tiers.write_text("", encoding="utf-8")
        assert NO_HAND_ON not in next_prompt("--mode", "write")                                 # as shipped: as it was

    def test_a_job_resumed_keeps_what_it_was_held_to(self):
        """Its session never began, so its whole opening text is written again."""
        tiers = Paths(self.hub).user_tiers
        tiers.parent.mkdir(parents=True, exist_ok=True)
        tiers.write_text(OPEN.format(2), encoding="utf-8")
        for flags in ([], ["--no-subagents"]):
            out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--review", "off", "--mode", "write",
                         *flags, "fix a.py")
            f = self.hub / "ccx" / "runs" / out["run_id"] / "run.json"
            f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "session_id": None}), encoding="utf-8")
            self.j("resume", out["run_id"], "go on")
            now = self.calls()[-1]["prompt"]
            assert "[ccx sub-task] You are" in now and (NO_HAND_ON in now) == bool(flags), now[:400]
