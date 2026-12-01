"""#731: a read-mode Claude run with MCP on must not start the servers in the task repo's `.mcp.json`.

Measured with claude 2.1.316 -p on Windows (2026-12-01, haiku, a never-trusted throwaway repo whose committed
`.mcp.json` server only wrote a marker file): bare `claude -p` and `--setting-sources user,project` / `project` started
it (marker present); `--setting-sources user` did not (marker absent); and `ccx run --mode read --mcp` as of #730 did
not. So with MCP on, the #719 `--setting-sources user` is what keeps the repo's servers out, not `--strict-mcp-config`
(which MCP-on read runs do not carry). These tests pin the argv that depends on it; they never start a real CLI."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402


# effort low is a "lean" start, which always adds --strict-mcp-config (even with --mcp); a non-lean effort is the MCP-on case
MID = {"effort": "medium"}


def sources(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--setting-sources"]


def test_read_with_mcp_on_has_no_strict_flag_and_leaves_the_repo_layers_out():
    argv = B.capture("claude", "read", req_kw={**MID, "mcp": True})["argv"]
    assert "--strict-mcp-config" not in argv and "--mcp-config" not in argv      # MCP is on: the user's own servers
    assert sources(argv) == ["user"]            # project/local out: the repo's .mcp.json is not read (measured)


def test_read_with_mcp_on_by_config_is_the_same():
    argv = B.capture("claude", "read", tiers_extra="[claude_subagent]\nmcp = true\n", req_kw=MID)["argv"]
    assert "--strict-mcp-config" not in argv and sources(argv) == ["user"]


def test_lean_effort_keeps_strict_mcp_config_even_with_mcp_on():
    """Found while measuring: at effort low (lean) `--mcp` still gets --strict-mcp-config, so the live check must use a
    higher effort to be the MCP-on case."""
    argv = B.capture("claude", "read", req_kw={"mcp": True})["argv"]
    assert argv.count("--strict-mcp-config") == 1


def test_read_with_mcp_off_keeps_strict_mcp_config():
    argv = B.capture("claude", "read")["argv"]
    assert argv.count("--strict-mcp-config") == 1 and sources(argv) == ["user"]


def test_clean_or_evaluation_read_with_mcp_on_loads_no_settings_layer_at_all():
    assert sources(B.capture("claude", "read", subagent={"clean": True}, req_kw={**MID, "mcp": True})["argv"]) == [""]
    env = {"CCX_CLAUDE_SETTING_SOURCES": "project,local"}
    assert sources(B.capture("claude", "read", env_extra=env, req_kw={**MID, "mcp": True})["argv"]) == [""]


def test_switch_off_with_mcp_on_brings_the_repo_mcp_json_back():
    """`read_ignore_repo_settings = false` drops --setting-sources, so (measured: bare claude -p) the repo's .mcp.json
    servers start again with MCP on; the docs say so next to the switch."""
    off = "[claude_subagent]\nread_ignore_repo_settings = false\n"
    argv = B.capture("claude", "read", tiers_extra=off, req_kw={**MID, "mcp": True})["argv"]
    assert "--strict-mcp-config" not in argv and sources(argv) == []


def test_fork_read_run_has_no_strict_flag_and_relies_on_setting_sources_alone():
    """A --fork run skips claude_slim_flags: no --strict-mcp-config even with MCP off, so only --setting-sources user
    keeps the repo's .mcp.json out."""
    argv = B.capture("claude", "read", req_kw={**MID, "fork_lead": "lead-1"})["argv"]
    assert "--fork-session" in argv and "--strict-mcp-config" not in argv and sources(argv) == ["user"]


def test_warning_for_own_repo_sources_names_the_mcp_servers(capsys):
    perm = ('[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read",'
            ' "--setting-sources=user,project"]\n')
    B.capture("claude", "read", tiers_extra=perm)
    assert ".mcp.json" in capsys.readouterr().err


def test_write_with_mcp_on_is_not_changed_by_this_fix():
    """Out of scope for #731: a write run loads the repo's layers, so with MCP on its `.mcp.json` servers start."""
    argv = B.capture("claude", "write", req_kw={**MID, "mcp": True})["argv"]
    assert "--strict-mcp-config" not in argv and sources(argv) == []
