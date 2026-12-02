"""#734: `permissions.allow` merges across every settings layer (the user's ~/.claude/settings.json too), and deny
outranks allow at any level (Claude Code permissions docs, "Settings precedence"). Measured with claude 2.1.316 -p on
Windows (2026-12-01, haiku): with `tools_read` widened to include Write and Edit and an allow rule for them in the
--settings layer, a read run wrote and edited a file; with `--disallowed-tools Write Edit NotebookEdit` it did not (#777 adds PowerShell)
("No such tool available"). A Bash(*) allow did not get past ccx's PreToolUse hook (a blocking hook outranks allow
rules); with the hook off it did. These tests pin the argv and hook config that depend on it; they never start a real
CLI."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx.delegate import READ_DENIED_TOOLS, add_disallowed  # noqa: E402


def flag_values(argv: list[str], name: str) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == name]


def denied(argv: list[str]) -> list[str]:
    (value,) = flag_values(argv, "--disallowed-tools")          # exactly one flag with one value
    return value.split()


def test_read_run_denies_the_write_tools_and_keeps_the_git_output_deny():
    argv = B.capture("claude", "read")["argv"]
    d = denied(argv)
    assert {"Write", "Edit", "NotebookEdit", "PowerShell"} <= set(d)
    assert READ_DENIED_TOOLS == ("Write", "Edit", "NotebookEdit", "PowerShell")
    assert "Bash(git * --out*)" in " ".join(d)                                  # the #650 deny list is still there
    assert flag_values(argv, "--tools") == ["Read,Grep,Glob,Bash"]            # default: only these four are loaded
    assert flag_values(argv, "--permission-mode") == ["dontAsk"]


def test_widening_tools_read_does_not_open_writes():
    """The reproduction of #734 (2): a user who adds Write/Edit to tools_read, with an allow rule for them somewhere."""
    argv = B.capture("claude", "read", tiers_extra='[claude_subagent]\ntools_read = "Read,Grep,Glob,Bash,Write,Edit"\n')["argv"]
    assert flag_values(argv, "--tools") == ["Read,Grep,Glob,Bash,Write,Edit"]
    assert {"Write", "Edit", "NotebookEdit", "PowerShell"} <= set(denied(argv))


def test_the_hook_stays_in_the_settings_layer_that_outranks_the_repo():
    argv = B.capture("claude", "read")["argv"]
    settings = json.loads(flag_values(argv, "--settings")[0])
    assert settings["hooks"]["PreToolUse"][0]["matcher"] == "Bash" and settings["disableAllHooks"] is False


def test_switch_off_restores_the_old_deny_list():
    on = denied(B.capture("claude", "read")["argv"])
    off = denied(B.capture("claude", "read", tiers_extra="[claude_subagent]\nread_deny_write_tools = false\n")["argv"])
    assert not {"Write", "Edit", "NotebookEdit", "PowerShell"} & set(off) and len(on) == len(off) + 4


def test_write_mode_is_unchanged():
    argv = B.capture("claude", "write")["argv"]
    assert "--disallowed-tools" not in argv and "Write" in flag_values(argv, "--allowed-tools")[0].split()


def test_a_fork_read_run_without_subagents_keeps_one_flag():
    argv = B.capture("claude", "read", req_kw={"fork_lead": "lead-1", "allow_subagents": False})["argv"]
    d = denied(argv)
    assert "--fork-session" in argv and {"Write", "Edit", "NotebookEdit", "PowerShell", "Agent"} <= set(d)


def test_the_users_own_deny_list_is_extended_not_duplicated():
    perm = ('[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read",'
            ' "--disallowed-tools", "Bash(rm *) Edit"]\n')
    d = denied(B.capture("claude", "read", tiers_extra=perm)["argv"])
    assert d.count("Edit") == 1 and {"Write", "NotebookEdit", "PowerShell"} <= set(d) and "Bash(rm" in d


def test_add_disallowed_keeps_text_and_is_idempotent():
    perm = ["--disallowed-tools", "Bash(git * --out*) Write"]
    add_disallowed(perm, READ_DENIED_TOOLS)
    add_disallowed(perm, READ_DENIED_TOOLS)
    assert perm == ["--disallowed-tools", "Bash(git * --out*) Write Edit NotebookEdit PowerShell"]
    bare = ["--permission-mode", "dontAsk"]
    add_disallowed(bare, READ_DENIED_TOOLS)
    assert bare[-2:] == ["--disallowed-tools", "Write Edit NotebookEdit PowerShell"]


def test_widening_tools_read_with_powershell_still_denies_it_777():
    """#777: PowerShell is outside the Bash-only hook; a user who names it in tools_read still gets the deny."""
    argv = B.capture("claude", "read", tiers_extra='[claude_subagent]\ntools_read = "Read,Grep,Glob,Bash,PowerShell"\n')["argv"]
    assert flag_values(argv, "--tools") == ["Read,Grep,Glob,Bash,PowerShell"]
    assert "PowerShell" in denied(argv)


def test_default_read_argv_denies_powershell_and_switch_off_does_not_777():
    assert "PowerShell" in denied(B.capture("claude", "read")["argv"])
    off = B.capture("claude", "read", tiers_extra="[claude_subagent]\nread_deny_write_tools = false\n")["argv"]
    assert "PowerShell" not in " ".join(off)
