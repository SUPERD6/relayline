"""The arguments as they were given to `ccx.cmd`, line breaks and all (#1837).

cmd.exe, which runs every batch file, ends its command line at the first line break: of a handoff in three lines `%*`
holds the first, and ccx would keep that one and say that all is well. The line that cmd.exe itself was started with is
whole, and Windows tells it, so it is read from there; that needs no help from the batch file, which can be anyone's.
Where it holds a line break there are two ways: ccx.cmd is the whole command and what arrived is exactly its first line,
then the rest is put back; anything else is refused, never a part kept as if it were all, also at the price of a command
that had lost nothing (`ccx now && other "one<break>two"`: from the line alone that looks like a text with a quote in it).
Where it holds none a text may still have been cut: by the cmd.exe that started this one, as it does for each side of a
`|`, whose line is looked at too; or typed into a window, from a variable, within a batch file. What python.exe itself was
given then mostly ends inside a quote, and is refused as well."""
from __future__ import annotations

import os
import re

_CMD = re.compile(r'\s*(?:"[^"]*cmd(?:\.exe)?"|[^\s"]*cmd(?:\.exe)?)\s+(?:/\w\S*\s+)*?/([ck])\s*(.*)\Z', re.I | re.S)
_SELF = re.compile(r'\s*(?:"(?:[^"]*[\\/])?ccx(?:\.cmd)?"|(?:[^\s"]*[\\/])?ccx(?:\.cmd)?)(?:\s+(.*))?\Z', re.I | re.S)
_MAYBE = "it cannot be seen whether the whole text arrived"
_CUT = ("{}: cmd.exe, which runs ccx.cmd, ends a command at its first line break, and what it left out cannot be put back "
        "for certain. Nothing was done. Give the text in one line, or in a file where the command takes one "
        "(for example `ccx handoff --file`), or start `python ccx.py`, or the ccx.exe pip installs, without cmd.exe")


def split(line: str) -> tuple[list[str], bool, str]:
    """(the arguments of a Windows command line, by the rules of Microsoft's C runtime, which python.exe follows;
    whether every quote is closed; what stands outside of them)."""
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
    return out + ([] if arg is None else [arg]), not quoted, bare


def _same(got: list[str], args: list[str]) -> bool:
    return bool(got and args) and got[:-1] == args[:-1] and got[-1].rstrip() == args[-1].rstrip()     # cmd.exe drops blanks at the end


def _body(text: str) -> str:
    """What `cmd /c` runs: without the quotes around it (`cmd /?`), unless they are only those of a program's name."""
    if text[:1] != '"' or text.count('"') == 2 and re.match(r'"[^"&<>()@^|\r\n]+\.(?:cmd|bat|exe|com)"', text, re.I):
        return text
    head, _, tail = text[1:].rpartition('"')
    return head + tail


def _ran(line: str) -> str:
    """What a cmd.exe with this line runs; the whole line when it is not `cmd /c` or `/k`."""
    m = _CMD.match(line)
    return (_body(m[2].rstrip()) if m else line).rstrip()


def _ends_inside(line: str) -> bool:
    """Whether the line a cmd.exe gave to another one ends inside a quote. `/c` takes the first and the last quote off, so
    with an even number the last one is then not at the end: `cmd /c ""C:\\ccx.cmd" handoff "one`."""
    m = _CMD.match(line)
    if line.count('"') % 2 or not m or _body(m[2]) == m[2] or not m[2].rpartition('"')[2].strip():
        return line.count('"') % 2 == 1
    # closed, with more behind it: `"ccx" now`, `"ccx now" 2>nul`, `""C:\\ccx.cmd" now --x "a b"" 2>nul`
    return not (re.fullmatch(r'"[^"]*[^"\s]"\s[^"]*', m[2]) or re.search(r'""\s+\d?>[^\s"]*\s*\Z', m[2]))


def whole(args: list[str], lines: list[str], raw: str = "") -> list[str]:
    """`args`, or all of what was given when cmd.exe cut it. ValueError when a part is lost, or may be. `lines`: what the
    cmd.exe that ran ccx was started with, then the cmd.exe that started that one, and so on; none: no cmd.exe took part,
    or Windows does not say. `raw`: `args` as python.exe got them, not taken apart."""
    if not args or not lines:
        return args
    broken = [bool(re.search(r"[\r\n]", _ran(x))) for x in lines]
    if not broken[0]:
        if any(broken) or any(_ends_inside(x) for x in lines[:-1]):
            raise ValueError(_CUT.format(_MAYBE))
        raw = raw.strip()
        meant = re.search(r'(?:^|\s)"(?:\w:|\.{0,2}\\)[^"]*\\"\Z', raw)              # `--cwd "C:\x\"` was meant to be closed
        m = _CMD.match(lines[0])                        # `5" pipe` as PowerShell passes it on; not from a cmd.exe, which may have cut it
        as_given = len(lines) == 1 and m and m[1].lower() == "c" and _ran(lines[0]).rstrip('" ').endswith(raw.rstrip('" '))
        if not split(raw)[1] and not meant and not as_given:
            raise ValueError(_CUT.format("the command ends inside a quote, so " + _MAYBE))
        return args
    m = _CMD.match(lines[0].rstrip())
    if m and m[1].lower() == "c" and (own := _SELF.match(_ran(lines[0])) or _SELF.match(m[2])):  # /k: a window, where later commands see the same line
        full, closed, bare = split(own[1] or "")
        if closed and not re.search(r"[&|<>^\r\n]|%[^%]+%|![^!]+!", bare) and _same(split(re.split(r"[\r\n]", own[1])[0])[0], args):
            return full
    raise ValueError(_CUT.format(_MAYBE))


def _behind(line: str) -> str:
    """What stands behind the script in the line python.exe was started with."""
    return re.split(r'(?:ccx\.(?:py|exe)"?|-m\s+ccx)(?=\s|\Z)', line, maxsplit=1)[-1]


def _processes(args: list[str]) -> tuple[list[str], str]:
    """(`lines`, `raw`) for `whole`, asked of Windows; none where it does not say."""
    if os.name != "nt" or not args:
        return [], ""
    import ctypes
    from ctypes import wintypes as wt
    kernel, query = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll").NtQueryInformationProcess
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    query.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)]
    query.restype = ctypes.c_long

    class Text(ctypes.Structure):
        _fields_ = [("bytes", wt.USHORT), ("room", wt.USHORT), ("at", ctypes.c_void_p)]

    def ask(pid: int) -> tuple[str, str, int]:
        """(path of the program, its command line, who started it)."""
        handle = kernel.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return "", "", 0
        try:
            said = []
            for what in (27, 60):                           # ProcessImageFileName, ProcessCommandLineInformation (Windows 8.1)
                buf = ctypes.create_string_buffer(70000)    # a command line is 32767 characters at the most
                bad = query(handle, what, buf, len(buf), None)
                t = Text.from_buffer(buf)
                said.append("" if bad or not t.at else ctypes.wstring_at(t.at, t.bytes // 2))
            basic = (ctypes.c_void_p * 6)()
            return said[0], said[1], 0 if query(handle, 0, basic, ctypes.sizeof(basic), None) else basic[5] or 0
        finally:
            kernel.CloseHandle(handle)

    lines: list[str] = []
    pid, raw = os.getppid(), _behind(ask(os.getpid())[1])
    for _ in range(9):
        program, line, above = ask(pid)
        if program.lower().endswith("\\cmd.exe"):
            lines.append(line)
        elif lines or split(line)[0][-len(args):] != args:
            break                                           # not one that only passes on what it got, as python.exe of a venv does
        pid = above
    return lines, raw


def given(args: list[str]) -> list[str]:
    """`whole` for this process."""
    try:
        lines, raw = _processes(args)
    except (OSError, AttributeError, ImportError):          # a Windows that cannot be asked: ccx works as it did before
        return args
    return whole(args, lines, raw)
