"""`ccx -h` groups commands by use: every command sits in exactly one group and shows up in the help."""
from __future__ import annotations

import argparse

import pytest

from ccx import cli


def _commands() -> set[str]:
    ap = cli.build_parser()
    sub = next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices) - set(cli.META)


PENDING = {"demo"}        # grouped ahead of its PR: skipped in the help until the command is registered


def test_every_command_is_in_one_group():
    grouped = [n for _, names in cli.GROUPS for n in names]
    assert len(grouped) == len(set(grouped)), "a command is listed in two groups"
    assert set(grouped) - PENDING == _commands() - PENDING, "ungrouped: %s, unknown: %s" % (
        sorted(_commands() - set(grouped)), sorted(set(grouped) - _commands() - PENDING))


def _section(text: str, title: str) -> str:
    return text.split(NL + title + ":" + NL, 1)[1].split(NL + NL, 1)[0]


NL = "\n"


def test_groups_put_everyday_first_and_developer_last():
    text = cli.build_parser(full=True).format_help()
    titles = [t for t, _ in cli.GROUPS]
    assert titles[0] == "Everyday" and titles[-1] == "Developer" and "Advanced" in titles
    at = [text.index(NL + t + ":" + NL) for t in titles]
    assert at == sorted(at)
    every = NL + _section(text, "Everyday")
    for n in ("show", "undo", "run", "setup"):
        assert NL + "  " + n + " " in every, n
    for n, group in (("q", "Advanced"), ("lead", "Accounting and reports")):      # off the first screen, still listed
        assert NL + "  " + n + " " not in every, n
        assert NL + "  " + n + " " in NL + _section(text, group), n
    dev = _section(text, "Developer")
    assert {x.strip() for x in dev.replace(NL, ",").split(",") if x.strip()} == {
        "trial", "ab", "bench", "improve", "namecheck"}
    adv = _section(text, "Advanced")
    for n in ("where", "projects", "intake", "init", "uninstall", "repair", "agents"):
        assert "  " + n + " " in adv, n
    if "demo" not in _commands():
        assert " demo " not in text                       # not listed before it exists


def test_help_shows_every_command_and_the_new_description():
    text = cli.build_parser(full=True).format_help()
    for n in _commands():
        assert f" {n}" in text, n
    assert "DeepSeek" in text and "Claude Code <-> Codex bridge" not in text
    assert "cost-saving" not in text            # not an unconditional promise; docs/measured.md has the numbers
    assert text.startswith("usage: ccx [-h] [--version] <command> ...")


def test_default_help_is_the_persons_commands_and_all_lists_the_rest(capsys):
    """`ccx -h`: the person's groups; the agent-facing board commands left Everyday but stay listed under --all and
    callable; `ccx -h --all` (either order) prints every group."""
    short = cli.build_parser().format_help()
    every = _section(short, "Everyday")
    for n in ("peek", "board", "say", "reply"):
        assert NL + "  " + n + " " not in NL + every, n
    for t in cli.SHORT:
        assert NL + t + ":" + NL in short
    for t in ("Between agents", "Advanced", "Maintenance", "Developer"):
        assert NL + t + ":" + NL not in short
    flat = " ".join(short.split())                    # the footer wraps with the terminal width
    assert "`ccx advanced` (or `ccx -h --all`) lists" in flat and "between agents (peek, board, say, reply)" in flat
    for argv in (["-h", "--all"], ["--all", "-h"], ["--help", "--all"]):
        with pytest.raises(SystemExit) as e:
            cli.parse(argv)
        assert e.value.code == 0
        out = capsys.readouterr().out
        for t, _ in cli.GROUPS:
            assert NL + t + ":" + NL in out, t
        agents = _section(out, "Between agents")
        for n in ("peek", "board", "say", "reply"):
            assert "  " + n + " " in agents, n
    for n in ("peek", "board", "say", "reply"):
        with pytest.raises(SystemExit) as e:
            cli.parse([n, "-h"])
        assert e.value.code == 0


def test_first_screen_is_the_core_commands_and_ask_now_sit_under_advanced():
    every = NL + _section(cli.build_parser().format_help(), "Everyday")
    listed = [x.split()[0] for x in every.split(NL) if x.startswith("  ") and not x.startswith("   ")]
    # agreed on 2026-12-24: eight at most; swap one or drop one, never add a ninth
    assert listed == ["setup", "doctor", "run", "show", "resume", "stop", "undo", "ui"]
    full = cli.build_parser(full=True).format_help()
    adv = NL + _section(full, "Advanced")
    assert NL + "  ask " in adv and NL + "  now " in adv
    for n, group in (("verify", "Accounting and reports"), ("mem", "Memory and context"),
                     ("handoff", "Memory and context"), ("demo", "Advanced")):     # moved off it, still listed
        assert NL + "  " + n + " " in NL + _section(full, group), n


@pytest.mark.parametrize("argv, instead", [
    (["improve", "-h"], "GitHub issue"), (["ctx", "init", "-h"], "ccx project init"),
    (["ability", "set", "-h"], "--model"), (["inbox", "-h"], "file's path"), (["intake", "-h"], "issue link"),
    (["relay", "-h"], "--carry-on")])
def test_unused_commands_say_not_recommended_and_what_to_use(argv, instead, capsys):
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "not recommended" in out and instead in out, out


@pytest.mark.parametrize("argv", [["ctx", "-h"], ["ability", "-h"], ["dev"]])
def test_not_recommended_shows_in_the_help_one_level_up(argv, capsys):
    try:
        cli.main(argv)
    except SystemExit as e:
        assert e.code == 0
    assert "not recommended" in " ".join(capsys.readouterr().out.split())


def test_run_help_puts_rubric_and_coordinator_flags_under_advanced():
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), pytest.raises(SystemExit):
        cli.parse(["run", "-h"])
    text = buf.getvalue()
    head, adv = text.split(NL + "advanced (", 1)
    for o in ("--coupling", "--clarity", "--risk", "--novelty", "--b ", "--minutes", "--seat", "--autonomy",
              "--proposal", "--namecheck", "--quota", "--provider", "--from"):
        assert NL + "  " + o.strip() + " " in adv and NL + "  " + o.strip() + " " not in head, o
    for o in ("--to", "--mode", "--check", "--review", "--worktree", "--bg", "--model", "--effort", "--tradeoff",
              "--context"):
        assert NL + "  " + o in head, o
    a = cli.parse(["run", "--coupling", "cross", "--risk", "low", "--seat", "r", "--to", "codex", "x"])   # parses as before
    assert (a.coupling, a.risk, a.seat, a.to, a.brief) == ("cross", "low", "r", "codex", ["x"])


@pytest.mark.parametrize("argv", [["q", "--cwd", "D", "done", "q1", "--ok", "1"], ["q", "done", "q1", "--ok", "1", "--cwd", "D"],
                                  ["q", "ls", "--cwd", "D"], ["q", "--cwd", "D", "ls"], ["q", "tree", "--cwd", "D"],
                                  ["q", "run", "--cwd", "D"], ["q", "resume", "--cwd", "D"], ["q", "accept", "q1", "--cwd", "D"],
                                  ["q", "--cwd", "D", "accept", "q1"], ["q", "budget", "1", "--cwd", "D"]])
def test_q_takes_cwd_before_or_after_the_subcommand(argv):
    assert cli.parse(argv).cwd == "D"


def test_handoff_takes_deepseek_for_dsh_and_run_keeps_the_provider():
    a = cli.parse(["handoff", "--to", "deepseek", "--by", "DeepSeek"])
    assert (a.to, a.by) == ("dsh", "dsh")
    assert cli.parse(["handoff", "--to", "dsh"]).to == "dsh"
    assert cli.parse(["run", "--to", "deepseek", "x"]).to == "deepseek"        # the provider, unchanged


def test_help_text_for_verify_ok_and_reply_id(capsys):
    for argv, want in ((["verify", "-h"], "1 = right, 0 = wrong"), (["reply", "-h"], "board message number"),
                       (["reply", "-h"], "--from AGENT"), (["demo", "-h"], "made-up projects")):
        with pytest.raises(SystemExit):
            cli.parse(argv)
        assert want in capsys.readouterr().out, (argv, want)


# ---- a brief after the options (r5f/r5g: `resume R --check X "fix"` exited 2 with "unrecognized arguments")
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402


@pytest.mark.parametrize("argv, brief", [
    (["resume", "R", "--check", "X", "fix it"], ["fix it"]),
    (["resume", "R", "fix it", "--check", "X"], ["fix it"]),
    (["run", "--check", "pytest", "--to", "codex", "do", "it"], ["do", "it"]),
    (["run", "--check", "pytest -q", "do", "--mode", "read", "it", "now"], ["do", "it", "now"]),
    (["run", "--check=pytest -q", "do", "it"], ["do", "it"]),
    (["ask", "--to", "codex", "why", "--from", "claude", "is it slow"], ["why", "is it slow"]),
])
def test_a_brief_around_the_options_is_kept_in_order(argv, brief):
    a = cli.parse(argv)
    assert a.brief == brief
    if "--check" in argv:
        assert a.check == argv[argv.index("--check") + 1]
    if "--check=pytest -q" in argv:
        assert a.check == "pytest -q"


@pytest.mark.parametrize("argv", [
    ["resume", "R", "--chek", "X", "fix"],        # a mistyped option is still an error
    ["run", "do", "--bogus"],
    ["stats", "extra"],                           # a command without a brief takes no extra words
])
def test_unknown_options_and_stray_words_still_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize("argv, word", [   # a bare word after a free-text value is its 2nd word: never shorten a check
    (["run", "fix it", "--check", "pytest", "tests/test_x.py"], "tests/test_x.py"),
    (["resume", "R", "--check", "make", "test"], "test"),
    (["resume", "R", "fix", "--check", "X", "more"], "more"),
    (["run", "do", "--check", "pytest", "it"], "it"),
    (["run", "--check", "pytest", "tests/x.py"], "tests/x.py"),      # argparse itself would make it the brief
    (["run", "do", "--check=pytest", "it"], "it"),
    (["run", "do", "--label", "a", "b"], "b"),
    # #2163: Python 3.13 puts the word into the brief of `resume` by itself, 3.11 and 3.12 leave it over
    (["resume", "R", "--reviewer", "claude", "more"], "more"),
    (["resume", "R", "--reviewer=claude", "more"], "more"),
    (["resume", "R", "--model", "a", "b"], "b"),
    (["resume", "R", "--check", "X", "more"], "more"),
])
def test_a_bare_word_after_a_one_value_option_exits_2(argv, word, capsys):
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert repr(word) in err and "Quote a value of several words" in err


@pytest.mark.parametrize("argv, brief", [
    (["resume", "R", "--reviewer", "claude", "fix it"], ["fix it"]),
    (["resume", "R", "more", "--reviewer", "claude"], ["more"]),
    (["resume", "R", "--reviewer", "claude"], []),
    (["resume", "R", "--effort", "low", "-"], ["-"]),
    (["resume", "R", "--check", "-x --y", "fix it"], ["fix it"]),            # an option's own value may look like one
    (["resume", "R", "--reviewer", "claude", "- fix it"], ["- fix it"]),
    (["resume", "R", "--reviewer", "claude", "--", "-x", "it"], ["-x", "it"]),
    (["run", "--provider", "deepseek", "x"], ["x"]),
])
def test_a_quoted_brief_or_one_before_the_options_is_still_taken(argv, brief):
    assert cli.parse(argv).brief == brief


@pytest.mark.parametrize("argv, words", [
    (["reply", "1", "--from", "deepseek", "hi there"], ["hi there"]),
    (["reply", "1", "hi there", "--from", "deepseek"], ["hi there"]),
    (["reply", "1", "--from", "deepseek", "- done"], ["- done"]),         # a list, as DeepSeek likes to answer
    (["reply", "1", "--from", "deepseek", "-"], ["-"]),                   # stdin
    (["reply", "1", "--from", "deepseek", "--", "-hi", "--there"], ["-hi", "--there"]),
    (["reply", "1", "one", "--from", "deepseek", "two"], ["one", "two"]),
    (["reply", "1", "--from", "deepseek", "one", "--cwd", "X", "two"], ["one", "two"]),
    (["reply", "1", "--from", "deepseek"], []),                           # then it is read from stdin
])
def test_a_reply_may_stand_on_either_side_of_its_options(argv, words):
    a = cli.parse(argv)                               # #1851: 3.11 and 3.12 refused the first one
    assert (a.id, a.from_, a.message) == (1, "deepseek", words)


@pytest.mark.parametrize("argv", [["reply", "1", "--form", "deepseek", "hi"], ["reply", "1", "hi", "--form=deepseek"],
                                  ["reply", "1", "--from", "deepseek", "--bogus", "--", "hi"], ["resume", "R", "--bogus", "- done"],
                                  ["run", "do it", "--to", "codex", "--chek=make test"],
                                  ["run", "do it", "--to", "codex", "--check:pytest"], ["run", "do it", "--to", "codex", "--max-usd:5"],
                                  ["run", "do it", "--to", "codex", "--check make test"], ["run", "do it", "--to", "codex", "---check"],
                                  ["resume", "R", "--effort", "low", "--chek=make test"], ["resume", "R", "--effort", "low", "--check make test"],
                                  ["reply", "1", "--from", "deepseek", "--form=hi there"]])
def test_words_after_the_options_do_not_hide_a_mistyped_one(argv):
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 2


def test_intake_takes_its_words_on_either_side_too():
    for argv in (["intake", "done", "1", "--pr", "5", "it is done"], ["intake", "done", "1", "it is done", "--pr", "5"]):
        a = cli.parse(argv)
        assert (a.number, a.result, a.pr) == (1, ["it is done"], "5")
    assert cli.parse(["intake", "ask", "1", "go ahead?"]).question == ["go ahead?"]        # it has no options


@pytest.mark.parametrize("spec", ["2", "off", "auto"])
def test_a_short_follow_up_after_the_subagent_limit(spec):
    a = cli.parse(["resume", "R", "--subagents", spec, "继续"])
    assert a.subagents == spec and a.brief == ["继续"]


@pytest.mark.parametrize("value", ["", " ", "0", "many"])
def test_a_bad_subagent_limit_does_not_lift_a_ban(value):
    with pytest.raises(SystemExit) as e:
        cli.parse(["resume", "R", "--subagents=" + value, "go on"])
    assert e.value.code == 2


def test_a_mistyped_option_exits_2_as_a_real_process():
    ccx = Path(__file__).resolve().parent.parent / "ccx.py"
    r = subprocess.run([sys.executable, str(ccx), "resume", "R", "--chek", "X", "fix"], capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 2 and "unrecognized arguments: --chek" in r.stderr
    assert "a text that starts with '-' goes last, after a bare --" in r.stderr
