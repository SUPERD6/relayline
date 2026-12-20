"""Project commands must not select the calling project when a target was given (#1418)."""
import json
from pathlib import Path

import pytest

from ccx import cli, memory, project


@pytest.mark.parametrize("action", ["status", "compact"])
def test_target_project_from_another_initialized_project(tmp_path, monkeypatch, capsys, action):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    caller, target = tmp_path / "caller", tmp_path / "target"
    for root in (caller, target):
        project.init(root)
        memory.add(project.ProjectPaths(root), "only in " + root.name, "test")
    monkeypatch.chdir(caller)
    unchanged = {f: f.read_bytes() for f in (caller / ".ccx").rglob("*") if f.is_file()}
    assert cli.main(["project", "--cwd", str(target), action]) == 0
    payload = json.loads(capsys.readouterr().out)
    if action == "status":
        assert Path(payload["project"]).resolve() == target.resolve()
    else:
        assert payload["folded"] == 1
        assert "only in target" in (target / ".ccx" / "context.md").read_text("utf-8")
    assert {f: f.read_bytes() for f in (caller / ".ccx").rglob("*") if f.is_file()} == unchanged
