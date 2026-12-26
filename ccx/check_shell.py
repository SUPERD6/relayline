"""Select a POSIX shell only for acceptance commands that need it on Windows, and run every line of one that has several."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import subprocess

from .runners import which


def _bash_expansion(token: str) -> bool:
    for match in re.finditer(r"(?<![\\^])\$(?:[A-Za-z_][A-Za-z_0-9]*(?![A-Za-z_0-9:])|\{|\()", token):
        # A dollar embedded in a literal path is not enough to select a shell.
        # A leading expansion such as $ROOT/tests is still shell syntax.
        prefix = token[:match.start()].strip("\"'")
        if not re.match(r"[A-Za-z]:", prefix) and not any(separator in prefix for separator in ("/", "\\")):
            return True
    return False


def needs_bash(cmd: str) -> bool:
    """Recognize shell-level syntax, leaving shared cmd.exe operators alone.

    Quoted program text is not scanned for commands such as export. Single-quoted
    dollars are literal; double-quoted dollars still request shell expansion.
    """
    lexer = shlex.shlex(cmd, posix=False, punctuation_chars=";&|\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    start = True
    interpreter = False
    program_text = False
    try:
        for token in lexer:
            if program_text:
                program_text = False
                continue
            if token in ("&&", "||", ";", "|", "&", "\n"):
                start = True
                interpreter = False
                continue
            if interpreter and token.lower() in ("-c", "-command", "/c"):
                program_text = True
                continue
            if start:
                executable = token.strip("\"'").replace("\\", "/").rsplit("/", 1)[-1]
                interpreter = bool(re.fullmatch(
                    r"(?:python(?:\d+(?:\.\d+)*)?|node|ruby|perl|php|bash|sh|cmd|powershell|pwsh)(?:\.exe)?",
                    executable, re.I))
            if token.startswith("'"):
                start = False
                continue
            if _bash_expansion(token):
                return True
            if start and (token == "export" or re.match(r"[A-Za-z_][A-Za-z_0-9]*=", token)):
                return True
            start = False
    except ValueError:
        pass  # Malformed quotes remain the native shell's responsibility.
    return False


def find_bash(env: dict) -> str | None:
    """Find PATH's Bash or Git Bash beside git.exe; exclude the WSL launcher.

    A WSL bash.exe needs a separately configured Linux distribution and does not
    share native Windows executable/path semantics with Git Bash.
    """
    path = next((v for k, v in env.items() if k.upper() == "PATH"), "")
    bash = which("bash", path=path)
    if bash and not re.search(
            r"[\\/](?:windows[\\/](?:system32|syswow64|sysnative)|windowsapps(?:[\\/].*)?)[\\/]bash\.exe$",
            bash, re.I):
        return bash
    git = which("git", path=path)
    if git:
        # Git may be exposed from cmd/, mingw64/bin/, or a Scoop shim/symlink.
        roots = list(Path(git).resolve().parents)[:4]
        for root in roots:
            for relative in ("bin/bash.exe", "usr/bin/bash.exe", "apps/git/current/bin/bash.exe",
                             "apps/git/current/usr/bin/bash.exe"):
                candidate = root / relative
                if candidate.is_file():
                    return os.fspath(candidate)
    return None


_HERE_DOCUMENT = re.compile(r"""(?<!<)<<(?!<)(-?)[ \t]*((?:'[^']*'|"[^"]*"|\\.|[^\s;&|<>()'"\\])+)""")
_REMARK = re.compile(r"[\s@]*(?:rem(?!\w)|::|#)", re.I)
_CMD_SETS = re.compile(r"\bset\s+(?:/[ap]\s+)?\"?(\w+)=", re.I)
_CMD_BLOCK = re.compile(r"[\s@]*(?:if|for)\b|(?:^|[&|(])[\s@]*\(", re.I)      # brackets that group commands
_CMD_LITERAL = re.compile(r'"[^"]*"|\^.')                                      # what cmd.exe takes as it stands


def refuse_unless_every_line_runs(cmd: str | None) -> None:
    """For whoever takes a check, before anything is paid: ValueError when `run_check` could not run all its lines."""
    bash = needs_bash(cmd or "") if os.name == "nt" else False
    found = find_bash(dict(os.environ)) if bash else None
    if cmd and (found or not bash):                         # no Bash: run_check says so, as for a check of one line
        every_line(cmd, posix_shell(found))


def posix_shell(bash: str | None) -> list[str] | None:
    """How the POSIX shell a check runs in is started; None: it runs in cmd.exe."""
    if bash:
        return [bash, "--noprofile", "--norc"]
    return None if os.name == "nt" else ["/bin/sh"]


def every_line(cmd: str, shell: list[str] | None) -> str:
    """`cmd` in a form that runs line after line and ends with the first that fails, with that line's exit code. As it
    stands, cmd.exe runs the first line and drops the rest, and a POSIX shell goes by the last line only. `shell`: see
    posix_shell. A command of one line stays as it is. ValueError: not every line can be run, and why."""
    text = cmd.replace("\r\n", "\n")
    text = (text if shell else text.replace("\r", "\n")).strip("\n")
    if "\n" not in text and text.strip():
        return text if cmd[0] in "\r\n" else cmd
    try:
        parts = _posix_parts(text, shell) if shell else _cmd_parts(text)
        if not parts:
            raise ValueError("there is no command in it")
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"ccx cannot run every line of this --check: {e}. Put the steps in a script file and give the "
                         "command that runs it") from None
    if len(parts) == 1:
        return parts[0]
    if shell:                                # on lines of their own, so `cd`, `export` and `set -e` hold for what follows
        return "\ncase $? in 0) ;; *) exit $? ;; esac\n".join(parts)
    return "&& ".join(f"({x})" for x in parts)


def _posix_parts(text: str, shell: list[str]) -> list[str]:
    """The commands of `text`, of one or more lines each (a loop, a quotation, a here-document): the shell itself says
    where one is complete."""
    def unread(script: str) -> str:
        r = subprocess.run([*shell, "-n", "-c", script], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, timeout=30)
        return (r.stderr.strip() or f"exit {r.returncode}").splitlines()[0][:200] if r.returncode else ""

    parts, part, why = [], "", ""
    for line in text.split("\n"):
        if not part and (not line.strip() or line.lstrip().startswith("#")):
            continue
        part = f"{part}\n{line}" if part else line
        why = _here_document_open(part) or unread(part)
        if not why and (len(line) - len(line.rstrip("\\"))) % 2 and not unread(f"{part}\n&& :"):
            why = "it ends with a backslash"          # the next line belongs to it (not so at the end of a comment)
        if not why:
            parts.append(part)
            part = ""
    if part:
        raise ValueError(f"the shell cannot read it to the end ({why})")
    return parts


def _here_document_open(part: str) -> str:
    lines = part.split("\n")
    for n, line in enumerate(lines):
        for m in _HERE_DOCUMENT.finditer(line):
            if re.search(r"\(\([^)]*$", line[:m.start()]):         # `$((1 << n))`
                continue
            end = re.sub(r"""['"\\]""", "", m[2])
            if not any((x.lstrip("\t") if m[1] else x) == end for x in lines[n + 1:]):
                return f"no line `{end}` after `{m[0]}`"
    return ""


def _cmd_parts(text: str) -> list[str]:
    parts, line, was_set = [], "", {"ERRORLEVEL"}
    lines = text.split("\n")
    for n, more in enumerate(lines, 1):
        line += more
        plain = _CMD_LITERAL.sub("", line)
        if '"' in plain:
            raise ValueError(f"cmd.exe cannot go on with a quotation on the next line (line {n})")
        if plain.endswith("^"):
            line = line[:-1]                          # the next line belongs to it
            if n < len(lines):
                continue
        now, line = line.strip(), ""
        if not now or _REMARK.match(now):
            continue
        if (goes_on := re.search(r"(?:&&|\|| \\)\s*$", plain)) and n < len(lines):
            raise ValueError(f"cmd.exe does not go on in the next line after `{goes_on[0].strip()}` (line {n}); `^` does that")
        if re.search(r"[&|(][\s@]*rem(?!\w)", plain, re.I):
            raise ValueError(f"cmd.exe would take all that follows `rem` in line {n} for the remark")
        if parts and (early := next((v for v in re.findall(r"%(\w+)(?::[^%]*)?%", now) if v.upper() in was_set), "")):
            raise ValueError(f"cmd.exe fills in %{early}% before any line runs, so line {n} would not see what the lines "
                             "before it did")
        was_set.update(v.upper() for v in _CMD_SETS.findall(now))
        if re.search(r"(?:^|[&|(])[\s@]*(?:cd|chdir|pushd|popd)\b", plain, re.I):
            was_set.add("CD")
        if _CMD_BLOCK.search(plain):
            if plain.count("(") != plain.count(")"):
                raise ValueError(f"cmd.exe needs the brackets around commands on one line (line {n})")
        else:                                         # a bracket that is text would end the block each line is put in
            now = re.sub(r'("[^"]*"|\^.)|([()])', lambda m: m[1] or "^" + m[2], now)
        parts.append(now)
    return parts
