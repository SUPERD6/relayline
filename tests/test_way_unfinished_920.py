"""#920: `ccx way` starts nothing after a build or fix run that did not finish its work, and does not call the whole
way done. A fake runner only: no agent CLI, no real hub."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ways  # noqa: E402

PLAN_BUILD = {"way": "plan_build", "roles": {"planner": "claude", "builder": "codex"}}
SOLO = {"way": "solo", "roles": {"builder": "codex"}}

DONE = {"ok": True, "session_id": "s1", "result": {"status": "done", "summary": "built"}}
# (the run record's own fields, the way's state, a word its error must carry)
UNFINISHED = {
    "failed": ({"ok": True, "session_id": "s1", "result": {"status": "failed"}}, "failed", "status failed"),
    "partial": ({"ok": True, "session_id": "s1", "result": {"status": "partial"}}, "failed", "status partial"),
    "blocked": ({"ok": True, "session_id": "s1", "result": {"status": "blocked"}}, "failed", "status blocked"),
    "quota": ({"ok": False, "kind": "quota", "session_id": "s1", "result": None}, "failed", "quota"),
    "auth": ({"ok": False, "kind": "auth", "result": None}, "failed", "auth"),
    "timeout": ({"ok": False, "kind": "timeout", "session_id": "s1", "result": None}, "failed", "timeout"),
    "over_budget": ({"ok": False, "kind": "over_budget", "session_id": "s1", "result": None}, "failed",
                    "over_budget"),
    "user_stopped": ({"ok": False, "kind": "user_stopped", "session_id": "s1", "result": None}, "stopped",
                     "ccx stop"),
    # #849: a stop in the last moment: the run ends ok, only stop_requested says the person asked
    "stop_requested": ({**DONE, "stop_requested": True}, "stopped", "ccx stop"),
}


def run_way(tmp_path, choice, builds, review="issues"):
    """`builds`: the records of the build run, then of the fix run. The acceptance always says `review`."""
    p = types.SimpleNamespace(runs=tmp_path / "runs", state=tmp_path / "state")
    left, n = list(builds), [0]

    def runner(**kw):
        n[0] += 1
        label = kw.get("label") or ""
        base = {"run_id": f"r{n[0]}", "to": kw["to"], "attempts": [], "cwd": str(tmp_path)}
        if label.endswith(":plan"):
            return {**base, "ok": True,
                    "result": {"status": "done", "summary": "plan", "open_questions": ["[step] a"]}}
        if label.startswith("review:"):
            items = ["[must] a.py:1 - not done"] if review == "issues" else []
            return {**base, "ok": True, "result": {"status": "done", "summary": f"REVIEW: {review}",
                                                   "open_questions": items}}
        return {**base, **left.pop(0)}

    out = ways.run(p, "task", choice, cwd=tmp_path, runner=runner)
    saved = json.loads((p.state / "ways" / f"{out['id']}.json").read_text(encoding="utf-8"))
    assert saved["state"] == out["state"]
    return out


def steps(out):
    return [s["step"] for s in out["steps"]]


@pytest.mark.parametrize("name", UNFINISHED)
def test_unfinished_build_starts_no_acceptance_and_no_fix(tmp_path, name):
    rec, state, word = UNFINISHED[name]
    out = run_way(tmp_path, PLAN_BUILD, [rec, DONE])
    assert steps(out) == ["plan", "build"]
    assert out["state"] == state
    assert "build" in out["error"] and "codex" in out["error"] and word in out["error"]
    assert out["run_id"] == "r2"                 # still there to look at or resume
    assert "acceptance" not in out


@pytest.mark.parametrize("name", UNFINISHED)
def test_unfinished_fix_is_not_accepted_again(tmp_path, name):
    rec, state, word = UNFINISHED[name]
    out = run_way(tmp_path, PLAN_BUILD, [DONE, rec])
    assert steps(out) == ["plan", "build", "accept", "fix"]
    assert out["state"] == state
    assert "fix" in out["error"] and word in out["error"]
    assert out["run_id"] == "r4"


@pytest.mark.parametrize("name", UNFINISHED)
def test_unfinished_solo_build_is_not_done(tmp_path, name):
    rec, state, word = UNFINISHED[name]
    out = run_way(tmp_path, SOLO, [rec])
    assert out["state"] == state
    assert word in out["error"]
    assert out["run_id"] == "r1"


@pytest.mark.parametrize("extra", [{}, {"kind": "check_failed", "check": {"cmd": "t", "passed": False, "exit": 1}}],
                         ids=["ok", "check_failed"])
def test_finished_build_is_accepted_and_fixed_as_before(tmp_path, extra):
    """The sub-agent finished: also with a failed check, which is what the acceptance and the fix round are for."""
    out = run_way(tmp_path, PLAN_BUILD, [{**DONE, **extra}, {**DONE, **extra}])
    assert steps(out) == ["plan", "build", "accept", "fix", "accept"]
    assert out["state"] == "done"
    assert "error" not in out
    assert out["run_id"] == "r4" and out["acceptance"]["verdict"] == "issues"


def test_finished_solo_build_is_done_as_before(tmp_path):
    out = run_way(tmp_path, SOLO, [DONE])
    assert (steps(out), out["state"]) == (["build"], "done")
    assert "error" not in out
