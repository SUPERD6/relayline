"""#1096: `_numstat` builds a throwaway index with `read-tree` and `add -A` and then reads `diff --cached --numstat`.
When one of the first two steps fails the last one can still succeed with a number that is too small, so each step's
return code counts: a failed step is "cannot measure the change" (a refusal, nothing committed or merged), not a
smaller number. Git in temp folders; only the one git step is made to fail, every other call goes to the real `_git`."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401

from ccx import automerge, autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402


def fail_step(monkeypatch, step):
    """Make `git <step> ...` return non-zero when it runs against the throwaway index; everything else is real."""
    real, hit = autonomy._git, []

    def fake(cwd, *args, env=None):
        if args and args[0] == step and env and "GIT_INDEX_FILE" in env:
            hit.append(args)
            # a long run of warnings first, the real reason last (as git prints it)
            return 128, ("warning: LF will be replaced by CRLF in some/file.txt\n" * 12
                         + "fatal: unable to write new index file")
        return real(cwd, *args, env=env)

    monkeypatch.setattr(autonomy, "_git", fake)
    return hit


@pytest.mark.parametrize("step", ["read-tree", "add"])
@pytest.mark.parametrize("apply", [False, True])
def test_a_failed_index_step_is_a_change_that_cannot_be_measured(tmp_path, monkeypatch, step, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    hit = fail_step(monkeypatch, step)
    out = automerge.merge(paths(), run_id, L2, apply=apply)
    assert hit, "the failure was not injected"
    why = " ".join(out["why_not"])
    assert out["can_merge"] is False and out["merged"] is False, out
    assert "cannot measure the change" in why and "unable to write new index file" in why, out
    assert "nothing changed" not in why, out
    assert out["lines"] == 0 and out["files"] == [], out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip   # nothing committed
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8")


def test_the_numstat_of_a_good_worktree_is_unchanged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    base = git(repo, "merge-base", "HEAD", f"ccx/{run_id}")
    lines, files = autonomy._numstat(wt, base)
    assert lines > 0 and files, (lines, files)
    assert automerge.merge(paths(), run_id, L2)["can_merge"] is True
