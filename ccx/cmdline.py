"""The arguments as they were given to `bin/ccx.cmd`, line breaks and all (#1837).

cmd.exe, which runs every batch file, ends its command line at the first line break: of a handoff in three lines `%*`
holds the first, and ccx would keep that one and say that all is well. The whole line is in `CMDCMDLINE`; ccx.cmd hands
it over as CCX_CMDLINE. Where it holds a line break there are three ways: ccx.cmd is the whole command and what arrived is
exactly its first line, then the rest is put back; ccx's part of the line ended before the break, or the break is in what
another program was given, then nothing is missing; anything else is refused, never a part kept as if it were all. Where
the line holds none, a text may still have been cut (typed into a window, from a variable or within a batch file): what
python.exe itself was given then ends inside a quote, and is refused too."""
from __future__ import annotations

import os
import re

NAME = "CCX_CMDLINE"
_CMD = re.compile(r'\s*(?:"[^"]*cmd(?:\.exe)?"|[^\s"]*cmd(?:\.exe)?)\s+(?:/\w\S*\s+)*?/([ck])\s*(.*)\Z', re.I | re.S)
_SELF = re.compile(r'\s*(?:"(?:[^"]*[\\/])?ccx(?:\.cmd)?"|(?:[^\s"]*[\\/])?ccx(?:\.cmd)?)(?:\s+(.*))?\Z', re.I | re.S)
_ONLY, _MAYBE = "only the first line of the text arrived", "it cannot be seen whether the whole text arrived"
_CUT = ("{}: cmd.exe, which runs ccx.cmd, ends a command at its first line break, and what it left out cannot be put back "
        "for certain. Nothing was done. Give the text in one line, or in a file where the command takes "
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


def _body(text: str) -> str:
    """What `cmd /c` runs: without the quotes around it (`cmd /?`), unless they are only those of a program's name."""
    if text[:1] != '"' or text.count('"') == 2 and re.match(r'"[^"&<>()@^|]+\.(?:cmd|bat|exe|com)"', text, re.I):
        return text
    head, _, tail = text[1:].rpartition('"')
    return head + tail


def whole(args: list[str], line: str | None, raw: str = "") -> list[str]:
    """`args`, or all of what was given when cmd.exe cut it. ValueError when a part is lost, or may be. `raw`: the same
    arguments as python.exe got them, not taken apart."""
    line, raw = (line or "").rstrip(), raw.strip()
    unclosed = not split(raw)[1]
    if line == "?":                                     # ccx.cmd could not read it
        raise ValueError(_CUT.format(_MAYBE))
    if not re.search(r"[\r\n]", line):
        if unclosed and raw not in line and not raw.endswith('\\"'):             # `--cwd "C:\\x\\"` was meant to be closed
            raise ValueError(_CUT.format("the command ends inside a quote, so " + _MAYBE))
        return args
    m = _CMD.match(line)
    stays, given = (m[1].lower() == "k", m[2]) if m else (False, line)     # /k: a window, where later commands see the same line
    text = _body(given) if m else given
    first = re.split(r"[\r\n]", text, maxsplit=1)[0]
    *done, last = _commands(first)
    in_quote = not split(last)[1]                       # else what comes before the break may be a part of ccx's own text
    if in_quote and "ccx" not in last.lower() and any((own := _SELF.match(c)) and split(own[1] or "")[:2] == (args, True) for c in done):
        return args                                     # `ccx now && other "one<break>two"`
    if not stays and (own := _SELF.match(text) or _SELF.match(given)):
        full, clean, bare = split(own[1] or "")
        if clean and not done and not re.search(r"[&|<>^]|%[^%]+%|![^!]+!", bare) and _same(split(re.split(r"[\r\n]", own[1])[0])[0], args):
            return full
        raise ValueError(_CUT.format(_ONLY))
    # Another batch file may have passed on what it was given, and cmd.exe changes % ! and ^ on the way
    ends = [e.strip() for e in (*split(first)[0][-1:], *split(last)[0][-1:], first.rpartition('"')[2]) if e.strip()]
    if unclosed or not in_quote or not ends or re.search("[%!^]", first) or any(e in a for e in ends for a in args[1:]):
        raise ValueError(_CUT.format(_MAYBE))
    return args


def _raw() -> str:
    """What this process was started with, behind the name of the script."""
    if os.name != "nt":
        return ""
    import ctypes
    get = ctypes.windll.kernel32.GetCommandLineW
    get.restype = ctypes.c_wchar_p
    return re.split(r'ccx\.py"?(?=\s|\Z)', get() or "", maxsplit=1)[-1]


def given(args: list[str]) -> list[str]:
    """`whole` for this process, when ccx.cmd started it; what it starts does not get the variable."""
    line = os.environ.pop(NAME, None)
    return args if line is None else whole(args, line, _raw())
