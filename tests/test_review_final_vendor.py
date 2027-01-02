"""Review independence and merge previews follow the agent that completed the write."""
import pytest

from test_autonomy import GIT_ENV, L2, work_repo
from test_projects import run_ccx, run_env
from test_third_vendor import _path_with_only_python_and_git

from ccx import automerge, ledger
from ccx.config import paths


def _build_only(agent):
    """Give this agent a write model but no allowed review model."""
    return (f'[tiers.T2.{agent}]\nmodel = "build-only"\n'
            f'[security]\nallowed_models = ["{agent}:build-only"]\n')


def _run(tmp_path, monkeypatch, start, mode, *, fallback=None, config=""):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(work_repo(tmp_path))
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(f'[review]\nmode = "{mode}"\n{config}', encoding="utf-8")
    env = run_env(tmp_path)
    env.update(PATH=_path_with_only_python_and_git(), FAKE_WRITE="a.py=x = 2\n", FAKE_REVIEW_BY="codex")
    if fallback:
        env[f"FAKE_STATUS_{start.upper()}"] = "quota"
    code, out = run_ccx(env, "run", "--from", "user", "--to", start, "--tier", "T2", "--mode", "write",
                        "--worktree", "--no-escalate", "--review", "on", "--check", 'python -c "import a"',      # a.py is the work, not the check
                        "change x to 2 in a.py")
    assert code == 0, out
    rec = ledger.load_run(p, out["run_id"])
    assert rec["check"]["passed"] and rec["agent"] == (fallback or start)
    if fallback:
        assert rec["quota_fallback"]["from"] == start and rec["quota_fallback"]["to"] == fallback
    else:
        assert "quota_fallback" not in rec
    preview = automerge.merge(p, out["run_id"], L2)
    assert not preview["merged"]
    assert (out["review"].get("independent") is False) == (rec["review"].get("independent") is False)
    return rec["review"], preview


@pytest.mark.parametrize("mode", ["read", "tests"])
def test_review_candidates_exclude_final_vendor(tmp_path, monkeypatch, mode):
    rv, preview = _run(tmp_path, monkeypatch, "codex", mode, fallback="claude")
    assert rv["by"].startswith("codex:")
    if mode == "read":                # no reviewer could run: never marked independent
        assert rv["verdict"] == "not-run" and "independent" not in rv
    else:
        assert rv["verdict"] == "unknown" and rv["independent"] is True
    assert not preview["can_merge"]  # the other vendor is still out of quota


@pytest.mark.parametrize("start,final", [("codex", "claude"), ("claude", "codex")])
def test_read_review_same_final_vendor_is_not_independent(tmp_path, monkeypatch, start, final):
    rv, preview = _run(tmp_path, monkeypatch, start, "read", fallback=final, config=_build_only(start))
    assert rv["by"].startswith(final + ":") and rv["verdict"] == "pass"
    assert rv.get("independent") is False
    assert not preview["can_merge"] and any("same vendor" in why for why in preview["why_not"])


def test_confirmation_excludes_final_vendor(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_REVIEW", "issues,pass")
    config = 'must_needs_repro = "confirm"\nalso = ["claude:sonnet:medium"]\n' + _build_only("codex")
    rv, preview = _run(tmp_path, monkeypatch, "codex", "read", fallback="claude", config=config)
    assert rv["repro"]["mode"] == "confirm" and "confirm_by" not in rv["repro"]
    assert rv["independent"] is False and not preview["can_merge"]


@pytest.mark.parametrize("start,final", [("codex", "claude"), ("claude", "codex")])
def test_pinned_test_reviewer_must_differ_from_final_vendor(tmp_path, monkeypatch, start, final):
    config = f'tests_model = "{final}:reviewer:low"\n'
    rv, preview = _run(tmp_path, monkeypatch, start, "tests", fallback=final, config=config)
    assert rv["by"].startswith(final + ":")
    assert rv["independent"] is False
    assert rv["verdict"] == "unknown" and not rv["reviewer_calls"]
    assert not preview["can_merge"] and any("independent review" in why for why in preview["why_not"])


@pytest.mark.parametrize("mode", ["read", "tests"])
def test_cross_vendor_review_is_independent(tmp_path, monkeypatch, mode):
    rv, preview = _run(tmp_path, monkeypatch, "codex", mode)
    assert rv["by"].startswith("claude:") and rv["verdict"] == "pass"
    if mode == "tests":
        assert rv["independent"] is True
    else:
        assert "independent" not in rv
    assert preview["can_merge"], preview
