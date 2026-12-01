"""#750: `--setting-sources user` (read mode, #719) was measured only on Claude Code 2.1.316. Below that version, or when
`claude --version` cannot be read, ccx still passes the flag (nothing is refused) but run.json `read_repo_settings`
says "unverified" instead of "ignored", and ccx warns once on stderr, like `read_guard` does for its version gate.
The tests use the fake CLI and a patched version reader; they never start a real CLI."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx import delegate  # noqa: E402
from ccx.delegate import repo_settings_state  # noqa: E402


def sources(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--setting-sources"]


def at(monkeypatch, version: str) -> None:
    monkeypatch.setattr(delegate, "_claude_version", lambda: version)


def test_measured_version_and_newer_say_plain_ignored(monkeypatch):
    for v in ("2.1.316 (Claude Code)", "2.1.400 (Claude Code)", "2.2.0 (Claude Code)"):
        at(monkeypatch, v)
        assert repo_settings_state({}, []) == "ignored"


@pytest.mark.parametrize("version, why", [("2.1.315 (Claude Code)", "2.1.315 is older than 2.1.316"),
                                           ("2.0.9 (Claude Code)", "2.0.9 is older than 2.1.316"),
                                           ("", "version unknown")])
def test_older_or_unreadable_version_is_unverified(monkeypatch, version, why):
    at(monkeypatch, version)
    state = repo_settings_state({}, [])
    assert state.startswith("ignored (unverified:") and why in state


def test_old_version_still_gets_the_flag_and_a_single_warning(monkeypatch, capsys):
    at(monkeypatch, "2.1.300 (Claude Code)")
    got = B.capture("claude", "read")
    assert sources(got["argv"]) == ["user"]                        # same start as before: nothing is refused
    assert got["record"]["read_repo_settings"] == "ignored (unverified: Claude Code 2.1.300 is older than 2.1.316)"
    err = capsys.readouterr().err
    assert err.count("read mode ignored (unverified:") == 1 and ".mcp.json" in err


def test_unreadable_version_warns_and_records_why(monkeypatch, capsys):
    at(monkeypatch, "")
    got = B.capture("claude", "read")
    assert sources(got["argv"]) == ["user"] and "version unknown" in got["record"]["read_repo_settings"]
    assert "read mode ignored (unverified:" in capsys.readouterr().err


def test_measured_version_has_no_new_warning(monkeypatch, capsys):
    at(monkeypatch, "2.1.316 (Claude Code)")
    got = B.capture("claude", "read")
    assert got["record"]["read_repo_settings"] == "ignored"
    assert "unverified" not in capsys.readouterr().err


def test_fake_cli_reports_the_version_it_is_told(monkeypatch):
    """The fake `claude --version` follows FAKE_CLAUDE_VERSION (default: the measured version), so the real
    `_claude_version` path is covered too, not only the patched reader."""
    monkeypatch.setattr(delegate, "_CLAUDE_VERSIONS", {})
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.200")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(Path(__file__).parent / "fakes" / "fake_claude.py"))
    assert repo_settings_state({}, []).startswith("ignored (unverified: Claude Code 2.1.200 is older")
    monkeypatch.setattr(delegate, "_CLAUDE_VERSIONS", {})
    monkeypatch.delenv("FAKE_CLAUDE_VERSION")
    assert repo_settings_state({}, []) == "ignored"
    monkeypatch.setattr(delegate, "_CLAUDE_VERSIONS", {})


def test_the_users_own_sources_and_the_off_switch_skip_the_version_check(monkeypatch):
    at(monkeypatch, "2.0.1 (Claude Code)")
    assert repo_settings_state({}, ["--setting-sources=user"]).startswith("not managed")
    assert repo_settings_state({"claude_subagent": {"read_ignore_repo_settings": False}}, []).startswith("loaded")
