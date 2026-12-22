"""task-split is a part that can be missing, broken or older than ccx: a run and `ccx verify` still work, and what
task-routing learns from the run is kept, once per run. Fake CLIs."""
import json

import pytest

from ccx import learn
from test_ccx import Env


class _Rig(Env):
    __test__ = False

    def runTest(self):
        pass


@pytest.fixture
def rig():
    t = _Rig()
    t.setUp()
    yield t
    t.tearDown()


COPIES = [
    (None, ""), ("def (\n", "SyntaxError"), ("def main(args):\n    pass\n", "AttributeError"),
    ("raise RuntimeError('no')\n", "RuntimeError: no"),
    ("raise SystemExit('needs Python 3.99')\n", "SystemExit: needs"),
    ("open(__file__ + '.toml')\n", "FileNotFoundError")]          # a copy without its data file


def install(rig, copy):
    if copy is not None:
        f = rig.hub / "skills" / "task-split" / "scripts" / "split_plan.py"
        f.parent.mkdir(parents=True)
        f.write_text(copy, encoding="utf-8")


def record(rig, rid):
    return json.loads((rig.hub / "ccx" / "runs" / rid / "run.json").read_text("utf-8"))


def outcomes(rig):
    f = rig.hub / "ccx" / "routing-state.json"
    return [x["ok"] for x in json.loads(f.read_text("utf-8"))["outcomes"]] if f.exists() else []


def said(r, says):
    return r.stderr.count("could not be used") == bool(says) and says in r.stderr


@pytest.mark.parametrize("copy, says", COPIES)
def test_a_run_learns_once_without_a_working_task_split(rig, copy, says):
    install(rig, copy)
    r = rig.ccx("run", "do it", "--from", "codex", "--to", "claude", "--files", "1", "--minutes", "20", "--check",
                "python -c pass")
    assert r.returncode == 0, r.stdout + r.stderr
    assert record(rig, json.loads(r.stdout)["run_id"])["learned"] == "auto"
    assert outcomes(rig) == [True] and said(r, says)


@pytest.mark.parametrize("copy, says", COPIES)
def test_a_verdict_is_saved_and_learned_once_without_a_working_task_split(rig, copy, says):
    install(rig, copy)
    r = rig.ccx("run", "do it", "--from", "codex", "--to", "claude", "--files", "1", "--minutes", "20")
    assert r.returncode == 0, r.stdout + r.stderr
    rid = json.loads(r.stdout)["run_id"]
    assert record(rig, rid).get("learned") is None and outcomes(rig) == []       # nothing proved it yet
    v = rig.ccx("verify", rid, "--ok", "1")
    assert v.returncode == 0, v.stdout + v.stderr
    rec = record(rig, rid)
    assert rec["verdict"]["ok"] is True and rec["learned"] == "lead"
    assert outcomes(rig) == [True] and said(v, says)


def test_several_attempts_are_each_learned_and_the_note_is_said_once(rig, capsys, monkeypatch):
    from ccx.config import paths
    install(rig, "def state_path():\n    raise OSError('locked')\n")
    monkeypatch.setenv("CCX_HUB", str(rig.hub))
    monkeypatch.setattr(learn, "_split_said", set())
    one = {"agent": "codex", "model": "gpt-6.1-sol", "seconds": 1}
    rec = {"mode": "write", "route": {"b": 4.0, "minutes": 20.0},
           "attempts": [{**one, "effort": "low"}, {**one, "effort": "medium"}]}
    for _ in range(2):
        learn.record_outcomes(paths(), rec, final_ok=True)
    assert outcomes(rig) == [False, True] * 2
    assert capsys.readouterr().err.count("could not be used") == 1
