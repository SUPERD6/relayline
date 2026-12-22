"""task-split is a part that can be missing, broken or older than ccx: a run and `ccx verify` still work, and what
task-routing learns from the run is kept, once per run. Fake CLIs."""
import json

import pytest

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
    t.doCleanups()


@pytest.mark.parametrize("copy, says", [
    (None, ""), ("def (\n", "SyntaxError"), ("def main(args):\n    pass\n", "AttributeError"),
    ("raise RuntimeError('no')\n", "RuntimeError: no")])
def test_a_run_and_its_verdict_do_not_need_a_working_task_split(rig, copy, says):
    if copy is not None:
        f = rig.hub / "skills" / "task-split" / "scripts" / "split_plan.py"
        f.parent.mkdir(parents=True)
        f.write_text(copy, encoding="utf-8")
    r = rig.ccx("run", "codex", "do it", "--from", "claude", "--files", "1", "--minutes", "20", "--check", "true")
    assert r.returncode == 0, r.stdout + r.stderr
    rid = json.loads(r.stdout)["run_id"]
    assert json.loads((rig.hub / "ccx" / "runs" / rid / "run.json").read_text("utf-8"))["learned"] == "auto"
    assert says in r.stderr and ("could not be used" in r.stderr) == bool(says)

    def seen():
        return len(json.loads((rig.hub / "ccx" / "routing-state.json").read_text("utf-8"))["outcomes"])
    before = seen()
    assert before == 1
    v = rig.ccx("verify", rid, "--ok", "1")
    assert v.returncode == 0, v.stdout + v.stderr
    assert seen() == before                      # the same outcome is not counted twice
