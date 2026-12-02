"""Read-mode guard for Claude sub-agents (#706): a PreToolUse hook that sees each Bash command after splitting it by
bash's rules, so quote and backslash tricks that dodge text-matching deny rules (`-""-output=x`, `-\\-output=x`, ...)
are judged on the arguments git would really get.

ccx adds it only to the Claude sub-agents it starts in read mode (see `hook_settings`). Claude Code runs it in exec
form (`command` + `args`, no shell) with `onFailure: "block"`, so a crash, a missing interpreter or a timeout blocks
the call instead of letting it through (Claude Code docs, hooks page, "Exec form and shell form" and "Block the
action when a hook fails"; `onFailure` needs v2.1.295+; checked 2026-11-30 against Claude Code 2.1.316).

The splitting follows bash (Claude Code's Bash tool runs Git Bash on Windows, and on macOS/Linux follows the user's
shell, which may be zsh with options from ~/.zshrc); zsh-only syntax is not modelled, it is kept out by what is
allowed: a git word may hold only a short list of unquoted characters, and `(` and `#` are refused where zsh and bash
read them differently. Everything is an allow-list; nothing is a list of known tricks:
- a command word must be bare `git`, one of `READERS` (external tools with no option that writes or runs anything;
  no shell builtins, since `printf -v` / `test -v` evaluate array subscripts), or the run's exact acceptance command
  (passed as `--allow <command>`);
- git: only the global options in `GIT_GLOBAL`, only the subcommands in `GIT_SUBCOMMANDS`, and for each only the
  options listed for it, spelled in full (`--op`, `--outp` and every other abbreviation are refused because they are
  not in a list); values of `--format` / `--pretty` may not ask for a signature (`%G`);
- no unquoted `*`, `?`, `[` anywhere in a git command (a file named `--output=x` would expand into an option), and
  an unquoted word of a git command may hold only `[A-Za-z0-9._/:=,+%@-]` and non-ASCII letters, plus: `^` and `~` in
  the middle of a word that does not start with `-` (`HEAD^`, `HEAD~2`; a word starting with `-` is an option, and
  `--format=%^y` would let zsh pick a file called `--format=%G?`), `~` at the start only as `~` or `~/...`, and
  `{...}` only right after `@` or `^` (`@{u}`, `HEAD^{commit}`). Everything else (`!`, `<`, a leading `^` or `=`, ...)
  must be quoted. zsh reads these as patterns that can match a name starting with `-` (a file called `--output=x`
  becomes an option), most of them only with options such as `EXTENDED_GLOB` that a user's ~/.zshrc may set;
- an unquoted `&` that runs a command in the background is refused (`&&`, `&>`, `>&`, `|&` are judged as before): the
  command would go on running after the check and after the execution test's last look at the tree;
- an unquoted `(` after the first word of a command or after a redirection is refused (a subshell there is never
  needed; in zsh it is a glob group), and so is a `#`: inside a word, and also one that starts a comment which has any text after it (zsh
  takes the `#` after a `(...)` group as an ordinary character, so the "comment" would be commands bash never sees).
  This applies to the readers too, whose other arguments are not restricted. Measured on Ubuntu and macOS CI (zsh
  5.9, #706, #780); only what the execution test's corpus contains is covered;
- no environment assignment except `GIT_PAGER=cat` / `PAGER=cat` (or empty);
- no output redirection except to /dev/null, no here-documents, no `$` outside single quotes, backticks, process
  substitution, brace expansion (nested too), C0 control characters other than tab and newline; anything it cannot
  split (an unclosed quote, a trailing backslash) is refused.

Repository config that runs programs by itself (#682, #747) is handled in two places, because the hook sees only the
command line: (1) `git_guard_env` gives the sub-agent's process environment `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` /
`GIT_CONFIG_VALUE_n` entries, which outrank the repository's own config (`core.fsmonitor`, `core.hooksPath` for the
hooks `git status` / `git diff` run when they refresh the index, `log.showSignature`, every `gpg.*.program`), plus
`GIT_OPTIONAL_LOCKS=0` (that keeps `git status` from rewriting the index; `git diff` rewrites it anyway),
`diff.submodule=short`, `protocol.allow=never` and `GIT_NO_LAZY_FETCH=1` (a partial clone's automatic fetch of a missing
object runs `remote.<name>.uploadpack` / `core.sshCommand`); (2) `diff.external` and `diff.<name>.textconv` cannot be switched off from the environment
(measured: an empty or `false` value makes git try to run it) and their names are not known in advance, so `git diff`
must carry `--no-ext-diff --no-textconv`, `git show` / `git blame` / a `git log` that prints a patch must carry
`--no-textconv`, and `--pretty` / `--format` take only a built-in name or a literal format (a `pretty.<name>` alias
from the repo config can expand to `%G?`); `git status` takes no `-v` / `--verbose` (it prints the staged diff through
textconv and takes no `--no-textconv`). `filter.<name>.clean` / `.process` drivers (#765) are run by `git status`,
`git diff`, `git blame`, `git ls-files -m` for any file with a `filter=` attribute (from `.gitattributes`,
`.git/info/attributes` or `core.attributesFile`) whose stat does not match the index. Their names are not known when
the hook runs, so ccx reads them from the repository-level git config of the folder and of its submodules and nested
repositories before the run (ccx/gitfilters.py) and `git_guard_env` switches each one off by name; when they cannot be
read or written into an entry, the run does not start (run.json `read_git_filters` says why).

Standard library only and no package imports: Claude Code starts this file directly with ccx's own interpreter."""
from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

GUARD_TIMEOUT_S = 30
MIN_CLAUDE_VERSION = (2, 1, 295)          # `onFailure` on command hooks (Claude Code hooks docs)
# External readers (coreutils), each checked for an option that writes a file or runs a program; none has one:
#   ls   - lists; no option writes or executes (GNU ls --help)
#   cat  - prints files; only formatting options
#   head - prints the first lines; -n/-c/-q/-v/-z only
#   tail - prints the last lines; -f/-F only follow (block until the timeout), nothing writes
#   wc   - counts; --files0-from reads a list of names, nothing writes
# Shell builtins (printf, test, [, cd, echo, pwd, ...) are left out on purpose: bash evaluates array subscripts in
# `printf -v` / `test -v`, which runs `$(...)` hidden inside single quotes. grep, sort, find, rg, xargs are left out
# too (the Grep and Glob tools cover searching; sort -o, find -exec/-delete/-fprint, rg --pre write or run).
READERS = {"ls", "cat", "head", "tail", "wc"}
GIT_NAMES = {"git", "git.exe"}
# git's own options before the subcommand: these only, exact. Everything else is refused, notably -c, --config-env,
# -C, --git-dir, --work-tree, --namespace, --exec-path, --attr-source, --shallow-file, -p/--paginate: some take the
# next word as their value (`git --attr-source log config ...` runs `git config`), others point git at another
# repository or config.
GIT_GLOBAL = {"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs", "--glob-pathspecs",
              "--noglob-pathspecs", "--icase-pathspecs"}
# Options shared by the commands that print a diff (diff, log, show). Not here on purpose: --output, --ext-diff,
# --textconv, --no-index, -O<orderfile>, --color-moved and anything that reads another file or runs a program.
_DIFF_FLAGS = {"-p", "-u", "--patch", "-s", "--no-patch", "--raw", "--stat", "--numstat", "--shortstat",
               "--name-only", "--name-status", "--summary", "--patch-with-stat", "--patch-with-raw", "--no-color",
               "--color", "--word-diff", "-w", "--ignore-all-space", "-b", "--ignore-space-change",
               "--ignore-blank-lines", "--ignore-space-at-eol", "--no-ext-diff", "--no-textconv", "--minimal",
               "--patience", "--histogram", "-M", "--find-renames", "--no-renames", "--full-index", "--abbrev",
               "--no-abbrev", "-R", "--function-context", "-W", "--dirstat", "--check", "--compact-summary",
               "--relative", "--no-relative", "--text", "-a", "-z"}
_DIFF_VALUED = {"--color": {"always", "never", "auto"}, "--word-diff": {"plain", "color", "porcelain", "none"},
                "--diff-filter": None, "--stat": None, "--unified": None, "--abbrev": None, "--find-renames": None,
                "--dirstat": None, "--relative": None, "--inter-hunk-context": None}
_LOG_FLAGS = {"--oneline", "--graph", "--decorate", "--no-decorate", "--all", "--reverse", "-i",
              "--regexp-ignore-case", "--abbrev-commit", "--no-abbrev-commit", "--no-merges", "--merges",
              "--first-parent", "--follow", "--name-only", "--left-right", "--date-order", "--topo-order",
              "--author-date-order", "--full-history", "--simplify-merges", "--boundary", "--no-walk", "-E",
              "--extended-regexp", "-F", "--fixed-strings", "--all-match", "--invert-grep", "--cc", "-m",
              "--no-notes", "--source", "--parents", "--children", "--relative-date", "--use-mailmap"}
_LOG_VALUED = {"--max-count": None, "--skip": None, "--since": None, "--until": None, "--after": None,
               "--before": None, "--author": None, "--committer": None, "--grep": None, "--format": None,
               "--pretty": None, "--date": None, "--decorate": {"short", "full", "auto", "no"}, "--branches": None,
               "--tags": None, "--remotes": None}
# separate-word values (`-n 5`): the next word is the value; it may not start with "-"
_SEPARATE = {"log": {"-n"}, "show": {"-n"}, "blame": {"-L"}}
# stuck short values: -n5, -U3, -L10,20, -<n> (log)
_STUCK = {"log": ("-n", "-U"), "show": ("-n", "-U"), "diff": ("-U",), "blame": ("-L",)}
GIT_SUBCOMMANDS: dict[str, tuple[set, dict]] = {
    "status": ({"-s", "--short", "-b", "--branch", "--porcelain", "--long", "-u", "-uno", "-unormal", "-uall",
                "--ignored", "-z", "--show-stash", "--ahead-behind", "--no-ahead-behind"},
               {"--porcelain": {"v1", "v2"}, "--untracked-files": {"no", "normal", "all"},
                "--ignored": {"traditional", "no", "matching"}}),
    "diff": (_DIFF_FLAGS | {"--cached", "--staged", "--merge-base", "--exit-code", "--quiet"}, dict(_DIFF_VALUED)),
    "log": (_DIFF_FLAGS | _LOG_FLAGS, {**_DIFF_VALUED, **_LOG_VALUED}),
    "show": (_DIFF_FLAGS | _LOG_FLAGS, {**_DIFF_VALUED, **_LOG_VALUED}),
    "blame": ({"-w", "-M", "-C", "-e", "--show-email", "-s", "-l", "-t", "-f", "--show-name", "-n",
               "--show-number", "--porcelain", "--line-porcelain", "--root", "--show-stats", "--no-textconv"},
              {"--date": None, "--abbrev": None}),
    "ls-files": ({"-c", "--cached", "-m", "--modified", "-o", "--others", "-d", "--deleted", "-i", "--ignored",
                  "--exclude-standard", "-s", "--stage", "-z", "--full-name", "--error-unmatch", "--directory",
                  "--no-empty-directory", "-t", "-v", "--deduplicate", "--eol"}, {"--abbrev": None}),
    "rev-parse": ({"--short", "--abbrev-ref", "--show-toplevel", "--git-dir", "--git-common-dir",
                   "--is-inside-work-tree", "--is-inside-git-dir", "--is-bare-repository", "--verify", "-q",
                   "--quiet", "--symbolic", "--symbolic-full-name", "--show-prefix", "--show-cdup",
                   "--absolute-git-dir"},
                  {"--short": None, "--abbrev-ref": {"strict", "loose"}}),
}
# `--pretty=<name>` / `--format=<name>`: a `pretty.<name>` alias in the repo config can expand to `%G?` and run gpg
# (#747), so only these built-in names or a literal format (`format:`, `tformat:`, anything containing `%`, which git
# reads as `tformat:`) pass. `%G` in a literal format is refused separately.
PRETTY_BUILTIN = {"oneline", "short", "medium", "full", "fuller", "reference", "raw", "email"}
# options that make `git log` print a patch (measured on git 2.54: each one ran a textconv driver without --no-textconv)
_LOG_PATCH = {"-p", "-u", "--patch", "--patch-with-stat", "--patch-with-raw", "--cc"}
OUTPUT_OPS = {">", ">>", ">|", "&>", "&>>", "<>"}
DUP_OPS = {">&", "<&"}
INPUT_OPS = {"<", "<<<"}
SEPARATORS = {";", "&", "&&", "||", "|", "|&", "(", ")", ";;", ";&", ";;&", "\n"}
# longest first, so `&>>` wins over `&>` and `&`
OPERATORS = sorted({*OUTPUT_OPS, *DUP_OPS, *INPUT_OPS, *SEPARATORS, "<<", "<<-"} - {"\n"}, key=len, reverse=True)
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.S)
SAFE_ASSIGNMENTS = {"GIT_PAGER=cat", "GIT_PAGER=", "PAGER=cat", "PAGER="}
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class Refuse(Exception):
    """The command is refused; the message says why."""


class Word:
    __slots__ = ("text", "glob", "brace", "quoted", "raw_assign", "bad")

    def __init__(self) -> None:
        self.text, self.glob, self.brace, self.quoted = "", False, False, False
        self.bad = None                    # the first unquoted character a git word may not hold (see `_unquoted_ok`)
        self.raw_assign = None             # True when the word starts `NAME=` with NAME unquoted (a real assignment)


SAFE_CHARS = "._/:,+%@-"                   # besides letters and digits; see the module docstring


def _unquoted_ok(c: str, word: Word, nxt: str, depth: int) -> bool:
    """May this unquoted character be part of a git word (`word.text` is what came before it)?"""
    if c.isalnum() or c in SAFE_CHARS:
        return True
    if c == "=":
        return bool(word.text)             # a word-initial `=cmd` is zsh's path expansion
    if c in "^~":
        if word.text:
            return word.text[0] != "-"
        return c == "~" and nxt in ("", "/", " ", "\t", "\n", ";", "&", "|", ")", "<", ">")
    if c == "{":
        return word.text[-1:] in ("@", "^")
    if c == "}":
        return depth > 0
    return False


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
            j = n if j < 0 else j
            if cmd[i + 1:j].strip():
                raise Refuse("a comment with text after the `#` is not allowed in read mode (zsh may read what "
                             "follows as commands); drop the comment")
            i = j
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
            if c == "<" and re.match(r"<\d*-\d*>", cmd[i:]):
                raise Refuse("an unquoted `<N-M>` is zsh's numeric glob, not a redirection, and is not allowed in "
                             "read mode; put it in single quotes")
            if c == "(" and w is not None:
                # `f()` with no space, zsh `=(...)` / `*(e:...)`. A spaced `f () ( ... )` is not refused here: it
                # splits into ordinary commands, and the body is checked like any other command
                raise Refuse("a `(` stuck to a word (`f()`, zsh `=(...)`) is not allowed in read mode")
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
            if c == "#":
                raise Refuse("an unquoted `#` inside a word is not allowed in read mode (zsh with extendedglob reads it "
                             "as a pattern); put the word in single quotes")
            if word.bad is None and not _unquoted_ok(c, word, cmd[i + 1:i + 2], depth):
                word.bad = c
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
    redirected = False                               # a redirection already came in this command
    k = 0
    while k < len(tokens):
        kind, val = tokens[k]
        if kind == "op" and val in SEPARATORS:
            if val == "&":
                raise Refuse("running a command in the background (an unquoted `&`) is not allowed in read mode: "
                             "nothing here needs it, and a command left running after the check is one it did not see")
            if val == "(" and (cmds[-1] or redirected):
                raise Refuse("an unquoted `(` after a word is not allowed in read mode (zsh reads it as a glob group, "
                             "and what follows may not be what it looks like); put the word in single quotes")
            cmds.append([])
            redirected = False
        elif kind == "op":
            redirected = True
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


def _require_no_program_flags(sub: str, opts: list[str]) -> None:
    """#682: `diff.external` and `diff.<name>.textconv` in the repo's own config run programs, and neither can be
    switched off from the environment (measured: an empty or `false` value makes git try to run it; the driver names
    are not known in advance). The only switch is the option, so the command must carry it. `git diff` also runs
    `diff.<name>.command`, which `--no-ext-diff` stops (measured)."""
    need: list[str] = []
    if sub == "diff":
        need = ["--no-ext-diff", "--no-textconv"]
    elif sub in ("show", "blame"):
        need = ["--no-textconv"]
    elif sub == "log" and any(o in _LOG_PATCH or o.startswith(("--unified", "-U")) for o in opts):
        need = ["--no-textconv"]
    missing = [o for o in need if o not in opts]
    if missing and sub in ("show", "blame"):
        # neither is in the default read permissions (`git status|diff|log` only), so a retry with the option would be
        # refused by the permissions: point at the Read tool; the option stays the way for a run that allows them
        raise Refuse(f"git {sub} is not in the default read-mode permissions and can run the repository's own "
                     f"`diff.<name>.textconv` program; to see a file's content use the Read tool. If your read "
                     f"permissions do allow it, write `git {sub} {' '.join(need)} ...`")
    if missing:
        raise Refuse(f"git {sub} must be written with {' '.join(missing)} in read mode: the repository's own config "
                     "can name a program (`diff.external`, `diff.<name>.textconv`) that this command would run. "
                     f"For example `git {sub} {' '.join(need)} ...`")


def _check_git(args: list[Word]) -> None:
    for w in args:
        if w.glob:
            raise Refuse(f"unquoted glob characters in a git argument ({w.text}) are not allowed in read mode; "
                         "quote the pattern and let git match it")
        if w.bad is not None:
            hint = ("; zsh reads a leading `^` as a pattern: quote it ('^main') or write main..feature"
                    if w.bad == "^" and w.text.startswith("^") else "; put the word in single quotes")
            raise Refuse(f"the unquoted character {w.bad!r} in a git argument ({w.text}) is not allowed in read mode "
                         f"(only letters, digits and . _ / : = , + % @ - are, plus ^ and ~ inside a word that does "
                         f"not start with -, ~/ at the start, and {{...}} after @ or ^){hint}")
    k = 0
    while k < len(args) and args[k].text.startswith("-"):     # git's own options, before the subcommand
        if args[k].text not in GIT_GLOBAL:
            raise Refuse(f"git option {args[k].text} is not allowed in read mode")
        k += 1
    if k >= len(args):
        raise Refuse("git without a subcommand is not allowed in read mode")
    sub = args[k].text
    if sub not in GIT_SUBCOMMANDS:
        raise Refuse(f"git {sub} is not allowed in read mode (allowed: {', '.join(sorted(GIT_SUBCOMMANDS))})")
    flags, valued = GIT_SUBCOMMANDS[sub]
    separate, stuck = _SEPARATE.get(sub, set()), _STUCK.get(sub, ())
    rest = args[k + 1:]
    stop = next((j for j, w in enumerate(rest) if w.text == "--"), len(rest))     # options end at `--`
    i = 0
    while i < len(rest):
        w = rest[i]
        a = w.text
        i += 1
        if a == "--":
            break                                    # the rest are paths: git does not read them as options
        if not a.startswith("-") or a == "-":
            continue                                 # a revision or a path
        if a in flags:
            continue
        if a in separate:
            if i >= len(rest) or rest[i].text.startswith("-"):
                raise Refuse(f"git {sub} {a} needs a value that does not start with '-'")
            i += 1
            continue
        if sub in ("log", "show") and re.fullmatch(r"-\d+", a):
            continue                                 # log -5
        if any(a.startswith(p) and len(a) > len(p) and re.fullmatch(r"[\d,:+^$/a-zA-Z_.-]+", a[len(p):])
               for p in stuck) and not a.startswith("--"):
            continue                                 # -n5, -U3, -L10,20
        if a.startswith("--") and "=" in a:
            name, value = a.split("=", 1)
            if name in valued:
                allowed = valued[name]
                if allowed is not None and value not in allowed:
                    raise Refuse(f"git {sub} {name}={value} is not allowed in read mode")
                if name in ("--format", "--pretty"):
                    if "%G" in value:
                        raise Refuse("a git format asking for a signature (%G) runs gpg; not allowed in read mode")
                    if not (value in PRETTY_BUILTIN or value.startswith(("format:", "tformat:")) or "%" in value):
                        raise Refuse(f"git {sub} {name}={value}: a name that is not built in is looked up in the "
                                     "repository's own config (`pretty.<name>`), which can expand to a signature "
                                     f"format and run gpg; use one of {', '.join(sorted(PRETTY_BUILTIN))} or "
                                     f"`{name}=format:<placeholders>`")
                continue
        raise Refuse(f"git {sub} option {a} is not allowed in read mode (only listed options, spelled in full)")
    _require_no_program_flags(sub, [w.text for w in rest[:stop]])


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
    if name not in READERS:                   # a reader never runs or writes through its arguments
        raise Refuse(f"`{head.text}` is not a read-only command ccx allows in read mode")


# appended to every refusal, so the sub-agent knows what still works
HINT = ("To search or read files use the Grep, Glob and Read tools; write one git call per command, "
        "without cd.")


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
        return f"{e}. {HINT}"
    except Exception as e:                           # noqa: BLE001 - a bug here must refuse, not allow
        return f"cannot parse: {type(e).__name__}. {HINT}"


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


_CONFIG_KEY = re.compile(r"[A-Za-z][A-Za-z0-9-]*(\.[^\x00-\x1f=]+)?\.[A-Za-z][A-Za-z0-9-]*\Z")


def parse_config_parameters(text: str) -> tuple[list[tuple[str, str]], int]:
    r"""The settings in a `GIT_CONFIG_PARAMETERS` value (what `git -c key=value` leaves in the environment) as
    (key, value) pairs in order, and how many entries could not be used. Two forms exist, both shell-quoted words
    separated by spaces: `'key=value'` (older git) and `'key'='value'` (newer; `'key'` or `'key'=` for no value).
    shlex reads both the same way (`'it'\''s'` is `it's`). A key without a value is `true`, as for `git -c key`. An
    entry whose key git would not accept (it would make every git command fail) is dropped, and so is a value that
    cannot be split at all (counted as one)."""
    import shlex
    text = text or ""
    # raw words first: a quoted segment, a backslash-escaped quote, or any other non-blank character, run together
    raw = re.findall(r"(?:'[^']*'|\\.|[^\s'\\])+", text)
    if re.sub(r"\s+", "", "".join(raw)) != re.sub(r"\s+", "", text):
        return [], 1                                  # a quote that never closes, a trailing backslash
    pairs: list[tuple[str, str]] = []
    dropped = 0
    for word in raw:
        no_value = word.endswith("=")                    # `'key'=` is a key with no value (`'key'=''` is an empty one)
        try:
            parts = shlex.split(word[:-1] if no_value else word, posix=True)
        except ValueError:
            dropped += 1
            continue
        if len(parts) != 1:
            dropped += 1
            continue
        key, eq, value = parts[0].partition("=")
        if no_value:
            key, eq, value = parts[0], "", ""
        if not _CONFIG_KEY.match(key) or "\x00" in value:
            dropped += 1
            continue
        pairs.append((key, value if eq else "true"))
    return pairs, dropped


def git_guard_env(base: Mapping[str, str], scratch: Path, filter_names: Sequence[str] = ()) -> dict[str, str]:
    """#682 / #747: environment entries for a read-mode sub-agent that switch off the repository-config keys that run
    programs on their own. git reads `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` after the
    repository's `.git/config`, so these win (measured on git 2.54, one repo per key). `base`: the environment the
    child would otherwise get; its own entries stay and ours come after them. `scratch`: a folder ccx owns, for the
    two paths that must name nothing (an empty hooks folder, a program that does not exist: git then reports the
    signature as unverifiable instead of running anything).

    `GIT_CONFIG_PARAMETERS` (what `git -c` writes) outranks all of these (measured), so it may not stay in the child's
    environment (ccx/delegate.py removes it). The caller's own settings in it are kept: they become entries after the
    ones `base` already has and before ours (`parse_config_parameters`; what cannot be parsed is dropped, and
    delegate.py notes how many in run.json `read_git_env`).

    `filter_names` (#765): the filter drivers the repository's own config defines (ccx/gitfilters.py reads them before
    the run). For each name, `clean`, `smudge` and `process` become empty and `required` false: git then runs nothing
    for a `filter=<name>` attribute (measured on 2.54; with `required=true` left as the repo has it, an empty program
    makes every command fail). The names are not known when the hook runs, which is why this is done by name.

    Not here, and why: `diff.external` and `diff.<name>.textconv` (no value turns them off, see
    `_require_no_program_flags`)."""
    no_hooks = scratch / "no-hooks"
    no_hooks.mkdir(parents=True, exist_ok=True)
    no_gpg = str(scratch / "no-gpg" / "gpg").replace("\\", "/")
    pairs = [("core.fsmonitor", "false"), ("core.hooksPath", str(no_hooks).replace("\\", "/")),
             ("log.showSignature", "false"), ("gpg.program", no_gpg), ("gpg.openpgp.program", no_gpg),
             ("gpg.x509.program", no_gpg), ("gpg.ssh.program", no_gpg),
             # `diff.submodule=diff` in the repo config makes `git diff` / `git log -p` / `git show` start a process in
             # the submodule, which does not get --no-textconv (measured)
             ("diff.submodule", "short"),
             ]
    try:
        have = max(0, int(str(base.get("GIT_CONFIG_COUNT", "0")).strip() or 0))
    except ValueError:
        have = 0
    kept, _dropped = parse_config_parameters(next((v for k, v in base.items() if k.upper() == "GIT_CONFIG_PARAMETERS"),
                                                  ""))
    for name in filter_names:
        pairs += [(f"filter.{name}.clean", ""), (f"filter.{name}.smudge", ""), (f"filter.{name}.process", ""),
                  (f"filter.{name}.required", "false")]
    pairs = kept + pairs
    # A partial clone fetches a missing object by itself, which runs `remote.<name>.uploadpack`, `ext::` addresses,
    # `core.sshCommand`, `core.gitProxy`. GIT_NO_LAZY_FETCH=1 stops that (git 2.45+; measured). Before 2.45 the only
    # switch is GIT_ALLOW_PROTOCOL=none, which overrides every `protocol.*` config key (git docs; measured on 2.54 with
    # the variable alone, not on an older git). A `protocol.allow=never` entry is not enough: the repo config's own
    # `protocol.<name>.allow=always` outranks it (measured).
    out = {"GIT_CONFIG_COUNT": str(have + len(pairs)), "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1",
           "GIT_ALLOW_PROTOCOL": "none"}
    for n, (key, value) in enumerate(pairs, start=have):
        out[f"GIT_CONFIG_KEY_{n}"], out[f"GIT_CONFIG_VALUE_{n}"] = key, value
    return out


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
        if not reason.endswith(HINT):
            reason = f"{reason}. {HINT}"
        sys.stderr.write(f"ccx read mode refused this command: {reason}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
