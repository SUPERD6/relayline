"""#1125: the `undo` an L2 merge prints (and the `warning` of one that landed elsewhere) names the branch and does not
drop what came later. Real git in temp folders; the text is followed the way a person pastes it: each `git -C ...`
line is run whether or not the line before it worked, and the parts of a line joined by ` && ` stop at the first
one that fails."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, repo_with_run  # noqa: E402,F401
from test_autonomy_recheck_target_1086 import around_merge, branch_with_own_commit  # noqa: E402

from ccx import autonomy  # noqa: E402
from ccx.config import paths  # noqa: E402

PREFIX = 'git -C "'


def command_blocks(text):
    """The runs of consecutive `git -C "<repo>" ...` lines of the text; a block is a list of lines, a line a list of
    its parts (joined by ` && `), a part the args after the path."""
    out, cur = [], []
    for line in text.splitlines():
        if line.startswith(PREFIX):
            cur.append([seg.split('" ', 1)[1].split() for seg in line.split(" && ")])
        elif cur:
            out.append(cur)
            cur = []
    return out + ([cur] if cur else [])


def paste(repo, text, word):
    """Paste into a shell the block of the text that has a `word` command (`revert` or `reset`): its lines one after the
    other whether or not the line before worked, the parts of a line in order up to the first that fails; never
    raises. -> the returncodes of the parts that ran."""
    chosen = [b for b in command_blocks(text) if any(c[0] == word for line in b for c in line)]
    assert chosen, f"no `{word}` block in: {text}"
    codes = []
    for line in chosen[0]:
        for cmd in line:
            r = subprocess.run(["git", "-C", str(repo), *cmd], capture_output=True, text=True, encoding="utf-8")
            codes.append(r.returncode)
            if r.returncode:
                break
    return codes


def merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    return repo, before, out


def commit_on(repo, name):
    (repo / name).write_text("n\n", encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-qm", f"add {name}")
    return git(repo, "rev-parse", "HEAD")


def test_undo_is_still_one_string_that_names_the_branch(tmp_path):
    repo, before, out = merged(tmp_path)
    undo = out["undo"]
    assert isinstance(undo, str) and "branch work" in undo and "ONE of the two lines" in undo, undo
    assert f"switch --no-guess work && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in undo, undo
    assert undo.rstrip().endswith(f"git -C \"{repo}\" reset --keep {before}"), undo
    assert f"switch --no-guess work && git -C \"{repo}\" merge-base --is-ancestor HEAD {out['head']} && " in undo
    assert "<branch>" not in undo
    assert "reset --hard" not in undo and out["head"][:12] in undo
    assert "PowerShell 5.1" in undo and "this revert is reverted" in undo      # what the person is told about


def test_following_the_text_after_a_later_commit_keeps_that_commit(tmp_path):
    repo, before, out = merged(tmp_path)
    later = commit_on(repo, "later.py")                       # someone else's, after the merge
    assert paste(repo, out["undo"], "revert") == [0, 0]
    assert (repo / "later.py").exists() and git(repo, "merge-base", "--is-ancestor", later, "HEAD") == ""
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8")        # what the merge brought is gone
    assert git(repo, "status", "--porcelain") == ""


def test_following_the_text_from_another_branch_leaves_that_branch_alone(tmp_path):
    repo, before, out = merged(tmp_path)
    git(repo, "checkout", "-qb", "side")                    # from the merge commit, with a commit of its own
    side = commit_on(repo, "side.txt")
    assert paste(repo, out["undo"], "reset") == [0, 0, 0]    # the line switches to the branch first
    assert git(repo, "rev-parse", "side") == side and git(repo, "show", "side:side.txt") == "n"
    assert git(repo, "rev-parse", "work") == before          # the branch it names is where it was before the merge


@pytest.mark.parametrize("which", ["revert", "reset"])
def test_a_switch_that_is_refused_stops_the_line(tmp_path, which):
    """`work` is checked out in another worktree and the person is on `side`: the switch fails, and nothing after it on
    the line runs on `side` (a pasted line goes on after a failure, so it has to be one line joined by `&&`)."""
    repo, before, out = merged(tmp_path)
    git(repo, "checkout", "-qb", "side")
    side = commit_on(repo, "side.txt")
    work = git(repo, "rev-parse", "work")
    git(repo, "worktree", "add", "-q", str(tmp_path / "elsewhere"), "work")      # `work` is held there now
    codes = paste(repo, out["undo"], which)
    assert codes[0] != 0 and len(codes) == 1, codes
    assert git(repo, "rev-parse", "side") == side and git(repo, "rev-parse", "work") == work
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "side"


def test_the_second_line_stops_by_itself_when_the_branch_has_new_commits(tmp_path):
    repo, before, out = merged(tmp_path)
    later = commit_on(repo, "later.py")
    codes = paste(repo, out["undo"], "reset")
    assert codes[-1] != 0, codes
    assert git(repo, "rev-parse", "work") == later and (repo / "later.py").exists()


def test_the_second_line_stops_by_itself_after_the_first_ran(tmp_path):
    repo, before, out = merged(tmp_path)
    assert paste(repo, out["undo"], "revert") == [0, 0]
    reverted = git(repo, "rev-parse", "work")
    codes = paste(repo, out["undo"], "reset")
    assert codes[-1] != 0, codes
    assert git(repo, "rev-parse", "work") == reverted


def test_following_the_text_as_it_stands_goes_back_to_before_the_merge(tmp_path):
    repo, before, out = merged(tmp_path)
    (repo / "mine.txt").write_text("uncommitted\n", encoding="utf-8")      # a new, untracked file: stays
    assert paste(repo, out["undo"], "reset") == [0, 0, 0]
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "work"
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8") and (repo / "mine.txt").exists()


PLAIN = ["work", "feature/x-1", "v1.2_rc", "a/b-1.x", "Release_9"]
ODD = ["it's", 'q"r', "a;b", "a&b", "a|b", "x$y", "a`b", "a b", "a<b", "a>b", "50%", "a^b", "a!b", "(x)", "a=b",
       "a,b", "a+b", "a@b", "a:b", "café", "分支", "-x", "--force", "", "a\\b", "a{b}"]
FAKE = Path("/some/repo")
HEAD, FROM = "a" * 40, "b" * 40


def command_text(text):
    return [line for line in text.splitlines() if line.startswith(PREFIX)]


@pytest.mark.parametrize("name", PLAIN)
def test_a_plain_branch_name_goes_into_the_commands_as_it_is(name):
    assert autonomy.plain_name(name)
    lines = command_text(autonomy.undo_text(FAKE, name, HEAD, FROM))
    assert len(lines) == 2 and all(f" switch --no-guess {name} " in x for x in lines), lines
    assert not any("<branch>" in x for x in lines)


@pytest.mark.parametrize("name", ODD)
def test_a_branch_name_with_other_characters_is_not_written_into_any_command(name):
    assert not autonomy.plain_name(name)
    text = autonomy.undo_text(FAKE, name, HEAD, FROM)
    lines = command_text(text)
    assert len(lines) == 2 and all("<branch>" in x for x in lines), lines
    if name:
        assert not any(name in x for x in lines), lines                   # not in any `git -C` line
        assert f"({name})" in text and "按你用的 shell 加好引号" in text, text    # but the sentences say which branch
        assert f"merged into branch {name} as merge commit" in text
    assert text.rstrip().endswith(f"git -C \"{FAKE}\" reset --keep {FROM}")


def test_the_odd_name_in_the_warning_of_a_merge_that_landed_elsewhere(tmp_path, monkeypatch):
    odd = "it's;a&b$c"
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, odd)
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", odd))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == odd and "undo" not in out, out
    lines = command_text(out["warning"])
    assert len(lines) == 2 and all("<branch>" in x for x in lines), lines
    assert not any(odd in x for x in lines) and f"({odd})" in out["warning"], out["warning"]


def test_the_off_target_merge_still_gets_no_undo(tmp_path, monkeypatch):
    """#1108 stays: a merge that landed elsewhere than confirmed has a warning and no `undo` key."""
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and "undo" not in out and out["warning"], out


@pytest.mark.parametrize("which", ["revert", "reset"])
def test_the_warning_of_a_merge_that_landed_elsewhere_gives_the_same_lines(tmp_path, monkeypatch, which):
    repo, run_id = repo_with_run(tmp_path)
    other_tip = branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "other" and "undo" not in out, out
    warning = out["warning"]
    assert "ONE of the two lines" in warning and "reset --hard" not in warning, warning
    assert f"switch --no-guess other && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in warning, warning
    assert warning.rstrip().endswith(f"git -C \"{repo}\" reset --keep {other_tip}"), warning
    assert f"switch --no-guess other && git -C \"{repo}\" merge-base --is-ancestor HEAD {out['head']} && " in warning
    later = commit_on(repo, "later.py")                       # someone commits on `other` after the merge
    if which == "revert":
        assert paste(repo, warning, "revert") == [0, 0]
        assert (repo / "later.py").exists() and git(repo, "merge-base", "--is-ancestor", later, "HEAD") == ""
        assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8")
    else:
        git(repo, "reset", "-q", "--hard", out["head"])       # as if nothing came after: the branch is at the merge
        assert paste(repo, warning, "reset") == [0, 0, 0]
        assert git(repo, "rev-parse", "HEAD") == other_tip


def test_the_warning_for_a_merge_on_several_branches_asks_which_and_names_the_commit(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"),
                 after=lambda: git(repo, "branch", "dup"))
    out = autonomy.merge(paths(), run_id, L2, apply=True)
    warning = out["warning"]
    assert "undo" not in out and "check out the one of dup, other you mean" in warning, warning
    assert f"switch --no-guess <branch> && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in warning, warning
