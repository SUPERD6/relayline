"""#650: Claude's read mode allows `git diff` / `git log` by prefix, and git's `--output=<file>` writes to any path.
The shipped read-mode argv carries a deny for it (anywhere in the command, abbreviations, quoted and split spellings);
write mode is unchanged. The exact rule set was run against a live Claude Code 2.1.316 on 2026-11-30 (#650). It is
partial protection: spellings that split the leading `--` itself still get through, and the real fix is #706, not more
rules. Change a rule only after measuring again."""
from __future__ import annotations

import os
import sys
import tempfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

TIERS = Path(__file__).resolve().parent.parent / "config" / "tiers.toml"
# Claude Code matches a rule against the raw command text. `*--out*` needs no space before `--out` ("--output,
# '--output); the `--"`, `--o"`, `--ou"` rules (and the ' and \ ones) catch `output` split by a quote or a backslash
# (`--"output"`, `--o\utput`). The backslash rules must reach Claude with FOUR backslashes: with two they did not fire.
RULES = ['Bash(git * --out*)', 'Bash(git *--out*)',
         'Bash(git *--"*)', 'Bash(git *--o"*)', 'Bash(git *--ou"*)',
         "Bash(git *--'*)", "Bash(git *--o'*)", "Bash(git *--ou'*)",
         r'Bash(git *--\\\\*)', r'Bash(git *--o\\\\*)', r'Bash(git *--ou\\\\*)']
DENY = " ".join(RULES)


def _denied(argv: list[str]) -> str:
    return argv[argv.index("--disallowed-tools") + 1] if "--disallowed-tools" in argv else ""


def test_shipped_read_permissions_deny_git_output():
    perm = tomllib.loads(TIERS.read_text(encoding="utf-8"))["permissions"]["claude"]
    assert _denied(perm["read"]) == DENY
    allowed = perm["read"][perm["read"].index("--allowed-tools") + 1]
    assert "Bash(git diff:*)" in allowed and "Bash(git log:*)" in allowed      # nothing allowed was taken away
    assert "--disallowed-tools" not in perm["write"]


def test_read_argv_reaches_claude_byte_for_byte(monkeypatch):
    # the backslash count matters (see RULES), and b3_capture normalizes backslashes, so build the argv uncaptured
    # ccx.agents.claude and ccx.runners import each other: enter through ccx.runners first, as the product code does,
    # so this test also passes when its file runs alone
    import ccx.runners  # noqa: F401
    from ccx.agents.claude import claude_invocation
    from ccx.config import Paths, load_config
    from ccx.delegate import claude_slim_flags
    tmp = Path(tempfile.mkdtemp(prefix="deny650-"))
    for var in [k for k in os.environ if k.startswith("CCX_")]:
        monkeypatch.delenv(var)
    monkeypatch.setenv("CCX_HUB", str(tmp / "hub"))
    monkeypatch.setenv("CCX_CONFIG", str(tmp / "user-config.toml"))      # no user config: the shipped defaults
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(B.FAKES / "fake_claude.py"))
    cfg = load_config(Paths(tmp / "hub"))
    perm = list(cfg["permissions"]["claude"]["read"]) + claude_slim_flags(cfg, "read", None)
    inv = claude_invocation(model="haiku", effort="low", perm=perm, cwd=tmp, prompt="x", run_dir=tmp / "run")
    assert _denied(inv.argv) == DENY and inv.argv.count("--disallowed-tools") == 1
    assert _denied(inv.argv).count("\\") == 12


def test_claude_read_start_carries_the_deny():
    got = B.capture("claude", "read", False)
    assert "Bash(git *--out*)" in _denied(got["argv"]) and 'Bash(git *--"*)' in _denied(got["argv"])
    assert "Bash(git diff:*)" in got["argv"][got["argv"].index("--allowed-tools") + 1]


def test_claude_write_start_has_no_such_deny():
    assert "--out*" not in _denied(B.capture("claude", "write", False)["argv"])


def test_read_fork_without_subagents_keeps_the_deny_in_one_flag():
    # the fork path adds `Agent` to the deny; one flag with one value, so no repeated flag can drop the git deny
    got = B.capture("claude", "read", False, req_kw={"fork_lead": "lead-1", "allow_subagents": False})
    argv = got["argv"]
    assert "--fork-session" in argv and argv.count("--disallowed-tools") == 1
    denied = _denied(argv)
    assert denied.split()[-5:] == ["Agent", "Write", "Edit", "NotebookEdit", "PowerShell"] and "Bash(git *--out*)" in denied and 'Bash(git *--o"*)' in denied
