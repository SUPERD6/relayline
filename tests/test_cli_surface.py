"""No command or option goes quietly: tests/data/cli_surface.json froze every command path, option and positional of
`ccx` before the help was regrouped (B2), and scripts/freeze_cli.py adds what a release brings. Each must still be there
and still parse, unless tests/data/cli_deprecated.toml and CHANGELOG.md say that a release called it not recommended and
that the maintainer agreed to it going afterwards; `ccx advanced`
lists every group and `ccx dev <command>` runs a developer command as `ccx <command>` does."""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import tomllib
from datetime import date
from pathlib import Path

import pytest

import ccx
from ccx import cli

FROZEN = json.loads((Path(__file__).parent / "data" / "cli_surface.json").read_text(encoding="utf-8"))
_LISTED = tomllib.loads((Path(__file__).parent / "data" / "cli_deprecated.toml").read_text(encoding="utf-8"))
GOING, EARLIER = _LISTED.get("going", []), _LISTED.get("earlier", [])
CHANGELOG = (Path(__file__).parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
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


def _releases(changelog: str) -> dict[str, tuple[str, str]]:
    """Version -> the day it was released and what CHANGELOG.md says of it, in one line."""
    parts = re.split(r"^## (\d+\.\d+\.\d+) — (\d{4}-\d{2}-\d{2})", re.sub(r"^## Unreleased", "", changelog, flags=re.M),
                     flags=re.M)
    return {parts[i]: (parts[i + 1], " ".join(parts[i + 2].split())) for i in range(1, len(parts), 3)}


def _said_so(e: dict, releases: dict) -> bool:
    """Does CHANGELOG.md say, under that release, that this command or option is not recommended? The help of a past
    release cannot be read here, so the entry alone would prove nothing."""
    return f"`ccx {e.get('what')}` is not recommended" in releases.get(e.get("marked_in"), ("", ""))[1]


def _may_go(what: str, going: list[dict], releases: dict, now=()) -> bool:
    """Has this command, or option of a command ("run --x"), gone through the steps before the last one? A command on
    the list takes along what it holds, but only when it goes itself (it is not in `now`)."""
    return any((what == e.get("what") or what.startswith(f"{e.get('what')} ") and e.get("what") not in now)
               and _said_so(e, releases) and e.get("approved", "") >= releases[e["marked_in"]][0] for e in going)


def _is_day(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _wrong(going: list[dict], now: dict[str, dict], helps: dict[str, str], releases: dict) -> list[str]:
    """What is wrong with the list of what is going. `helps`: what the help says of each command and option there is."""
    out = []
    names = [e.get("what") for e in going]
    known = {f"{k} {o}".strip() for t in (FROZEN, now) for k in t for o in ("", *t[k]["options"])} | set(EARLIER)
    for e in going:
        w = e.get("what")
        if set(e) != {"what", "instead", "marked_in", "approved"} or not all(isinstance(x, str) for x in e.values()):
            out.append(f"{w}: an entry has what, instead, marked_in and approved, each a text")
            continue
        if names.count(w) > 1 or not w or w not in known:
            out.append(f"{w}: listed twice, or no command or option of ccx")
        if not e["instead"].strip():
            out.append(f"{w}: say what to use instead")
        if e["marked_in"] != "Unreleased" and not _said_so(e, releases):
            out.append(f"{w}: CHANGELOG.md does not say under {e['marked_in']} that `ccx {w}` is not recommended")
        if e["approved"] and not _is_day(e["approved"]):
            out.append(f"{w}: approved is a day (2030-01-31), or empty")
        said = " ".join(helps.get(w, "").split())
        if w in helps and not ("not recommended" in said and e["instead"] in said):
            out.append(f"{w}: its help must say \"not recommended\" and {e['instead']}")
    return out


def _helps() -> dict[str, str]:
    """What `-h` prints for a command, and the help line of an option. (The one line a command gives its group is not
    enough: the maintenance commands are listed by name only.)"""
    out: dict[str, str] = {}

    def walk(p: argparse.ArgumentParser, path: str) -> None:
        out[path] = p.format_help()
        for a in p._actions:
            out.update({f"{path} {o}".strip(): a.help or "" for o in a.option_strings})
            if isinstance(a, argparse._SubParsersAction):
                for n, sp in a.choices.items():
                    walk(sp, f"{path} {n}".strip())
    walk(cli.build_parser(), "")
    return out


HOW = '(the steps to remove one: CONTRIBUTING.md, "Keep the core")'


def _check_surface(now: dict[str, dict], going: list[dict], releases: dict) -> None:
    missing = {k for k in FROZEN if k not in now and not _may_go(k, going, releases, now)}
    assert not missing, f"commands gone: {sorted(missing)} {HOW}"
    for k in FROZEN.keys() & now.keys():
        v = FROZEN[k]
        gone = {o for o in set(v["options"]) - now[k]["options"] if not _may_go(f"{k} {o}".strip(), going, releases, now)}
        assert not gone, f"`ccx {k}` lost {sorted(gone)} {HOW}"
        for o, shape in v.get("actions", {}).items():          # moving an option to a help group changes none of it
            assert o not in now[k]["actions"] or _same_or_a_new_tool(now[k]["actions"][o], shape), (k, o)
        assert v["positionals"] == now[k]["positionals"][:len(v["positionals"])], k


def test_every_frozen_command_option_and_positional_is_still_there():
    _check_surface(_surface(), GOING, _releases(CHANGELOG))


def test_the_list_of_what_is_going_is_in_order():
    assert not _wrong(GOING, _surface(), _helps(), _releases(CHANGELOG))


LOG = """## Unreleased

- `ccx trial` is not recommended: use `ccx way`.

## 0.9.0 — 2030-01-10 (x)

- `ccx ab` is not
  recommended: use `ccx trial`. It works as before.
- `ccx run --no-ab` is not recommended: leave it out.
- `ccx sum` lists more. Another thing is not recommended.

## 0.8.2 — 2029-12-01
"""


def _entry(what: str = "ab", **kw) -> dict:
    return {"what": what, "instead": "`ccx trial`", "marked_in": "0.9.0", "approved": "2030-01-10"} | kw


def test_a_command_goes_only_after_a_release_that_said_so_and_a_yes_after_it():
    out = _releases(LOG)
    assert {k: v[0] for k, v in out.items()} == {"0.9.0": "2030-01-10", "0.8.2": "2029-12-01"}
    ab, no_ab = _entry(), _entry("run --no-ab")
    assert _may_go("ab", [ab], out) and _may_go("ab done", [ab], out) and _may_go("ab done --ok", [ab], out)
    assert _may_go("run --no-ab", [no_ab], out)
    for what, e in (("ability", ab), ("run --no-ab", ab), ("run", no_ab), ("run --no-ab-x", no_ab),
                    ("ab", _entry(marked_in="Unreleased")),            # no release has said so yet
                    ("ab", _entry(marked_in="0.8.2")), ("ab", _entry(marked_in="0.9.1")),      # that one did not
                    ("trial", _entry("trial")), ("sum", _entry("sum")),
                    ("ab", _entry(approved="")), ("ab", _entry(approved="2030-01-09")),        # a yes before it was out
                    ("ab", {"what": "ab"})):
        assert not _may_go(what, [e], out), (what, e)
    assert not _may_go("ab", [], out)
    # a command and one it holds, both listed: either order, the one that is through its steps counts
    waiting = _entry("ab done", approved="")
    assert _may_go("ab done", [waiting, ab], out) and _may_go("ab done", [ab, waiting], out)
    # still there itself: nothing of it goes ahead of it
    assert not _may_go("ab done", [ab], out, now={"ab": {}}) and _may_go("ab", [ab], out, now={"run": {}})


def test_one_change_cannot_list_and_remove_a_command():
    now = {k: v for k, v in _surface().items() if k != "sum"}
    for e in ([], [_entry("sum", marked_in="0.8.2", approved="2026-12-24")]):
        with pytest.raises(AssertionError, match="commands gone: .'sum'"):
            _check_surface(now, e, _releases(CHANGELOG))
    said = CHANGELOG.replace("\n## ", "\n## 99.0.0 — 2030-01-10\n\n- `ccx sum` is not recommended.\n\n## ", 1)
    _check_surface(now, [_entry("sum", marked_in="99.0.0")], _releases(said))


def test_the_list_says_what_is_wrong_with_an_entry():
    now = {"ab": {"options": {"--ok"}}}
    good, out = _entry(), _releases(LOG)
    helps = {"ab": "usage: ccx ab\n\nnot\nrecommended (use `ccx trial`): a comparison", "ab --ok": "it went well"}
    assert not _wrong([good], now, helps, out) and not _wrong([good | {"marked_in": "Unreleased"}], now, helps, out)
    assert not _wrong([good], {}, {}, out)                            # gone: its help is no more, the entry stays
    for bad in ({"what": "no-such"}, {"instead": " "}, {"instead": "`ccx other`"}, {"marked_in": "0.8.2"},
                {"approved": "yes"}, {"approved": "2030-13-01"}, {"approved": 20300110}, {"what": "ab --ok"},
                {"why": "x"}):
        assert _wrong([good | bad], now, helps, out), bad
    assert _wrong([good, good], now, helps, out)
    assert _wrong([{"what": "ab"}], now, helps, out)


def test_the_help_read_for_a_command_is_what_its_h_prints():
    helps = _helps()
    assert helps["sum"].startswith("usage: ccx sum") and helps["mem add"].startswith("usage: ccx mem add")
    assert "not recommended" in helps["way --risk"] and set(FROZEN) <= set(helps)


def test_the_list_has_what_the_last_release_brought():
    assert _LISTED["frozen_for"] == ccx.__version__, "run python scripts/freeze_cli.py --apply (docs/maintenance.md, 5)"


def test_a_release_adds_what_it_brings_and_changes_nothing_that_is_there():
    spec = importlib.util.spec_from_file_location("freeze_cli", Path(__file__).parents[1] / "scripts" / "freeze_cli.py")
    f = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(f)
    one = lambda *o, pos=(): {"options": set(o), "positionals": list(pos), "actions": {x: [x] for x in o}}   # noqa: E731
    old = {"b": {"options": ["--gone", "--x"], "positionals": ["p"], "actions": {"--gone": [1], "--x": [1]}},
           "z": {"options": [], "positionals": [], "actions": {}}}
    out, new = f.added(old, {"b": one("--x", "--new", "--mine", pos=("p", "q")), "a": one("--y"), "own": one()},
                       ["own", "b --mine"])
    assert new == ["b --new", "b q", "a"] and list(out) == ["a", "b", "z"]
    assert out["b"] == {"options": ["--gone", "--new", "--x"], "positionals": ["p", "q"],
                        "actions": {"--gone": [1], "--new": ["--new"], "--x": [1]}}
    assert f.stamped('x = 1\nfrozen_for = "0.1.0"\n# end\n', "0.2.0") == 'x = 1\nfrozen_for = "0.2.0"\n# end\n'
    assert f.text(FROZEN) == (Path(__file__).parent / "data" / "cli_surface.json").read_text(encoding="utf-8")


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
