"""The arguments as they were given to `bin/ccx.cmd`, line breaks and all (#1837).

cmd.exe, which runs every batch file, ends its command line at the first line break: of a handoff in three lines `%*`
holds the first, and ccx would keep that one and say that all is well. The whole line is in `CMDCMDLINE`; ccx.cmd hands
it over as CCX_CMDLINE. It is used only where it holds a line break, and only when what cmd.exe did pass on is exactly
its beginning. Anything else that lost a part is refused: never a part of a text kept as if it were all of it."""
from __future__ import annotations

import os
import re

NAME = "CCX_CMDLINE"
_CMD = re.compile(r'\s*(?:"[^"]*cmd(?:\.exe)?"|[^\s"]*cmd(?:\.exe)?)\s+(?:/\w\S*\s+)*?/[ck]\s*(.*)\Z', re.I | re.S)
_SELF = re.compile(r'(?:"(?:[^"]*[\\/])?ccx(?:\.cmd)?"|(?:[^\s"]*[\\/])?ccx(?:\.cmd)?)(?:\s+(.*))?\Z', re.I | re.S)
_CUT = ("only the first line of the text arrived: cmd.exe, which runs ccx.cmd, ends a command at its first line break, and "
        "the rest could not be recovered. Nothing was done. Give the text in one line, or in a file where the command takes "
        "one (for example `ccx handoff --file`), or start ccx another way (`python ccx.py`, or the ccx.exe pip installs)")


def split(line: str) -> tuple[list[str], bool]:
    """(the arguments of a Windows command line, by the rules of Microsoft's C runtime, which python.exe follows;
    whether every quote is closed and no line break is outside of them)."""
    out, arg, quoted, clean, i = [], None, False, True, 0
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
            clean = clean and (quoted or c not in "\r\n")
            arg = (arg or "") + c
        i += 1
    return out + ([] if arg is None else [arg]), clean and not quoted


def whole(args: list[str], line: str | None) -> list[str]:
    """`args`, or all of what was given when cmd.exe cut it. ValueError when a part is lost."""
    line = (line or "").rstrip()
    if line == "?":                                     # ccx.cmd could not read it
        raise ValueError(_CUT.replace("only the first line of the text arrived", "it cannot be seen whether the whole text arrived"))
    if not re.search(r"[\r\n]", line):
        return args
    first = re.split(r"[\r\n]", line, maxsplit=1)[0]
    if m := _CMD.match(line):
        given = m[1]
        for text in ([given[1:-1]] if given[:1] == given[-1:] == '"' else []) + [given]:       # /c takes off the outer quotes
            if own := _SELF.match(text):
                full, clean = split(own[1] or "")
                n = len(args) - 1
                if clean and args and full[:n] == args[:n] and len(full) > n \
                        and re.split(r"[\r\n]", full[n])[0].rstrip() == args[n].rstrip():     # cmd.exe drops blanks at the end
                    return full
                raise ValueError(_CUT)
    # ccx.cmd inside a longer command: its own part was cut when the break comes right after what arrived. Else the
    # break is in what another batch file, which called this one, was given
    if args and re.search(r"\bccx(?:\.cmd)?[\"\s]", first, re.I) and first.rstrip().endswith(args[-1]):
        raise ValueError(_CUT)
    return args


def given(args: list[str]) -> list[str]:
    """`whole` for this process; what it starts does not get the variable."""
    return whole(args, os.environ.pop(NAME, None))
