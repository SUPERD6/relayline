"""No command or option goes quietly: tests/data/cli_surface.json holds every command path, option and positional of
`ccx` up to 0.8.2 (without `ccx relay` and `ccx report --quota-workspace`, decided on earlier). Each must still be there
and still parse, unless the maintainer said yes to removing it (tests/data/cli_may_go.toml); `ccx advanced`
lists every group and `ccx dev <command>` runs a developer command as `ccx <command>` does."""
from __future__ import annotations

import argparse
import json
import re
import tomllib
from datetime import date
from pathlib import Path

import pytest

from ccx import cli

FROZEN = json.loads((Path(__file__).parent / "data" / "cli_surface.json").read_text(encoding="utf-8"))
MAY_GO = tomllib.loads((Path(__file__).parent / "data" / "cli_may_go.toml").read_text(encoding="utf-8"))
NL = "\n"


def _shape(a: argparse.Action) -> list:
    """What an option parses to: dest, kind, nargs, choices, default, type (as JSON-comparable values)."""
    return [a.dest, type(a).__name__, a.nargs if not isinstance(a.nargs, int) else int(a.nargs),
            sorted(map(str, a.choices)) if a.choices else None, a.default if isinstance(
                a.default, (str, int, float, bool, type(None))) else repr(a.default),
            getattr(a.type, "__name__", None)]


def _same_or_a_new_tool(now: list, frozen: list) -> bool:
    """The option parses as frozen; its choices may have grown by the names of tools added since (an adapter and its
    name in config.DELEGATE_AGENTS add it to --to, --from, ... with no edit here, #1253). No frozen choice may go."""
    if now == frozen:
        return True
    from ccx.agents import NAMES
    if now[:3] != frozen[:3] or now[4:] != frozen[4:] or not (now[3] and frozen[3]):
        return False
    return set(frozen[3]) <= set(now[3]) and set(now[3]) - set(frozen[3]) <= set(NAMES)


def test_choices_may_grow_only_by_a_tool_name():
    shape = ["to", "_StoreAction", None, ["auto", "codex"], "auto", None]
    assert _same_or_a_new_tool(["to", "_StoreAction", None, ["auto", "claude", "codex"], "auto", None], shape)
    assert not _same_or_a_new_tool(["to", "_StoreAction", None, ["auto", "claude"], "auto", None], shape)  # lost
    assert not _same_or_a_new_tool(["to", "_StoreAction", None, ["auto", "codex", "x"], "auto", None], shape)
    assert not _same_or_a_new_tool(["to", "_StoreAction", None, ["auto", "codex"], "codex", None], shape)


def _surface() -> dict[str, dict]:
    out: dict[str, dict] = {}

    def walk(p: argparse.ArgumentParser, path: list[str]) -> None:
        out[" ".join(path)] = {
            "options": {o for a in p._actions for o in a.option_strings},
            "actions": {o: _shape(a) for a in p._actions for o in a.option_strings},
            "positionals": [a.dest for a in p._actions
                            if not a.option_strings and not isinstance(a, argparse._SubParsersAction)]}
        for a in p._actions:
            if isinstance(a, argparse._SubParsersAction):
                for n, sp in a.choices.items():
                    walk(sp, path + [n])
    walk(cli.build_parser(), [])
    return out


def _lost(frozen: dict, now: dict, going: list[dict]) -> list[str]:
    """The frozen commands and options that are missing without the maintainer's yes. A command takes along what it
    holds, once it is gone itself; while it is there, only what is listed by its own name may go."""
    for e in going:
        assert set(e) == {"what", "instead", "approved"} and e["what"] and e["instead"], e
        assert date.fromisoformat(e["approved"]), e
    names = {e["what"] for e in going}
    gone_with = tuple(f"{n} " for n in names if n not in now)
    lost = [k for k in frozen if k not in now and k not in names and not k.startswith(gone_with)]
    return lost + [f"{k} {o}".strip() for k, v in frozen.items() if k in now
                   for o in v["options"] if o not in now[k]["options"] and f"{k} {o}".strip() not in names]


def test_every_frozen_command_option_and_positional_is_still_there():
    now = _surface()
    lost = _lost(FROZEN, now, MAY_GO.get("going", []))
    assert not lost, f'gone without the maintainer\'s yes: {lost} (how one goes: CONTRIBUTING.md, "Keep the core")'
    for k in FROZEN.keys() & now.keys():
        v = FROZEN[k]
        for o, shape in v.get("actions", {}).items():          # moving an option to a help group changes none of it
            assert o not in now[k]["actions"] or _same_or_a_new_tool(now[k]["actions"][o], shape), (k, o)
        assert v["positionals"] == now[k]["positionals"][:len(v["positionals"])], k


def test_only_what_the_maintainer_said_yes_to_may_be_missing():
    def has(**commands):
        return {k.replace("_", " "): {"options": v} for k, v in commands.items()}

    def yes(what, **kw):
        return {"what": what, "instead": "ccx other", "approved": "2030-01-31"} | kw
    frozen = has(a=["--x", "--y"], a_b=["--z"], ab=[])
    assert _lost(frozen, frozen, []) == [] and _lost(frozen, has(), []) == ["a", "a b", "ab"]
    assert _lost(frozen, has(ab=[]), [yes("a")]) == []                            # with all it holds, not `ab`
    assert _lost(frozen, has(a=["--x", "--y"]), [yes("a"), yes("ab")]) == ["a b"]  # `a` is still there: `a b` by name
    assert _lost(frozen, has(a=[], a_b=[], ab=[]), [yes("a"), yes("a --x")]) == ["a --y", "a b --z"]
    for bad in (yes("a", approved=""), yes("a", approved="soon"), yes("a", instead=""), {"what": "a"}):
        with pytest.raises((AssertionError, ValueError)):
            _lost(frozen, has(ab=[]), [bad])


@pytest.mark.parametrize("path", sorted(k for k in FROZEN.keys() & _surface().keys() if k))
def test_every_frozen_command_still_parses_its_help(path, capsys):
    argv = path.split() + ["-h"]
    with pytest.raises(SystemExit) as e:
        cli.parse(argv)
    assert e.value.code == 0, (argv, capsys.readouterr().err)


def test_plan_still_passes_its_words_on():
    assert cli.parse(["plan", "size", "x"]).args == ["size", "x"]
    assert cli.parse(["plan", "size", "-h"]).args == ["size", "-h"]


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_plan_help_prints_usage(flag, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["plan", flag])
    assert e.value.code == 0
    assert capsys.readouterr().out.startswith("usage: ccx plan [-h]")


@pytest.mark.parametrize("name", cli.DEV)
def test_dev_runs_a_developer_command_as_its_own_name(name, capsys):
    for argv in (["dev", name, "-h"], [name, "-h"]):
        with pytest.raises(SystemExit) as e:
            cli.parse(argv)
        assert e.value.code == 0
    a, b = capsys.readouterr().out.split(f"usage: ccx {name}")[1:]
    assert a == b


def test_dev_keeps_the_options_of_the_command():
    a, b = cli.parse(["dev", "namecheck", "--base", "HEAD~1", "--json"]), cli.parse(["namecheck", "--base", "HEAD~1",
                                                                                      "--json"])
    assert (a.cmd, a.base, a.json, a.fn) == (b.cmd, b.base, b.json, b.fn) == ("namecheck", "HEAD~1", True, b.fn)


def test_dev_alone_lists_the_developer_commands_and_a_wrong_name_exits_2(capsys):
    assert cli.main(["dev"]) == 0
    out = capsys.readouterr().out
    for n in cli.DEV:
        assert NL + "  " + n + " " in out, n
    with pytest.raises(SystemExit) as e:
        cli.parse(["dev", "bogus"])
    assert e.value.code == 2


def test_advanced_prints_every_group_like_help_all(capsys):
    assert cli.main(["advanced"]) == 0
    out = capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.parse(["-h", "--all"])
    assert out.strip() == capsys.readouterr().out.strip()
    for t, _ in cli.GROUPS:
        assert NL + t + ":" + NL in out, t


def test_short_help_is_the_everyday_commands_only():
    short = cli.build_parser().format_help()
    every = short.split(NL + "Everyday:" + NL, 1)[1].split(NL + NL, 1)[0]
    for n in ("run", "show", "verify", "ui", "mem", "setup", "doctor"):
        assert NL + "  " + n + " " in NL + every, n
    for t, _ in cli.GROUPS[1:]:
        assert NL + t + ":" + NL not in short, t
    assert "`ccx dev`" in short and "`ccx advanced`" in short
    assert "cheapest" not in short and "cost-saving" not in short


@pytest.mark.parametrize("cmd, group", [("verify", "advanced (hooks"), ("resume", "advanced (routing"),
                                        ("lead", "advanced (for hooks")])
def test_rare_options_sit_under_advanced_and_still_parse(cmd, group, capsys):
    with pytest.raises(SystemExit):
        cli.parse([cmd, "-h"])
    head, adv = capsys.readouterr().out.split(NL + group, 1)
    rare = {"verify": ("--sweep", "--sample", "--builtin", "--agent-id"), "resume": ("--tier", "--from", "--budget"),
            "lead": ("--hint", "--as")}[cmd]
    for o in rare:
        at = re.compile(r"\n  " + re.escape(o) + r"(\s|$)")         # a narrow terminal wraps right after it
        assert at.search(adv) and not at.search(head), o
    if cmd == "verify":
        a = cli.parse(["verify", "--sweep", "--after-h", "3", "--builtin", "claude-builtin:haiku:low", "--b", "2"])
        assert (a.sweep, a.after_h, a.builtin, a.b) == (True, 3.0, "claude-builtin:haiku:low", 2.0)
    elif cmd == "resume":
        a = cli.parse(["resume", "R", "--tier", "T1", "--from", "claude", "--budget", "1", "--no-escalate", "go"])
        assert (a.tier, a.caller, a.budget, a.no_escalate, a.brief) == ("T1", "claude", 1.0, True, ["go"])
    else:
        a = cli.parse(["lead", "--hint", "--as", "codex", "--threshold", "5"])
        assert (a.hint, a.as_, a.threshold) == (True, "codex", 5)


# #919 A6: route / propose / way / handoff list the common options first and the rest under "advanced", as run does
MAIN = {"route": "--minutes --tradeoff --lead",
        "propose": "--minutes --tradeoff --lead --no --stats",
        "way": "--brief-file --risk --preset --max-usd --check --cwd --yes --dry-run --stats",
        "handoff": "--to --by --file --next --from-transcript --print --cwd"}
ROUTE_ADVANCED = ("--role --cwd --mode --to --parallel --files --independent-parts --coupling --clarity --risk "
                  "--novelty --b --kind --ctx-files --ctx-tokens --lead-ctx --turns-left --requests --needs --quota")
ADVANCED = {"route": ROUTE_ADVANCED,
            "propose": ROUTE_ADVANCED + " --days",
            "way": "--kind --with --from --force --label --days --include-evals",
            "handoff": ("--unfinished --title --session --skip-session --no-model --max-chars --minutes "
                        "--difficulty --risk --handoff-id --wake --target-session --ack --state --step --reason "
                        "--write-receipt --receipt-status")}


def _command(name: str) -> argparse.ArgumentParser:
    top = cli.build_parser()
    return next(a for a in top._actions if isinstance(a, argparse._SubParsersAction)).choices[name]


@pytest.mark.parametrize("name", sorted(MAIN))
def test_help_lists_the_common_options_first_and_the_rest_under_advanced(name):
    p = _command(name)
    main = {o for a in p._optionals._group_actions for o in a.option_strings} - {"-h", "--help"}
    adv = [g for g in p._action_groups if (g.title or "").startswith("advanced (")]
    assert len(adv) == 1
    rare = {o for a in adv[0]._group_actions for o in a.option_strings}
    assert main == set(MAIN[name].split())
    assert rare == set(ADVANCED[name].split())
    # no option sits in a third group, and grouping hides none of them
    every = {o for a in p._actions for o in a.option_strings} - {"-h", "--help"}
    assert main | rare == every
    assert [o for a in p._actions if a.required for o in a.option_strings] == []
    text = p.format_help()
    for o in every:
        assert re.search(r"\n  " + re.escape(o) + r"(\s|$)", text), o


def test_regrouped_options_the_frozen_list_lacks_still_parse_as_before():
    # tests/data/cli_surface.json lacked these when they moved; their full shape (_shape, as that list has it)
    flag = lambda dest: [dest, "_StoreTrueAction", 0, None, False, None]                       # noqa: E731
    value = lambda dest, kind=None: [dest, "_StoreAction", None, None, None, kind]             # noqa: E731
    pinned = {"--cwd": value("cwd"), "--role": value("role", "role_name"), "--requests": value("requests", "float"),
              "--independent-parts": flag("independent_parts"), "--parallel": flag("parallel")}
    for name, want in (("route", pinned), ("propose", pinned), ("way", {"--force": flag("force")})):
        got = {o: _shape(a) for a in _command(name)._actions for o in a.option_strings}
        for o, shape in want.items():
            assert got[o] == shape, (name, o)


def test_options_under_advanced_still_parse():
    a = cli.parse(["propose", "--lead", "claude:opus:high", "--files", "2", "--b", "3", "--days", "1", "go"])
    assert (a.lead, a.files, a.b, a.days, a.text) == ("claude:opus:high", 2, 3.0, 1.0, ["go"])
    a = cli.parse(["way", "--kind", "code", "--with", "codex", "--force", "--days", "5", "go"])
    assert (a.kind, a.with_, a.force, a.days, a.brief) == ("code", "codex", True, 5.0, ["go"])
    a = cli.parse(["handoff", "--to", "codex", "--title", "t", "--difficulty", "4", "--risk", "low"])
    assert (a.title, a.b, a.risk) == ("t", 4.0, "low")
