"""The arguments as they were given to `bin/ccx.cmd`, line breaks and all (#1837).

cmd.exe, which runs every batch file, ends its command line at the first line break: of a handoff in three lines `%*`
holds the first, and ccx would keep that one and say that all is well. The whole line is in `CMDCMDLINE`; ccx.cmd hands
it over as CCX_CMDLINE. Where that holds a line break there are two ways: ccx.cmd is the whole command and what arrived is
exactly its first line, then the rest is put back; anything else is refused, never a part kept as if it were all, also at
the price of a command that had lost nothing (`ccx now && other "one<break>two"`: from the line alone that looks like a
text with a quote in it). Where it holds none, a text may still have been cut: typed into a window, from a variable, or
within a batch file. What python.exe itself was given then mostly ends inside a quote, and is refused too."""
from __future__ import annotations

import os
import re

NAME = "CCX_CMDLINE"
_CMD = re.compile(r'\s*(?:"[^"]*cmd(?:\.exe)?"|[^\s"]*cmd(?:\.exe)?)\s+(?:/\w\S*\s+)*?/([ck])\s*(.*)\Z', re.I | re.S)
_SELF = re.compile(r'\s*(?:"(?:[^"]*[\\/])?ccx(?:\.cmd)?"|(?:[^\s"]*[\\/])?ccx(?:\.cmd)?)(?:\s+(.*))?\Z', re.I | re.S)
_MAYBE = "it cannot be seen whether the whole text arrived"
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


def _same(got: list[str], args: list[str]) -> bool:
    return bool(got and args) and got[:-1] == args[:-1] and got[-1].rstrip() == args[-1].rstrip()     # cmd.exe drops blanks at the end


def _body(text: str) -> str:
    """What `cmd /c` runs: without the quotes around it (`cmd /?`), unless they are only those of a program's name."""
    if text[:1] != '"' or text.count('"') == 2 and re.match(r'"[^"&<>()@^|\r\n]+\.(?:cmd|bat|exe|com)"', text, re.I):
        return text
    head, _, tail = text[1:].rpartition('"')
    return head + tail


def whole(args: list[str], line: str | None, raw: str = "") -> list[str]:
    """`args`, or all of what was given when cmd.exe cut it. ValueError when a part is lost, or may be. `raw`: the same
    arguments as python.exe got them, not taken apart."""
    line, raw = (line or "").rstrip(), raw.strip()
    if line == "?":                                     # ccx.cmd could not read it
        raise ValueError(_CUT.format(_MAYBE))
    m = _CMD.match(line)
    text = _body(m[2]).rstrip() if m else line
    if not re.search(r"[\r\n]", text):
        meant = re.search(r'(?:^|\s)"[^"]*\\"\Z', raw)      # `--cwd "C:\x\"` was meant to be closed
        if not split(raw)[1] and raw not in line and not meant:
            raise ValueError(_CUT.format("the command ends inside a quote, so " + _MAYBE))
        return args
    if m and m[1].lower() == "c" and (own := _SELF.match(text) or _SELF.match(m[2])):           # /k: a window, where later commands see the same line
        full, clean, bare = split(own[1] or "")
        if clean and not re.search(r"[&|<>^]|%[^%]+%|![^!]+!", bare) and _same(split(re.split(r"[\r\n]", own[1])[0])[0], args):
            return full
    raise ValueError(_CUT.format(_MAYBE))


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
