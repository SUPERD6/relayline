"""#650: Claude's read mode allows `git diff` / `git log` by prefix, and git's `--output=<file>` writes to any path.
The shipped read-mode argv must deny it (anywhere in the command, abbreviations included); write mode is unchanged."""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

TIERS = Path(__file__).resolve().parent.parent / "config" / "tiers.toml"


def _denied(argv: list[str]) -> str:
    return argv[argv.index("--disallowed-tools") + 1] if "--disallowed-tools" in argv else ""


def test_shipped_read_permissions_deny_git_output():
    perm = tomllib.loads(TIERS.read_text(encoding="utf-8"))["permissions"]["claude"]
    assert "Bash(git * --out*)" in _denied(perm["read"])
    allowed = perm["read"][perm["read"].index("--allowed-tools") + 1]
    assert "Bash(git diff:*)" in allowed and "Bash(git log:*)" in allowed      # nothing allowed was taken away
    assert "--disallowed-tools" not in perm["write"]


def test_claude_read_start_carries_the_deny():
    got = B.capture("claude", "read", False)
    assert "Bash(git * --out*)" in _denied(got["argv"])
    assert "Bash(git diff:*)" in got["argv"][got["argv"].index("--allowed-tools") + 1]


def test_claude_write_start_has_no_such_deny():
    assert "Bash(git * --out*)" not in _denied(B.capture("claude", "write", False)["argv"])


def test_read_fork_without_subagents_keeps_the_deny_in_one_flag():
    # the fork path adds `Agent` to the deny; one flag with one value, so no repeated flag can drop the git deny
    got = B.capture("claude", "read", False, req_kw={"fork_lead": "lead-1", "allow_subagents": False})
    argv = got["argv"]
    assert "--fork-session" in argv and argv.count("--disallowed-tools") == 1
    denied = _denied(argv).split()
    assert "Agent" in denied and "Bash(git" in denied and "--out*)" in denied
