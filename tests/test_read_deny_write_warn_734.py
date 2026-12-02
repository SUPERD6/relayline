"""#734 review follow-ups: every spelling of the deny flag merges into one value, a tool the user's own configuration
names is recorded in run.json (`read_deny_write_tools`) and warned about once, and the guard-off warning mentions that
a Bash allow in the user's settings lets shell writes through. Fake CLI only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx.delegate import READ_DENIED_TOOLS, add_disallowed, named_write_tools  # noqa: E402


def test_add_disallowed_knows_the_alias_and_the_equals_form():
    """A second flag with the same name is of unverified effect (#650): every spelling merges into one value."""
    alias = ["--disallowedTools", "Bash(rm *)"]
    add_disallowed(alias, READ_DENIED_TOOLS)
    assert alias == ["--disallowedTools", "Bash(rm *) Write Edit NotebookEdit PowerShell"]
    joined = ["--disallowed-tools=Edit,Bash(rm *)"]
    add_disallowed(joined, READ_DENIED_TOOLS)
    assert joined == ["--disallowed-tools=Edit,Bash(rm *) Write NotebookEdit PowerShell"]
    alias_joined = ["--disallowedTools=Agent"]
    add_disallowed(alias_joined, ("Agent", "Write"))
    assert alias_joined == ["--disallowedTools=Agent Write"]


def test_the_users_alias_flag_in_the_permissions_stays_the_only_deny_flag():
    perm = ('[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read",'
            ' "--disallowedTools", "Bash(rm *)"]\n')
    argv = B.capture("claude", "read", tiers_extra=perm)["argv"]
    assert argv.count("--disallowedTools") == 1 and "--disallowed-tools" not in argv
    assert {"Write", "Edit", "NotebookEdit", "PowerShell"} <= set(argv[argv.index("--disallowedTools") + 1].split())


def test_named_write_tools_reads_every_spelling():
    assert named_write_tools(["--tools", "Read,Write,Edit"]) == ["Write", "Edit"]
    assert named_write_tools(["--allowed-tools", "Read Edit(src/**) Bash(git status:*)"]) == ["Edit"]
    assert named_write_tools(["--allowedTools=Read,NotebookEdit"]) == ["NotebookEdit"]
    assert named_write_tools(["--tools=Read,Grep,Glob,Bash"]) == []


def test_default_run_records_on_and_does_not_warn(capsys):
    rec = B.capture("claude", "read")["record"]
    assert rec["read_deny_write_tools"] == "on" and "read mode refuses" not in capsys.readouterr().err


def test_a_named_write_tool_is_recorded_and_warned_once(capsys):
    tiers = '[claude_subagent]\ntools_read = "Read,Grep,Glob,Bash,Write,Edit"\n'
    rec = B.capture("claude", "read", tiers_extra=tiers)["record"]
    assert rec["read_deny_write_tools"].startswith("on: denied although you named Write, Edit")
    err = capsys.readouterr().err
    assert err.count("read mode refuses Write, Edit") == 1 and "read_deny_write_tools = false" in err


def test_a_permissions_allowed_tool_is_named_too(capsys):
    perm = '[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read Edit(src/**)"]\n'
    rec = B.capture("claude", "read", tiers_extra=perm)["record"]
    assert "named Edit" in rec["read_deny_write_tools"] and "read mode refuses Edit" in capsys.readouterr().err


def test_switch_off_records_off_and_does_not_warn(capsys):
    tiers = '[claude_subagent]\nread_deny_write_tools = false\ntools_read = "Read,Grep,Glob,Bash,Write,Edit"\n'
    rec = B.capture("claude", "read", tiers_extra=tiers)["record"]
    assert rec["read_deny_write_tools"].startswith("off:") and "read mode refuses" not in capsys.readouterr().err


def test_guard_off_warning_mentions_the_bash_allow(capsys):
    B.capture("claude", "read", tiers_extra="[claude_subagent]\nread_guard = false\n")
    err = capsys.readouterr().err
    assert "read-mode guard is off" in err and "Bash(*)-style allow in your settings lets shell writes through" in err


def test_write_run_records_nothing():
    assert "read_deny_write_tools" not in B.capture("claude", "write")["record"]


def test_a_named_powershell_is_recorded_and_warned_once_777(capsys):
    assert named_write_tools(["--tools", "Read,Bash,PowerShell"]) == ["PowerShell"]
    assert named_write_tools(["--allowed-tools", "Read PowerShell(Get-ChildItem *)"]) == ["PowerShell"]
    tiers = '[claude_subagent]\ntools_read = "Read,Grep,Glob,Bash,PowerShell"\n'
    rec = B.capture("claude", "read", tiers_extra=tiers)["record"]
    assert rec["read_deny_write_tools"].startswith("on: denied although you named PowerShell")
    assert capsys.readouterr().err.count("read mode refuses PowerShell") == 1
