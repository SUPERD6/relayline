"""Read-mode guard for Claude sub-agents (#706): a PreToolUse hook that sees each Bash command after shell-style
splitting, so quote and backslash tricks that dodge text-matching deny rules (`-""-output=x`, `-\\-output=x`, ...)
are judged on the arguments git would really get.

ccx adds it only to the Claude sub-agents it starts in read mode (see `hook_settings`). Claude Code runs it in exec
form (`command` + `args`, no shell) with `onFailure: "block"`, so a crash, a missing interpreter or a timeout blocks
the call instead of letting it through (Claude Code docs, hooks page, "Exec form and shell form" and "Block the
action when a hook fails"; `onFailure` needs v2.1.295+; checked 2026-11-30 against Claude Code 2.1.316).

What it refuses, in read mode only:
- git: `--output` and every abbreviation of it (`--o`, `--out`, `--outp`, ...), wherever it sits; `--ext-diff` and
  `--textconv` (and their abbreviations), which run a configured program; `git format-patch` (writes files); git
  global `-c` / `--config-env` / `--exec-path=` / `-p` / `--paginate`; `GIT_*` and `PAGER` assignments (except a
  pager of `cat` or nothing).
- shell: output redirection to anything but /dev/null (`>`, `>>`, `&>`, `>|`, `<>`, `>&file`), here-documents,
  any `$` outside single quotes (variables, `$(...)`, `$'...'`), backticks, process substitution, brace lists
  (`{a,b}`), glob characters in a command name or in a git option, `xargs`, `env -S`.
- `sh|bash|... -c '<script>'` and `eval` are checked recursively; a shell with no visible script is refused.
- anything it cannot split (an unclosed quote, a trailing backslash) is refused.

Not covered (#682): repository config that runs programs on its own (`diff.external` without `--ext-diff`,
textconv drivers, `core.fsmonitor`). Other commands are left to the allow-list.

Standard library only and no package imports: Claude Code starts this file directly with ccx's own interpreter."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

GUARD_TIMEOUT_S = 30
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "busybox"}
# commands that never run their arguments: a word like `sh` after them is data, not a shell
PLAIN_COMMANDS = {"ls", "cat", "echo", "printf", "head", "tail", "wc", "grep", "rg", "pwd", "true", "false", "test"}
OUTPUT_OPS = {">", ">>", ">|", "&>", "&>>", "<>"}
DUP_OPS = {">&", "<&"}
INPUT_OPS = {"<", "<<<"}
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", ";;", ";&", ";;&", "\n"}
# longest first, so `&>>` wins over `&>` and `&`
OPERATORS = sorted({*OUTPUT_OPS, *DUP_OPS, *INPUT_OPS, *SEPARATORS, "<<", "<<-"} - {"\n"}, key=len, reverse=True)
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
# git's global options that take the next word as their value when written without `=`
GIT_GLOBAL_WITH_VALUE = {"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--list-cmds"}


class Refuse(Exception):
    """The command is refused; the message says why."""


class Word:
    __slots__ = ("text", "glob", "brace", "quoted")

    def __init__(self) -> None:
        self.text, self.glob, self.brace, self.quoted = "", False, False, False


def _lex(cmd: str) -> list[tuple[str, object]]:
    """Split a command line like a POSIX shell would before running it: ("word", Word) and ("op", str) tokens.
    Refuses what it cannot split statically."""
    out: list[tuple[str, object]] = []
    w: Word | None = None
    brace_open = brace_list = False    # an unquoted `{` in the current word; a `,` or `..` after it
    i, n = 0, len(cmd)

    def end() -> None:
        nonlocal w, brace_open, brace_list
        if w is not None:
            out.append(("word", w))
        w, brace_open, brace_list = None, False, False

    def cur() -> Word:
        nonlocal w
        if w is None:
            w = Word()
        return w

    while i < n:
        c = cmd[i]
        if c in " \t\r":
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
                i += 2                 # line continuation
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
                    raise Refuse("shell expansion inside double quotes ($ or `) is not allowed in read mode")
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
            op = next(o for o in OPERATORS if cmd.startswith(o, i))
            if op in OUTPUT_OPS | DUP_OPS | INPUT_OPS | {"<<", "<<-"} and w is not None \
                    and not w.quoted and w.text.isdigit():
                w = None               # `2>`: a file descriptor number, not a word
            end()
            if op in ("<<", "<<-"):
                raise Refuse("here-documents are not allowed in read mode")
            out.append(("op", op))
            i += len(op)
        else:
            word = cur()
            if c in "*?[":
                word.glob = True
            elif c == "{":
                brace_open, brace_list = True, False
            elif brace_open and (c == "," or cmd.startswith("..", i)):
                brace_list = True
            elif brace_open and c == "}":
                word.brace = word.brace or brace_list     # `{a,b}` / `{1..3}`; `@{u}..HEAD` is not a list
                brace_open = False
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


def _base(name: str) -> str:
    return re.split(r"[\\/]", name)[-1].lower()


def _check_assignment(w: Word) -> None:
    m = ASSIGN.match(w.text)
    if not m:
        return
    name, value = m.group(1), m.group(2)
    if name in ("GIT_PAGER", "PAGER") and value in ("", "cat"):
        return
    if name.startswith("GIT_") or name == "PAGER":
        raise Refuse(f"setting {name} is not allowed in read mode (it can make git run a program or write)")


def _check_git(args: list[Word]) -> None:
    k = 0
    while k < len(args):                             # git's own options, before the subcommand
        a = args[k].text
        if not a.startswith("-"):
            break
        if a.startswith("-c") or a.startswith("--config-env"):
            raise Refuse("git -c / --config-env is not allowed in read mode")
        if a.startswith("--exec-path="):
            raise Refuse("git --exec-path=<dir> is not allowed in read mode")
        if a in ("-p", "--paginate"):
            raise Refuse("git -p / --paginate is not allowed in read mode (the pager is a program)")
        k += 2 if a in GIT_GLOBAL_WITH_VALUE else 1
    if k < len(args) and args[k].text == "format-patch":
        raise Refuse("git format-patch writes files; not allowed in read mode")
    for w in args[k:]:
        a = w.text
        if a.startswith("-") and w.glob:
            raise Refuse(f"glob characters in a git option ({a}) are not allowed in read mode")
        if not a.startswith("--"):
            continue
        name = a[2:].split("=", 1)[0].lower()
        if name and "output".startswith(name):
            raise Refuse(f"git {a.split('=', 1)[0]} is --output, which writes a file; not allowed in read mode")
        if len(name) >= 3 and "ext-diff".startswith(name):
            raise Refuse("git --ext-diff runs a configured program; not allowed in read mode")
        if len(name) >= 5 and "textconv".startswith(name):
            raise Refuse("git --textconv runs a configured program; not allowed in read mode")


def _check_simple(words: list[Word], depth: int) -> None:
    for w in words:
        if w.brace:
            raise Refuse(f"brace expansion ({w.text}) is not allowed in read mode")
        _check_assignment(w)
    rest = list(words)
    while rest and ASSIGN.match(rest[0].text):
        rest.pop(0)
    if not rest:
        return
    if rest[0].glob:
        raise Refuse(f"glob characters in a command name ({rest[0].text}) are not allowed in read mode")
    names = [_base(w.text) for w in rest]
    # A plain reader (`ls sh`) only gets the git scan below; any other command is scanned for wrapped shells,
    # eval, xargs and env -S anywhere, since `sudo -u x bash -c ...` hides the real command name.
    plain = names[0] in PLAIN_COMMANDS
    if not plain and "xargs" in names:
        raise Refuse("xargs is not allowed in read mode (its arguments cannot be checked)")
    if not plain and "env" in names:
        after = rest[names.index("env") + 1:]
        if any(w.text in ("-S", "--split-string") or w.text.startswith(("-S", "--split-string=")) for w in after):
            raise Refuse("env -S is not allowed in read mode")
    for j, name in enumerate(names):
        if plain and name not in ("git", "git.exe"):
            continue
        if name == "eval":
            check(" ".join(w.text for w in rest[j + 1:]), depth + 1)
            return
        if name in SHELLS or (name.endswith(".exe") and name[:-4] in SHELLS):
            opts = rest[j + 1:]
            for m, w in enumerate(opts):
                if w.text.startswith("-") and not w.text.startswith("--") and "c" in w.text[1:]:
                    if m + 1 >= len(opts):
                        raise Refuse("cannot parse: shell -c without a script")
                    check(opts[m + 1].text, depth + 1)
                    return
            raise Refuse(f"running {name} without a visible -c script is not allowed in read mode")
        if name in ("git", "git.exe"):
            _check_git(rest[j + 1:])
            return


def check(cmd: str, depth: int = 0) -> str | None:
    """None when the command may run in read mode, else the reason it may not. Never raises."""
    try:
        if depth > 8:
            raise Refuse("cannot parse: shell nesting too deep")
        for words in _commands(_lex(cmd)):
            _check_simple(words, depth)
        return None
    except Refuse as e:
        if depth:
            raise
        return str(e)
    except Exception as e:                             # noqa: BLE001 - a bug here must refuse, not allow
        if depth:
            raise Refuse(f"cannot parse: {type(e).__name__}") from e
        return f"cannot parse: {type(e).__name__}"


def hook_settings() -> dict:
    """The `hooks` block ccx merges into a read-mode Claude sub-agent's --settings."""
    return {"PreToolUse": [{"matcher": "Bash", "hooks": [{
        "type": "command", "command": sys.executable, "args": ["-I", str(Path(__file__).resolve())],
        "timeout": GUARD_TIMEOUT_S, "onFailure": "block"}]}]}


def main() -> int:
    """Hook entry: the tool call as JSON on stdin; exit 2 with the reason on stderr refuses it, exit 0 lets the
    normal permission rules decide."""
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        if data.get("tool_name") != "Bash":
            return 0
        command = (data.get("tool_input") or {}).get("command")
        reason = check(command) if isinstance(command, str) else "cannot parse: no command"
    except Exception as e:                             # noqa: BLE001
        reason = f"cannot read the tool call: {type(e).__name__}"
    if reason:
        sys.stderr.write(f"ccx read mode refused this command: {reason}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
