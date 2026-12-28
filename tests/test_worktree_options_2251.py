"""Keep existing run option abbreviations when adding worktree options (#2251)."""
import pytest

from ccx import cli


@pytest.mark.parametrize(("short", "full"), [
    *((name, "--worktree") for name in ("--wo", "--wor", "--work", "--workt", "--worktr", "--worktre")),
    ("--ne", "--new"), ("--fr=user", "--from=user"), ("--fro=user", "--from=user"),
    ("--con=off", "--context=off"),
])
def test_an_existing_run_keeps_its_options(short, full):
    def parsed(option):
        args = cli.parse(["run", option, "--", "keep", "--worktr", "--ne", "--fr=user", "--con=off"])
        assert args.brief == ["keep", "--worktr", "--ne", "--fr=user", "--con=off"]
        return args.worktree, args.new, args.caller, args.context, args._explicit

    assert parsed(short) == parsed(full)


def test_top_level_flag_and_a_separate_command():
    assert cli.parse(["--all", "run", "--worktr", "fix"]).worktree
    assert cli.parse(["ask", "--fr=user", "hello"]).caller == "user"
    assert cli.parse(["run", "--label=--worktr", "--", "fix"]).label == "--worktr"


def test_worktree_options_remain_distinct_after_the_old_abbreviation():
    args = cli.parse(["run", "--worktr", "--worktree-d=copy", "--new-b=topic", "--confirm-w=p",
                      "--fro", "user", "--from-b=main", "--con", "off", "fix"])
    assert args.worktree and args.worktree_dir == "copy" and args.new_branch == "topic"
    assert args.confirm_worktree == "p" and args.caller == "user" and args.from_branch == "main"
    assert args.context == "off" and args.brief == ["fix"]
    assert {"--worktree", "--worktree-dir", "--new-branch", "--confirm-worktree",
            "--from", "--from-branch", "--context"} <= args._explicit


@pytest.mark.parametrize("token", ["--w", "--co", "--f", "--n", "--worktr=oops"])
def test_an_ambiguous_or_invalid_run_option_still_fails(token):
    with pytest.raises(SystemExit) as exit_info:
        cli.parse(["run", token, "do"])
    assert exit_info.value.code == 2
