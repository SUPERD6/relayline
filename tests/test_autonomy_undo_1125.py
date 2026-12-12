"""#1125: the `undo` an L2 merge prints names the branch and does not drop what came later. Real git in temp folders;
the text is followed the way a person would: its `git -C ...` lines, run in order, each block on its own."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, repo_with_run  # noqa: E402,F401

from ccx import autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402

PREFIX = 'git -C "'


def blocks(undo):
    """The runs of consecutive `git -C "<repo>" ...` lines in the text, each as a list of the args after the path."""
    out, cur = [], []
    for line in undo.splitlines():
        if line.startswith(PREFIX):
            cur.append(line.split('" ', 1)[1].split())
        elif cur:
            out.append(cur)
            cur = []
    return out + ([cur] if cur else [])


def follow(repo, undo, word):
    """Run the block of the text that has a `word` command (`revert` or `reset`), as written; fail when none has."""
    chosen = [b for b in blocks(undo) if any(c[0] == word for c in b)]
    assert chosen, f"no `{word}` block in: {undo}"
    for cmd in chosen[0]:
        git(repo, *cmd)


def merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    return repo, before, out


def test_undo_is_still_one_string_that_names_the_branch(tmp_path):
    repo, before, out = merged(tmp_path)
    undo = out["undo"]
    assert isinstance(undo, str) and "branch work" in undo and "switch work" in undo, undo
    assert f"revert -m 1 {out['head']}" in undo and undo.rstrip().endswith(f"reset --keep {before}"), undo
    assert "reset --hard" not in undo and out["head"][:12] in undo


def test_following_the_text_after_a_later_commit_keeps_that_commit(tmp_path):
    repo, before, out = merged(tmp_path)
    (repo / "later.py").write_text("n = 1\n", encoding="utf-8")
    git(repo, "add", "later.py")
    git(repo, "commit", "-qm", "someone else's, after the merge")
    later = git(repo, "rev-parse", "HEAD")
    follow(repo, out["undo"], "revert")
    assert (repo / "later.py").exists() and git(repo, "merge-base", "--is-ancestor", later, "HEAD") == ""
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8")        # what the merge brought is gone
    assert git(repo, "status", "--porcelain") == ""


def test_following_the_text_from_another_branch_leaves_that_branch_alone(tmp_path):
    repo, before, out = merged(tmp_path)
    git(repo, "checkout", "-qb", "side")                    # from the merge commit, with a commit of its own
    (repo / "side.txt").write_text("s\n", encoding="utf-8")
    git(repo, "add", "side.txt")
    git(repo, "commit", "-qm", "on side")
    side = git(repo, "rev-parse", "side")
    follow(repo, out["undo"], "reset")                      # the text says to switch to the branch first
    assert git(repo, "rev-parse", "side") == side and git(repo, "show", "side:side.txt") == "s"
    assert git(repo, "rev-parse", "work") == before          # the branch it names is where it was before the merge


def test_following_the_text_as_it_stands_goes_back_to_before_the_merge(tmp_path):
    repo, before, out = merged(tmp_path)
    (repo / "mine.txt").write_text("uncommitted\n", encoding="utf-8")      # a new, untracked file: stays
    follow(repo, out["undo"], "reset")
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "work"
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8") and (repo / "mine.txt").exists()


@pytest.mark.parametrize("name, word", [("work", "work"), ("a/b-1.x", "a/b-1.x"), ("x$y", '"x\\$y"'),
                                        ('q"r', '"q\\"r"'), ("-x", '"-x"'), ("a`b", '"a\\`b"')])
def test_a_branch_name_is_one_shell_word(name, word):
    assert autonomy._word(name) == word


def test_the_off_target_merge_still_gets_no_undo(tmp_path, monkeypatch):
    """#1108 stays: a merge that landed elsewhere than confirmed has a warning and no `undo` key."""
    from test_autonomy_recheck_target_1086 import around_merge, branch_with_own_commit
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and "undo" not in out and out["warning"], out
