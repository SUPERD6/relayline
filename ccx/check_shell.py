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
            if token in ("&&", "||", ";", "|", "&") or "\n" in token and not token.strip(";&|\n"):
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


NO_BASH = ("check requires Bash syntax, but Git Bash/bash was not found. Install Git Bash or rewrite --check for "
           "cmd.exe")

# in a POSIX command: the start of a here-document, or something a `<<` or a `#` in it is no such start: a quotation, an
# escaped character, `((1 << n))`, a comment
_POSIX_WORDS = re.compile(r"""<<<+|<<(?P<tabs>-?)[ \t]*(?P<end>(?:'[^']*'|"[^"]*"|\\.|[^\s;&|<>()'"\\])+)|'[^']*'"""
                          r"""|"(?:\\.|[^"\\])*"|\\.|\(\((?:[^()]|\([^()]*\))*\)\)|(?<!\S)\#[^\n]*|\n""", re.S)
_REMARK = re.compile(r"[\s@]*(?:rem(?!\w)|::|#)", re.I)
_CMD_LITERAL = re.compile(r'"[^"]*"|\^.')                                      # what cmd.exe takes as it stands
_CMD_BLOCK = re.compile(r"[\s@]*(?:if|for)\b|(?:^|[&|(])[\s@]*\(", re.I)      # brackets that group commands


_SHELL = re.compile(r"(?<![\w.-])(?:ba|da|z|k)?sh(?:\.exe)?(?![\w./-])")


def only_commands(cmd: str, windows: bool | None = None) -> str:
    """The commands of a check as `every_line` runs them, to be read and not run: remarks and the texts of here-documents are
    left out (not one that a shell reads), and what goes on in the next line stands in one. A line end outside quotes ends a
    command then. `windows`: cmd.exe runs it (default: as it is here)."""
    windows = os.name == "nt" and not needs_bash(cmd) if windows is None else windows
    text, out, waiting, at = cmd.replace("\r\n", "\n").replace("\r", "\n"), [], [], 0
    more: list[str] = []
    if windows:
        lines, goes_on = [], False
        for x in text.split("\n"):
            if goes_on or not _REMARK.match(x):
                goes_on = (len(x) - len(x.rstrip("^"))) % 2 == 1
                lines.append(x[:-1] if goes_on else x + "\n")
        text = "".join(lines)
    while m := _POSIX_WORDS.search(text, at):
        out.append(text[at:m.start()])
        at = m.end()
        if m["end"]:
            waiting.append((m["tabs"], re.sub(r"""['"\\]""", "", m["end"])))
        elif m[0] == "\\\n":                          # cmd.exe takes a path to a folder so, and ends the command
            out.append("/\n" if windows and not out[-1][-1:].isspace() else "")
        elif not m[0].startswith("#"):
            out.append(m[0])
        while m[0] == "\n" and waiting:
            tabs, end = waiting.pop(0)
            last = re.compile(rf"^{chr(9) + '*' if tabs else ''}{re.escape(end)}$\n?", re.M).search(text, at)
            if _SHELL.search("".join(out).rstrip("\n").rpartition("\n")[2]):
                more.append(only_commands(text[at:last.start() if last else len(text)], windows) + "\n")
            at = last.end() if last else len(text)
        out, more = out + more, []
    return "".join(out) + text[at:]


def refuse_unless_every_line_runs(cmd: str | None) -> None:
    """For whoever takes a check, before anything is paid: ValueError when `run_check` could not run all its lines."""
    if not cmd or not re.search(r"[\r\n]", cmd) and cmd.strip():
        return
    bash = None
    if os.name == "nt" and needs_bash(cmd) and not (bash := find_bash(dict(os.environ))):
        raise ValueError(NO_BASH)
    every_line(cmd, posix_shell(bash, os.name == "nt"))


def posix_shell(bash: str | None, windows: bool) -> list[str] | None:
    """How the POSIX shell a check runs in is started; None: it runs in cmd.exe."""
    if bash:
        return [bash, "--noprofile", "--norc"]
    return None if windows else ["/bin/sh"]


def every_line(cmd: str, shell: list[str] | None, rewrite=str) -> str:
    """`cmd` in a form that runs line after line and ends with the first that fails, with that line's exit code. As it
    stands, cmd.exe runs the first line and drops the rest, and a POSIX shell goes by the last line only. `shell`: see
    posix_shell. `rewrite`: what each command for cmd.exe goes through. A command of one line stays as it is.
    ValueError: not every line can be run, and why."""
    text = cmd.replace("\r\n", "\n")
    text = (text if shell else text.replace("\r", "\n")).strip("\n")
    if "\n" not in text and text.strip():
        text = text if cmd[0] in "\r\n" else cmd
        return text if shell else rewrite(text)
    try:
        parts = _posix_parts(text, shell) if shell else _cmd_parts(text, rewrite)
        if not parts:
            raise ValueError("there is no command in it")
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"ccx cannot run every line of this --check: {e}. Put the steps in a script file and give the "
                         "command that runs it") from None
    if not shell:
        return "&& ".join(f"({x})" for x in parts) if len(parts) > 1 else parts[0]
    if len(parts) == 1 and "\n" not in parts[0]:
        return parts[0]
    # `set -e` for the lines inside a loop or a group; it passes over `a && b`, so the result of each whole command is
    # looked at too. On lines of their own, so `cd` and `export` hold for what follows
    return "set -e\n" + "\ncase $? in 0) ;; *) exit $? ;; esac\n".join(parts)


def _posix_parts(text: str, shell: list[str]) -> list[str]:
    """The commands of `text`, of one or more lines each (a loop, a quotation, a here-document): the shell itself says
    where one is complete."""
    def unread(script: str) -> str:
        # from standard input: some shells take no notice of `-n` beside `-c` and would run it
        r = subprocess.run([*shell, "-n"], input=os.fsencode(script), capture_output=True, timeout=30)
        said = r.stderr.decode("utf-8", errors="replace").strip() or f"exit {r.returncode}"
        return said.splitlines()[0][:200] if r.returncode else ""

    parts, part, why = [], "", ""
    for line in text.split("\n"):
        if not part and (not line.strip() or line.lstrip().startswith("#")):
            continue
        part = f"{part}\n{line}" if part else line
        why = _here_document_open(part) or unread(part)
        if not why and (len(line) - len(line.rstrip("\\"))) % 2 and unread(part[:-1] + "'"):
            why = "it ends with a backslash"        # the next line belongs to it. In a comment (there the quote opened
        if not why:                                 # nothing) it does not
            parts.append(part)
            part = ""
    if part:
        raise ValueError(f"the shell cannot read it to the end ({why})")
    return parts


def _here_document_open(part: str) -> str:
    """Which here-document of `part` has no end yet: a shell would take all that follows for its text and say nothing."""
    waiting, at = [], 0
    while m := _POSIX_WORDS.search(part, at):
        at = m.end()
        if m["end"]:
            waiting.append((m["tabs"], re.sub(r"""['"\\]""", "", m["end"]), m[0]))
        elif m[0] == "\n":
            while waiting:
                tabs, end, start = waiting[0]
                if not (last := re.compile(rf"^{chr(9) + '*' if tabs else ''}{re.escape(end)}$", re.M).search(part, at)):
                    return f"no line `{end}` after `{start}`"
                at = last.end() + 1 if len(waiting) > 1 else last.end()
                waiting.pop(0)
    return f"no line `{waiting[0][1]}` after `{waiting[0][2]}`" if waiting else ""


def _cmd_parts(text: str, rewrite) -> list[str]:
    parts, line, was_set = [], "", {"ERRORLEVEL"}
    lines = text.split("\n")
    for n, more in enumerate(lines, 1):
        if not line and (not more.strip() or _REMARK.match(more)):
            continue
        line += more
        plain = _CMD_LITERAL.sub("", line)
        if '"' in plain or re.search(r"(?:^|[\s=])'[^']*$", plain):
            raise ValueError(f"cmd.exe cannot go on with a quotation on the next line (line {n})")
        if plain.endswith("^"):
            line = line[:-1]                          # the next line belongs to it
            if n < len(lines):
                continue
        if n < len(lines) and (goes_on := re.search(r"(?:&&|\|| \\)\s*$", plain)):
            raise ValueError(f"cmd.exe does not go on in the next line after `{goes_on[0].strip()}` (line {n}); `^` does that")
        if re.search(r"[&|(][\s@]*rem(?!\w)", plain, re.I):
            raise ValueError(f"cmd.exe would take all that follows `rem` in line {n} for the remark")
        if parts and (early := next((v for v in re.findall(r"%([^%:\s]+)(?::[^%]*)?%", line) if v.upper() in was_set), "")):
            raise ValueError(f"cmd.exe fills in %{early}% before any line runs, so line {n} would not see what the lines "
                             "before it did")
        for said in re.findall(r"\bset(?=[\s/])([^&|]*)", line, re.I):
            was_set.update(v.upper() for v in re.findall(r"""([^\s=,"()]+?)\s*[-+*/%&^|<>]*=""", said))
        if re.search(r"(?:^|[&|(])[\s@]*(?:cd|chdir|pushd|popd)\b", plain, re.I):
            was_set.add("CD")
        line, now = "", rewrite(line.strip())
        if _CMD_BLOCK.search(plain):
            if plain.count("(") != plain.count(")"):
                raise ValueError(f"cmd.exe needs the brackets around commands on one line (line {n})")
        else:                                         # a bracket that is text would end the block each line is put in
            now = re.sub(r'("[^"]*"|\^.)|([()])', lambda m: m[1] or "^" + m[2], now)
        parts.append(now)
    return parts
