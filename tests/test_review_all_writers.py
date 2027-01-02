"""Independent reviews exclude every vendor that contributed to the change."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from test_autonomy import GIT_ENV, L2, git, work_repo
from test_projects import run_ccx, run_env
from test_third_vendor import FAKES, _path_with_only_python_and_git

from ccx import agents, automerge, delegate, ledger, recover, review, review_tests, workspace, writers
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
                        "--worktree", "--no-escalate", "--review", "on", "--check", 'python -c "import a"',      # a.py is the work, not the check
                        "change x to 2 in a.py")
    assert code == 0, out
    rec = ledger.load_run(p, out["run_id"])
    parent = ledger.load_run(p, rec["review_of"]) if rec.get("review_of") else rec
    last = "claude" if first == "codex" else "codex"
    assert [a["agent"] for a in parent["attempts"]] == [first, last]
    tree = Path(rec["cwd"])
    assert (tree / "part.py").exists() is wrote
    assert (tree / "a.py").read_text(encoding="utf-8") == "x = 2\n" and rec["check"]["passed"]
    preview = automerge.merge(p, rec["run_id"], L2)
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


@pytest.mark.parametrize("no_op", ["first", "last"])
def test_resume_trusts_only_the_verified_no_op(tmp_path, monkeypatch, no_op):
    # The first attempt can be cleared by matching the base. The last can leave a dirty tree unchanged.
    prev, _ = _run(tmp_path, monkeypatch, "codex", wrote=no_op != "first", last_wrote=no_op != "last")
    p = paths()
    snap = {**workspace.run_snapshot(p, prev), "chain_from": prev["run_id"]}
    skipped, writer = prev["attempts"] if no_op == "first" else reversed(prev["attempts"])
    assert skipped["started_at"] and skipped["contributed"] is False
    assert "contribution_check" not in writer
    rec = {}
    writers.inherit_writers(p, rec, prev, snap)
    assert rec["prior_writers"] == [writer["agent"]]
    assert not rec.get("writer_history_incomplete")

    # Losing just this attempt's evidence must not clear it, even with a complete snapshot.
    skipped.pop("contribution_check", None)
    legacy = {}
    writers.inherit_writers(p, legacy, prev, snap)
    assert set(legacy["prior_writers"]) == {"codex", "claude"}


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


@pytest.mark.parametrize("rounds, ok, counts", [(1, True, True), (0, True, False), (1, False, False), (None, True, False)])
def test_who_only_argued_in_a_fix_round_does_not_judge_that_answer(rounds, ok, counts):
    """codex wrote, a review found problems, codex was cut off fixing them and claude went on: it left the files alone."""
    rec = {"to": "claude", "review_round": rounds, "prior_writers": ["codex"], "attempts": [
        {"agent": "codex", "vendor": "openai", "ok": False, "kind": "quota", "started_at": 1},
        {"agent": "claude", "vendor": "anthropic", "ok": ok, "kind": "ok" if ok else "error", "started_at": 2,
         "contributed": False, "contribution_check": writers.HANDOFF_CONTENT_CHECK}]}
    who = writers.implementation_writers(None, rec, {})
    assert ({w.agent for w in who} == {"codex", "claude"}) is counts
    assert writers.writer_vendor("claude", who, {}) is counts                     # so it is no candidate ...
    said = {"by": "claude:haiku:low", "verdict": "pass"}
    review.mark_independence(said, who, {"ok": True, "agent": "claude", "attempts": [
        {"agent": "claude", "vendor": "anthropic", "ok": True, "kind": "ok"}]}, False)
    assert (said.get("independent") is False) is counts                           # ... and marked when it is the only one


def test_an_argument_that_did_not_stand_makes_no_writer():
    same = {"contributed": False, "contribution_check": writers.HANDOFF_CONTENT_CHECK}
    rec = {"to": "antigravity", "review_round": 1, "prior_writers": ["codex"], "attempts": [
        {"agent": "claude", "vendor": "anthropic", "ok": True, "kind": "ok", "started_at": 1, **same},
        {"agent": "claude", "vendor": "anthropic", "ok": False, "kind": "quota", "started_at": 2, **same},
        {"agent": "antigravity", "vendor": "google", "ok": True, "kind": "ok", "started_at": 3}]}
    assert {w.agent for w in writers.implementation_writers(None, rec, {})} == {"codex", "antigravity"}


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


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    _local_agents(tmp_path, monkeypatch)
    return repo


def test_restoring_a_staged_only_file_keeps_its_author(checkout, tmp_path, monkeypatch):
    # Codex leaves an AD entry. The next writer recovers its contents without writing them.
    monkeypatch.setenv("FAKE_STATUS_CODEX", "quota_after_work")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "part.py=y = 1\n")
    monkeypatch.setenv("FAKE_STAGE", "part.py")
    monkeypatch.setenv("FAKE_DELETE", "part.py")
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    subprocess.run(['git', 'diff', '--quiet', 'HEAD'], check=True)\n"
        "    assert not Path('part.py').exists()\n"
        "    subprocess.run(['git', 'restore', '--', 'part.py'], check=True)\n"
        "    os.environ['FAKE_WRITE'] = 'a.py=x = 2\\n'\n"))
    rec = delegate.run(Request(to="codex", brief="change x and add y", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert (checkout / "part.py").read_text(encoding="utf-8") == "y = 1\n"
    assert "+x = 2" in git(checkout, "diff", "HEAD", "--", "a.py")
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert rec["attempts"][0].get("contributed") is not False


def test_resume_without_start_head_keeps_the_committer(checkout, tmp_path, monkeypatch):
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    provider = ('[providers.builder]\nagent = "codex"\nmodels = ["sample"]\nprices.sample = {{ input = 1, cached = 1, output = 1 }}\nvendor = "{}"\n'
                'args = ["-c", "model_provider=builder"]\n')
    p.user_tiers.write_text(provider.format("anthropic"), encoding="utf-8")
    base = git(checkout, "rev-parse", "HEAD")
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "import subprocess\n"
        "Path('a.py').write_text('x = 2\\n', encoding='utf-8')\n"
        "subprocess.run(['git', 'commit', '-qm', 'change x', '--', 'a.py'], check=True)\n"
        f"subprocess.run(['git', 'restore', '--source={base}', '--', 'a.py'], check=True)\n"))
    first = delegate.run(Request(to="builder", model="sample", brief="stage x", cwd=checkout, caller="user",
                                 escalate=False, review="off"), p)
    snap = delegate.run_snapshot(p, first)
    assert snap.pop("head") == snap["base"] == base and snap["untracked"] == []
    assert git(checkout, "show", ":a.py") == "x = 2" and not git(checkout, "diff", base)
    # A partial record still has a valid end state, so the resume inherits this base.
    (p.runs / first["run_id"] / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    strict = workspace.unchanged(snap, require_content=True)
    p.user_tiers.write_text(provider.format("openai"), encoding="utf-8")
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    subprocess.run(['git', 'restore', '--', 'a.py'], check=True)\n"))
    rec = delegate.run(Request(to="builder", resume_run=first["run_id"], brief="restore x", caller="user",
                               escalate=False, review="on"), p)
    assert delegate.run_snapshot(p, rec)["chain_from"] == first["run_id"]
    assert "+x = 2" in git(checkout, "diff", base)
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert strict is None and not rec.get("writer_base_reset")


def test_resume_restores_a_legacy_writers_commit_without_a_start_head(checkout, tmp_path, monkeypatch):
    p = paths()
    base = git(checkout, "rev-parse", "HEAD")
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    Path('a.py').write_text('x = 2\\n', encoding='utf-8')\n"
        "    subprocess.run(['git', 'commit', '-qm', 'change x', '--', 'a.py'], check=True)\n"
        f"    subprocess.run(['git', 'restore', '--source={base}', '--', 'a.py'], check=True)\n"
        "    os.environ['FAKE_STATUS_CODEX'] = 'quota'\n"))
    monkeypatch.setenv("FAKE_WRITE", "part.py=y = 1\n")
    first = delegate.run(Request(to="codex", brief="change x and add y", cwd=checkout, caller="user",
                                 escalate=False, review="off"), p)
    assert [a["agent"] for a in first["attempts"]] == ["codex", "claude"]
    assert git(checkout, "show", ":a.py") == "x = 2" and not git(checkout, "diff", base)
    # Recreate a pre-vendor handoff which discounted the first attempt on the files alone.
    run_dir = p.runs / first["run_id"]
    snap = delegate.run_snapshot(p, first)
    assert snap.pop("head") == base and snap["untracked"] == []
    (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    for attempt in first["attempts"]:
        attempt.pop("vendor")
    first["attempts"][0]["contributed"] = False
    ledger.write_record(run_dir, first)
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    subprocess.run(['git', 'restore', '--', 'a.py'], check=True)\n"))
    rec = delegate.run(Request(to="claude", resume_run=first["run_id"], brief="restore x", caller="user",
                               escalate=False, review="on"), p)
    assert delegate.run_snapshot(p, rec)["chain_from"] == first["run_id"]
    assert "+x = 2" in git(checkout, "diff", base)
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert set(rec["prior_writers"]) == {"codex", "claude"}


@pytest.mark.parametrize("commit", [False, True])
def test_last_writer_can_leave_content_only_in_the_index(checkout, tmp_path, monkeypatch, commit):
    base = git(checkout, "rev-parse", "HEAD")
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[providers.builder]\nagent = "codex"\nmodels = ["sample"]\nprices.sample = { input = 1, cached = 1, output = 1 }\nvendor = "openai"\n'
                            'args = ["-c", "model_provider=builder"]\n'
                            '[tiers.T2.builder]\nmodel = "sample"\neffort = "medium"\n',      # so how strong it is, is known
                            encoding="utf-8")
    monkeypatch.setenv("FAKE_STATUS_CODEX", "quota_after_work")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "part.py=y = 1\n")
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    Path('a.py').write_text('x = 2\\n', encoding='utf-8')\n"
        "    subprocess.run(['git', 'add', '--', 'a.py'], check=True)\n"
        f"    if {commit!r}: subprocess.run(['git', 'commit', '-qm', 'change x', '--', 'a.py'], check=True)\n"
        f"    subprocess.run(['git', 'restore', '--source={base}', '--', 'a.py'], check=True)\n"))
    rec = delegate.run(Request(to="builder", model="sample", tier="T2", brief="add y and stage x", cwd=checkout,
                               caller="user", escalate=False, review="off"), p)
    assert [a["agent"] for a in rec["attempts"]] == ["builder", "claude"]
    assert git(checkout, "show", ":a.py") == "x = 2" and not git(checkout, "diff", base)
    # On resume the original provider takes over and restores the other writer's version.
    monkeypatch.delenv("FAKE_STATUS_CODEX")
    monkeypatch.delenv("FAKE_WRITE_CODEX")
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    subprocess.run(['git', 'restore', '--', 'a.py'], check=True)\n"))
    restored = delegate.run(Request(to="builder", model="sample", resume_run=rec["run_id"], brief="restore x",
                                    caller="user", escalate=False, review="on"), p)
    assert delegate.run_snapshot(p, restored)["chain_from"] == rec["run_id"]
    assert restored["agent"] == "builder" and "+x = 2" in git(checkout, "diff", base)
    assert restored["review"]["verdict"] == "pass" and restored["review"].get("independent") is False
    assert rec["attempts"][1].get("contributed") is not False


@pytest.mark.parametrize("flag", ["assume-unchanged", "skip-worktree"])
def test_index_flag_hiding_the_first_writers_edit(checkout, tmp_path, monkeypatch, flag):
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        f"    subprocess.run(['git', 'update-index', '--{flag}', '--', 'a.py'], check=True)\n"
        "    Path('a.py').write_text('x = 2\\n', encoding='utf-8')\n"
        "    os.environ['FAKE_STATUS_CODEX'] = 'quota'\n"))
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        f"    subprocess.run(['git', 'update-index', '--no-{flag}', '--', 'a.py'], check=True)\n"
        "    os.environ['FAKE_WRITE'] = 'part.py=y = 1\\n'\n"))
    rec = delegate.run(Request(to="codex", brief="change x and add y", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert "+x = 2" in git(checkout, "diff", "HEAD", "--", "a.py")
    assert (checkout / "part.py").read_text(encoding="utf-8") == "y = 1\n"
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert rec["attempts"][0].get("contributed") is not False


def _prime_stat_cache(repo):
    git(repo, "config", "--local", "core.trustctime", "false")
    # Older than the index so Git's same-second protection does not force a content check.
    os.utime(repo / "a.py", (1000000000, 1000000000))
    git(repo, "update-index", "--refresh")


def test_resume_after_a_cached_legacy_reset_keeps_the_hidden_author(checkout, monkeypatch):
    _prime_stat_cache(checkout)
    p = paths()
    run_dir = p.runs / "legacy"
    run_dir.mkdir(parents=True)
    snap = workspace.undo_snapshot(checkout)
    assert snap["head"] == snap["base"] == git(checkout, "rev-parse", "HEAD") and snap["untracked"] == []
    (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")

    # Codex changes the bytes but restores the timestamp. The old handover saw a clean base.
    path = checkout / "a.py"
    path.write_bytes(path.read_bytes().replace(b"1", b"2"))
    os.utime(path, (1000000000, 1000000000))
    assert workspace.unchanged(snap) is True
    assert workspace.unchanged(snap, require_content=True) is not True
    # Claude refreshes the timestamp, leaving Codex's edit in the patch when the old run ends.
    os.utime(path, None)
    assert "+x = 2" in git(checkout, "diff", "HEAD")
    workspace.mark_run_end(run_dir, checkout)
    ledger.write_record(run_dir, {
        "run_id": "legacy", "to": "claude", "mode": "write", "cwd": str(checkout), "session_id": "legacy-session",
        "state": "finished", "writer_base_reset": True,
        "attempts": [{"agent": "codex", "vendor": "openai", "started_at": 1, "contributed": False},
                     {"agent": "claude", "vendor": "anthropic", "started_at": 2}]})
    monkeypatch.setenv("FAKE_WRITE", "part.py=y = 1\n")
    rec = delegate.run(Request(to="claude", resume_run="legacy", brief="add y", caller="user",
                               escalate=False, review="on"), p)
    assert workspace.run_snapshot(p, rec)["chain_from"] == "legacy"
    assert (checkout / "part.py").exists() and "+x = 2" in git(checkout, "diff", "HEAD")
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert set(rec["prior_writers"]) == {"codex", "claude"}


@pytest.mark.parametrize("writer", ["first", "last"])
def test_cached_stat_cannot_hide_a_writers_edit(checkout, tmp_path, monkeypatch, writer):
    _prime_stat_cache(checkout)
    hidden = (
        "    import subprocess\n"
        "    a = Path('a.py')\n"
        "    a.write_bytes(a.read_bytes().replace(b'1', b'2'))\n"
        "    os.utime(a, (1000000000, 1000000000))\n"
        "    subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--', 'a.py'], check=True)\n")
    visible = "    Path('part.py').write_bytes(b'y = 1\\n')\n"
    worker = "if prompt and '[ccx review' not in prompt:\n"
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex", worker + (hidden if writer == "first" else visible)
        + "    os.environ['FAKE_STATUS_CODEX'] = 'quota'\n"))
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude", worker + (visible + "    os.utime('a.py', None)\n" if writer == "first" else hidden)))
    rec = delegate.run(Request(to="codex", brief="change x and add y", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert (checkout / "part.py").read_bytes() == b"y = 1\n"
    os.utime(checkout / "a.py", None)
    assert "+x = 2" in git(checkout, "diff", "HEAD", "--", "a.py")
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert all(a.get("contributed") is not False for a in rec["attempts"])


def test_handoff_compares_file_contents_under_line_ending_warnings(checkout):
    git(checkout, "config", "--local", "core.autocrlf", "true")
    git(checkout, "config", "--local", "core.safecrlf", "warn")
    path = checkout / "handoff.txt"
    path.write_bytes(b"draft one\n")
    tree = workspace.full_tree(checkout)
    assert tree
    index = checkout / ".git" / "index"
    before = index.read_bytes()
    assert workspace.handoff_content_matches(checkout, tree, 10)
    path.write_bytes(b"draft two\n")
    assert not workspace.handoff_content_matches(checkout, tree, 10)
    assert index.read_bytes() == before
    assert git(checkout, "config", "--local", "core.safecrlf") == "warn"


def test_strict_comparison_reads_content_without_changing_the_index(checkout):
    _prime_stat_cache(checkout)
    snap = workspace.undo_snapshot(checkout)
    path = checkout / "a.py"
    index = checkout / ".git" / "index"
    before = index.read_bytes()
    assert workspace.unchanged(snap, timeout=10, require_content=True) is True
    path.write_bytes(path.read_bytes().replace(b"1", b"2"))
    os.utime(path, (1000000000, 1000000000))
    assert not git(checkout, "--no-optional-locks", "diff", "HEAD")
    assert workspace.unchanged(snap, timeout=10, require_content=True) is not True
    assert index.read_bytes() == before


@pytest.mark.parametrize("error", [OSError("cannot read"), subprocess.TimeoutExpired("git", 10)])
def test_unverified_handoff_content_cannot_clear_a_writer(checkout, monkeypatch, error):
    run = workspace.run_tree
    limits = []

    def unreadable(args, *, env, timeout, **kwargs):
        if env.get("GIT_INDEX_FILE"):
            limits.append(timeout)
            raise error
        return run(args, env=env, timeout=timeout, **kwargs)

    monkeypatch.setattr(workspace, "run_tree", unreadable)
    monkeypatch.setenv("FAKE_STATUS_CODEX", "quota")
    monkeypatch.setenv("FAKE_WRITE", "a.py=x = 2\n")
    rec = delegate.run(Request(to="codex", brief="change x", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert not rec.get("writer_base_reset") and rec["attempts"][0].get("contributed") is not False
    assert "writer_base_reset_check" not in rec and all("contribution_check" not in a for a in rec["attempts"])
    assert rec["review"].get("independent") is False
    # what is left of the time is a difference of two clock readings: 10.000000000000057 on Windows (#1864)
    assert limits and all(0 < t <= delegate.HANDOFF_TIMEOUT + 1e-6 for t in limits)


@pytest.mark.parametrize("also_writes", [False, True])
def test_staging_a_rewritten_untracked_file_does_not_erase_its_writer(checkout, tmp_path, monkeypatch, also_writes):
    part = checkout / "part.py"
    part.write_bytes(b"y = 0\n")
    os.utime(part, (1000000000, 1000000000))
    monkeypatch.setenv("CCX_CODEX_BIN", _wrap(
        tmp_path, "codex",
        "if prompt and '[ccx review' not in prompt:\n"
        "    Path('part.py').write_bytes(b'y = 1\\n')\n"
        "    os.utime('part.py', (1000000000, 1000000000))\n"
        "    os.environ['FAKE_STATUS_CODEX'] = 'quota'\n"))
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    subprocess.run(['git', 'add', '--', 'part.py'], check=True)\n"
        f"    if {also_writes!r}: os.environ['FAKE_WRITE'] = 'a.py=x = 2\\n'\n"))
    rec = delegate.run(Request(to="codex", brief="change x and y", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert git(checkout, "show", ":part.py") == "y = 1" and part.stat().st_mtime == 1000000000
    assert rec["review"]["verdict"] == "pass"
    assert rec["attempts"][0].get("contributed") is not False
    if also_writes:
        assert rec["attempts"][1].get("contributed") is not False and rec["review"].get("independent") is False
    else:  # the second vendor only staged the first one's content
        assert rec["review"]["by"].startswith("claude:") and "independent" not in rec["review"]
        # The full before/after comparison still holds when the original base lacked the untracked bytes.
        snap = {**workspace.run_snapshot(paths(), rec), "chain_from": rec["run_id"]}
        assert not workspace.has_content_baseline(snap)
        resumed = {}
        writers.inherit_writers(paths(), resumed, rec, snap)
        assert resumed["prior_writers"] == ["codex"]


@pytest.mark.parametrize("second_writes", [True, False])
def test_resumed_provider_keeps_the_vendor_at_each_attempt(checkout, monkeypatch, second_writes):
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    provider = ('[providers.builder]\nagent = "codex"\nmodels = ["sample"]\nprices.sample = {{ input = 1, cached = 1, output = 1 }}\nvendor = "{}"\n'
                'args = ["-c", "model_provider=builder"]\n')
    p.user_tiers.write_text(provider.format("anthropic"), encoding="utf-8")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "part.py=y = 1\n")
    first = delegate.run(Request(to="builder", model="sample", brief="add y", cwd=checkout, caller="user",
                                 escalate=False, review="off"), p)
    assert (checkout / "part.py").is_file()
    p.user_tiers.write_text(provider.format("openai"), encoding="utf-8")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "a.py=x = 2\n" if second_writes else "")
    rec = delegate.run(Request(to="builder", resume_run=first["run_id"], brief="check x", caller="user",
                               escalate=False, review="on"), p)
    assert delegate.run_snapshot(p, rec)["chain_from"] == first["run_id"]
    assert rec["review"]["verdict"] == "pass"
    if second_writes:
        assert rec["review"].get("independent") is False and rec["review"]["same_vendor"]
    else:
        assert rec["review"]["by"].startswith("codex:") and "independent" not in rec["review"]
    assert ledger.load_run(p, first["run_id"])["attempts"][0]["vendor"] == "anthropic"
    assert rec["attempts"][0]["vendor"] == "openai"


@pytest.mark.parametrize("mode", ["read", "confirm", "tests", "legacy", "redirected", "unknown_reviewer",
                                  "legacy_writer_named_codex", "legacy_reviewer_named_gemini"])
def test_historical_provider_is_excluded_even_after_reconfiguration(tmp_path, monkeypatch, mode):
    p = paths()
    prev = {"run_id": "first", "attempts": [{"agent": "builder", "vendor": "anthropic"}]}
    if mode == "legacy":
        prev["attempts"][0].pop("vendor")
    elif mode == "legacy_writer_named_codex":
        # A configured provider can share a name with a built-in adapter.
        prev.update(provider="codex", attempts=[{"agent": "codex"}])
    rec = {"run_id": "next", "attempts": [{"agent": "codex"}], "check": {"cmd": "python a.py", "passed": True}}
    writers.inherit_writers(p, rec, prev, {"chain_from": "first"})
    rc = {"by": {"codex": "gemini:other:low" if mode == "confirm" else "claude:haiku:low"},
          "also": ["claude:sonnet:medium", "gemini:other:low"], "must_needs_repro": "confirm",
          "mode": "tests" if mode in ("tests", "redirected") else "read",
          "tests_model": "gemini:other:low" if mode == "redirected" else "claude:haiku:low"}
    cfg = {"review": rc, "providers": {"builder": {"vendor": "openai"}}}
    asked = []

    def answer(req, p):
        asked.append(req.to)
        issues = mode == "confirm" and len(asked) == 1
        result = {"summary": "REVIEW: issues" if issues else "REVIEW: pass",
                  "open_questions": ["[must] a.py:1 — wrong value"] if issues else []}
        actual = {"redirected": "claude", "unknown_reviewer": "retired_alias"}.get(mode, req.to)
        return {"run_id": "review", "ok": True, "agent": actual, "result": result,
                **({"provider": "gemini"} if mode == "legacy_reviewer_named_gemini" else {})}

    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("codex", "gemini", "claude"))
    monkeypatch.setattr(review, "changes", lambda *args: (["a.py"], "+x = 2"))
    req = Request(to="codex", brief="set x to 2", cwd=tmp_path, review="on")
    review.review_run(req, p, cfg, rec, tmp_path, tmp_path, run_agent=answer)
    rv = rec["review"]
    if mode == "tests":
        assert asked == [] and rv["independent"] is False and rv["verdict"] == "unknown"
    elif mode == "redirected":
        assert asked == ["gemini"] and rv["independent"] is False and rv["verdict"] == "unknown"
        assert rv["by"] == "claude:unknown:unknown" and rv["requested_by"] == "gemini:other:low"
    elif mode in ("unknown_reviewer", "legacy_reviewer_named_gemini"):
        assert asked == ["gemini"] and rv["verdict"] == "pass" and rv.get("independent") is False
    elif mode in ("legacy", "legacy_writer_named_codex"):
        assert rv["verdict"] == "pass" and rv.get("independent") is False
        assert rec.get("writer_history_incomplete") is True
    else:
        assert asked == ["gemini"] and "independent" not in rv
        if mode == "confirm":
            assert rv["repro"]["mode"] == "confirm" and "confirm_by" not in rv["repro"]


def _write_passing_test(tree):
    (tree / "checks/test_value.py").write_text(
        "import unittest\nclass Test(unittest.TestCase):\n    def test_ok(self): self.assertEqual(1, 1)\n",
        encoding="utf-8", newline="")
    (tree / "manifest.json").write_text(
        '{"cases":[{"file":"test_value.py","task_quote":"set x to 2"}]}', encoding="utf-8")


@pytest.mark.parametrize("mode", ["read", "confirm", "tests", "test_confirm"])
def test_redirected_review_identifies_the_returning_reviewer(tmp_path, monkeypatch, mode):
    rec = {"run_id": "change", "to": "claude", "tier": "T2", "ok": True, "cwd": str(tmp_path),
           "attempts": [{"agent": "codex"}, {"agent": "claude"}],
           "check": {"cmd": "python a.py", "passed": True, "exit": 0}}
    test_mode = mode in ("tests", "test_confirm")
    requested = "gemini:other:low"
    cfg = {"review": {"mode": "tests" if test_mode else "read", "must_needs_repro": "confirm",
                      "by": {"claude": "gemini:small:low" if mode == "confirm" else requested},
                      "also": [requested]}}

    def answer(req, p):
        assert req.to == "gemini"
        if req.model == "small":
            return {"run_id": "first", "ok": True, "agent": "gemini", "result": {
                "summary": "REVIEW: issues", "open_questions": ["[must] a.py:1 — wrong value"]}}
        if mode == "test_confirm" and req.mode == "write":
            return {"run_id": "tests", "ok": True, "agent": "gemini", "result": {"status": "done"}}
        return {"run_id": "returned", "ok": True, "agent": "claude",
                "attempts": [{"agent": "claude", "vendor": "anthropic", "model": "sonnet", "effort": "high"}],
                "result": {"status": "done", "summary": "REVIEW: pass"}}

    monkeypatch.setattr(agents, "find_bin", lambda a: a == "gemini")
    monkeypatch.setattr(review, "changes", lambda *args: (["a.py"], "+x = 2"))
    if mode == "test_confirm":
        monkeypatch.setattr(review_tests, "execute", lambda *a: {"tests_failed": 1, "evidence": []})
    req = Request(to="claude", brief="set x to 2", cwd=tmp_path, review="on")
    review.review_run(req, paths(), cfg, rec, tmp_path, tmp_path, run_agent=answer)
    rv = rec["review"]
    assert rv["run_id"] == "returned" and rv["independent"] is False
    assert rv["verdict"] == ("unknown" if test_mode else "pass")
    for receipt in (rv, delegate.compact(rec, cfg)["review"]):
        assert receipt["by"] == "claude:sonnet:high" and receipt["requested_by"] == requested
    if mode == "confirm":
        assert rv["first_by"] == "gemini:small:low" and rv["repro"]["confirm_by"] == rv["by"]
        assert rv["repro"]["confirm_requested_by"] == requested
    if test_mode:
        assert rv["reviewer_calls"][-1]["by"] == rv["by"]
        assert rv["reviewer_calls"][-1]["model"] == "sonnet"
        assert rv["reviewer_calls"][-1]["effort"] == "high"
        assert rv["reviewer_calls"][-1]["requested_by"] == requested
        if mode == "test_confirm":
            assert rv["reviewer_calls"][0]["by"] == requested


@pytest.mark.parametrize("mode", ["read", "confirm", "tests"])
@pytest.mark.parametrize("receipt", ["anonymous", "conflict", "missing_last"])
def test_success_without_reviewer_identity_is_not_independent(tmp_path, monkeypatch, mode, receipt):
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "check": {"cmd": "python a.py", "passed": True}}
    cfg = {"review": {"mode": "tests" if mode == "tests" else "read", "must_needs_repro": "confirm",
                      "by": {"codex": "claude:haiku:low"}, "also": ["gemini:other:low"]}}
    asked = []

    def answer(req, p):
        asked.append(req.to)
        if mode == "confirm" and len(asked) == 1:
            return {"run_id": "first", "ok": True, "agent": "claude", "result": {
                "summary": "REVIEW: issues", "open_questions": ["[must] a.py:1 — wrong value"]}}
        if mode == "tests":
            _write_passing_test(req.cwd)
        identity = {}
        if receipt == "conflict":
            identity = {"agent": req.to, "attempts": [{"agent": req.to, "vendor": "anthropic"}],
                        "current": {"n": 0, "agent": req.to, "vendor": "openai"}}
        elif receipt == "missing_last":
            identity = {"agent": req.to, "attempts": [{"agent": req.to}, None]}
        return {"run_id": receipt, "ok": True, "result": {"status": "done", "summary": "REVIEW: pass"}, **identity}

    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "gemini"))
    monkeypatch.setattr(review, "changes", lambda *args: (["a.py"], "+x = 2"))
    req = Request(to="codex", brief="set x to 2", cwd=tmp_path, review="on")
    review.review_run(req, paths(), cfg, rec, tmp_path, tmp_path, run_agent=answer)
    rv = rec["review"]
    assert asked == (["claude", "gemini"] if mode == "confirm" else ["claude"])
    assert rv["run_id"] == receipt
    if receipt in ("anonymous", "missing_last"):
        assert rv["by"] == "unknown:unknown:unknown" and rv["requested_by"].startswith(asked[-1] + ":")
    if mode == "tests":
        assert rv["verdict"] == "unknown" and rv["tests_run"] == 0
        assert rv["unknown_reasons"] == [writers.UNKNOWN_WRITERS_NOTE]
    else:
        assert rv["verdict"] == "pass" and rv.get("note") == writers.UNKNOWN_WRITERS_NOTE
    assert rv["independent"] is False


def test_legacy_reviewer_name_is_not_reinterpreted_by_todays_provider():
    cfg = {"providers": {"claude": {"vendor": "openai"}}}
    wrote = (writers.Writer("builder", "anthropic"),)
    assert writers.writer_vendor("gemini", wrote, cfg, {"agent": "claude"}) is True


@pytest.mark.parametrize("trace", [
    {"usage": {"output_tokens": 17}}, {"kind": "quota", "usage": {"output_tokens": 1}},
    {"kind": "quota"}, {"session_id": "session"}, {"cost_usd": 0.01}, {"ae_usd": 0.01},
    {"startup_seconds": 0}, {"quota_units": 12}, {"usage_partial": True}, {"codex_total": {"input": 1}},
])
def test_execution_evidence_outweighs_a_missing_launch_time(trace):
    past = {"agent": "codex", "contributed": False, **trace}
    record = {"attempts": [past, {"agent": "gemini", "ok": True}]}
    wrote = writers.implementation_writers(Request(to="gemini", brief="test"), record, {})
    assert {w.agent for w in wrote} == {"codex", "gemini"}
    assert writers.writer_vendor("gemini", (writers.Writer("codex", "openai"),), {},
                                {**record, "ok": True, "agent": "gemini"}, wrote_tests=True) is True


@pytest.mark.parametrize("write", [True, False])
@pytest.mark.parametrize("last", [{"contributed": False}, {"ok": False, "kind": "error"}])
def test_conflicting_successful_reviewer_is_unknown(write, last):
    result = {"ok": True, "agent": "codex", "attempts": [{"agent": "gemini"}, {"agent": "codex", **last}]}
    assert writers.writer_vendor("gemini", (writers.Writer("claude", "anthropic"),), {},
                                result, wrote_tests=write) is None
    assert writers.reviewer_receipt("gemini:other:low", result) == {
        "by": "unknown:unknown:unknown", "requested_by": "gemini:other:low"}


@pytest.mark.parametrize("kind", ["quota", "auth", "timeout", "error", "cancelled", "unexpected"])
def test_a_failed_attempt_cannot_supply_a_successful_review(kind):
    result = {"agent": "gemini", "ok": True, "attempts": [{"agent": "gemini", "kind": kind}]}
    assert writers.writer_vendor("gemini", (writers.Writer("codex", "openai"),), {}, result) is None
    assert writers.reviewer_receipt("gemini:other:low", result)["by"] == "unknown:unknown:unknown"


@pytest.mark.parametrize("trace", [
    {"permission_denials": [{"tool_name": "Edit"}]}, {"check_seconds": 0.4}, {"check_started_at": "before"},
    {"timeout_context": {"stage": "worker"}}, {"startup_seconds": 0}, {"output": "work completed"},
])
def test_tool_or_checker_traces_keep_the_possible_writer(trace):
    a = {"agent": "codex", "kind": "error", "contributed": False, **trace}
    record = {"attempts": [a, {"agent": "gemini"}]}
    wrote = writers.implementation_writers(Request(to="gemini", brief="test"), record, {})
    assert {w.agent for w in wrote} == {"codex", "gemini"}


@pytest.mark.parametrize("trace", [
    {"error": "timed out", "timeout_context": {"stage": "work"}},
    {"error": "interrupted"}, {"timeout_context": {}}, {"auth_problem": True}, {"stalled": True},
    {"retry_after": "later"}, {"ok": True, "kind": "ok", "error": "incomplete"},
])
def test_failure_evidence_is_not_a_returned_answer(trace):
    response = {"ok": True, "agent": "gemini", "attempts": [{"agent": "gemini", **trace}]}
    assert writers.reviewer_receipt("gemini:other:low", response)["by"] == "unknown:unknown:unknown"
    for wrote in (True, False):
        assert writers.writer_vendor("gemini", (writers.Writer("codex", "openai"),), {},
                                    response, wrote_tests=wrote) is None


def test_empty_diagnostics_on_an_older_answer_do_not_disqualify_it():
    last = {"agent": "gemini", "auth_problem": False, "error": "", "retry_after": None}
    result = {"ok": True, "agent": "gemini", "attempts": [last]}
    assert writers.writer_vendor("gemini", (writers.Writer("codex", "openai"),), {}, result) is False


@pytest.mark.parametrize("field", ["check_seconds", "check_started_at"])
def test_zero_check_time_is_evidence_of_an_attempt(field):
    trace = {"agent": "codex", "kind": "error", "contributed": False, field: 0.0}
    result = {"attempts": [trace, {"agent": "gemini"}]}
    wrote = writers.implementation_writers(Request(to="gemini", brief="test"), result, {})
    assert {w.agent for w in wrote} == {"codex", "gemini"}


@pytest.mark.parametrize("last", [{"agent": "retired_alias"}, {"agent": "gemini", "error": "interrupted"}])
def test_known_test_writer_survives_an_unknown_returning_reviewer(tmp_path, last):
    def answer(req, p):
        _write_passing_test(req.cwd)
        return {"run_id": "tests", "agent": last["agent"], "ok": True, "result": {"status": "done"},
                "attempts": [{"agent": "codex"}, last]}

    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    review_tests.run_review(Request(to="codex", brief="set x to 2"), paths(), {}, rec, tmp_path, tmp_path,
                            [("gemini", "other", "low")], "asked", run_agent=answer)
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and not rv["independent"] and rv["tests_run"] == 0
    assert writers.UNKNOWN_WRITERS_NOTE in rv["unknown_reasons"]
    assert any("same vendor" in reason for reason in rv["unknown_reasons"])


def test_test_author_overlap_and_unknown_alias_are_both_reported(tmp_path):
    def answer(req, p):
        _write_passing_test(req.cwd)
        return {"run_id": "tests", "agent": "gemini", "ok": True, "result": {"status": "done"},
                "attempts": [{"agent": "codex"}, {"agent": "retired_alias"}, {"agent": "gemini"}]}

    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    review_tests.run_review(Request(to="codex", brief="set x to 2"), paths(), {}, rec, tmp_path, tmp_path,
                            [("gemini", "other", "low")], "asked", run_agent=answer)
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and not rv["independent"] and rv["tests_run"] == 0
    assert writers.UNKNOWN_WRITERS_NOTE in rv["unknown_reasons"]
    assert any("same vendor" in reason for reason in rv["unknown_reasons"])


def test_a_verified_nonwriter_still_counts_as_the_returning_test_reviewer():
    result = {"ok": True, "agent": "codex", "attempts": [{"agent": "gemini"}, {
        "agent": "codex", "ok": True, "contributed": False, "contribution_check": "handoff-content-v1"}]}
    assert writers.writer_vendor("gemini", (writers.Writer("codex", "openai"),), {},
                                result, wrote_tests=True) is True


@pytest.mark.parametrize("history, independent", [
    ({"attempts": [{"agent": "codex"}, {"agent": "gemini", "contributed": False}]}, False),
    ({"attempts": [{"agent": "tester", "vendor": "openai"}, {"agent": "tester", "vendor": "google"}]}, False),
    ({"attempts": [{"agent": "retired_alias"}, {"agent": "gemini"}]}, False),
    ({"attempts": [{"agent": "gemini"}], "writer_history_incomplete": True}, False),
    ({"attempts": [{"agent": "gemini"}], "prior_writer_vendors": {"tester": ["openai"]}}, False),
    ({"attempts": [{"agent": "gemini", "contributed": False}]}, False),  # nobody accounts for the test
    ({"attempts": [{"agent": "codex", "contributed": False}, {"agent": "gemini"}]}, True),
    ({"attempts": [{"agent": "gemini"}, {"agent": "codex", "contributed": False}]}, False),
    ({"attempts": [{"agent": "codex", "started_at": 1, "contributed": False}, {"agent": "gemini"}]}, False),
    ({"attempts": [{"agent": "gemini"}, {"agent": "codex", "started_at": 2, "contributed": False}]}, False),
    ({"attempts": [{"agent": "codex", "started_at": 1, "contributed": False, "contribution_check": "unknown"},
                   {"agent": "gemini"}]}, False),
])
def test_test_review_checks_every_test_author(tmp_path, history, independent):
    def answer(req, p):
        assert req.mode == "write" and not req.fallback and not req.escalate
        _write_passing_test(req.cwd)
        return {"run_id": "tests", "agent": history["attempts"][-1]["agent"], "ok": True,
                "result": {"status": "done"}, **history}

    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    cfg = {"providers": {"tester": {"vendor": "google"}}}
    review_tests.run_review(Request(to="codex", brief="set x to 2"), paths(), cfg, rec, tmp_path, tmp_path,
                            [("gemini", "other", "low")], "asked", run_agent=answer)
    rv = rec["review"]
    assert rv["independent"] is independent
    assert (rv["verdict"], rv["tests_run"]) == (("pass", 1) if independent else ("unknown", 0))


@pytest.mark.parametrize("saved", [
    {"prior_writers": ["builder"], "prior_writer_vendors": {"builder": ["anthropic"]}},
    {"prior_writer_vendors": {"builder": ["anthropic"]}},
    {"prior_writers": ["claude"]},
    {"current": {"n": 1, "vendor": "anthropic"}},
])
def test_broken_chain_still_excludes_saved_writers(tmp_path, monkeypatch, saved):
    prev = {"run_id": "second", "resumed_from": "gone", **saved,
            "attempts": [{"agent": "builder", "vendor": "openai"}]}
    rec = {"run_id": "third", "attempts": [{"agent": "codex"}]}
    cfg = {"providers": {"builder": {"vendor": "openai"}},
           "review": {"by": {"codex": "claude:haiku:low"}, "also": ["gemini:other:low"]}}
    asked = []

    def answer(req, p):
        asked.append(req.to)
        return {"run_id": "review", "ok": True, "agent": req.to, "result": {"summary": "REVIEW: pass"}}

    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "gemini"))
    monkeypatch.setattr(review, "changes", lambda *args: (["a.py"], "+x = 2"))
    req = Request(to="codex", brief="set x to 2", cwd=tmp_path, review="on")
    writers.inherit_writers(paths(), rec, prev, {"chain_from": "gone"})
    review.review_run(req, paths(), cfg, rec, tmp_path, tmp_path, run_agent=answer)
    assert rec["writer_history_incomplete"] is True and rec["review"]["independent"] is False
    assert asked == ["gemini"]
    assert {w.vendor for w in writers.implementation_writers(req, rec, cfg)} == {"openai", "anthropic"}


@pytest.mark.parametrize("reset", [False, True])
def test_ancestor_without_attempts_does_not_erase_a_saved_vendor(reset):
    p = paths()
    (p.runs / "old").mkdir(parents=True)
    ledger.write_record(p.runs / "old", {"run_id": "old", "attempts": [], "writer_base_reset": reset,
                                         "prior_writers": ["gemini"]})
    prev = {"run_id": "next", "resumed_from": "old", "attempts": [{"agent": "builder", "vendor": "openai"}],
            "prior_writers": ["builder"], "prior_writer_vendors": {"builder": ["anthropic"]}}
    rec = {}
    writers.inherit_writers(p, rec, prev, {"chain_from": "old"})
    assert rec["writer_history_incomplete"] is True
    assert rec["prior_writers"] == ["builder"]
    assert set(rec["prior_writer_vendors"]["builder"]) == {"anthropic", "openai"}


def test_partial_history_after_reset_cannot_override_a_newer_vendor_snapshot():
    p = paths()
    (p.runs / "old").mkdir(parents=True)
    ledger.write_record(p.runs / "old", {"run_id": "old", "writer_base_reset": True,
                                         "attempts": [{"agent": "gemini", "vendor": "google"}],
                                         "prior_writers": ["before_reset"]})
    prev = {"run_id": "next", "resumed_from": "old", "attempts": [{"agent": "builder", "vendor": "openai"}],
            "prior_writer_vendors": {"gemini": ["google"], "builder": ["anthropic"]}}
    rec = {}
    writers.inherit_writers(p, rec, prev, {"chain_from": "old"})
    assert set(rec["prior_writers"]) == {"builder", "gemini"}
    assert set(rec["prior_writer_vendors"]["builder"]) == {"anthropic", "openai"}
    assert rec["writer_history_incomplete"] is True


@pytest.mark.parametrize("damaged", [{"prior_writers": [None]},
                                     {"prior_writers": ["claude"], "prior_writer_vendors": {"claude": True}}])
def test_damaged_writer_summary_cannot_certify_a_test_review(tmp_path, damaged):
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], **damaged}
    review_tests.run_review(Request(to="codex", brief="set x to 2"), paths(), {}, rec, tmp_path, tmp_path,
                            [("gemini", "other", "low")], "asked",
                            run_agent=lambda *args: pytest.fail("unknown history"))
    assert rec["review"]["verdict"] == "unknown" and rec["review"]["independent"] is False
    assert not rec["review"]["reviewer_calls"]


@pytest.mark.parametrize("candidate", ["claude", "codex"])
def test_old_and_new_records_can_name_the_same_agent_with_two_vendors(tmp_path, candidate):
    p = paths()
    (p.runs / "old").mkdir(parents=True)
    ledger.write_record(p.runs / "old", {"run_id": "old", "attempts": [{"agent": "codex"}]})
    prev = {"run_id": "next", "resumed_from": "old", "attempts": [{"agent": "codex", "vendor": "anthropic"}]}
    rec = {"run_id": "fix", "attempts": [{"agent": "gemini"}]}
    writers.inherit_writers(p, rec, prev, {"chain_from": "old"})
    review_tests.run_review(Request(to="gemini", brief="check x"), p, {}, rec, tmp_path, tmp_path,
                            [(candidate, "sample", "low")], "asked", run_agent=lambda *args: pytest.fail("writer"))
    assert rec["review"]["independent"] is False and not rec["review"]["reviewer_calls"]


def test_inflight_attempt_does_not_hide_known_writers():
    prev = {"run_id": "first", "to": "claude", "attempts": [{"agent": "codex"}],
            "current": {"n": 1, "agent": "claude"}}
    rec = {}
    writers.inherit_writers(paths(), rec, prev, {"chain_from": "first"})
    assert rec["writer_history_incomplete"] is True
    assert set(rec["prior_writers"]) == {"claude", "codex"}


def test_interrupted_vendor_without_an_agent_survives_a_second_handoff(tmp_path):
    p = paths()
    run = p.runs / "first"
    run.mkdir(parents=True)
    ledger.write_record(run, {"run_id": "first", "to": "codex", "state": "running", "cwd": str(tmp_path),
                              "attempts": [{"agent": "codex", "vendor": "openai", "seconds": 1}],
                              "current": {"n": 0, "vendor": "anthropic"}})
    prev = recover.close_dead(p, "first", "killed", "interrupted", "stopped", "run")
    resumed = {"run_id": "second", "resumed_from": "first", "attempts": [{"agent": "codex"}]}
    writers.inherit_writers(p, resumed, prev, {"chain_from": "first"})
    # Only the summary survives in this later fix. Do not attach the vendor to a guessed alias.
    resumed["resumed_from"] = "gone"
    fix = {"run_id": "fix", "attempts": [{"agent": "codex"}]}
    writers.inherit_writers(p, fix, resumed, {"chain_from": "first"})
    wrote = writers.implementation_writers(Request(to="codex", brief="fix x"), fix, {})
    assert fix["writer_history_incomplete"] is True
    assert {w.vendor for w in wrote} == {"openai", "anthropic"}
    assert all(w.agent != "codex" for w in wrote if w.vendor == "anthropic")


@pytest.mark.parametrize("attempt", [{"vendor": "openai"}, {"vendor": "openai", "contributed": False}])
def test_interrupted_alias_with_conflicting_vendors_keeps_both(tmp_path, attempt):
    p = paths()
    run = p.runs / "first"
    run.mkdir(parents=True)
    ledger.write_record(run, {"run_id": "first", "to": "builder", "state": "running", "cwd": str(tmp_path),
                              "attempts": [{"agent": "builder", "seconds": 1, **attempt}],
                              "current": {"n": 0, "agent": "builder", "vendor": "anthropic"}})
    prev = recover.close_dead(p, "first", "killed", "interrupted", "stopped", "run")
    rec = {"run_id": "second", "attempts": [{"agent": "gemini"}]}
    writers.inherit_writers(p, rec, prev, {"chain_from": "first"})
    assert set(rec["prior_writer_vendors"]["builder"]) == {"anthropic", "openai"}
    assert rec["writer_history_incomplete"] is True


@pytest.mark.parametrize("baseline, keep", [
    ({"base": "a" * 40, "head": "a" * 40, "untracked": []}, False),
    ({"base": "a" * 40, "head": "a" * 40, "untracked": ["part.py"]}, True),
    ({"base": "a" * 40, "untracked": []}, True),
    ({"head": "a" * 40, "untracked": []}, True),
])
def test_checked_base_reset_needs_a_complete_baseline_but_a_failed_launch_does_not(baseline, keep):
    prev = {"run_id": "old", "writer_base_reset": True, "writer_base_reset_check": "base-content-v1",
            "attempts": [{"agent": "gemini", "kind": "error", "contributed": False},
                         {"agent": "codex", "started_at": 1, "contributed": False,
                          "contribution_check": "base-content-v1"},
                         {"agent": "claude", "started_at": 2}]}
    rec = {}
    writers.inherit_writers(paths(), rec, prev, {"chain_from": "old", **baseline})
    assert rec["prior_writers"] == (["claude", "codex"] if keep else ["claude"])
    assert not rec.get("writer_history_incomplete")


@pytest.mark.parametrize("head", [{}, {"head": "a" * 40}])
def test_legacy_reset_cannot_clear_earlier_runs_even_with_a_complete_snapshot(head):
    p = paths()
    (p.runs / "old").mkdir(parents=True)
    ledger.write_record(p.runs / "old", {"run_id": "old", "attempts": [{"agent": "gemini"}]})
    prev = {"run_id": "next", "resumed_from": "old", "writer_base_reset": True,
            "attempts": [{"agent": "codex", "vendor": "openai", "started_at": 1, "contributed": False},
                         {"agent": "claude", "vendor": "anthropic", "started_at": 2}]}
    rec = {}
    writers.inherit_writers(p, rec, prev, {"chain_from": "old", "base": "a" * 40, "untracked": [], **head})
    assert set(rec["prior_writers"]) == {"claude", "codex", "gemini"}


def test_pinned_test_writer_and_incomplete_history_are_both_reported(tmp_path):
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "writer_history_incomplete": True}
    cfg = {"review": {"tests_model": "codex:sample:low"}}
    review_tests.run_review(Request(to="codex", brief="change x"), paths(), cfg, rec, tmp_path, tmp_path,
                            [("claude", "haiku", "low")], "asked", run_agent=lambda *args: pytest.fail("writer"))
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and rv["independent"] is False and not rv["reviewer_calls"]
    assert any("same vendor" in reason for reason in rv["unknown_reasons"])
    assert writers.UNKNOWN_WRITERS_NOTE in rv["unknown_reasons"]


def test_recovery_keeps_the_vendor_of_the_interrupted_provider(tmp_path):
    p = paths()
    run = p.runs / "first"
    run.mkdir(parents=True)
    ledger.write_record(run, {"run_id": "first", "to": "builder", "state": "running", "cwd": str(tmp_path),
                              "attempts": [], "current": {"n": 0, "agent": "builder", "cli": "codex",
                                                           "vendor": "anthropic", "model": "sample"}})
    prev = recover.close_dead(p, "first", "killed", "interrupted", "stopped", "run")
    assert prev["attempts"][0]["recovered"] and prev["attempts"][0]["vendor"] == "anthropic"
    rec = {"run_id": "second", "attempts": [{"agent": "codex"}]}
    writers.inherit_writers(p, rec, prev, {"chain_from": "first"})
    assert not rec.get("writer_history_incomplete")
    review_tests.run_review(Request(to="codex", brief="check x"), p, {}, rec, tmp_path, tmp_path,
                            [("claude", "haiku", "low")], "asked", run_agent=lambda *args: pytest.fail("same vendor"))
    assert rec["review"]["independent"] is False and not rec["review"]["reviewer_calls"]


def test_fix_round_does_not_revive_writers_cleared_at_the_base(checkout, monkeypatch):
    p = paths()
    monkeypatch.setenv("FAKE_STATUS_CODEX", "quota_after_work")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "a.py=x = 2\n")
    monkeypatch.setenv("FAKE_WRITE", "a.py=x = 1\n")
    root = delegate.run(Request(to="codex", brief="try a change", cwd=checkout, caller="user",
                                escalate=False, review="off"), p)
    assert [a["agent"] for a in root["attempts"]] == ["codex", "claude"]
    assert not git(checkout, "status", "--porcelain")
    monkeypatch.delenv("FAKE_STATUS_CODEX")
    monkeypatch.setenv("FAKE_WRITE", "a.py=x = 3\n")
    monkeypatch.setenv("FAKE_REVIEW", "issues,pass")
    fix = delegate.run(Request(to="claude", resume_run=root["run_id"], brief="set x to 3", caller="user",
                               escalate=False, review="on"), p)
    assert fix["review_of"] == fix["resumed_from"] and fix["first_review"]["by"].startswith("codex:")
    assert delegate.run_snapshot(p, fix)["chain_from"] == root["run_id"]
    assert fix["review"]["verdict"] == "pass" and "independent" not in fix["review"]
    assert fix["review"]["by"].startswith("codex:") and fix["prior_writers"] == ["claude"]
    reset = ledger.load_run(p, fix["resumed_from"])
    assert reset["writer_base_reset"] is True
    reset.pop("writer_base_reset_check", None)
    legacy = {}
    writers.inherit_writers(p, legacy, reset, delegate.run_snapshot(p, fix))
    assert set(legacy["prior_writers"]) == {"codex", "claude"}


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
    if history in ("missing", "missing_tests", "cycle"):
        # An incomplete chain alone cannot authorize a resume. Establish the job
        # settings separately, leaving the broken writer history in place.
        before = Path("a.py").read_bytes()
        code, out = run_ccx(run_env(tmp_path), "resume", "--review", "on", fix["run_id"], "set x to 3")
        assert code == 3 and "job limits" in out["error"], out
        assert Path("a.py").read_bytes() == before
        ledger.write_record(p.runs / fix["run_id"], {**fix, "job_limits": {}})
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
        assert rec["review"]["verdict"] == "pass" and writers.UNKNOWN_WRITERS_NOTE in rec["review"]["note"]
        assert out["review"]["independent"] is False and out["review"]["note"] == rec["review"]["note"]
        assert rec["review"]["same_vendor"] and review.SAME_VENDOR_NOTE in rec["review"]["note"]
    preview = automerge.merge(p, rec["run_id"], L2)
    assert not preview["can_merge"]
    if history in ("missing", "cycle"):
        assert any("same vendor" in why for why in preview["why_not"])
        assert any(writers.UNKNOWN_WRITERS_NOTE in why for why in preview["why_not"])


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


@pytest.mark.parametrize("stopped", ["during the attempt", "after the attempt", "attempt not recorded"])
def test_resume_after_an_interruption(tmp_path, monkeypatch, stopped):
    """One vendor, ccx interrupted: `current` stays in the record. The other vendor's review still counts."""
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    env = run_env(tmp_path)
    env.update(PATH=_path_with_only_python_and_git(), FAKE_WRITE="a.py=x = 2\n", FAKE_REVIEW_BY="claude")
    code, out = run_ccx(env, "run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write",
                        "--no-escalate", "--review", "off", "change x to 2 in a.py")
    assert code == 0, out
    p = paths()
    rec = ledger.load_run(p, out["run_id"])
    rec.update(state="interrupted", ok=False, current={"n": 0, "agent": "codex"})
    if stopped == "during the attempt":
        rec["attempts"][-1]["recovered"] = True
    elif stopped == "attempt not recorded":
        rec["current"]["n"] = len(rec["attempts"])
    ledger.write_record(p.runs / rec["run_id"], rec)
    code, out = run_ccx({**env, "FAKE_WRITE": "a.py=x = 3\n"}, "resume", "--review", "on", rec["run_id"], "set x to 3")
    assert code == 0, out
    rec = ledger.load_run(p, out["run_id"])
    assert delegate.run_snapshot(p, rec)["chain_from"] == rec["resumed_from"]
    assert rec["review"]["verdict"] == "pass" and rec["review"]["by"].startswith("claude")
    assert rec["review"].get("independent") is (False if stopped == "attempt not recorded" else None)
    if stopped == "attempt not recorded":
        assert writers.UNKNOWN_WRITERS_NOTE in str(automerge.merge(p, rec["run_id"], L2))


def test_vendor_about_to_start_when_interrupted_counts(tmp_path):
    prev = {"run_id": "first", "to": "claude", "attempts": [{"agent": "codex"}], "current": {"n": 0, "agent": "codex"}}
    rec = {}
    writers.inherit_writers(paths(), rec, prev, {"chain_from": "first"})
    assert rec == {"prior_writers": ["claude", "codex"]}


def test_taking_over_vendor_is_on_record_before_it_starts(tmp_path, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    _local_agents(tmp_path, monkeypatch, FAKE_STATUS_CODEX="quota_after_work", FAKE_WRITE_CODEX="part.py=y = 1\n")
    real, seen = delegate.execute, []

    def execute(cli, *args, **kwargs):
        seen.append((cli, [ledger.load_run(paths(), d.name)["to"] for d in paths().runs.iterdir() if d.is_dir()]))
        return real(cli, *args, **kwargs)

    monkeypatch.setattr(delegate, "execute", execute)
    delegate.run(Request(to="codex", brief="add part.py", cwd=repo, caller="user", escalate=False, review="off"),
                 paths())
    assert seen[1] == ("claude", ["claude"])


def test_run_closed_during_the_handoff_starts_no_other_vendor(tmp_path, monkeypatch):
    """`ccx stop --abandon` while ccx prepares the next vendor."""
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    monkeypatch.chdir(repo)
    _local_agents(tmp_path, monkeypatch, FAKE_STATUS_CODEX="quota_after_work", FAKE_WRITE_CODEX="part.py=y = 1\n")
    real, seen = delegate.execute, []

    def execute(cli, *args, **kwargs):
        seen.append(cli)
        return real(cli, *args, **kwargs)

    def closes(cwd, timeout):
        run_dir, = [d for d in paths().runs.iterdir() if d.is_dir()]
        assert ledger.claim_final(run_dir, "stop")
        rec = ledger.load_run(paths(), run_dir.name)
        ledger.write_record(run_dir, {**rec, "state": "interrupted", "kind": "abandoned", "ok": False})
        return False

    monkeypatch.setattr(delegate, "execute", execute)
    monkeypatch.setattr(delegate, "handoff_visible", closes)
    delegate.run(Request(to="codex", brief="add part.py", cwd=repo, caller="user", escalate=False, review="off"),
                 paths())
    assert seen == ["codex"]
    run_dir, = [d for d in paths().runs.iterdir() if d.is_dir()]
    rec = ledger.load_run(paths(), run_dir.name)
    assert rec["state"] == "interrupted" and [a["agent"] for a in rec["attempts"]] == ["codex"]


@pytest.mark.parametrize("resumed_from", [None, 5, "gone"])
def test_a_continued_run_without_its_own_snapshot(tmp_path, resumed_from):
    """Nothing to review from: nothing is said about the writers. A damaged link never raises."""
    p = paths()
    prev = {"run_id": "first", "to": "codex", "attempts": [{"agent": "codex"}], "resumed_from": resumed_from}
    (p.runs / "first").mkdir(parents=True)
    ledger.write_record(p.runs / "first", prev)
    rec = {"run_id": "second", "resumed_from": "first"}
    writers.inherit_writers(p, rec, prev, None)
    assert rec == {"run_id": "second", "resumed_from": "first"}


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


@pytest.mark.parametrize("state", ["modified", "staged", "committed", "cached"])
def test_dirty_submodule_keeps_the_writer(tmp_path, monkeypatch, state):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    nested = work_repo(repo)
    git(repo, "add", "proj")
    git(repo, "commit", "-qm", "track nested project")
    if state == "cached":
        _prime_stat_cache(nested)
    assert workspace.handoff_visible(repo, 10)
    (nested / "a.py").write_text("x = 3\n", encoding="utf-8")
    if state == "cached":
        os.utime(nested / "a.py", (1000000000, 1000000000))
        assert not git(nested, "status", "--porcelain")
    elif state != "modified":
        git(nested, "add", "a.py")
    if state == "committed":
        git(nested, "commit", "-qm", "change x")
    assert not workspace.handoff_visible(repo, 10)


@pytest.mark.parametrize("file", ["a.py", "ignored.py"])
def test_redirected_submodule_cannot_hide_the_original_worktree(checkout, file):
    sub = work_repo(checkout)
    (sub / ".git" / "info" / "exclude").write_bytes(b"ignored.py\n")
    git(checkout, "add", "proj")
    git(checkout, "commit", "-qm", "track nested project")
    # A second, clean copy inside the disposable repository. Only the real submodule path was edited.
    other = checkout / ".git" / "elsewhere"
    other.mkdir()
    (other / "a.py").write_bytes((sub / "a.py").read_bytes())
    git(sub, "config", "core.worktree", other.as_posix())
    (sub / file).write_bytes(b"x = 3\n")
    assert not workspace.handoff_visible(checkout, 10)


def test_ignored_submodule_file_can_become_part_of_the_patch(checkout, tmp_path, monkeypatch):
    nested = work_repo(checkout)
    (nested / ".git" / "info" / "exclude").write_text("part.py\n", encoding="utf-8")
    git(checkout, "add", "proj")
    git(checkout, "commit", "-qm", "track nested project")
    monkeypatch.setenv("FAKE_STATUS_CODEX", "quota_after_work")
    monkeypatch.setenv("FAKE_WRITE_CODEX", "proj/part.py=y = 1\n")
    monkeypatch.setenv("CCX_CLAUDE_BIN", _wrap(
        tmp_path, "claude",
        "if prompt and '[ccx review' not in prompt:\n"
        "    import subprocess\n"
        "    assert not subprocess.check_output(['git', 'status', '--porcelain', '--ignore-submodules=none'])\n"
        "    Path('proj/part.py').rename('part.py')\n"
        "    os.environ['FAKE_WRITE'] = 'a.py=x = 2\\n'\n"))
    rec = delegate.run(Request(to="codex", brief="change x and add y", cwd=checkout, caller="user",
                               escalate=False, review="on"), paths())
    assert [a["agent"] for a in rec["attempts"]] == ["codex", "claude"]
    assert (checkout / "part.py").read_text(encoding="utf-8") == "y = 1\n"
    assert "+x = 2" in git(checkout, "diff", "HEAD", "--", "a.py")
    assert rec["review"]["verdict"] == "pass" and rec["review"].get("independent") is False
    assert rec["attempts"][0].get("contributed") is not False


@pytest.mark.parametrize("hidden", ["ignored", "skip-worktree", "nested"])
def test_submodule_with_local_gitfile_needs_a_visible_tree(checkout, hidden, monkeypatch):
    sub = work_repo(checkout)
    if hidden == "nested":
        inner = work_repo(sub)
        git(sub, "config", "-f", ".gitmodules", "submodule.proj.path", "proj")
        git(sub, "add", ".gitmodules", "proj")
        git(sub, "commit", "-qm", "track inner")
    git(checkout, "config", "-f", ".gitmodules", "submodule.proj.path", "proj")
    git(checkout, "add", ".gitmodules", "proj")
    git(checkout, "commit", "-qm", "track submodule")
    # Homebrew Git's submodule script needs system utilities such as basename and sed (#1496).
    # Restore the fixture's restricted PATH before checking the tree.
    with monkeypatch.context() as setup:
        if os.name == "posix":
            setup.setenv("PATH", os.environ["PATH"] + os.pathsep + os.defpath)
        git(checkout, "submodule", "absorbgitdirs", "--", "proj")
    here = checkout / "src"
    here.mkdir()
    if hidden != "nested":
        assert workspace.handoff_visible(here, 10)
    if hidden == "skip-worktree":
        git(sub, "update-index", "--skip-worktree", "a.py")
        (sub / "a.py").write_bytes(b"x = 2\n")
    else:
        target = inner if hidden == "nested" else sub
        git(target, "config", "core.excludesFile", str(checkout / ".git" / "hidden"))
        (checkout / ".git" / "hidden").write_bytes(b"part.py\n")
        (target / "part.py").write_bytes(b"y = 1\n")
    assert not git(checkout, "status", "--porcelain", "--ignore-submodules=none")
    assert not workspace.handoff_visible(here, 10)


@pytest.mark.parametrize("layout", ["uninitialized", "link", "external gitfile"])
def test_unverifiable_submodule_does_not_start_git_through_a_link(checkout, tmp_path, monkeypatch, layout):
    other = tmp_path / "other"
    other.mkdir()
    outside = work_repo(other)
    git(checkout, "update-index", "--add", "--cacheinfo", f"160000,{git(outside, 'rev-parse', 'HEAD')},sub")
    git(checkout, "commit", "-qm", "track submodule")
    sub = checkout / "sub"
    if layout == "link":
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(sub))
        else:
            sub.symlink_to(outside, target_is_directory=True)
    else:
        sub.mkdir()
        if layout == "external gitfile":
            (sub / ".git").write_text(f"gitdir: {(outside / '.git').as_posix()}\n", encoding="utf-8")
    run = workspace.run_tree

    def parent_only(args, *, cwd, **kwargs):
        assert cwd == checkout
        assert "status" not in args or "--ignore-submodules=all" in args
        return run(args, cwd=cwd, **kwargs)

    monkeypatch.setattr(workspace, "run_tree", parent_only)
    assert not workspace.handoff_visible(checkout, 10)


@pytest.mark.parametrize("what", ["nested repository", "untracked .ccx", "tracked .ccx"])
def test_places_the_trees_leave_out_keep_the_writer(tmp_path, monkeypatch, what):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    repo = work_repo(tmp_path)
    (repo / ".ccx").mkdir(exist_ok=True)
    (repo / ".ccx" / "note.md").write_text("x", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "b.py").write_text("y = 1\n", encoding="utf-8")
    assert workspace.handoff_visible(repo, 10) and workspace.handoff_visible(repo / "sub", 10)
    if what == "nested repository":
        work_repo(repo)
    else:
        (repo / "sub" / ".ccx").mkdir()
        (repo / "sub" / ".ccx" / "c.py").write_text("z = 1\n", encoding="utf-8")
        if what == "tracked .ccx":
            git(repo, "add", "-f", "sub")
            git(repo, "commit", "-qm", "track it")
    assert not workspace.handoff_visible(repo, 10)


def test_inherited_base_includes_a_link_without_its_own_snapshot(tmp_path):
    p = paths()
    root = p.runs / "first"
    root.mkdir(parents=True)
    (root / "undo.json").write_text('{"base":"head"}', encoding="utf-8")
    ledger.write_record(root, {"run_id": "first", "attempts": [{"agent": "codex"}]})
    prev = {"run_id": "fix", "resumed_from": "first", "attempts": [{"agent": "claude"}]}
    rec = {}
    writers.inherit_writers(p, rec, prev, {"chain_from": "fix"})
    assert set(rec["prior_writers"]) == {"claude", "codex"}


def test_very_long_history_stops_without_independent_evidence(monkeypatch):
    def link(i):
        return {"run_id": str(i), "resumed_from": str(i + 1), "attempts": [{"agent": "codex"}]}

    monkeypatch.setattr(ledger, "load_run", lambda p, rid: link(int(rid)))
    rec = {}
    writers.inherit_writers(paths(), rec, link(0), {"chain_from": "10000"})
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


@pytest.mark.parametrize("kind", ["env", "user_stopped"])
def test_real_failed_launch_kinds_exempt_unstarted_attempt_but_started_ones_stay(kind):
    unstarted = {"agent": "claude", "kind": kind, "contributed": False, "error": "ccx launch failed"}
    assert writers._failed_launch(unstarted) is True
    started = {**unstarted, "started_at": "2026-12-20T00:00:00Z"}
    assert writers._failed_launch(started) is False


def test_review_run_preserves_same_vendor_note_when_review_evidence_is_also_incomplete(tmp_path, monkeypatch):
    from ccx.config import load_config
    cfg = load_config()
    p = paths()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    rec = {"run_id": "work1", "to": "codex", "attempts": [{"agent": "codex", "ok": True}]}
    req = Request(to="codex", brief="change x", cwd=tmp_path, caller="user", review="on")
    fake_review = {
        "run_id": "rev1",
        "ok": True,
        "agent": "codex",
        "model": "gpt-6-luna",
        "effort": "low",
        "result": {"status": "done", "summary": "PASS: looks good"},
        "attempts": [{"agent": "codex", "model": "gpt-6-luna", "effort": "low", "ok": True}],
        "current": {"agent": "claude", "n": 1},
    }
    monkeypatch.setattr(review, "changes", lambda *a, **k: (["a.py"], "diff --git a/a.py b/a.py\n+x = 2\n"))
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [])
    monkeypatch.setattr(review, "same_vendor_reviewers", lambda *a, **k: [("codex", "gpt-6-luna", "low")])
    review.review_run(req, p, cfg, rec, tmp_path, run_dir, run_agent=lambda *a: fake_review)
    rv = rec["review"]
    assert rv["independent"] is False
    assert rv.get("same_vendor") is True
    assert review.SAME_VENDOR_NOTE in rv["note"]
    assert writers.UNKNOWN_WRITERS_NOTE in rv["note"]
