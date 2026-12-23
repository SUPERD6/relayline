"""#1659: a piece that failed and was started afresh does not keep its old run meanwhile: a verdict given before the new
run is written back must not go to the old one. Made-up runs only, no agent CLI."""
import contextlib
import json

import pytest

from ccx import cli, delegate, holds, ledger
from ccx import queue as wq
from ccx.commands import workqueue
from ccx.config import paths
from test_queue_kept_whole_1639 import FOR_GOOD, _one, _run_of, items, root  # noqa: F401 — root is a fixture

BAD, GOOD = {"status": "failed", "summary": "no"}, {"status": "done", "summary": "all of it"}


@pytest.fixture
def failed(root, monkeypatch):  # noqa: F811
    """q1 failed once and is to be started again: the id of that run."""
    monkeypatch.chdir(root)
    rid = _one(root, monkeypatch, BAD, contextlib.nullcontext)["run"]
    it = items(root)["q1"]
    assert (it["status"], it["failures"], it["run"]) == ("todo", 1, rid)
    return rid


def test_a_verdict_does_not_go_to_the_run_that_failed(root, monkeypatch, failed, capsys):  # noqa: F811
    row = _one(root, monkeypatch, GOOD, FOR_GOOD["read"])
    it = items(root)["q1"]
    assert it["status"] == "doing" and it["live"] == row["run"] != failed and not it["run"]
    assert cli.main(["q", "done", "q1", "--ok", "1"]) == 0
    assert "verdict" not in ledger.load_run(paths(), failed)
    assert items(root)["q1"]["status"] == "done" and not items(root)["q1"].get("verdict_run")


def test_resume_still_takes_the_new_run(root, monkeypatch, failed, capsys):  # noqa: F811
    row = _one(root, monkeypatch, GOOD, FOR_GOOD["read"])
    assert cli.main(["q", "resume"]) == 0
    assert [r["run"] for r in json.loads(capsys.readouterr().out)["results"]] == [row["run"]]
    assert (items(root)["q1"]["status"], items(root)["q1"]["run"]) == ("done", row["run"])


@pytest.mark.parametrize("error", [workqueue.DispatchStopped("stopped"), ValueError("no such model"),
                                   holds.Held("look at .git/config first"),
                                   delegate.NotInstalled("codex is not installed")])
def test_a_start_that_came_to_nothing_leaves_the_piece_its_run(root, monkeypatch, failed, error):  # noqa: F811
    """Its worktree too: a yes to that work waits for the merge (#1219)."""
    meanwhile = []
    wq.update(root, "q1", worktree=str(root / "tree"), branch="ccx/one")

    def run(req, p):
        meanwhile.append(items(root)["q1"]["run"])
        raise error
    monkeypatch.setattr(workqueue, "run", run)
    workqueue._one(items(root)["q1"], root, "claude", paths(), {})
    it = items(root)["q1"]
    assert (meanwhile, it["status"], it["run"], it["live"]) == ([None], "todo", failed, None)
    assert (it["worktree"], it["branch"], it["left_branches"]) == (str(root / "tree"), "ccx/one", [])


def test_one_held_before_its_first_attempt_leaves_it_too(root, monkeypatch, failed):  # noqa: F811
    held = {"git_held": ["core.hookspath"], "error": "a person has to look"}
    monkeypatch.setattr(workqueue, "run", lambda req, p: {**_run_of(root, p, BAD, ok=False)(req, p), **held})
    assert workqueue._one(items(root)["q1"], root, "claude", paths(), {})["skipped"] == held["error"]
    it = items(root)["q1"]
    assert (it["status"], it["run"], it["live"]) == ("todo", failed, None)


def test_resume_starts_afresh_when_the_new_run_left_nothing(root, monkeypatch, failed, capsys):  # noqa: F811
    """Not in the failed run's session: the piece had been started afresh."""
    rec = {**ledger.load_run(paths(), failed), "dispatch_id": failed, "task_id": "q1"}          # as real records say
    ledger.write_record(paths().runs / failed, rec)
    wq.update(root, "q1", status="doing", run=None, live="20260101-000000-0000")
    asked = []
    monkeypatch.setattr(workqueue, "run", lambda req, p: asked.append(req.resume_run) or _run_of(root, p, GOOD)(req, p))
    assert cli.main(["q", "resume"]) == 0
    assert asked == [None] and items(root)["q1"]["status"] == "done"
