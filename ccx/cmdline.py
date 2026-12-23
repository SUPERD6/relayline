"""The arguments as they were given to `bin/ccx.cmd`, line breaks and all (#1837).

cmd.exe, which runs every batch file, ends its command line at the first line break: of a handoff in three lines `%*`
holds the first, and ccx would keep that one and say that all is well. The whole line is in `CMDCMDLINE`; ccx.cmd hands
it over as CCX_CMDLINE. Where it holds a line break there are three ways: ccx.cmd is the whole command and what arrived is
exactly its first line, then the rest is put back; ccx's part of the line ended before the break, or the break is in what
another program was given, then nothing is missing; anything else is refused, never a part kept as if it were all."""
from __future__ import annotations

import os
import re

NAME = "CCX_CMDLINE"
_CMD = re.compile(r'\s*(?:"[^"]*cmd(?:\.exe)?"|[^\s"]*cmd(?:\.exe)?)\s+(?:/\w\S*\s+)*?/([ck])\s*(.*)\Z', re.I | re.S)
_SELF = re.compile(r'\s*(?:"(?:[^"]*[\\/])?ccx(?:\.cmd)?"|(?:[^\s"]*[\\/])?ccx(?:\.cmd)?)(?:\s+(.*))?\Z', re.I | re.S)
_CUT = ("only the first line of the text arrived: cmd.exe, which runs ccx.cmd, ends a command at its first line break, and "
        "the rest could not be recovered. Nothing was done. Give the text in one line, or in a file where the command takes "
        "one (for example `ccx handoff --file`), or start ccx another way (`python ccx.py`, or the ccx.exe pip installs)")


def split(line: str) -> tuple[list[str], bool, str]:
    """(the arguments of a Windows command line, by the rules of Microsoft's C runtime, which python.exe follows;
    whether every quote is closed and no line break is outside of them; what stands outside of them)."""
    out, arg, quoted, bare, i = [], None, False, "", 0
    while i < len(line):
        c = line[i]
        if c == "\\":
            n = len(line) - i - len(line[i:].lstrip("\\"))
            i += n
            if line[i:i + 1] == '"':                    # 2n backslashes and a quote: n and the quote's work; 2n+1: n and a "
                arg = (arg or "") + "\\" * (n // 2) + ('"' if n % 2 else "")
                i += n % 2
            else:
                arg = (arg or "") + "\\" * n
            continue
        if c == '"':
            arg = arg or ""
            if quoted and line[i + 1:i + 2] == '"':
                arg += '"'
                i += 1
            else:
                quoted = not quoted
        elif c in " \t" and not quoted:
            if arg is not None:
                out.append(arg)
            arg = None
        else:
            bare += "" if quoted else c
            arg = (arg or "") + c
        i += 1
    return out + ([] if arg is None else [arg]), not quoted and not re.search(r"[\r\n]", bare), bare


def _commands(line: str) -> list[str]:
    """One line as cmd.exe takes it apart, at each & | < > that no quote holds and no ^ stands before."""
    out, quoted, i = [""], False, 0
    while i < len(line):
        c = line[i]
        quoted ^= c == '"'
        if c == "^" and not quoted:
            i += 1
            out[-1] += line[i:i + 1]
        elif c in "&|<>" and not quoted:
            if c in "<>":
                out[-1] = re.sub(r"(^|\s)\d\Z", "", out[-1])            # the 2 of `2>`
            out.append("")
        else:
            out[-1] += c
        i += 1
    return out


def _same(got: list[str], args: list[str]) -> bool:
    return bool(got and args) and got[:-1] == args[:-1] and got[-1].rstrip() == args[-1].rstrip()     # cmd.exe drops blanks at the end


def whole(args: list[str], line: str | None) -> list[str]:
    """`args`, or all of what was given when cmd.exe cut it. ValueError when a part is lost, or may be."""
    line = (line or "").rstrip()
    if line == "?":                                     # ccx.cmd could not read it
        raise ValueError(_CUT.replace("only the first line of the text arrived", "it cannot be seen whether the whole text arrived"))
    if not re.search(r"[\r\n]", line):
        return args
    m = _CMD.match(line)
    stays, text = (m[1].lower() == "k", m[2]) if m else (False, line)     # /k: a window, where later commands see the same line
    texts = ([text[1:-1]] if text[:1] == text[-1:] == '"' else []) + [text]             # cmd.exe takes off the outer quotes
    texts += [text[1:]] if text[:1] == '"' else []
    ends = []                                           # what stands right before the break
    for text in texts:
        first = re.split(r"[\r\n]", text, maxsplit=1)[0]
        *done, last = _commands(first)
        if "ccx" not in last.lower() and any((own := _SELF.match(c)) and (got := split(own[1] or ""))[1] and got[0] == args for c in done):
            return args                                 # `ccx now && other "one<break>two"`
        if not stays and (own := _SELF.match(text)):
            full, clean, bare = split(own[1] or "")
            if clean and not done and not re.search(r"[&|<>^]|%[^%]+%", bare) and _same(split(_SELF.match(first)[1] or "")[0], args):
                return full
            raise ValueError(_CUT)
        ends += [*split(first)[0][-1:], *split(last)[0][-1:], first.rpartition('"')[2]]
    # Another batch file may have passed on what it was given; what it was given no longer shows once a variable is filled in
    ends = [e.strip() for e in ends if e.strip()]
    if not ends or re.search(r"[%!].*[%!]", first) or any(e in a for e in ends for a in args):
        raise ValueError(_CUT)
    return args


def given(args: list[str]) -> list[str]:
    """`whole` for this process; what it starts does not get the variable."""
    return whole(args, os.environ.pop(NAME, None))
