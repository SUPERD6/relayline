"""#1199 step 4, part b: statistics and words. What a tool does is asked of its adapter or of the tier table, not of
its name: a tool whose tier table says effort "default" (it takes no effort setting) gets "default" when no effort is
given, whichever tool it is; and the pages, quota and messages name only what is installed."""
from __future__ import annotations

import copy

from ccx.config import load_config


def _no_effort(cfg: dict, agent: str) -> dict:
    """The tier table as if `agent` took no effort setting (as Gemini CLI's says today)."""
    cfg = copy.deepcopy(cfg)
    for tier in cfg["tiers"].values():
        if isinstance(tier, dict) and isinstance(tier.get(agent), dict):
            tier[agent]["effort"] = "default"
    return cfg


def test_a_named_model_gets_no_effort_when_the_tools_tier_table_says_so():
    from ccx.commands.common import resolve
    from ccx.config import paths
    got, _ = resolve({"model": "gpt-x", "to": "codex"}, "claude", paths(), _no_effort(load_config(), "codex"))
    assert got["effort"] == "default"
    plain, _ = resolve({"model": "gpt-x", "to": "codex"}, "claude", paths(), load_config())
    assert plain["effort"] == "medium"                     # unchanged for a tool that takes one
    gem, _ = resolve({"model": "pro", "to": "gemini"}, "claude", paths(), load_config())
    assert gem["effort"] == "default"                      # Gemini CLI as before


def test_ask_gives_no_effort_when_the_tools_tier_table_says_so():
    from ccx.commands.common import default_effort
    assert default_effort(_no_effort(load_config(), "codex"), "codex", "low") == "default"
    assert default_effort(load_config(), "codex", "low") == "low"
    assert default_effort(load_config(), "gemini", "low") == "default"
