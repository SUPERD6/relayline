"""Read-mode guard for Claude sub-agents (#706): a PreToolUse hook that sees each Bash command after splitting it by
bash's rules, so quote and backslash tricks that dodge text-matching deny rules (`-""-output=x`, `-\\-output=x`, ...)
are judged on the arguments git would really get.

ccx adds it only to the Claude sub-agents it starts in read mode (see `hook_settings`). Claude Code runs it in exec
form (`command` + `args`, no shell) with `onFailure: "block"`, so a crash, a missing interpreter or a timeout blocks
the call instead of letting it through (Claude Code docs, hooks page, "Exec form and shell form" and "Block the
action when a hook fails"; `onFailure` needs v2.1.295+; checked 2026-11-30 against Claude Code 2.1.316).

The splitting follows bash (Claude Code's Bash tool runs Git Bash on Windows); zsh-only syntax is not modelled, only
refused where it shows (an unquoted `(` stuck to a word). It is an allow-list, not a list of known tricks:
- every command word must be `git` or one of a few plain readers (`PLAIN_COMMANDS`), or a command the run allowed
  exactly (the acceptance check, passed as `--allow <command>`); shells, `eval`, `exec`, `env`, `nice`, `alias`,
  `xargs`, function definitions and `{ ...; }` groups are refused;
- git: only read-only subcommands (`GIT_READ_SUBCOMMANDS`); `--output` in any abbreviation, `--ext-diff`,
  `--textconv`, `git grep -O` / `--open-files-in-pager` refused anywhere; global `-c` / `--config-env` /
  `--exec-path=` / `-p` / `--paginate` refused; unquoted `*`, `?`, `[` in a git argument before `--` refused (a file
  named `--output=x` would expand into one);
- any environment assignment is refused, except `GIT_PAGER=cat` / `PAGER=cat` (or empty) (`HOME=.` would make git
  read a committed `.gitconfig`);
- output redirection to anything but /dev/null, here-documents, any `$` outside single quotes, backticks, process
  substitution, brace expansion (nested too), C0 control characters other than tab and newline, and anything it
  cannot split (an unclosed quote, a trailing backslash) are refused.

Not covered (#682): repository config that runs programs on its own (`diff.external` without `--ext-diff`,
textconv drivers, `core.fsmonitor`).

Standard library only and no package imports: Claude Code starts this file directly with ccx's own interpreter."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

GUARD_TIMEOUT_S = 30
MIN_CLAUDE_VERSION = (2, 1, 295)          # `onFailure` on command hooks (Claude Code hooks docs)
# readers that never run, or write through, their arguments
PLAIN_COMMANDS = {"ls", "cat", "head", "tail", "wc", "grep", "pwd", "echo", "printf", "true", "false", "cd", "cut",
                  "tr", "test"}
GIT_NAMES = {"git", "git.exe"}
GIT_READ_SUBCOMMANDS = {"status", "diff", "log", "show", "blame", "rev-parse", "ls-files", "ls-tree", "cat-file",
                        "shortlog", "describe", "rev-list", "diff-tree", "diff-files", "diff-index", "merge-base",
                        "name-rev", "grep", "version", "help", "range-diff", "whatchanged"}
OUTPUT_OPS = {">", ">>", ">|", "&>", "&>>", "<>"}
DUP_OPS = {">&", "<&"}
INPUT_OPS = {"<", "<<<"}
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", ";;", ";&", ";;&", "\n"}
# longest first, so `&>>` wins over `&>` and `&`
OPERATORS = sorted({*OUTPUT_OPS, *DUP_OPS, *INPUT_OPS, *SEPARATORS, "<<", "<<-"} - {"\n"}, key=len, reverse=True)
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.S)
SAFE_ASSIGNMENTS = {"GIT_PAGER=cat", "GIT_PAGER=", "PAGER=cat", "PAGER="}
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# git's global options that take the next word as their value when written without `=`
GIT_GLOBAL_WITH_VALUE = {"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--list-cmds"}


class Refuse(Exception):
    """The command is refused; the message says why."""


class Word:
    __slots__ = ("text", "glob", "brace", "quoted", "raw_assign")

    def __init__(self) -> None:
        self.text, self.glob, self.brace, self.quoted = "", False, False, False
        self.raw_assign = None             # True when the word starts `NAME=` with NAME unquoted (a real assignment)


def _lex(cmd: str) -> list[tuple[str, object]]:
    """Split a command line like bash would before running it: ("word", Word) and ("op", str) tokens.
    Refuses what it cannot split statically."""
    out: list[tuple[str, object]] = []
    w: Word | None = None
    depth = 0                              # unquoted `{` not yet closed in the current word
    i, n = 0, len(cmd)

    def end() -> None:
        nonlocal w, depth
        if w is not None:
            out.append(("word", w))
        w, depth = None, 0

    def cur() -> Word:
        nonlocal w
        if w is None:
            w = Word()
        return w

    while i < n:
        c = cmd[i]
        if c in " \t":
            end()
            i += 1
        elif c == "\n":
            end()
            out.append(("op", "\n"))
            i += 1
        elif c == "#" and w is None:
            j = cmd.find("\n", i)
            i = n if j < 0 else j
        elif c == "\\":
            if i + 1 >= n:
                raise Refuse("cannot parse: trailing backslash")
            if cmd[i + 1] == "\n":
                i += 2                     # line continuation
                continue
            cur().text += cmd[i + 1]
            cur().quoted = True
            i += 2
        elif c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise Refuse("cannot parse: unclosed single quote")
            cur().text += cmd[i + 1:j]
            cur().quoted = True
            i = j + 1
        elif c == '"':
            i += 1
            word = cur()
            word.quoted = True
            while True:
                if i >= n:
                    raise Refuse("cannot parse: unclosed double quote")
                d = cmd[i]
                if d == '"':
                    i += 1
                    break
                if d in "$`":
                    raise Refuse("shell expansion inside double quotes ($ or `) is not allowed in read mode; "
                                 "use single quotes")
                if d == "\\" and i + 1 < n and cmd[i + 1] in '$`"\\\n':
                    if cmd[i + 1] != "\n":
                        word.text += cmd[i + 1]
                    i += 2
                    continue
                word.text += d
                i += 1
        elif c == "$":
            raise Refuse("shell expansion ($...) is not allowed in read mode; quote literal text in single quotes")
        elif c == "`":
            raise Refuse("command substitution (backticks) is not allowed in read mode")
        elif c in ";&|()<>":
            if c in "<>" and i + 1 < n and cmd[i + 1] == "(":
                raise Refuse("process substitution is not allowed in read mode")
            if c == "(" and w is not None:
                raise Refuse("a `(` stuck to a word (a function definition or zsh syntax) is not allowed in read mode")
            op = next(o for o in OPERATORS if cmd.startswith(o, i))
            if op in OUTPUT_OPS | DUP_OPS | INPUT_OPS | {"<<", "<<-"} and w is not None \
                    and not w.quoted and w.text.isdigit():
                w = None                   # `2>`: a file descriptor number, not a word
            end()
            if op in ("<<", "<<-"):
                raise Refuse("here-documents are not allowed in read mode")
            out.append(("op", op))
            i += len(op)
        else:
            word = cur()
            if word.raw_assign is None:
                word.raw_assign = bool(re.match(r"[A-Za-z_][A-Za-z0-9_]*\+?=", cmd[i:])) and not word.text
            if c in "*?[":
                word.glob = True
            elif c == "{":
                depth += 1
            elif c == "}" and depth:
                depth -= 1
            elif depth and (c == "," or cmd.startswith("..", i)):
                word.brace = True          # `{a,b}`, `{1..3}`, `{a,{b}}`; `@{u}..HEAD` closes first, so not a list
            word.text += c
            i += 1
    end()
    return out


def _commands(tokens: list[tuple[str, object]]) -> list[list[Word]]:
    """Group tokens into simple commands; check every redirection on the way."""
    cmds: list[list[Word]] = [[]]
    k = 0
    while k < len(tokens):
        kind, val = tokens[k]
        if kind == "op" and val in SEPARATORS:
            cmds.append([])
        elif kind == "op":
            if k + 1 >= len(tokens) or tokens[k + 1][0] != "word":
                raise Refuse(f"cannot parse: `{val}` without a target")
            target = tokens[k + 1][1].text           # type: ignore[union-attr]
            if val in OUTPUT_OPS and target != "/dev/null":
                raise Refuse(f"output redirection (`{val} {target}`) is not allowed in read mode")
            if val in DUP_OPS and not (target.isdigit() or target == "-" or target == "/dev/null"):
                raise Refuse(f"output redirection (`{val}{target}`) is not allowed in read mode")
            k += 1                                   # the target is not part of the command
        else:
            cmds[-1].append(val)                     # type: ignore[arg-type]
        k += 1
    return [c for c in cmds if c]


def _check_git(args: list[Word]) -> None:
    k = 0
    while k < len(args):                             # git's own options, before the subcommand
        a = args[k].text
        if args[k].glob:
            raise Refuse(f"glob characters in a git argument ({a}) are not allowed in read mode")
        if not a.startswith("-"):
            break
        if a.startswith("-c") or a.startswith("--config-env"):
            raise Refuse("git -c / --config-env is not allowed in read mode")
        if a.startswith("--exec-path="):
            raise Refuse("git --exec-path=<dir> is not allowed in read mode")
        if a in ("-p", "--paginate"):
            raise Refuse("git -p / --paginate is not allowed in read mode (the pager is a program)")
        k += 2 if a in GIT_GLOBAL_WITH_VALUE else 1
    sub = args[k].text if k < len(args) else ""
    if sub and sub not in GIT_READ_SUBCOMMANDS:
        raise Refuse(f"git {sub} is not a read-only git command; not allowed in read mode")
    past_dashdash = False
    for w in args[k + 1:]:
        a = w.text
        if a == "--" and not w.quoted:
            past_dashdash = True                     # what follows is a pathspec; still checked below (conservative)
        elif w.glob and not past_dashdash:
            raise Refuse(f"glob characters in a git argument ({a}) are not allowed in read mode before `--`")
        if sub == "grep" and a.startswith("-") and not a.startswith("--") and "O" in a[1:]:
            raise Refuse("git grep -O runs a program; not allowed in read mode")
        if not a.startswith("--"):
            continue
        name = a[2:].split("=", 1)[0].lower()
        if name and "output".startswith(name):
            raise Refuse(f"git {a.split('=', 1)[0]} is --output, which writes a file; not allowed in read mode")
        if len(name) >= 3 and "ext-diff".startswith(name):
            raise Refuse("git --ext-diff runs a configured program; not allowed in read mode")
        if len(name) >= 5 and "textconv".startswith(name):
            raise Refuse("git --textconv runs a configured program; not allowed in read mode")
        if len(name) >= 4 and "open-files-in-pager".startswith(name):
            raise Refuse("git grep --open-files-in-pager runs a program; not allowed in read mode")


def _check_simple(words: list[Word]) -> None:
    for w in words:
        if w.brace:
            raise Refuse(f"brace expansion ({w.text}) is not allowed in read mode")
    rest = list(words)
    while rest and rest[0].raw_assign:
        if rest[0].text not in SAFE_ASSIGNMENTS:
            m = ASSIGN.match(rest[0].text)
            raise Refuse(f"setting {m.group(1) if m else rest[0].text} is not allowed in read mode "
                         "(only GIT_PAGER=cat / PAGER=cat)")
        rest.pop(0)
    if not rest:
        return
    head = rest[0]
    if head.glob:
        raise Refuse(f"glob characters in a command name ({head.text}) are not allowed in read mode")
    if "/" in head.text or "\\" in head.text:     # `./cat` could be a script the repo ships
        raise Refuse(f"a command given by path ({head.text}) is not allowed in read mode; use the bare name")
    name = head.text.lower()
    if name in GIT_NAMES:
        _check_git(rest[1:])
        return
    if name not in PLAIN_COMMANDS:            # a plain reader never runs its arguments, so they need no check
        raise Refuse(f"`{head.text}` is not a read-only command ccx allows in read mode")


def check(cmd: str, allow: tuple[str, ...] = ()) -> str | None:
    """None when the command may run in read mode, else the reason it may not. Never raises. `allow`: whole commands
    the run allowed exactly (the acceptance check), accepted as they are."""
    try:
        if not isinstance(cmd, str) or not cmd.strip():
            raise Refuse("empty command")
        if cmd in allow:
            return None
        if CONTROL.search(cmd):
            raise Refuse("control characters other than tab and newline are not allowed in read mode")
        for words in _commands(_lex(cmd)):
            _check_simple(words)
        return None
    except Refuse as e:
        return str(e)
    except Exception as e:                           # noqa: BLE001 - a bug here must refuse, not allow
        return f"cannot parse: {type(e).__name__}"


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def hook_settings(allow: tuple[str, ...] = ()) -> dict:
    """The `hooks` block ccx merges into a read-mode Claude sub-agent's --settings."""
    args = ["-I", str(Path(__file__).resolve())]
    for a in allow:
        args += ["--allow", a]
    return {"PreToolUse": [{"matcher": "Bash", "hooks": [{
        "type": "command", "command": sys.executable, "args": args,
        "timeout": GUARD_TIMEOUT_S, "onFailure": "block"}]}]}


def main(argv: list[str] | None = None) -> int:
    """Hook entry: the tool call as JSON on stdin; exit 2 with the reason on stderr refuses it, exit 0 lets the
    normal permission rules decide. Anything missing or unreadable is refused."""
    argv = sys.argv[1:] if argv is None else argv
    allow = tuple(argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--allow")
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        tool = data.get("tool_name")
        if isinstance(tool, str) and tool and tool != "Bash":
            return 0                                 # the matcher is Bash; another tool is not ours to judge
        command = (data.get("tool_input") or {}).get("command")
        reason = check(command, allow) if tool == "Bash" else "no tool_name in the hook input"
    except Exception as e:                           # noqa: BLE001
        reason = f"cannot read the tool call: {type(e).__name__}"
    if reason:
        sys.stderr.write(f"ccx read mode refused this command: {reason}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
