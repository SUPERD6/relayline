"""Independent reviews exclude every vendor that contributed to the change."""
from pathlib import Path

import pytest

from test_autonomy import GIT_ENV, L2, work_repo
from test_projects import run_ccx, run_env
from test_third_vendor import FAKES, _path_with_only_python_and_git

from ccx import autonomy, ledger, review_tests
from ccx.config import paths
from ccx.delegate import Request


def _wrap(tmp_path, agent, setup):
    """Give a fake CLI a task-specific setup, leaving its normal responses intact."""
    script = tmp_path / f"{agent}.py"
    script.write_text(
        "import io, os, runpy, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(FAKES)!r})\n"
        "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
        "sys.stdin = io.StringIO(prompt)\n"
        + setup + f"runpy.run_path({str(FAKES / f'fake_{agent}.py')!r}, run_name='__main__')\n",
        encoding="utf-8", newline="")
    return str(script)


def _run(tmp_path, monkeypatch, first, *, wrote=True, last_wrote=True, third=False, mode="read",
         config="", answers="pass"):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(work_repo(tmp_path))
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(f'[review]\nmode = "{mode}"\n{config}', encoding="utf-8")
    env = run_env(tmp_path)
    env.update(PATH=_path_with_only_python_and_git(), FAKE_WRITE="a.py=x = 2\n" if last_wrote else "",
               FAKE_REVIEW_BY="codex", FAKE_REVIEW=answers)
    env[f"CCX_{first.upper()}_BIN"] = _wrap(
        tmp_path, first,
        "if prompt and '[ccx review' not in prompt and '[ccx test review]' not in prompt:\n"
        f"    if {wrote!r}: Path('part.py').write_text('y = 1', encoding='utf-8')\n"
        f"    if {not last_wrote!r}: Path('a.py').write_text('x = 2\\n', encoding='utf-8')\n"
        f"    os.environ['FAKE_STATUS_{first.upper()}'] = 'quota'\n")
    if third:
        env["CCX_GEMINI_BIN"] = _wrap(tmp_path, "gemini", "from fake_test_review import answer\nanswer(prompt)\n")
    code, out = run_ccx(env, "run", "--from", "user", "--to", first, "--tier", "T2", "--mode", "write",
                        "--worktree", "--no-escalate", "--review", "on", "--check", "python a.py",
                        "change x to 2 in a.py")
    assert code == 0, out
    rec = ledger.load_run(p, out["run_id"])
    parent = ledger.load_run(p, rec["review_of"]) if rec.get("review_of") else rec
    last = "claude" if first == "codex" else "codex"
    assert [a["agent"] for a in parent["attempts"]] == [first, last]
    tree = Path(rec["cwd"])
    assert (tree / "part.py").exists() is wrote
    assert (tree / "a.py").read_text(encoding="utf-8") == "x = 2\n" and rec["check"]["passed"]
    preview = autonomy.merge(p, rec["run_id"], L2)
    assert not preview["merged"]
    return rec, preview


@pytest.mark.parametrize("first", ["codex", "claude"])
@pytest.mark.parametrize("mode", ["read", "tests"])
def test_third_vendor_reviews_both_writers(tmp_path, monkeypatch, first, mode):
    rec, preview = _run(tmp_path, monkeypatch, first, third=True, mode=mode)
    rv = rec["review"]
    assert rv["by"].startswith("gemini:")
    assert rv["verdict"] == "pass"
    if mode == "tests":
        assert rv["independent"] is True and rv["tests_run"] == 1
    else:
        assert "independent" not in rv
    assert preview["can_merge"], preview


@pytest.mark.parametrize("first", ["codex", "claude"])
@pytest.mark.parametrize("mode", ["read", "tests"])
def test_two_writers_without_third_vendor_need_independent_review(tmp_path, monkeypatch, first, mode):
    rec, preview = _run(tmp_path, monkeypatch, first, mode=mode)
    rv = rec["review"]
    assert rv.get("independent") is False
    if mode == "read":
        assert rv["verdict"] == "pass" and "same vendor" in rv["note"]
    else:
        assert rv["verdict"] == "unknown" and not rv["reviewer_calls"] and rv["unknown_reasons"]
    assert not preview["can_merge"] and any("independent" in why for why in preview["why_not"])


def test_first_vendor_with_no_changes_can_review(tmp_path, monkeypatch):
    rec, preview = _run(tmp_path, monkeypatch, "codex", wrote=False)
    rv = rec["review"]
    assert rv["by"].startswith("codex:") and rv["verdict"] == "pass" and "independent" not in rv
    assert preview["can_merge"], preview


def test_last_vendor_with_no_changes_can_review(tmp_path, monkeypatch):
    rec, preview = _run(tmp_path, monkeypatch, "codex", last_wrote=False)
    rv = rec["review"]
    assert rv["by"].startswith("claude:") and rv["verdict"] == "pass" and "independent" not in rv
    assert preview["can_merge"], preview


def test_pinned_test_reviewer_excludes_earlier_writer(tmp_path, monkeypatch):
    rec, preview = _run(tmp_path, monkeypatch, "claude", third=True, mode="tests",
                        config='tests_model = "claude:haiku:low"\n')
    rv = rec["review"]
    assert rv["independent"] is False and not rv["reviewer_calls"]
    assert not preview["can_merge"]


def test_confirmation_excludes_earlier_writer(tmp_path, monkeypatch):
    rec, preview = _run(tmp_path, monkeypatch, "codex", answers="issues,pass",
                        config='must_needs_repro = "confirm"\nalso = ["codex:gpt-6-luna:high"]\n')
    rv = rec["review"]
    assert rv["repro"]["mode"] == "confirm" and "confirm_by" not in rv["repro"]
    assert rv["independent"] is False and not preview["can_merge"]


def test_fix_round_keeps_both_writers(tmp_path, monkeypatch):
    rec, preview = _run(tmp_path, monkeypatch, "codex", answers="issues,pass")
    assert rec["review_of"] and rec["first_review"]["verdict"] == "issues"
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert not preview["can_merge"]


def test_legacy_attempt_with_custom_vendor_counts_as_writer(tmp_path):
    cfg = {"providers": {"builder": {"vendor": "anthropic"}}}
    rec = {"run_id": "legacy", "attempts": [{"agent": "builder", "kind": "quota"}, {"agent": "codex"}]}
    review_tests.run_review(Request(to="codex", brief="change x to 2"), paths(), cfg, rec, tmp_path, tmp_path,
                            [("claude", "haiku", "low")], "asked", run_agent=lambda *args: pytest.fail("same vendor"))
    assert rec["review"]["independent"] is False and not rec["review"]["reviewer_calls"]
