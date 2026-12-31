"""ccx command line: the parser is put together from ccx/commands/*; main() runs one command."""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import sys
import textwrap
from pathlib import Path

from . import __version__, cmdline, commands, diskroom, hooktimeout, onlyperson, printed

DESCRIPTION = ("A team of AI coding agents: Claude Code, Codex and DeepSeek hand work to each other as lead or "
               "sub-agent (Gemini CLI: sub-agent adapter, not run for real), sharing memory and working "
               "context; ccx picks which agent takes each piece and checks what comes back.")

# `ccx -h` lists the everyday commands, at most eight (tests/test_cli_help.py); `ccx -h --all` (or `ccx advanced`)
# lists every group. Every command stays callable under its old name either way. Groups in NAMES_ONLY list names only;
# Developer (measuring ccx itself) comes last and also runs as `ccx dev <name>`. A name not registered (e.g. `demo`
# before it lands) is skipped.
# "Between agents" are the commands open sessions call to talk to each other (the person reads and answers the
# board in `ccx ui`). Advanced: the work queue, the hub, several projects, installing and wiring.
GROUPS = (
    ("Everyday", ("setup", "doctor", "run", "show", "resume", "stop", "undo", "ui")),
    ("Memory and context", ("mem", "handoff", "ctx", "project", "fresh", "inbox", "skills")),
    ("Accounting and reports", ("verify", "stats", "report", "quota", "lead")),
    ("Between agents", ("peek", "board", "say", "reply")),
    ("Advanced", ("q", "init", "projects", "where", "intake", "sync", "mcp", "config", "uninstall", "repair", "agents",
                  "models", "ability", "roles", "relay", "notify", "ask", "now", "held", "api", "walk", "demo",
                  "owed")),
    ("Maintenance", ("task", "send", "plan", "batch", "route", "propose", "way", "discuss", "turn", "sum", "archive",
                     "autonomy", "selftest")),
    ("Developer", ("trial", "ab", "bench", "improve", "namecheck")),
)
NAMES_ONLY = ("Maintenance", "Developer")
SHORT = ("Everyday",)               # what `ccx -h` shows; --all / `ccx advanced`: every group
UNGROUPED_TO = "Maintenance"        # a new command nobody grouped yet still shows up, here
META = ("advanced", "dev")          # help-only commands that list groups; in no group themselves
DEV = dict(GROUPS)["Developer"]


def _width() -> int:
    return max(60, min(shutil.get_terminal_size((100, 24)).columns, 120)) - 2


def _grouped_help(sub: argparse._SubParsersAction, full: bool = True) -> str:
    helps = {a.dest: a.help or "" for a in sub._choices_actions}
    width = _width()
    placed = {n for _, names in GROUPS for n in names}
    rest = tuple(n for n in sub.choices if n not in placed)
    groups = [(title, tuple(n for n in names if n in sub.choices) + (rest if title == UNGROUPED_TO else ()))
              for title, names in GROUPS]
    lines = []
    hidden = [(title, names) for title, names in groups if not full and title not in SHORT]
    for title, names in groups:
        if not full and title not in SHORT:
            continue
        lines.append(f"{title}:")
        if title in NAMES_ONLY:
            lines += textwrap.wrap(", ".join(names), width, initial_indent="  ", subsequent_indent="  ")
        else:
            for n in names:
                lines += textwrap.wrap(helps.get(n, ""), width, initial_indent=f"  {n:<10} ",
                                       subsequent_indent=" " * 13) or [f"  {n}"]
        lines.append("")
    if hidden:
        n = sum(len(names) for _, names in hidden)
        lines += textwrap.wrap(f"`ccx advanced` (or `ccx -h --all`) lists {n} more commands: " + "; ".join(
            f"{title.lower()} ({', '.join(names[:4])}{', ...' if len(names) > 4 else ''})" for title, names in hidden)
            + ".", width)
    lines.append("`ccx config set routing.mode off`: delegate no work, only cross-vendor review and talk (auto = as shipped).")
    lines.append("`ccx dev` lists the developer commands; `ccx dev <command>` runs one, as `ccx <command>` does.")
    lines.append("`ccx <command> -h` shows one command in full.")
    return "\n".join(lines)


def _dev_help(sub: argparse._SubParsersAction) -> str:
    """What `ccx dev` prints: the Developer group with each command's help."""
    helps = {a.dest: a.help or "" for a in sub._choices_actions}
    lines = ["Developer commands (measuring ccx itself). Each also runs under its own name: `ccx dev trial ...`",
             "is `ccx trial ...`.", ""]
    for n in DEV:
        if n in sub.choices:
            lines += textwrap.wrap(helps.get(n, ""), _width(), initial_indent=f"  {n:<10} ",
                                   subsequent_indent=" " * 13) or [f"  {n}"]
    return "\n".join(lines)


def _print(text: str) -> int:
    print(text.rstrip("\n"))
    return 0


def build_parser(full: bool = False, *, parser_class=argparse.ArgumentParser,
                 only: tuple[str, ...] | None = None) -> argparse.ArgumentParser:
    """The parser; its help lists the person's commands, or every group with full (`ccx -h --all`). `only`: the
    command modules to register (default every one); `parse` passes the one module a command line needs (#1686)."""
    ap = parser_class(prog="ccx", usage="ccx [-h] [--version] <command> ...",
                                 description=textwrap.fill(DESCRIPTION, _width()),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"ccx {__version__}")
    ap.add_argument("--all", action="store_true", dest="help_all", help="with -h: list every command, also the "
                    "ones agents call and the advanced, maintenance and developer ones (same as `ccx advanced`)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>", help=argparse.SUPPRESS, prog="ccx")
    for m in commands.modules(commands.NAMES if only is None else only):
        m.register(sub)
    ap.epilog = _grouped_help(sub, full)
    dev_text = _dev_help(sub)
    adv = sub.add_parser("advanced", help="every command, by group (same as `ccx -h --all`)",
                         description="Lists every command, by group: the same as `ccx -h --all`. Each command keeps "
                         "its own name: `ccx advanced` only lists them.")
    adv.set_defaults(fn=lambda a: _print(build_parser(full=True).format_help()))
    dv = sub.add_parser("dev", help="the developer commands (measuring ccx itself); `ccx dev <command>` runs one",
                        description=dev_text, formatter_class=argparse.RawDescriptionHelpFormatter)
    dv.add_argument("command", nargs="?", choices=[n for n in DEV if n in sub.choices],
                    help="a developer command; its own options follow, as for `ccx <command>`")
    dv.set_defaults(fn=lambda a: _print(dev_text))
    return ap


# what may start with "-" and is still text: "-" (stdin), a list ("- done") and a number. Anything else that does is a
# mistyped option (`--chek X`, `--check:X`, "--check X" in quotes): as text it would start the work without its check or cap
_TEXT = re.compile(r"-(\s|$|\d+(\.\d+)?$)")


def _before_dashes(words: list[str]) -> list[str]:
    return words[:words.index("--")] if "--" in words else words


def _mistyped(words: list[str]) -> list[str]:
    return [w for w in _before_dashes(words) if w.startswith("-") and not _TEXT.match(w)]


def _mistyped_and_placed(argv: list[str], placed: list[str]) -> list[str]:
    """Words after the first option that argparse of Python 3.13 took as the text of `resume` or `reply` though they look
    like an option (it does so when they hold a space); 3.11 and 3.12 leave them over (#2163)."""
    words = _before_dashes(argv)
    first = next((i for i, w in enumerate(words) if w.startswith("-") and " " not in w and w != "-"), len(words))
    return [w for w in _mistyped(words[first + 1:]) if w in placed]


def _unrecognized(words: list[str], takes_text: bool) -> str:
    said = f"unrecognized arguments: {' '.join(words)}"
    return said + (" (a text that starts with '-' goes last, after a bare --)" if takes_text and _mistyped(words) else "")


def parse(argv: list[str], *, parser_class=argparse.ArgumentParser) -> argparse.Namespace:
    """parse_args, except that words left over after an option join the brief. `ccx resume R --check X "fix"` and
    `ccx run --check pytest --to codex do it` stopped with "unrecognized arguments": argparse fills a `nargs="*"`
    brief only once. A leftover that starts with '-' is still a mistyped option and exits 2 (but for _TEXT, and after
    `--`), as does any leftover for a command without a brief. A bare brief word right after a free-text option's value exits 2 too: in
    `--check make test` or `--label a b` it is the value's second word, and taking it as brief would quietly shorten
    the check."""
    if len(argv) > 1 and argv[0] == "dev" and argv[1] in DEV:
        argv = argv[1:]                               # `ccx dev trial ...` is `ccx trial ...`
    if argv and "--all" in argv and set(argv) <={"-h", "--help", "--all"} and len(set(argv)) > 1:
        build_parser(full=True, parser_class=parser_class).print_help()  # `ccx -h --all`
        raise SystemExit(0)
    ap = build_parser(parser_class=parser_class, only=_modules_for(argv))
    a, rest = ap.parse_known_args(argv)
    normalized = _canonical_options(ap, a, argv)
    options = normalized[:normalized.index("--")] if "--" in normalized else normalized
    _one_project(ap, a, argv)
    if getattr(a, "carry_on", None):
        a._typed = normalized                          # to be given back with the folder named (commands/carry_on.py)
    if a.cmd == "q" and getattr(a, "bg", False):
        # The permission handoff and detach both remove --bg. These two queue
        # commands take no positional text. Even after a pre-command "--"
        # skipped by argparse, a bare --b here is the background switch.
        a._queue_line = ["--bg" if word == "--b" else word for word in argv]
    a._explicit = {x.split("=", 1)[0] for x in options if x.startswith("--")}
    if "--force" in a._explicit and getattr(a, "force", False) is True:
        a._user_force = True
    if a.cmd in ("resume", "reply") and (wrong := _mistyped_and_placed(argv, a.message if a.cmd == "reply" else a.brief)):
        ap.error(_unrecognized(wrong, True))
    if rest and (a.cmd == "reply" or isinstance(getattr(a, "brief", None), list)) and not _mistyped(rest):
        rest = [*_before_dashes(rest), *rest[len(_before_dashes(rest)) + 1:]]        # text, all of it
        if a.cmd == "reply":               # Python 3.13 gives `reply 1 --from deepseek "hi"` its text, 3.11 leaves it over (#1851)
            a.message, rest = a.message + rest, []
    elif rest:
        ap.error(_unrecognized(rest, a.cmd == "reply" or isinstance(getattr(a, "brief", None), list)))
    if isinstance(getattr(a, "brief", None), list):
        # leftovers: after any free-text option; words argparse itself put in the brief: after --check only (the
        # acceptance gate), so that a one-word brief such as `--provider deepseek x` keeps working. `resume` has a word
        # before its brief: there Python 3.11 and 3.12 leave over what 3.13 puts in, so all are looked at alike (#2163)
        hit = (_split_value(ap, a.cmd, normalized, rest)
               or _split_value(ap, a.cmd, normalized, a.brief, only=None if a.cmd == "resume" else {"--check"}))
        a.brief += rest
        if hit:
            opt, word = hit
            ap.error(f"{word!r} right after {opt}'s value: {opt} takes one value. Quote a value of several words "
                     f"({opt} \"make test\"), or put the brief before the options")
    return a


def _modules_for(argv: list[str]) -> tuple[str, ...] | None:
    """The command modules this command line needs (#1686): none for `ccx --version`, the defining one when it names
    a command first (the hooks, and every other command: its parser and its help are the same either way), None
    (every module) for anything else: the top-level help, `advanced`, `dev`, an unknown or a misspelled command, an
    option first, so that every help text and error message stays as it was."""
    first = argv[0] if argv else None
    if first == "--version":
        return ()
    mod = commands.COMMANDS.get(first)
    return (mod,) if mod else None


def _canonical_options(ap: argparse.ArgumentParser, args, argv: list[str]) -> list[str]:
    """Use the selected parsers' option names, including argparse's accepted long-option abbreviations."""
    parsers = [ap]
    while True:
        sub = next((a for a in parsers[-1]._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None or getattr(args, sub.dest, None) not in sub.choices:
            break
        parsers.append(sub.choices[getattr(args, sub.dest)])
    known = {o for parser in parsers for action in parser._actions for o in action.option_strings}
    out = []
    for i, token in enumerate(argv):
        if token == "--":
            return out + argv[i:]
        option, eq, value = token.partition("=")
        if option.startswith("--") and option not in known:
            matches = [o for o in known if o.startswith(option)]
            if len(matches) == 1:
                option = matches[0]
        out.append(option + eq + value)
    return out


def _one_project(ap: argparse.ArgumentParser, a, argv: list[str]) -> None:
    """`--project NAME`: an empty name is no project and not "none given" either (a variable that was never set), and of two
    different ones argparse takes the last. Both are refused before anything is done."""
    if not any(isinstance(getattr(a, x, None), str) for x in ("project", "project_before")):     # none given, or it takes no name here
        return
    ahead, typed = [x for x in (a.cmd, getattr(a, "autonomy_cmd", None)) if x], []
    for i, token in enumerate(argv):
        if token != "--":
            typed.append(token)
            ahead = ahead[1:] if ahead[:1] == [token] else ahead
        elif not ahead:                  # Python 3.13 passes over one before the command: options may still follow it
            typed += argv[i:]
            break
    typed = _canonical_options(ap, a, typed)
    typed = typed[:typed.index("--")] if "--" in typed else typed
    named = [typed[i + 1] if token == "--project" else token.removeprefix("--project=") for i, token in enumerate(typed)
             if token == "--project" and i + 1 < len(typed) or token.startswith("--project=")]
    if any(not x.strip() for x in named):
        ap.error("--project: the name is empty, so nothing was done: name the project, or leave --project out")
    if len(set(named)) > 1 and not (len(named) == 2 and set(named) == {getattr(a, "project_before", None), a.project}):
        # one before and one after its subcommand: `ccx autonomy` says it
        ap.error(f"--project is given twice, as {named[0]!r} and as {next(x for x in named if x != named[0])!r}: name one; nothing was done")


def _split_value(ap: argparse.ArgumentParser, cmd: str, argv: list[str], brief: list[str],
                 only: set[str] | None = None) -> tuple[str, str] | None:
    """(option, word) when a bare brief word comes right after the value of a free-text option (one value, no
    choices, not a number), else None. A brief word or a value with a space was quoted, so neither runs on."""
    sub = next(x for x in ap._actions if isinstance(x, argparse._SubParsersAction)).choices[cmd]
    free = {o for act in sub._actions for o in act.option_strings if o != "--role" and (cmd, o) != ("resume", "--subagents")
            if act.nargs is None and act.choices is None and act.type not in (int, float) and (not only or o in only)}
    words = {w for w in brief if " " not in w.strip()}
    for i, tok in enumerate(argv):
        if tok == "--":
            break
        if tok not in words or tok.startswith("-") or i < 1:
            continue
        prev = argv[i - 1]
        if "=" in prev and prev.split("=", 1)[0] in free and " " not in prev:
            return prev.split("=", 1)[0], tok
        if i >= 2 and argv[i - 2] in free and not prev.startswith("-") and " " not in prev:
            return argv[i - 2], tok
    return None


def _say_left_outside(a) -> None:
    """One line on stderr while this repository has none of its own yet (#1425): an empty list would look like a loss.
    Whether the outer one was used from here is not recorded, so it is said as a possibility."""
    what = {"q": "queue", "say": "message board", "reply": "message board", "board": "message board",
            "handoff": "handoffs", "fresh": "handoffs", "inbox": "memory", "project": "memory",
            "mem": "memory" if getattr(a, "project", None) else None}.get(a.cmd)
    if not what or getattr(a, "project_cmd", None) == "init":
        return
    from .project import left_outside
    try:
        if outer := left_outside(Path(getattr(a, "cwd", None) or os.getcwd()), what):
            print(f"ccx: note: this repository has nothing in its own {what} yet. Older ccx versions used the {what} "
                  f"of the project around it here, unless this repository had its own .ccx/context.md. If you used it from "
                  f"here, it is still in {outer / '.ccx'}: run the command in {outer} (or with --cwd {printed.folder(outer)}, where it "
                  "takes that) to go on with it",
                  file=sys.stderr, flush=True)
    except (OSError, ValueError):       # a folder gone, a name the terminal cannot print: the command itself still runs
        pass


def _backup_first() -> None:
    from . import backup
    from .config import paths
    try:
        p = paths()
    except (OSError, ValueError):       # a config nobody can read: `ccx init --hub X --force` repairs it, any other command says it
        return
    if said := backup.before_upgrade(p):
        print(f"ccx: {said}", file=sys.stderr, flush=True)


def _with_late_reviews(a, run) -> int:
    """`run` the command `a`. A review ccx still owes is looked at in the background, before it (it may run for hours: `ccx
    ui`) and after it (it may have left one). Nothing owed: one look into a folder."""
    from .config import paths
    from .owed import ids

    def look() -> None:
        with contextlib.suppress(OSError, ValueError):       # settings nobody can read: `ccx init --force` repairs them
            if a.cmd != "owed" and not (a.cmd == "setup" and a.restore) and ids(p := paths()):       # it waits for no work to run
                from .latereview import kick
                kick(p)
    if a.cmd == "demo" or getattr(a, "demo", False):       # nothing real is started, nor the real hub read
        return run()
    look()
    try:
        return run()
    finally:
        look()


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if argv is None:
        try:
            argv = sys.argv[1:] = cmdline.given(sys.argv[1:])       # sys.argv too: a run in the background is started from it
        except ValueError as e:
            from .commands.common import _out
            _out({"ok": False, "error": str(e)})
            return 3
    a = parse(argv)
    argv = getattr(a, "_queue_line", argv)
    if a.cmd in ("ui", "demo"):
        a.parse = parse        # the page checks what a button would run with this same parser
    try:
        if name := hooktimeout.hook_name(argv):          # L4: a slow hook prints nothing instead of holding the turn
            from .config import paths
            return hooktimeout.run(name, lambda: a.fn(a), paths(), as_=getattr(a, "as_", None))
        if "--hook" not in argv:
            _backup_first()
        _say_left_outside(a)
        return _with_late_reviews(a, lambda: onlyperson.through(a, argv, a.fn))
    except (PermissionError, FileNotFoundError, ValueError, RuntimeError) as e:
        from .commands.common import _out
        out = {"ok": False, "error": str(e)}
        if told := getattr(e, "what_happened", None):            # `ccx show` of a run whose record cannot be read
            out["what_happened"] = told
        if isinstance(e, PermissionError):
            # seen on a real headless Codex lead: its workspace-write sandbox may not write outside the project
            out["hint"] = ("ccx could not write there. If a sandboxed agent (e.g. Codex in workspace-write) ran this, "
                           "let it write to the ccx hub and use the network: see `ccx doctor --codex-lead`, row "
                           "'Codex as lead (sandbox)'.")
        _out(out)
        return 3
    except OSError as e:
        if not isinstance(e, diskroom.NotStarted) and not diskroom.is_full(e):
            raise
        from .commands.common import _out
        # #1876. It may have done a part of its work: "run it again" is not ccx's to say here
        _out({"ok": False, "error": str(e) if isinstance(e, diskroom.NotStarted) else
              f"a disk is full, and this command stopped there ({e}). Free some space; what it had finished before is kept"})
        return 3
