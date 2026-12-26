"""Checkpoints of several projects in one ccx: each run's go to its own (ccx/learn.py::checkpoint), and a step goes on only
from a run of its own project."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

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
    both, plain = threading.Barrier(2), cp._main

    def main(argv):
        if not old:
            both.wait(20)              # each has said where it is before either looks
        return plain(argv)
    monkeypatch.setattr(cp, "_main", main)
    went = [threading.Thread(target=learn.checkpoint, args=(p, d, "session", "t-1", "1", d.name)) for d in (a, b)]
    for t in went:
        t.start()
    for t in went:
        t.join(30)
    assert (step(a).get("session"), step(b).get("session")) == ("a", "b")
    assert "CHECKPOINT_ROOT" not in os.environ


def test_a_folder_the_person_named_is_kept(tmp_path, monkeypatch):
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    monkeypatch.setenv("CHECKPOINT_ROOT", str(b))
    learn.checkpoint(Paths(tmp_path / "hub"), a, "session", "t-1", "1", "s")
    assert (step(a).get("session"), step(b).get("session")) == (None, "s")
    assert os.environ["CHECKPOINT_ROOT"] == str(b)


def test_whose_run_it_is(tmp_path):
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    (a / "sub").mkdir()
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], cwd=a, check=True)
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt")], cwd=a, check=True, capture_output=True)
    here = delegation._of_project(learn.cp_root(a))
    for cwd in (a, a / "sub", tmp_path / "wt", a / ".ccx" / "worktrees" / "gone"):
        assert here({"cwd": str(cwd)}), cwd
    for cwd in (str(b), str(tmp_path / "gone"), "", None, 5):
        assert not here({"cwd": cwd}), cwd
