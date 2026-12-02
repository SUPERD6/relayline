"""#778: a read-mode Claude run with MCP on is told (stderr + run.json `read_mcp_tools`) that MCP tools which write are
not stopped, and `[claude_subagent] read_deny_mcp_tools` adds deny rules for them. Default argv does not change.
Fake CLI only; nothing real runs."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401
from ccx import readmcp  # noqa: E402

MID = {"effort": "medium"}      # effort low is lean and always carries --strict-mcp-config


def deny(argv: list[str]) -> list[str]:
    i = argv.index("--disallowed-tools")
    return argv[i + 1].split()


def test_default_with_mcp_on_warns_once_records_and_changes_no_argv(capsys):
    r = B.capture("claude", "read", req_kw={**MID, "mcp": True})
    assert r["record"]["read_mcp_tools"].startswith("open: MCP is on")
    err = capsys.readouterr().err
    assert err.count("read mode with MCP on does not stop MCP tools") == 1 and "read_deny_mcp_tools" in err
    assert not [t for t in deny(r["argv"]) if t.startswith("mcp__")]


def test_mcp_off_is_silent_and_recorded(capsys):
    r = B.capture("claude", "read")
    assert r["record"]["read_mcp_tools"] == "no MCP servers loaded"
    assert "MCP tools" not in capsys.readouterr().err
    assert not [t for t in deny(r["argv"]) if t.startswith("mcp__")]


def test_mcp_on_by_config_and_fork_runs_are_covered_too(capsys):
    assert B.capture("claude", "read", tiers_extra="[claude_subagent]\nmcp = true\n",
                     req_kw=MID)["record"]["read_mcp_tools"].startswith("open")
    assert B.capture("claude", "read", req_kw={**MID, "fork_lead": "lead-1"})["record"]["read_mcp_tools"].startswith("open")


def test_listed_rules_join_the_one_deny_value_and_silence_the_warning(capsys):
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["mcp__files__*", "mcp__db__write_row"]\n'
    r = B.capture("claude", "read", tiers_extra=extra, req_kw={**MID, "mcp": True})
    argv = r["argv"]
    assert argv.count("--disallowed-tools") == 1
    assert {"mcp__files__*", "mcp__db__write_row", "Write", "Edit", "NotebookEdit"} <= set(deny(argv))
    assert r["record"]["read_mcp_tools"] == "denied: mcp__files__* mcp__db__write_row"
    assert "MCP tools" not in capsys.readouterr().err


def test_listed_rules_are_not_added_when_no_mcp_is_loaded():
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["mcp__*"]\n'
    argv = B.capture("claude", "read", tiers_extra=extra)["argv"]       # MCP off: --strict-mcp-config
    assert "mcp__*" not in deny(argv)


def test_an_entry_without_the_mcp_prefix_is_ignored_with_a_warning(capsys):
    extra = '[claude_subagent]\nread_deny_mcp_tools = ["Bash(rm *)", "mcp__files__*"]\n'
    r = B.capture("claude", "read", tiers_extra=extra, req_kw={**MID, "mcp": True})
    assert "Bash(rm *)" not in deny(r["argv"]) and "mcp__files__*" in deny(r["argv"])
    assert "does not start with mcp__" in capsys.readouterr().err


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
    assert "MCP tools" not in capsys.readouterr().err


def test_mcp_loaded_reads_the_final_argv():
    assert readmcp.mcp_loaded(["--tools", "Read"]) is True
    assert readmcp.mcp_loaded(["--strict-mcp-config"]) is False
    assert readmcp.mcp_loaded(["--strict-mcp-config", "--mcp-config", "{}"]) is True
    assert readmcp.deny_rules({"claude_subagent": {"read_deny_mcp_tools": "mcp__a__* mcp__b"}}) == ["mcp__a__*", "mcp__b"]
