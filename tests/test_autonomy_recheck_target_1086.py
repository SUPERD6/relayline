"""#1086: the L2 merge looks at the project (branch, its tip, uncommitted changes) once more right before `git merge`,
after the worktree commit. Git in temp folders; the commit step is stubbed to do what another process would."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, git, record_of, repo_with_run  # noqa: E402
from test_autonomy_commit_window_1077 import write_during  # noqa: E402

from ccx import autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402


def run_with(monkeypatch, tmp_path, action):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(repo, "branch", "other")
    (repo / "b.py").write_text("b = 1\n", encoding="utf-8")    # a tracked file the merge does not touch
    git(repo, "add", "b.py")
    git(repo, "commit", "-qm", "b")
    tips = {x: git(repo, "rev-parse", x) for x in ("work", "other")}
    done = write_during(monkeypatch, wt, ("commit",), lambda: action(repo))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert done, "the change was not injected"
    return repo, wt, tips, out


def test_a_branch_switch_after_the_last_look_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: git(r, "checkout", "-q", "other"))
    assert not out["merged"] and not out["can_merge"], out
    assert any("项目检出的分支变了" in x and "branch changed" in x and "other" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"] and git(repo, "rev-parse", "other") == tips["other"]
    assert git(wt, "rev-parse", "HEAD")[:12] in " ".join(out["why_not"])      # the commit stays, and it is named


def test_a_new_commit_on_the_target_branch_is_not_merged(monkeypatch, tmp_path):
    def commit(r):
        (r / "c.py").write_text("c = 1\n", encoding="utf-8")
        git(r, "add", "c.py")
        git(r, "commit", "-qm", "someone else's")
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, commit)
    assert not out["merged"] and not out["can_merge"], out
    assert any("moved while the merge was being prepared" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") != tips["work"] and git(repo, "log", "-1", "--format=%s") == "someone else's"
    assert git(repo, "rev-parse", "other") == tips["other"]


def test_an_uncommitted_change_that_shows_up_in_the_project_is_not_merged(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path,
                                   lambda r: (r / "b.py").write_text("b = 2\n", encoding="utf-8"))
    assert not out["merged"] and not out["can_merge"], out
    assert any("未提交的改动" in x and "uncommitted changes" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "work") == tips["work"]
    assert (repo / "b.py").read_text(encoding="utf-8") == "b = 2\n"           # the person's edit is left alone


def test_nothing_changing_merges_as_before(monkeypatch, tmp_path):
    repo, wt, tips, out = run_with(monkeypatch, tmp_path, lambda r: None)
    assert out["merged"] and "warning" not in out, out
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "work" and git(repo, "rev-parse", "HEAD^1") == tips["work"]


def test_a_switch_after_the_second_look_is_reported_and_not_undone(monkeypatch, tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    git(repo, "branch", "other")
    real = autonomy.merge_branch

    def switching(r, *a, **kw):         # the few milliseconds left between the second look and `git merge`
        git(r, "checkout", "-q", "other")
        return real(r, *a, **kw)

    monkeypatch.setattr(autonomy, "merge_branch", switching)
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "other" and "没有自动撤回" in out["warning"], out
    assert "work" in out["warning"]
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "other"           # not switched back, not reset
    assert git(repo, "rev-parse", "HEAD") == out["head"]
