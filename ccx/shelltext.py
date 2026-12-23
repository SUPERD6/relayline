"""A shell command as text: which characters the shell takes as code, and its own variables written out.

Whether a command was for bash or PowerShell is not told, and the two part ways over a backslash and a backtick. So what
is said here holds in both, or nothing is said (None, or the command as it was): the callers then take it as not known."""
from __future__ import annotations

import re

_DOC = re.compile(r"<<-?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\([\w.-]+)|([\w.-]+))")
_END = re.compile(r"&&|\|\||\|&|(?<![<>])&(?!>)|[;\n|]")            # between two commands; not the & of `2>&1`, `&>`
_LIT = r"""("[^"\n]*"|'[^'\n]*'|(?:\$\((?:pwd|git rev-parse --show-toplevel)\))?[^\s"';&|<>(),]*)"""
_LET = re.compile(r"\s*(?:export\s+|readonly\s+)?([A-Za-z_]\w*)=" + _LIT + r"\s*")
_PS_LET = re.compile(r"\s*\$((?:env:)?[A-Za-z_]\w*)\s*=\s*" + r"""("[^"\n]*"|'[^'\n]*')\s*""", re.I)
# from here on a command may run more than once, or not at all, or set what is not seen here
_BLOCK = re.compile(r"(?<![\w$./-])(?:if|then|else|elif|for|foreach|while|until|do|case|select|switch|function|try|catch|trap)"
                    r"(?![\w./=-])|(?<!\$)\{|\(\)", re.I)
_HIDES = re.compile(r"(?<![\w$./-])(?:eval|read|mapfile|readarray|getopts|let|source|iex|Invoke-Expression|(?:Set|New|Clear|Remove)-Variable|sv)"
                    r"(?![\w./=-])|(?:^|[;&|\n({!]|\b(?:then|else|do|time|if|elif|while|until|command|builtin))\s*\.\s"
                    r"|\b(?:export|declare|typeset|local|readonly|set)\b[^;&|\n]*\$\(", re.I)
_ENV = re.compile(r"[;&|\n(]?\s*(?:source|\.)\s+[\"']?[^\s\"';&|]*(?:\bactivate(?:\.\w+)?|/nvm\.sh)[\"']?(?=\s|[;&|]|$)")   # sets none of its own
_START = re.compile(r"^(?:~|\$HOME|\$\{HOME\}|\$(?:TMPDIR|TEMP|TMP)|\$\{(?:TMPDIR|TEMP|TMP)\}|\$PWD|\$\{PWD\}|\$\(pwd\)"
                    r"|\$\(git rev-parse --show-toplevel\)|(?i:\$env:(?:USERPROFILE|TEMP|TMP)))(?=$|[\\/])")


def _how(said: str) -> str | None:
    """One letter for each character: " " code, "(" code inside `( )` or `$( )`, "q" in double quotes, "s" in single
    ones, "d" the text of a here-document that is taken as it stands, "e" of one with its variables put in, "#" a comment.
    A separator behind the shell's escape counts as inside. None when that cannot be told for certain."""
    bash = _marks(said, "\\")
    return bash if bash is not None and bash == _marks(said, "`") else None


def _marks(said: str, escape: str) -> str | None:
    out, inside, docs, i, n = [], [], [], 0, len(said)

    def take(k: int, mark: str = "") -> None:
        nonlocal i
        out.append((mark or ("(" if inside else " ")) * (min(i + k, n) - i))
        i += k
    while i < n:
        c, q = said[i], inside[-1] if inside else ""
        if q == "'":
            if c == "'":
                inside.pop()
            take(1, "s")
        elif c == escape:
            take(2, "q" if q == '"' else "(" if said[i + 1:i + 2] in (*";&|\n",) else "")
        elif c == "`":                                  # a command of its own in bash
            return None
        elif q == '"':
            if c == '"':
                inside.pop()
                take(1, "q")
            elif said.startswith("$(", i):
                inside.append("(")
                take(2)
            else:
                take(1, "q")
        elif c == "@" and said[i + 1:i + 2] in ("'", '"') and said[i + 2:i + 3] == "\n":       # PowerShell's @' ... '@
            end = said.find(f"\n{said[i + 1]}@", i + 2)
            if end < 0:
                return None
            take(end + 3 - i, "s" if said[i + 1] == "'" else "d")
        elif c in "'\"":
            inside.append(c)
            take(1, "s" if c == "'" else "q")
        elif c == "(":
            inside.append(c)
            take(1)
        elif c == ")":
            if not inside:                              # `case` has one alone
                return None
            take(1)
            inside.pop()
        elif c == "#" and (not i or said[i - 1] in " \t\n;&|("):
            end = said.find("\n", i)
            take((end if end >= 0 else n) - i, "#")
        elif said.startswith("<<<", i):
            take(3)
        elif said.startswith("<<", i):
            if not (m := _DOC.match(said, i)):
                return None
            docs.append((m[1] or m[2] or m[3] or m[4], "e" if m[4] else "d"))
            take(m.end() - i)
        elif c == "\n" and docs:
            take(1)
            for word, mark in docs:
                end = re.compile(r"^\t*" + re.escape(word) + "$", re.M).search(said, i)
                if not end or mark == "e" and re.search(r"\$\(|`", said[i:end.start()]):     # a command in it
                    return None
                take(end.end() - i, mark)
            docs = []
        else:
            take(1)
    return None if inside or docs else "".join(out)


def _commands(said: str, how: str) -> list[tuple[int, int, str, str]]:
    """(start, end, what stands before it, what after it) of each simple command outside any brackets; `how` is
    `_how(said)`."""
    out, at, before = [], 0, ""
    for m in _END.finditer(said):
        if how[m.start()] == " ":
            if m[0] != "\n" or before in ("", ";", "&", "\n") or _code(said[at:m.start()], how[at:m.start()]).strip():
                out.append((at, m.start(), before, m[0]))
                before = m[0]                           # else a line that ends in `&&` goes on in the next
            at = m.end()
    return [*out, (at, len(said), before, "")]


def filled(said: str) -> str:
    """The command with each variable that it gives a fixed value itself, once and for certain, written out where it is
    used after that. One set twice, in a loop or on a condition, or to what another command prints, stays as it is."""
    how = _how(said) if "$" in said else None
    if how is None or not all(_ENV.match(said, m.start()) for m in _HIDES.finditer(_code(said, how))):
        return said
    known: dict[str, tuple[str, int, int]] = {}     # the name ("$" before one of PowerShell's) -> its value, from
    parts = _commands(said, how)                    # where to where it is certain
    for i, (start, end, before, after) in enumerate(parts):
        if before not in ("", ";", "\n", "&&") or after not in ("", ";", "\n", "&&"):
            continue
        part = said[start:end]
        m = _LET.fullmatch(part) or _PS_LET.fullmatch(part)
        if not m or _BLOCK.search(_code(said[:start], how[:start])):
            continue
        ps, name = m.re is _PS_LET, m[1]
        value = _value(_put(m[2], how[start + m.start(2):start + m.end(2)], known, start), ps)
        if value is not None and _once(name, said[:start] + said[end:], ps):
            # behind `&&` it may not have come to that: then what follows on with `&&` did not run either
            until = len(said) if before != "&&" else next(e for _, e, _, x in parts[i:] if x not in ("&&", "|", "|&"))
            known["$" + name.lower() if ps else name] = value, end, until
    return _put(said, how, known, 0)


def _code(said: str, how: str) -> str:
    """`said` with only its code left, every character where it was."""
    return "".join(c if h in " (" else " " if h in "#de" else "_" for c, h in zip(said, how))


def _value(word: str, ps: bool) -> str | None:
    """What a variable is given, as it can stand in any word; None when the shell has to work it out."""
    bare = word[1:-1] if word[:1] in "\"'" else word
    begins = _START.match(bare)
    begins = begins[0] if begins else ""
    rest = bare[len(begins):]
    if not bare.strip() or re.search(r"[$%*?`\"'<>|;&(){}\n]", rest) or bare != word and bare.startswith("~"):
        return None
    if begins and (word[0] == "'" or re.search("pwd", begins, re.I) and ".." in rest):
        return None                                     # `$PWD/..` is read from another folder after a `cd`
    return begins + rest.replace(" ", "\\ ")


def _once(name: str, others: str, ps: bool) -> bool:
    """Nothing else in the command may set it: the name stands there only to be used, or as part of a path or word."""
    name = re.escape(name)
    if ps:
        return not re.search(r"\$\{?" + name + r"\}?\s*(?:[-+*/%]?=(?!=)|\+\+|--|in\b)|(?:Variable:?|-[a-z]v)\s*[\"'+]*" + name + r"(?!\w)",
                             others, re.I)
    return not re.search(r"(?<![\w$./\\:-])(?<!\$\{)" + name + r"(?![\w./\\-])", others)


def _put(said: str, how: str, known: dict[str, tuple[str, int, int]], at: int) -> str:
    """`said`, which begins at `at` of the command, with the known names replaced where the shell would."""
    def one(m: re.Match) -> str:
        name = m[1] or m[2]
        value, since, until = known.get(name) or known.get("$" + name.lower()) or ("", 0, 0)
        return value if value and how[m.start()] in " (qe" and since <= at + m.start() < until else m[0]
    return re.sub(r"\$(?:\{((?:env:)?\w+)\}|((?:env:)?\w+))", one, said, flags=re.I) if known else said
