"""#750: `--setting-sources user` (read mode, #719) was measured only on Claude Code 2.1.316. Below that, or when
`claude --version` cannot be read, ccx still passes the flag (nothing is refused) but run.json says so:
`read_repo_settings` keeps its old values ("ignored", ...) and two new fields say whether the start is verified
(`read_repo_settings_verified`, `read_repo_settings_verified_note`); ccx warns once on stderr, like `read_guard` does for
its version gate. Below 2.1.314 the Claude Code changelog records known --setting-sources defects (2.1.314: an excluded
settings file still supplied some settings; read 2026-12-01); 2.1.314 and 2.1.315 have the fix but were not measured.
The tests use the fake CLI and a patched version reader; they never start a real CLI, and `repo_settings_state` itself
no longer looks at the machine's Claude Code."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx.agents import claude_start  # noqa: E402
from ccx.delegate import repo_settings_state, setting_sources_check  # noqa: E402


def sources(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--setting-sources"]


def at(monkeypatch, version: str) -> None:
    monkeypatch.setattr(claude_start, "_claude_version", lambda: version)


def test_state_does_not_depend_on_the_machine(monkeypatch):
    """The old values are unchanged and no longer read `claude --version`: a machine without Claude Code (CI) gets
    the same answer."""
    def boom():
        raise AssertionError("repo_settings_state must not read the version")
    monkeypatch.setattr(claude_start, "_claude_version", boom)
    assert repo_settings_state({}, []) == "ignored"


def test_measured_version_and_newer_are_verified(monkeypatch):
    for v in ("2.1.316 (Claude Code)", "2.1.400 (Claude Code)", "2.2.0 (Claude Code)"):
        at(monkeypatch, v)
        assert setting_sources_check() == (True, "")


@pytest.mark.parametrize("version, word", [
    ("2.1.313 (Claude Code)", "records known defects"),
    ("2.0.9 (Claude Code)", "records known defects"),
    ("2.1.314 (Claude Code)", "was not measured"),
    ("2.1.315 (Claude Code)", "was not measured"),
    ("2.1.316-beta.1 (Claude Code)", "pre-release"),
    ("", "version unknown"),
    ("claude", "version unknown")])
def test_older_prerelease_or_unreadable_version_is_unverified(monkeypatch, version, word):
    at(monkeypatch, version)
    ok, note = setting_sources_check()
    assert ok is False and word in note and "2.1.316" in note


def test_old_version_still_gets_the_flag_one_warning_and_new_fields(monkeypatch, capsys):
    at(monkeypatch, "2.1.300 (Claude Code)")
    got = B.capture("claude", "read")
    assert sources(got["argv"]) == ["user"]                        # same start as before: nothing is refused
    rec = got["record"]
    assert rec["read_repo_settings"] == "ignored"                  # the old field keeps its value
    assert rec["read_repo_settings_verified"] is False and "records known defects" in rec["read_repo_settings_verified_note"]
    err = capsys.readouterr().err
    assert err.count("read mode: repo settings ignored (unverified:") == 1 and ".mcp.json" in err


def test_unreadable_version_warns_and_records_why(monkeypatch, capsys):
    at(monkeypatch, "")
    got = B.capture("claude", "read")
    assert sources(got["argv"]) == ["user"] and got["record"]["read_repo_settings"] == "ignored"
    assert "version unknown" in got["record"]["read_repo_settings_verified_note"]
    assert "read mode: repo settings ignored (unverified:" in capsys.readouterr().err


def test_measured_version_records_verified_and_does_not_warn(monkeypatch, capsys):
    at(monkeypatch, "2.1.316 (Claude Code)")
    rec = B.capture("claude", "read")["record"]
    assert rec["read_repo_settings"] == "ignored" and rec["read_repo_settings_verified"] is True
    assert rec["read_repo_settings_verified_note"] == "" and "unverified" not in capsys.readouterr().err


def test_fake_cli_reports_the_version_it_is_told(monkeypatch):
    """The fake `claude --version` follows FAKE_CLAUDE_VERSION (default: the measured version), so the real
    `_claude_version` path is covered too, not only the patched reader."""
    monkeypatch.setattr(claude_start, "_CLAUDE_VERSIONS", {})
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.200")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(Path(__file__).parent / "fakes" / "fake_claude.py"))
    ok, note = setting_sources_check()
    assert ok is False and "2.1.200" in note
    monkeypatch.setattr(claude_start, "_CLAUDE_VERSIONS", {})
    monkeypatch.delenv("FAKE_CLAUDE_VERSION")
    assert setting_sources_check() == (True, "")
    monkeypatch.setattr(claude_start, "_CLAUDE_VERSIONS", {})


def test_the_users_own_sources_and_the_off_switch_get_no_verified_field(monkeypatch):
    at(monkeypatch, "2.0.1 (Claude Code)")
    perm = ('[permissions.claude]\nread = ["--permission-mode", "dontAsk", "--allowed-tools", "Read",'
            ' "--setting-sources=user"]\n')
    assert "read_repo_settings_verified" not in B.capture("claude", "read", tiers_extra=perm)["record"]
    off = "[claude_subagent]\nread_ignore_repo_settings = false\n"
    assert "read_repo_settings_verified" not in B.capture("claude", "read", tiers_extra=off)["record"]
