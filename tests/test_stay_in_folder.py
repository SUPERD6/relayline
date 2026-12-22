"""[claude_subagent] stay_in_folder: what a Claude sub-agent is started with. What Claude Code then lets through was
measured with a real one and a stand-in model (docs/threat-model.md); no CLI is started here."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (as in test_read_deny_write_734.py: enter as the product does)
from ccx import stayin  # noqa: E402
from ccx.delegate import stay_in_folder  # noqa: E402

ON = "[claude_subagent]\nstay_in_folder = true\n"
FILE_TOOLS = {"Read", "Grep", "Glob", "Edit", "Write", "NotebookEdit"}


def value(argv, flag):
    return next((argv[i + 1] for i, a in enumerate(argv) if a == flag), None)


def rules(argv):
    return re.findall(r"[^\s,(]+(?:\([^)]*\))?", value(argv, "--allowed-tools"))


@pytest.mark.parametrize("mode", ["read", "write"])
def test_on_only_the_bare_file_tools_go_and_writes_outside_are_blocked(mode):
    off, on = (B.capture("claude", mode, tiers_extra=t)["argv"] for t in ("", ON))
    assert FILE_TOOLS & set(rules(off)) and not FILE_TOOLS & set(rules(on))
    assert [x for x in rules(off) if x not in FILE_TOOLS] == [x for x in rules(on) if not x.startswith("Read(")]
    assert value(on, "--tools") == value(off, "--tools")              # they still have the tools, for the folder
    was, now = json.loads(value(off, "--settings")), json.loads(value(on, "--settings"))
    assert "permissions" not in was and now.pop("permissions") == {"blockWritesOutsideWorkingDirectories": True}
    assert now.keys() == was.keys()


def test_off_is_the_default_and_codex_is_not_touched():
    assert B.capture("claude", "write")["argv"] != B.capture("claude", "write", tiers_extra=ON)["argv"]
    assert not stayin.wanted({}) and not stayin.wanted({"claude_subagent": {"stay_in_folder": "yes"}})
    assert B.capture("codex", "write", tiers_extra=ON)["argv"][1:4] == B.capture("codex", "write")["argv"][1:4]


def test_folders_named_stay_readable_and_so_do_the_persons_skills(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    got = stayin.narrow("Read", {"claude_subagent": {"also_read": [str(tmp_path / "my notes")]}})
    assert got.count("Read(//") == 2 and "/c/skills/**)" in got and "/my notes/**)" in got
    assert stayin._rule(Path("/srv/x")).endswith("//srv/x/**)")
    for bad in ("shared", str(tmp_path / "a(b)"), str(tmp_path / "*")):
        with pytest.raises(ValueError, match="also_read"):
            stayin.also_read({"claude_subagent": {"also_read": [bad]}})
    with pytest.raises(ValueError, match="list of folders"):
        stayin.also_read({"claude_subagent": {"also_read": "D:/x"}})


def test_only_whole_names_are_taken_out(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "(c)"))      # no rule can hold that name: none is added
    kept = "Bash(git log:*) Read(//d/x/**) mcp__a__Read ReadMcp"
    assert stayin.narrow(f"Read,Write Edit(*) Grep(**) {kept}", {}) == kept
    assert stayin.narrow("Read Grep", {}) == ""


def test_a_task_in_a_part_of_the_repository_may_use_the_rest_of_it(tmp_path, monkeypatch):
    repo = B.capture("claude", "write", tiers_extra=ON, git_init=True)
    assert "--add-dir" not in repo["argv"]
    monkeypatch.setattr("ccx.workspace._git", lambda *a, **k: (0, str(tmp_path)))
    (tmp_path / "part").mkdir()
    assert stay_in_folder(["--allowed-tools", "Read"], {}, tmp_path / "part") == ("on", {"stay_in": (tmp_path.resolve(),)})
    monkeypatch.setattr("ccx.workspace._git", lambda *a, **k: (128, ""))
    said, more = stay_in_folder(["--settings", "{}"], {}, tmp_path)
    assert more == {"stay_in": ()} and "without the block on writes" in said
