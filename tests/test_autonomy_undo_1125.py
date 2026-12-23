"""#1125: the `undo` an L2 merge prints (and the `warning` of one that landed elsewhere) names the branch and does not
drop what came later. Real git in temp folders; the text is followed the way a person pastes it: each `git -C ...`
line is run whether or not the line before it worked, and the parts of a line joined by ` && ` stop at the first
one that fails. The whole string may be pasted, so a branch name that is not plain shows nowhere in it as it is."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, repo_with_run  # noqa: E402,F401
from test_autonomy_recheck_target_1086 import around_merge, branch_with_own_commit  # noqa: E402

from ccx import automerge, autonomy  # noqa: E402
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


NEWLINES = ["\r", "\x0b", "\x0c", chr(0x85), chr(0x2028), chr(0x2029)]


def assert_pasteable(text, repo=None):
    """What keeps the whole string from running anything when it is pasted into bash, cmd or PowerShell: one line per
    `\\n` and no other line break; each line is a `git -C` command or a note that starts with `# ` (a comment in bash
    and PowerShell; in cmd an unknown command, and `&&` then runs nothing after it), and a note has no character cmd
    acts on even so (`<`, `>`, `|`, `^`, `%`, `!`, a single `&`) and its double quotes pair up. The repo path is the
    caller's, not a branch name, so it is left out."""
    if repo is not None:
        text = text.replace(str(repo), "REPO")
    assert not any(c in text for c in NEWLINES), repr(text)
    lines = text.split("\n")
    assert lines[0].startswith("# "), text
    for line in lines:
        if line.startswith(PREFIX):
            continue
        assert line.startswith("# "), line
        assert not set(line.replace("&&", "")) & set("<>|^%!&"), line
        assert line.count('"') % 2 == 0, line


def merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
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
    assert isinstance(undo, str) and undo.startswith("# merged into branch work as merge commit"), undo
    assert "ONE of the two git lines" in undo and out["into"] == "work", undo
    assert f"switch --no-guess work && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in undo, undo
    # the reset line switches first and checks, all in one line, and it is the last line
    assert undo.split("\n")[-1] == (f"git -C \"{repo}\" switch --no-guess work && git -C \"{repo}\" merge-base "
                                    f"--is-ancestor HEAD {out['head']} && git -C \"{repo}\" reset --keep {before}"), undo
    assert "<branch>" not in undo
    assert "reset --hard" not in undo and out["head"][:12] in undo
    assert "PowerShell 5.1" in undo and "this revert is reverted" in undo      # what the person is told about
    assert_pasteable(undo, repo)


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


def test_the_second_line_stops_at_its_check_when_the_branch_has_new_commits(tmp_path):
    repo, before, out = merged(tmp_path)
    later = commit_on(repo, "later.py")
    assert paste(repo, out["undo"], "reset") == [0, 1]       # the switch works, the check says no, no reset
    assert git(repo, "rev-parse", "work") == later and (repo / "later.py").exists()


def test_the_second_line_stops_at_its_check_after_the_first_ran(tmp_path):
    repo, before, out = merged(tmp_path)
    assert paste(repo, out["undo"], "revert") == [0, 0]
    reverted = git(repo, "rev-parse", "work")
    assert paste(repo, out["undo"], "reset") == [0, 1]       # the revert is a commit after the merge
    assert git(repo, "rev-parse", "work") == reverted


def test_the_second_line_stops_at_the_switch_while_the_first_is_stopped_on_a_conflict(tmp_path):
    repo, before, out = merged(tmp_path)
    (repo / "a.py").write_text("x = 1\ny0 = 0\ny1 = 1\ny2 = 99\n", encoding="utf-8")   # the lines the merge brought
    git(repo, "commit", "-qam", "later, on the same lines")
    later = git(repo, "rev-parse", "HEAD")
    codes = paste(repo, out["undo"], "revert")
    assert codes[0] == 0 and len(codes) == 2 and codes[1] != 0, codes      # the revert stops on the conflict
    codes = paste(repo, out["undo"], "reset")
    assert len(codes) == 1 and codes[0] != 0, codes          # git does not switch while a revert is going on
    assert git(repo, "rev-parse", "work") == later
    git(repo, "revert", "--abort")                           # what the text says to do then
    assert git(repo, "rev-parse", "work") == later and git(repo, "status", "--porcelain") == ""


def test_a_branch_already_put_back_before_the_merge_passes_the_check_and_keeps_its_commits(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    first = git(repo, "rev-parse", "HEAD")
    mine = commit_on(repo, "mine.txt")                       # the branch has a commit of its own before the merge
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and git(repo, "rev-parse", "HEAD^1") == mine, out
    git(repo, "reset", "-q", "--keep", first)                 # somebody put it back further than the merge
    assert paste(repo, out["undo"], "reset") == [0, 0, 0]
    assert git(repo, "rev-parse", "work") == mine and (repo / "mine.txt").exists()   # at the commit before the merge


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
    assert autonomy.plain_name(name) and autonomy.shown(name) == name
    text = autonomy.undo_text(FAKE, name, HEAD, FROM)
    lines = command_text(text)
    assert len(lines) == 2 and all(f" switch --no-guess {name} " in x for x in lines), lines
    assert not any("<branch>" in x for x in lines) and "placeholder" not in text
    assert text.startswith(f"# merged into branch {name} as merge commit")
    assert_pasteable(text, FAKE)


@pytest.mark.parametrize("name", ODD)
def test_a_branch_name_with_other_characters_is_not_written_into_any_command(name):
    assert not autonomy.plain_name(name)
    text = autonomy.undo_text(FAKE, name, HEAD, FROM)
    lines = command_text(text)
    assert len(lines) == 2 and all("<branch>" in x for x in lines), lines
    s = autonomy.shown(name)
    assert not any(name and name in x for x in lines), lines              # not in any `git -C` line
    assert f"# merged into branch {s} as merge commit" in text, text      # the notes say which branch, as `shown`
    assert "按你用的 shell 加好引号" in text and "the exact name is `into` of this result" in text, text
    if name and s != name:
        assert name not in text, text                                     # nowhere in the string as it is
    assert_pasteable(text, FAKE)
    assert text.rstrip().endswith(f"git -C \"{FAKE}\" reset --keep {FROM}")


# characters a shell reads in its own way, or that end a line; `?` is not here: it is what they show as
SPECIAL = (list("'\";&|$`<>%^!(){}[]=,+@:#~\\* \t\n\r") + ["\x0b", "\x00"]
           + [chr(c) for c in (0x85, 0xa0, 0x2013, 0x2014, 0x2018, 0x2019, 0x201c, 0x201d, 0x2028, 0x2029, 0x301,
                               0x200b, 0x202e, 0xff06, 0xff1b)])


@pytest.mark.parametrize("ch", SPECIAL, ids=lambda c: f"U+{ord(c):04X}")
def test_no_character_outside_letters_digits_and_dot_underscore_slash_dash_shows(ch):
    name = f"q{ch}z"
    assert autonomy.shown(name) == "q?z"
    text = autonomy.undo_text(FAKE, name, HEAD, FROM)
    assert name not in text and "q?z" in text and "`into` of this result" in text, text
    assert_pasteable(text, FAKE)


def test_letters_and_digits_of_any_script_still_show():
    assert autonomy.shown("功能/分支-1") == "功能/分支-1" and autonomy.shown("café;x") == "café?x"
    assert autonomy.shown("-x") == "-x" and autonomy.shown("") == "?"
    text = autonomy.undo_text(FAKE, "功能/分支", HEAD, FROM)
    assert "<branch>" in text and all(x.startswith("# ") for x in text.split("\n") if "功能/分支" in x)


def test_the_odd_name_in_the_warning_of_a_merge_that_landed_elsewhere(tmp_path, monkeypatch):
    odd = "it's;a&b$c"
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, odd)
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", odd))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == odd and "undo" not in out, out   # `into` keeps the exact name
    warning = out["warning"]
    lines = command_text(warning)
    assert len(lines) == 2 and all("<branch>" in x for x in lines), lines
    assert odd not in warning and "it?s?a?b?c" in warning, warning          # nowhere, also not in the notes
    assert "the exact name is `into` of this result" in warning and "check out the one of" not in warning
    assert_pasteable(warning, repo)


def test_a_comma_in_one_branch_name_is_still_one_branch(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "a,b")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "a,b"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "a,b", out
    warning = out["warning"]
    assert "check out the one of" not in warning and "the exact name is `into` of this result" in warning, warning
    assert "a,b" not in warning and "merge went into a?b on top of" in warning, warning
    assert_pasteable(warning, repo)


def test_an_odd_confirmed_branch_does_not_show_in_the_warning_either(tmp_path, monkeypatch):
    odd = "t;x&y$z"
    repo, run_id = repo_with_run(tmp_path, branch=odd)
    git(repo, "checkout", "-q", "-b", "other", "main")
    commit_on(repo, "other.txt")
    git(repo, "checkout", "-q", odd)
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "other", out
    warning = out["warning"]
    assert odd not in warning and "not into t?x?y?z on top of" in warning and "`confirmed_into`" in warning, warning
    row = json.loads((paths().runs / run_id / "merge.json").read_text(encoding="utf-8"))
    assert row["confirmed_into"] == odd                       # where the text says the exact name is
    assert_pasteable(warning, repo)


def test_a_merge_git_cannot_place_does_not_show_an_odd_confirmed_branch(tmp_path, monkeypatch):
    odd = "t;x&y$z"
    repo, run_id = repo_with_run(tmp_path, branch=odd)
    real = autonomy._git
    monkeypatch.setattr(autonomy, "_git", lambda cwd, *a, **kw: (1, "fatal: boom") if a[:1] == ("for-each-ref",)
                        else real(cwd, *a, **kw))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "?" and "cannot confirm where the merge went" in out["warning"], out
    assert odd not in out["warning"] and "t?x?y?z" in out["warning"], out
    assert_pasteable(out["warning"], repo)


def test_the_off_target_merge_still_gets_no_undo(tmp_path, monkeypatch):
    """#1108 stays: a merge that landed elsewhere than confirmed has a warning and no `undo` key."""
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and "undo" not in out and out["warning"], out


@pytest.mark.parametrize("which", ["revert", "reset"])
def test_the_warning_of_a_merge_that_landed_elsewhere_gives_the_same_lines(tmp_path, monkeypatch, which):
    repo, run_id = repo_with_run(tmp_path)
    other_tip = branch_with_own_commit(repo, "other")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "other"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "other" and "undo" not in out, out
    warning = out["warning"]
    assert warning.startswith("# the merge went into other on top of"), warning
    assert "ONE of the two git lines" in warning and "reset --hard" not in warning, warning
    assert f"switch --no-guess other && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in warning, warning
    assert warning.split("\n")[-1] == (f"git -C \"{repo}\" switch --no-guess other && git -C \"{repo}\" merge-base "
                                       f"--is-ancestor HEAD {out['head']} && git -C \"{repo}\" reset --keep {other_tip}")
    assert_pasteable(warning, repo)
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
    out = automerge.merge(paths(), run_id, L2, apply=True)
    warning = out["warning"]
    assert "undo" not in out and "check out the one of dup, other you mean" in warning, warning
    assert "quoted for the shell you use" in warning and "按你用的 shell 加好引号" in warning, warning
    assert f"switch --no-guess <branch> && git -C \"{repo}\" revert --no-edit -m 1 {out['head']}" in warning, warning
    assert_pasteable(warning, repo)


def test_odd_names_among_several_branches_do_not_show(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    branch_with_own_commit(repo, "o;1")
    around_merge(monkeypatch, repo, before=lambda: git(repo, "checkout", "-q", "o;1"),
                 after=lambda: git(repo, "branch", "o&2"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and out["into"] == "o&2, o;1", out                  # the exact names, as before
    warning = out["warning"]
    assert "o;1" not in warning and "o&2" not in warning, warning
    assert "check out the one of o?2, o?1 you mean" in warning and "quoted for the shell you use" in warning, warning
    assert_pasteable(warning, repo)
