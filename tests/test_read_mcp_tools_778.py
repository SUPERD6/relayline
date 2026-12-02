"""#778 (experimental): a read-mode Claude run that loads MCP is told (stderr once + run.json `read_mcp_tools`) that MCP
tools which write are not stopped, and `[claude_subagent] read_deny_mcp_tools` adds deny rules for them. The default argv
does not change; the state is judged on the final argv (lean runs add --strict-mcp-config late). Fake CLI only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401
from ccx import readmcp  # noqa: E402

MID = {"effort": "medium"}      # effort low is lean and always carries --strict-mcp-config
WARN = "does not stop MCP tools that write files"


def deny(argv: list[str]) -> list[str]:
    return argv[argv.index("--disallowed-tools") + 1].split()


def test_default_with_mcp_loaded_warns_records_and_changes_no_argv(capsys):
    r = B.capture("claude", "read", req_kw={**MID, "mcp": True})
    assert r["record"]["read_mcp_tools"].startswith("open: MCP is on")
    assert WARN in capsys.readouterr().err
    assert not [t for t in deny(r["argv"]) if t.startswith("mcp__")]


def test_lean_run_loads_no_mcp_so_no_warning_and_state_says_so(capsys):
    """effort low gets --strict-mcp-config late, in claude_invocation: the state must follow the final argv."""
    r = B.capture("claude", "read", req_kw={"mcp": True})
    assert "--strict-mcp-config" in r["argv"]
    assert r["record"]["read_mcp_tools"] == "no MCP servers loaded" and WARN not in capsys.readouterr().err


def test_listed_rule_in_a_lean_run_is_still_denied_and_state_follows_argv():
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["mcp__*"]\n'
    r = B.capture("claude", "read", tiers_extra=extra, req_kw={"mcp": True})
    assert "mcp__*" in deny(r["argv"]) and r["record"]["read_mcp_tools"] == "no MCP servers loaded"


def test_mcp_off_by_default_is_silent(capsys):
    r = B.capture("claude", "read")
    assert r["record"]["read_mcp_tools"] == "no MCP servers loaded" and WARN not in capsys.readouterr().err


def test_mcp_on_by_config_and_fork_runs_are_covered_too():
    assert B.capture("claude", "read", tiers_extra="[claude_subagent]\nmcp = true\n",
                     req_kw=MID)["record"]["read_mcp_tools"].startswith("open")
    assert B.capture("claude", "read", req_kw={**MID, "fork_lead": "lead-1"})["record"]["read_mcp_tools"].startswith("open")


def test_listed_rules_join_the_one_deny_value_and_count_as_knowing(capsys):
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["mcp__files__*", "mcp__db__write_row"]\n'
    r = B.capture("claude", "read", tiers_extra=extra, req_kw={**MID, "mcp": True})
    assert r["argv"].count("--disallowed-tools") == 1
    assert {"mcp__files__*", "mcp__db__write_row", "Write", "Edit", "NotebookEdit"} <= set(deny(r["argv"]))
    assert r["record"]["read_mcp_tools"] == "denied: mcp__files__* mcp__db__write_row"
    assert WARN not in capsys.readouterr().err


def test_the_users_own_deny_flag_in_the_permissions_stays_the_only_one():
    perm = ('[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read",'
            ' "--disallowedTools", "Bash(rm *)"]\n[claude_subagent]\nread_deny_mcp_tools = ["mcp__*"]\n')
    argv = B.capture("claude", "read", tiers_extra=perm, req_kw={**MID, "mcp": True})["argv"]
    assert argv.count("--disallowedTools") == 1 and "--disallowed-tools" not in argv
    assert "mcp__*" in argv[argv.index("--disallowedTools") + 1].split()


def test_write_mode_is_untouched(capsys):
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["mcp__*"]\n'
    r = B.capture("claude", "write", tiers_extra=extra, req_kw={**MID, "mcp": True})
    assert "read_mcp_tools" not in r["record"] and "mcp__*" not in " ".join(r["argv"])
    assert WARN not in capsys.readouterr().err


def test_warning_is_printed_once_for_a_run_with_several_open_attempts(capsys):
    """Climbing the ladder with `mcp = true`: the first rung is lean (strict, no MCP), the next three load MCP; the
    warning is per run, not per attempt."""
    blocked = {"status": "blocked", "summary": "stuck"}
    tiers = "[claude_subagent]\nmcp = true\n[defaults]\nmax_escalations = 3\n"
    r = B.capture("claude", "read", tiers_extra=tiers,
                  req_kw={"escalate": True}, results=[blocked, blocked, blocked, {"status": "done", "summary": "ok"}])
    open_attempts = [a for a in r["attempts_argv"] if "--strict-mcp-config" not in a]
    assert len(r["attempts_argv"]) == 4 and len(open_attempts) == 3
    assert capsys.readouterr().err.count(WARN) == 1


def test_state_reads_the_argv_it_is_given():
    cfg = {}
    assert readmcp.state(["--tools", "Read"], cfg)[0].startswith("open")
    assert readmcp.state(["--strict-mcp-config"], cfg) == ("no MCP servers loaded", None)
    assert readmcp.state(["--strict-mcp-config", "--mcp-config", "{}"], cfg)[0].startswith("open")
    assert readmcp.state(["--strict-mcp-config", "--mcp-config={}"], cfg)[0].startswith("open")
    assert readmcp.state([], {"claude_subagent": {"read_deny_mcp_tools": ["mcp__a__*"]}}) == ("denied: mcp__a__*", None)
