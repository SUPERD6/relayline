"""Independent reviews exclude every vendor that contributed to the change."""
from pathlib import Path

import pytest

from test_autonomy import GIT_ENV, L2, git, work_repo
from test_projects import run_ccx, run_env
from test_third_vendor import FAKES, _path_with_only_python_and_git

from ccx import autonomy, delegate, ledger, review, review_tests, workspace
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


def _local_agents(tmp_path, monkeypatch, **extra):
    env = run_env(tmp_path)
    env.update(PATH=_path_with_only_python_and_git(), FAKE_REVIEW_BY="codex", **extra)
    for key, value in env.items():
        if key.startswith(("CCX_", "FAKE_")) or key == "PATH":
            monkeypatch.setenv(key, value)


@pytest.mark.parametrize("history", ["legacy", "missing", "cycle", "inherited_snapshot", "missing_tests"])
def test_manual_resume_reviews_the_whole_chain(tmp_path, monkeypatch, history):
    fix, _ = _run(tmp_path, monkeypatch, "codex", answers="issues,pass")
    p = paths()
    root = fix["resumed_from"]
    assert root == fix["review_of"]
    fix.pop("prior_writers", None)
    if history == "missing_tests":
        p.user_tiers.write_text('[review]\nmode = "tests"\n', encoding="utf-8")
    if history in ("missing", "missing_tests"):
        fix["resumed_from"] = "unavailable"
    elif history == "cycle":
        fix["resumed_from"] = fix["run_id"]
    ledger.write_record(p.runs / fix["run_id"], fix)
    _local_agents(tmp_path, monkeypatch, FAKE_WRITE="a.py=x = 3\n")
    if history == "inherited_snapshot":
        monkeypatch.setattr(delegate, "chain_snapshot", lambda *args: None)
        rec = delegate.run(Request(to="claude", resume_run=fix["run_id"], brief="set x to 3",
                                   review="on", caller="user"), p)
        assert not (p.runs / rec["run_id"] / "undo.json").exists()
    else:
        code, out = run_ccx(run_env(tmp_path), "resume", "--review", "on", fix["run_id"], "set x to 3")
        assert code == 0, out
        rec = ledger.load_run(p, out["run_id"])
    assert rec["review_round"] == 0 and rec["resumed_from"] == fix["run_id"]
    assert delegate.run_snapshot(p, rec)["chain_from"] == root
    assert rec["review"].get("independent") is False
    if history in ("legacy", "inherited_snapshot"):
        assert set(rec["prior_writers"]) == {"claude", "codex"}
    elif history == "missing_tests":
        assert rec["review"]["verdict"] == "unknown" and not rec["review"]["reviewer_calls"]
    else:       # still reviewed, only not counted as independent
        assert rec["review"]["verdict"] == "pass" and review.UNKNOWN_WRITERS_NOTE in rec["review"]["note"]
        assert out["review"]["independent"] is False and out["review"]["note"] == review.UNKNOWN_WRITERS_NOTE
    assert not autonomy.merge(p, rec["run_id"], L2)["can_merge"]


@pytest.mark.parametrize("ignored_writer", ["first", "existing", "last"])
def test_capacity_switch_counts_ignored_files(tmp_path, monkeypatch, ignored_writer):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    (repo / ".gitignore").write_text("part.py\n", encoding="utf-8")
    if ignored_writer == "existing":
        (repo / "part.py").write_text("x = 0\n", encoding="utf-8")
    first = "a.py" if ignored_writer == "last" else "part.py"
    last = "part.py=y = 1\n" if ignored_writer == "last" else "a.py=x = 2\n;.gitignore=# updated\n"
    env = run_env(tmp_path)
    env.update(PATH=_path_with_only_python_and_git(), FAKE_WRITE=last, FAKE_REVIEW_BY="codex")
    env["CCX_CODEX_BIN"] = _wrap(
        tmp_path, "capacity",
        "if prompt and '[ccx review' not in prompt:\n"
        f"    Path({first!r}).write_text('x = 2\\n', encoding='utf-8')\n"
        "    os.environ['FAKE_CAPACITY_MODELS'] = 'all'\n")
    code, out = run_ccx(env, "run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write",
                        "--no-escalate", "--review", "on", "change x to 2 in a.py")
    assert code == 0, out
    rec = ledger.load_run(paths(), out["run_id"])
    assert [(a["agent"], a["kind"]) for a in rec["attempts"]] == [("codex", "capacity"), ("claude", "ok")]
    expected = "y = 1\n" if ignored_writer == "last" else "x = 2\n"
    assert (repo / "part.py").read_text(encoding="utf-8") == expected
    assert (repo / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    assert rec["review"].get("independent") is False
    assert all(a.get("contributed") is not False for a in rec["attempts"])


def test_unknown_handoff_tree_keeps_both_writers(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    _local_agents(tmp_path, monkeypatch, FAKE_STATUS_CODEX="quota_after_work", FAKE_WRITE_CODEX="part.py=y = 1\n")
    limits = []

    def unknown(cwd, timeout=None):
        limits.append(timeout)
        return None

    monkeypatch.setattr(delegate, "_seen_tree", unknown)
    rec = delegate.run(Request(to="codex", brief="add part.py", cwd=repo, caller="user", escalate=False,
                               review="on"), paths())
    assert len(rec["attempts"]) == 2 and (repo / "part.py").exists()
    assert rec["review"].get("independent") is False
    assert limits and all(t is not None and 0 < t <= 30 for t in limits)


def test_dirty_submodule_keeps_the_writer(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    nested = work_repo(repo)
    git(repo, "add", "proj")
    git(repo, "commit", "-qm", "track nested project")
    assert workspace.handoff_visible(repo, 10)
    (nested / "a.py").write_text("x = 3\n", encoding="utf-8")
    assert not workspace.handoff_visible(repo, 10)


def test_inherited_base_includes_a_link_without_its_own_snapshot(tmp_path):
    p = paths()
    root = p.runs / "first"
    root.mkdir(parents=True)
    (root / "undo.json").write_text('{"base":"head"}', encoding="utf-8")
    ledger.write_record(root, {"run_id": "first", "attempts": [{"agent": "codex"}]})
    prev = {"run_id": "fix", "resumed_from": "first", "attempts": [{"agent": "claude"}]}
    rec = {}
    review.inherit_writers(p, rec, prev, {"chain_from": "fix"})
    assert set(rec["prior_writers"]) == {"claude", "codex"}


def test_very_long_history_stops_without_independent_evidence(monkeypatch):
    def link(i):
        return {"run_id": str(i), "resumed_from": str(i + 1), "attempts": [{"agent": "codex"}]}

    monkeypatch.setattr(ledger, "load_run", lambda p, rid: link(int(rid)))
    rec = {}
    review.inherit_writers(paths(), rec, link(0), {"chain_from": "10000"})
    assert rec.get("writer_history_incomplete") is True


def test_single_vendor_skips_handoff_checks(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    _local_agents(tmp_path, monkeypatch, FAKE_WRITE_CODEX="a.py=x = 2\n")

    def unexpected(*args, **kwargs):
        pytest.fail("no vendor switch")

    monkeypatch.setattr(delegate, "handoff_visible", unexpected)
    monkeypatch.setattr(delegate, "_seen_tree", unexpected)
    rec = delegate.run(Request(to="codex", brief="change x to 2", cwd=repo, caller="user", review="on"), paths())
    assert rec["review"]["verdict"] == "pass" and "independent" not in rec["review"]
