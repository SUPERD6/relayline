"""Checkpoints of several projects in one ccx: each run's go to its own (ccx/learn.py::checkpoint), and a step goes on only
from a run of its own project."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from unittest import mock

import pytest

from ccx import learn
from ccx.commands import delegation
from ccx.config import Paths

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py"


def project(folder: Path, tid: str = "t-1") -> Path:
    (folder / ".ccx" / "tasks" / tid).mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    (folder / ".ccx" / "tasks" / tid / "plan.json").write_text(json.dumps(
        {"id": tid, "title": "x", "steps": [{"n": 1, "title": "a", "status": "todo"}]}), encoding="utf-8")
    return folder


def step(folder: Path, tid: str = "t-1") -> dict:
    return json.loads((folder / ".ccx" / "tasks" / tid / "plan.json").read_text(encoding="utf-8"))["steps"][0]


@pytest.mark.parametrize("old", [False, True])
def test_two_projects_at_the_same_time(tmp_path, monkeypatch, old):
    """old: the copy in the hub is from before `main` could be told the folder; the two are then asked one after the other."""
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    p = Paths(tmp_path / "hub")
    text = SCRIPT.read_text(encoding="utf-8")
    if old:
        text = text.replace("def main(argv=None, *, root=None, folder=None) -> int:", "def main(argv=None, root_=None, folder_=None) -> int:"
                            ).replace("_SAID.set((root, folder))", "_SAID.set((root_, folder_))")
        assert "root_" in text
    script = p.skills / "task-checkpoint" / "scripts" / "checkpoint.py"
    script.parent.mkdir(parents=True)
    script.write_text(text, encoding="utf-8", newline="")
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    cp = learn.module(p, "checkpoint")
    inside, go_on, plain = threading.Event(), threading.Event(), cp._main

    def main(argv):
        if argv[-1] == "a":                 # the first one is at work, with its place said, when the second one begins
            inside.set()
            assert go_on.wait(20)
        return plain(argv)
    monkeypatch.setattr(cp, "_main", main)
    one, two = (threading.Thread(target=learn.checkpoint, args=(p, d, "session", "t-1", "1", d.name)) for d in (a, b))
    one.start()
    assert inside.wait(20)
    two.start()
    two.join(1 if old else 30)
    assert two.is_alive() == old
    go_on.set()
    one.join(30)
    two.join(30)
    assert (step(a).get("session"), step(b).get("session")) == ("a", "b")
    assert "CHECKPOINT_ROOT" not in os.environ


@pytest.mark.parametrize("home", [False, True])
def test_a_folder_the_person_named_is_kept(tmp_path, monkeypatch, home):
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    named = "~/b" if home else str(b)
    monkeypatch.setenv("CHECKPOINT_ROOT", named)
    learn.checkpoint(Paths(tmp_path / "hub"), a, "session", "t-1", "1", "s")
    assert (step(a).get("session"), step(b).get("session")) == (None, "s")
    assert os.environ["CHECKPOINT_ROOT"] == named


def test_one_that_could_not_be_noted_is_said(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    a, p = project(tmp_path / "a"), Paths(tmp_path / "hub")
    cp = learn.module(p, "checkpoint")
    monkeypatch.setattr(cp, "_main", mock.Mock(side_effect=cp.Busy("task t-1 is being changed")))
    learn.checkpoint(p, a, "session", "t-1", "1", "s")
    assert "t-1 is being changed" in capsys.readouterr().err
    monkeypatch.undo()
    learn.checkpoint(p, a, "session", "not-there", "1", "s")
    assert capsys.readouterr().err == ""


def test_whose_run_it_is(tmp_path):
    a, b, other = project(tmp_path / "a"), project(tmp_path / "b"), project(tmp_path / "other")
    shutil.rmtree(other / ".ccx" / "tasks")
    (a / "sub").mkdir()
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], cwd=a, check=True)
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt")], cwd=a, check=True, capture_output=True)
    plain = tmp_path / "plain"                      # no git
    for d in ("sub", ".ccx/tasks/t-1", "copy/sub", "copy/.ccx/tasks/t-1"):
        (plain / d).mkdir(parents=True)
    project(plain / "repo")
    shutil.rmtree(plain / "repo" / ".ccx" / "tasks")
    for home, its, not_its, open_ in (
            (a, (a, a / "sub", a / "gone", tmp_path / "wt", a / ".ccx" / "worktrees" / "gone"), (b, plain, "", None, 5, "\0"),
             (other, tmp_path / "gone")),
            (plain, (plain, plain / "sub", plain / "repo"), (plain / "copy", plain / "copy" / "sub", a, b), (other,)),
            (plain / "copy", (plain / "copy", plain / "copy" / "sub"), (plain, plain / "sub", plain / "repo"), (other,))):
        here = delegation._of_project(learn.cp_root(home), "t-1", "s-1")
        for places, noted, not_noted in ((its, True, True), (not_its, False, False), (open_, True, False)):
            for cwd in places:
                cwd = str(cwd) if isinstance(cwd, Path) else cwd
                got = [here({"cwd": cwd, "session_id": s}) for s in ("s-1", "s-2")]
                assert got == [noted, not_noted], (home, cwd)


def test_a_place_that_cannot_be_looked_at_is_not_ours(tmp_path, monkeypatch):
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    here = delegation._of_project(learn.cp_root(a), "t-1", "s-1")
    monkeypatch.setattr(delegation.os, "stat", mock.Mock(side_effect=PermissionError(13, "no")))
    assert not here({"cwd": str(b), "session_id": "s-1"})
