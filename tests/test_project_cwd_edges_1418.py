"""Default lookup and invalid explicit directories for ccx project (#1418)."""
import json
from pathlib import Path

import pytest

from ccx import cli, memory, project


@pytest.mark.parametrize("action", ["status", "compact"])
@pytest.mark.parametrize("target", ["", "missing", "file", "../uninitialized"])
def test_invalid_target_does_not_use_caller(tmp_path, monkeypatch, capsys, target, action):
    caller = tmp_path / "caller"
    project.init(caller)
    memory.add(project.ProjectPaths(caller), "keep pending", "test")
    (caller / "file").touch()
    (tmp_path / "uninitialized").mkdir()
    monkeypatch.chdir(caller)
    snapshot = caller / ".ccx" / "context.md"
    before = snapshot.read_bytes()

    assert cli.main(["project", "--cwd", target, action]) == 3
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert snapshot.read_bytes() == before
    assert not (caller / "missing").exists()


def test_default_directory_still_finds_parent_project(tmp_path, monkeypatch, capsys):
    project.init(tmp_path)
    memory.add(project.ProjectPaths(tmp_path), "pending here", "test")
    child = tmp_path / "child"
    child.mkdir()
    monkeypatch.chdir(child)

    assert cli.main(["project", "status"]) == 0
    assert Path(json.loads(capsys.readouterr().out)["project"]) == tmp_path.resolve()
    assert cli.main(["project", "compact"]) == 0
    assert json.loads(capsys.readouterr().out)["folded"] == 1
    assert "pending here" in (tmp_path / ".ccx" / "context.md").read_text("utf-8")
