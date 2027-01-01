"""#1199 step 4, part b: statistics and words. What a tool does is asked of its adapter or of the tier table, not of
its name: a tool whose tier table says effort "default" (it takes no effort setting) gets "default" when no effort is
given, whichever tool it is; and the pages, quota and messages name only what is installed."""
from __future__ import annotations

import copy

import pytest

from ccx.config import load_config
from test_read_sessions_1199 import TOOL, _both, fake_tool  # noqa: F401 — fake_tool is a fixture used below


# ---- a third tool that only names a `sessions` reader (#1270 review)

def test_leadcost_says_it_cannot_break_down_a_tool_with_no_parser(fake_tool):
    """Its lead conversation is found through its reader, but ccx.leadcost only parses Claude Code's and Codex's
    logs: the page and `ccx lead --breakdown` say so instead of reading it as Codex's."""
    from ccx import ledger
    from ccx.config import paths
    from ccx.tokenflow import Flow
    p = paths()
    ledger.append(p, {"run_id": "r1", "to": "codex", "caller": TOOL, "lead_session": "s-1", "ts": 1.0,
                      "usage": {}, "sessions": []})
    out = Flow(p).leadcost(ledger.rows(p), TOOL, "s-1")
    assert out["found"] is True and out.get("readable") is False and "cannot break down" in out["note"]
    rc, text = _both("lead", "--breakdown", "--as", "dsh")        # no reader at all: said so, not "not found"
    assert rc != 0 and "cannot read" in text and "no dsh lead session found" not in text


def test_an_idle_third_tool_lead_with_its_own_file_is_a_real_zero(fake_tool):
    """No turns in the window, but its own reader finds the conversation: a real zero, not "unmeasured" (it used
    to be looked for in Codex's folders)."""
    from ccx import trial
    from ccx.config import paths
    got = trial._lead(paths(), TOOL, 10.0, 20.0, "s-1", set())
    assert got["turns"] == 0 and not got.get("unmeasured")
    gone = trial._lead(paths(), TOOL, 10.0, 20.0, "s-404", set())
    assert "no session file" in gone["unmeasured"]


def test_a_lead_is_read_when_its_adapter_names_a_sessions_reader(fake_tool):
    """`sessions` alone (no older `lead_events`) is what makes the A/B self-run and the lead's quota read it."""
    from ccx import sessions
    from ccx.agents import get, reads_lead
    assert get(TOOL).lead_events is None and reads_lead(TOOL)
    assert not reads_lead("dsh")
    assert [e["agent"] for e in sessions.events(TOOL, 0, set())[0]] == [TOOL]


def test_one_broken_reader_does_not_take_the_lead_usage_down(fake_tool, monkeypatch):
    import test_read_sessions_1199 as F
    from ccx import usage

    def boom(*a, **k):
        raise OSError("disk says no")
    monkeypatch.setattr(F, "FAKE", F.FAKE.__class__(**{**F.FAKE.__dict__, "events": boom}))
    failed: list = []
    evs, _ = usage.lead_events(0, set(), failed=failed)
    assert failed and failed[0][0] == TOOL and "disk says no" in failed[0][1]
    assert all(e["agent"] != TOOL for e in evs)


def test_a_broken_reader_is_said_on_stderr_when_no_list_is_kept(fake_tool, monkeypatch, capsys):
    """#1275 review: `ccx context` and scripts keep no `failed` list: the tool left out is said, not swallowed."""
    import test_read_sessions_1199 as F
    from ccx import context, usage
    from ccx.config import paths

    def boom(*a, **k):
        raise OSError("disk says no")
    monkeypatch.setattr(F, "FAKE", F.FAKE.__class__(**{**F.FAKE.__dict__, "events": boom}))
    usage.lead_events(0, set())
    assert TOOL in capsys.readouterr().err
    context.sessions.__wrapped__(paths()) if hasattr(context.sessions, "__wrapped__") else context.sessions(paths())
    assert "disk says no" in capsys.readouterr().err


def test_a_tool_without_a_reader_is_said_unread_in_a_relay(fake_tool):
    from ccx import relay_usage
    got = relay_usage.old_lead_usage({"source": "dsh", "source_session": "abc",
                                      "captured_at": "2026-12-01T00:00:00Z"})
    assert got[0] is None and "cannot read" in got[2]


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


def _readable_quota(monkeypatch, name="gemini"):
    """`name`'s adapter says its quota is read (a tool that keeps its own quota windows)."""
    import dataclasses
    from ccx import agents
    real = agents.get
    changed = dataclasses.replace(real(name), quota_readable=True)
    monkeypatch.setattr(agents, "get", lambda n: changed if n == name else real(n))


def test_quota_pressure_covers_every_tool_whose_quota_is_read(monkeypatch):
    import time
    from ccx import quota
    from ccx.config import paths
    _readable_quota(monkeypatch)
    now = time.time()
    rows = [{"window": "5h", "used": 0.4, "ts": now - 60, "resets_at": now + 3600}]
    monkeypatch.setattr(quota, "_readings", lambda p, agent, write_cache=True: rows if agent == "gemini" else [])
    got = quota.pressure(paths())
    assert got["quota"].get("gemini") == 0.4 and "gemini" in got["pace"] and "gemini" in got["freshness"]


def test_quota_of_a_tool_ccx_keeps_no_readings_for_is_empty_not_claudes(monkeypatch):
    from ccx import quota
    from ccx.config import paths
    monkeypatch.setattr(quota, "claude_readings", lambda p, days=8: [{"window": "5h", "used": 0.9, "ts": 1}])
    assert quota._readings(paths(), "gemini", write_cache=False) == []


@pytest.mark.parametrize("only", ["claude", "codex", "gemini", "dsh"])
def test_a_quota_stop_never_switches_to_a_tool_that_is_not_installed(monkeypatch, only):
    """With one tool installed there is no other one to continue on: none is named (it used to be Codex, or Claude
    Code for a Codex stop, installed or not)."""
    from vendor_combo import installed
    from ccx.plan import other
    installed(monkeypatch, (only,))
    assert other(only, load_config()) is None


def test_a_quota_stop_does_not_switch_to_a_tool_known_to_be_logged_out(monkeypatch, tmp_path):
    from vendor_combo import installed
    from ccx import agents, plan
    from ccx.config import paths
    from ccx.delegate import Request
    installed(monkeypatch, ("claude", "codex"))
    monkeypatch.setattr(agents, "readiness", lambda p, cfg, names=None: {
        ag: {"installed": True, "logged_in": False if ag == "codex" else True, "ready": ag != "codex",
             "why": f"{ag}: logged out" if ag == "codex" else ""} for ag in (names or [])})
    req = Request(to="claude", brief="x", cwd=tmp_path, caller="claude")
    assert plan._fallback_target(req, paths(), load_config(), {"agent": "claude", "tier": "T2"}) is None
    assert plan.no_switch_reason(paths(), load_config(), "claude") == "codex: not logged in"   # #1275 review
    from ccx.delegate import compact
    note = {"from": "claude", "why": "codex not logged in", "message": "x"}
    record = {"run_id": "r1", "to": "claude", "tier": "T2", "cwd": str(tmp_path), "kind": "quota", "ok": False,
              "quota_no_switch": note}
    assert compact(record)["quota_no_switch"] == note          # the receipt carries it


def test_the_board_takes_every_tool_that_can_lead(monkeypatch):
    """Board names come from the adapters that can lead (as before: claude, codex, deepseek); one more that can
    lead joins without an edit to the board."""
    import dataclasses
    from ccx import agents, board
    assert board.VENDORS == ("claude", "codex", "deepseek")
    real = agents.get
    monkeypatch.setattr(agents, "get", lambda n: dataclasses.replace(real(n), can_lead=True) if n == "gemini"
                        else real(n))
    assert board._vendors() == ("claude", "codex", "deepseek", "gemini")


def test_the_usage_page_shows_a_third_tools_lead_turns(fake_tool):
    """Its lead turns, read through its adapter, get their own stream on the usage page instead of being dropped;
    the page keeps the usual streams first."""
    from ccx import report
    from ccx.config import paths
    s = report.summarize(paths(), report.collect(paths(), days=1, include_lead=True))
    mine = [x for x in s["streams"] if x["agent"] == TOOL and x["role"] == "lead"]
    assert mine and mine[0]["events"] == 1 and "lead" in mine[0]["label"]
    assert [(x["agent"], x["role"]) for x in s["streams"]][:len(report.STREAMS)] == report.STREAMS
    assert any(f"{TOOL}:lead" in d for d in s["days_series"])
    assert mine[0]["label"] in report.render_html(report.output_summary(s))


def test_a_subscription_tools_sub_agent_is_not_called_pay_per_token():
    from ccx import report
    assert report._stream({"agent": "antigravity", "role": "sub"}, load_config()) == ("antigravity", "sub")
    assert report._stream({"agent": "dsh", "role": "sub"}, load_config()) == ("deepseek", "sub")


def test_one_resolve_reads_each_tools_quota_once(monkeypatch):
    """#1275 review: resolve keeps its own quota-reading scope (a helper put above it took the decorator)."""
    from vendor_combo import installed
    from ccx import quota
    from ccx.commands.common import resolve
    from ccx.config import paths
    installed(monkeypatch, ("claude", "codex"))
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    seen = {"codex": 0, "claude": 0}

    def count(name):
        def read(*a, **k):
            seen[name] += 1
            return []
        return read
    monkeypatch.setattr(quota, "codex_readings", count("codex"))
    monkeypatch.setattr(quota, "claude_readings", count("claude"))
    resolve({"to": "auto", "b": 4}, "claude", paths(), load_config())
    assert seen["codex"] <= 1 and seen["claude"] <= 1, seen
    assert seen["codex"] + seen["claude"] >= 1, seen          # it did read


def test_ask_gives_no_effort_when_the_tools_tier_table_says_so():
    from ccx.commands.common import default_effort
    assert default_effort(_no_effort(load_config(), "codex"), "codex", "low") == "default"
    assert default_effort(load_config(), "codex", "low") == "low"
    assert default_effort(load_config(), "gemini", "low") == "default"
