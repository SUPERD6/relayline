"""#719: a read-mode Claude run leaves out the task repo's own .claude/settings.json and .claude/settings.local.json
(`--setting-sources` without project and local). Measured with claude 2.1.316 -p on Windows: a never-trusted repo's
hooks and `env` ran and an untracked settings.local.json allow rule applied; `--setting-sources user` stopped them.
Write mode is unchanged; `[claude_subagent] read_ignore_repo_settings = false` restores the old read start."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (ccx.agents.claude and ccx.runners import each other: enter as the product does)
from ccx.agents.claude import without_repo_sources  # noqa: E402
from ccx.delegate import repo_settings_state  # noqa: E402


def sources(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--setting-sources"]


def test_without_repo_sources():
    assert without_repo_sources("") == "user"                       # unset = all three layers
    assert without_repo_sources("user,project,local") == "user"
    assert without_repo_sources("project,local") == ""              # clean / an evaluation: no settings file at all
    assert without_repo_sources(" user , local ") == "user"


def test_read_run_leaves_the_repo_settings_out_and_keeps_the_guard():
    got = B.capture("claude", "read")
    argv = got["argv"]
    assert sources(argv) == ["user"] and got["record"]["read_repo_settings"] == "ignored"
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings["hooks"]["PreToolUse"][0]["matcher"] == "Bash"     # ccx's own guard comes in by --settings
    assert settings["disableAllHooks"] is False


def test_write_run_is_unchanged():
    got = B.capture("claude", "write")
    assert sources(got["argv"]) == [] and got["record"]["read_repo_settings"] is None


def test_switch_off_restores_the_old_start_and_warns(capsys):
    got = B.capture("claude", "read", tiers_extra="[claude_subagent]\nread_ignore_repo_settings = false\n")
    assert sources(got["argv"]) == []
    assert got["record"]["read_repo_settings"] == "loaded: [claude_subagent] read_ignore_repo_settings = false"
    assert "read mode loaded: [claude_subagent] read_ignore_repo_settings = false" in capsys.readouterr().err


def test_clean_read_run_loads_no_settings_file():
    got = B.capture("claude", "read", subagent={"clean": True})
    assert sources(got["argv"]) == [""]


def test_an_evaluation_sources_setting_loses_only_the_repo_layers():
    full = B.capture("claude", "read", env_extra={"CCX_CLAUDE_SETTING_SOURCES": "user,project,local"})
    iso = B.capture("claude", "read", env_extra={"CCX_CLAUDE_SETTING_SOURCES": "project,local"})
    assert sources(full["argv"]) == ["user"] and sources(iso["argv"]) == [""]


def test_a_fork_read_run_leaves_them_out_too():
    got = B.capture("claude", "read", req_kw={"fork_lead": "lead-1"})
    assert "--fork-session" in got["argv"] and sources(got["argv"]) == ["user"]


def test_state_when_the_permissions_choose_their_own_sources():
    assert repo_settings_state({}, []) == "ignored"
    assert repo_settings_state({}, ["--setting-sources", "project"]).startswith("loaded: the permissions")
    assert repo_settings_state({"claude_subagent": {"read_ignore_repo_settings": False}}, []).startswith("loaded")
