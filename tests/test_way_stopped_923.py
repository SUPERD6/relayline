"""#923: a `ccx stop` on any step of `ccx way` (not only the build and the fix, #920) starts nothing after it, and the
way's state is `stopped`. A fake runner: no agent CLI, no real hub."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ways  # noqa: E402

PLAN_BUILD = {"way": "plan_build", "roles": {"planner": "claude", "builder": "codex"}}
TWO = {"way": "two_versions", "roles": {"builder": "codex", "second": "claude", "judge": "deepseek"}}

DONE = {"ok": True, "session_id": "s1", "result": {"status": "done", "summary": "built"}}
USER_STOPPED = {"ok": False, "kind": "user_stopped", "session_id": "s1", "result": None}
STOP_REQUESTED = {"stop_requested": True}


def run_way(tmp_path, choice, scripted, review="issues"):
    """`scripted`: step label -> fields to add to that step's run record. Labels: plan, build, accept, fix, A, B, pick.
    Without an entry a step finishes as normal (the acceptance says `review`). Returns (out, the steps that ran)."""
    p = types.SimpleNamespace(runs=tmp_path / "runs", state=tmp_path / "state")
    n, seen, builds = [0], [], []

    def runner(**kw):
        n[0] += 1
        label = kw.get("label") or ""
        if label.endswith(":plan"):
            which = "plan"
        elif label.startswith("review:"):
            which = "accept"
        elif label.endswith(":pick"):
            which = "pick"
        elif kw.get("worktree"):
            which = "AB"[len([s for s in seen if s in "AB"])]
        else:
            which = "fix" if kw.get("resume_run") else "build"
        seen.append(which)
        base = {"run_id": f"r{n[0]}", "to": kw["to"], "attempts": [], "cwd": str(tmp_path)}
        extra = scripted.get(which, {})
        if which == "plan":
            return {**base, "ok": True, "result": {"status": "done", "summary": "plan", "open_questions": ["[s] a"]},
                    **extra}
        if which == "accept":
            items = ["[must] a.py:1 - not done"] if review == "issues" else []
            return {**base, "ok": True, "result": {"status": "done", "summary": f"REVIEW: {review}",
                                                   "open_questions": items}, **extra}
        if which == "pick":
            return {**base, "ok": True, "result": {"status": "done", "summary": "PICK: A - better"}, **extra}
        builds.append(which)
        return {**base, **DONE, **extra}

    out = ways.run(p, "task", choice, cwd=tmp_path, runner=runner, yes=True)
    saved = json.loads((p.state / "ways" / f"{out['id']}.json").read_text(encoding="utf-8"))
    assert saved["state"] == out["state"]
    return out, seen


# --- the four cases of the issue, and the acceptance recorded as user_stopped (decided by the lead session)

def test_plan_stop_requested_starts_no_build(tmp_path):
    out, seen = run_way(tmp_path, PLAN_BUILD, {"plan": STOP_REQUESTED})
    assert seen == ["plan"]
    assert [s["step"] for s in out["steps"]] == ["plan"]
    assert out["state"] == "stopped"
    assert "plan" in out["error"] and "claude" in out["error"] and "ccx stop" in out["error"]
    assert "acceptance" not in out and "run_id" not in out


def test_accept_stop_requested_starts_no_fix(tmp_path):
    out, seen = run_way(tmp_path, PLAN_BUILD, {"accept": STOP_REQUESTED})
    assert seen == ["plan", "build", "accept"]            # the verdict said issues, and still no fix round
    assert out["state"] == "stopped"
    assert "accept" in out["error"] and "ccx stop" in out["error"]
    assert out["acceptance"]["verdict"] == "issues"       # what the acceptance found stays on the record
    assert out["run_id"] == "r2"


def test_accept_user_stopped_is_stopped_not_done(tmp_path):
    """Lead session's decision on #923: an acceptance recorded as user_stopped is stopped too (it was `done`, with
    `acceptance.verdict` not-run, and no fix round, before)."""
    out, seen = run_way(tmp_path, PLAN_BUILD, {"accept": USER_STOPPED})
    assert seen == ["plan", "build", "accept"]
    assert out["state"] == "stopped"
    assert "accept" in out["error"]
    assert out["acceptance"]["verdict"] == "not-run"
    assert out["run_id"] == "r2"


def test_accept_after_the_fix_stopped_too(tmp_path):
    """The second acceptance (the fifth run) stopped: same rule, the fix is the run left to look at."""
    p = types.SimpleNamespace(runs=tmp_path / "r2", state=tmp_path / "s2")
    n = [0]

    def runner(**kw):
        n[0] += 1
        label = kw.get("label") or ""
        base = {"run_id": f"q{n[0]}", "to": kw["to"], "attempts": [], "cwd": str(tmp_path), "ok": True,
                "session_id": "s1"}
        if label.endswith(":plan"):
            return {**base, "result": {"status": "done", "summary": "plan", "open_questions": []}}
        if label.startswith("review:"):
            return {**base, "result": {"status": "done", "summary": "REVIEW: issues",
                                       "open_questions": ["[must] a.py:1 - x"]},
                    **(STOP_REQUESTED if n[0] == 5 else {})}
        return {**base, "result": {"status": "done", "summary": "built"}}

    out = ways.run(p, "task", PLAN_BUILD, cwd=tmp_path, runner=runner)
    assert [s["step"] for s in out["steps"]] == ["plan", "build", "accept", "fix", "accept"]
    assert out["state"] == "stopped" and out["run_id"] == "q4"


def test_critical_a_user_stopped_starts_no_b(tmp_path):
    out, seen = run_way(tmp_path, TWO, {"A": USER_STOPPED})
    assert seen == ["A"]
    assert [s["step"] for s in out["steps"]] == ["build A"]
    assert out["state"] == "stopped"
    assert "build A" in out["error"] and "codex" in out["error"] and "ccx stop" in out["error"]
    assert out["pick"]["slot"] is None and set(out["versions"]) == {"A"}
    assert "run_id" not in out and "stopped" in out["next"]


def test_critical_a_stop_requested_starts_no_b_and_no_comparison(tmp_path):
    out, seen = run_way(tmp_path, TWO, {"A": STOP_REQUESTED})
    assert seen == ["A"]                                   # no B, and no pick step
    assert out["state"] == "stopped"
    assert out["pick"]["slot"] is None and set(out["versions"]) == {"A"}


def test_critical_b_stopped_is_not_compared(tmp_path):
    """The same rule for the second version: A finished, B was stopped: no comparison, stopped."""
    for extra in (USER_STOPPED, STOP_REQUESTED):
        out, seen = run_way(tmp_path, TWO, {"B": extra})
        assert seen == ["A", "B"]
        assert out["state"] == "stopped" and "build B" in out["error"]
        assert out["pick"]["slot"] is None and set(out["versions"]) == {"A", "B"}


def test_planner_user_stopped_is_stopped_not_failed(tmp_path):
    """A planner run recorded as user_stopped (ok false) is a stop too; before: failed, 'did not finish'."""
    out, seen = run_way(tmp_path, PLAN_BUILD, {"plan": {"ok": False, "kind": "user_stopped", "result": None}})
    assert seen == ["plan"] and out["state"] == "stopped"


# --- nothing changes when nobody stopped

def test_without_a_stop_plan_build_runs_as_before(tmp_path):
    out, seen = run_way(tmp_path, PLAN_BUILD, {})
    assert seen == ["plan", "build", "accept", "fix", "accept"]
    assert out["state"] == "done" and "error" not in out
    assert out["run_id"] == "r4" and out["acceptance"]["verdict"] == "issues"
    out, seen = run_way(tmp_path, PLAN_BUILD, {}, review="pass")
    assert seen == ["plan", "build", "accept"] and out["state"] == "done" and "error" not in out


def test_planner_that_did_not_finish_still_fails_with_the_same_words(tmp_path):
    out, seen = run_way(tmp_path, PLAN_BUILD, {"plan": {"ok": False, "kind": "quota", "result": None}})
    assert seen == ["plan"] and out["state"] == "failed"
    assert out["error"] == "the planner (claude) did not finish"


def test_without_a_stop_two_versions_runs_as_before(tmp_path):
    out, seen = run_way(tmp_path, TWO, {})
    assert seen == ["A", "B", "pick"]
    assert out["state"] == "done" and "error" not in out
    assert out["pick"]["slot"] == "A" and out["run_id"] == "r1"
    assert out["next"].startswith("merge the picked branch yourself")
    assert set(out["versions"]) == {"A", "B"}


def test_without_a_stop_one_version_failed_picks_the_other(tmp_path):
    out, seen = run_way(tmp_path, TWO, {"A": {"ok": False, "kind": "quota", "result": None}})
    assert seen == ["A", "B"]
    assert out["state"] == "done" and out["pick"] == {"slot": "B", "why": "only one version finished"}
