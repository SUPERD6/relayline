"""An ID returned by run --bg must be accounted for before the worker writes its record (#2167)."""
from unittest.mock import patch

import pytest

from ccx import viewreader, workbench
from ccx.commands import delegation
from ccx.config import Paths


@pytest.mark.parametrize("said", [True, False])
def test_project_accounts_for_a_background_start(tmp_path, monkeypatch, said):
    hub = Paths(tmp_path / "hub")
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    monkeypatch.chdir(project)
    monkeypatch.delenv("CCX_BG_ID", raising=False)
    with patch("subprocess.Popen") as spawn, patch.object(delegation.personcheck, "hand_on", return_value="1"):
        result = delegation._background(["run", "--bg", "--worktree", "--cwd", str(project), "test"], hub, cwd=project if said else None)
    assert result["state"] == "started" and spawn.call_count == 1
    run_id = result["run_id"]
    assert not (hub.runs / run_id / "run.json").exists()
    index, _ = workbench.collect(viewreader.Reader(hub), project, None)
    matches = [task for task in index["tasks"] if task["run_id"] == run_id]
    assert (len(matches), index["incomplete"]) == ((1, 0) if said else (0, 1))    # with no folder to list it under, the list says it is not complete
