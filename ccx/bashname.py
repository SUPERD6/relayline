"""Git Bash finds ccx too, where only a hand-made `ccx.cmd` is on PATH (#1997, Windows).

PowerShell and cmd find `ccx.cmd`; Bash looks for `ccx` or `ccx.exe` and says "command not found", and Bash is what Claude
Code runs its commands in. `ccx sync --apply` then puts a small `ccx` next to that file, as npm does for its commands: it
starts what the `ccx.cmd` starts, which is read from its text. Only the plain form is read, one command that hands its
arguments on; anything more is said and not guessed. A name that is taken is left alone, a file of ours that no longer
fits goes when it hides the right one, and `ccx uninstall --apply` takes the rest away. pip, pipx, uv and the `bin/` of a clone bring a name of their
own for Bash and need nothing."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .wake import trial_hub

HEAD = ("#!/bin/sh\n"
        "# Written by `ccx sync --apply`: Git Bash does not find the ccx.cmd beside it (`ccx uninstall --apply` removes it).\n")
_WORD = r"'(?:[^'\n]|'\\'')*'"
_OURS = re.compile(re.escape(HEAD) + rf'exec (?:/bin/sh )?{_WORD}(?:(?: -X utf8)? {_WORD})? "\$@"\n')
_NOISE = re.compile(r"\s*(?:@?\s*(?:(?:rem\b|::).*|echo off|setlocal|endlocal|chcp \d+(?:\s*>\s*nul)?|exit /b(?: %errorlevel%)?)\s*)?\Z", re.I)
_PART = r'(?:"([^"\n]+)"|([^\s"]+))'
_LINE = re.compile(rf'\s*@?\s*(?:call\s+)?{_PART}(?:(?:\s+(-X\s+utf8)|\s+-3[\d.]*)?\s+{_PART})?\s+%\*\s*\Z', re.I)


def _here(p) -> bool:
    """Whether to look at this computer's PATH: on Windows, and not for a hub in the temporary folder, which is a trial
    or a test and changes nothing outside of it."""
    return _windows() and not trial_hub(p)


def _windows() -> bool:
    return os.name == "nt"


def _folders() -> list[Path]:
    """The folders of PATH in order. An empty or a relative entry is the current folder, which may be anybody's."""
    found = [Path(x) for x in (e.strip().strip('"') for e in os.environ.get("PATH", "").split(os.pathsep)) if x and os.path.isabs(x)]
    return list(dict.fromkeys(found))


def _read(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if os.name == "nt" else "latin-1", "replace")


def ours(path: Path) -> bool:
    """A file of the form this module writes; with a line of a person's own in it, it is theirs."""
    return os.path.isfile(path) and bool(_OURS.fullmatch(_read(path)))      # os.path: a folder nobody may read is only a no


def _theirs(folder: Path) -> bool:
    """Whether Bash finds a ccx in this folder that is not ours: a file that says what runs it, or an .exe (the plain name
    comes first)."""
    file = folder / "ccx"
    return not ours(file) and (os.path.isfile(folder / "ccx.exe") or os.path.isfile(file) and _read(file)[:2] in ("#!", "MZ"))


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a == b


def _word(path: Path) -> str:
    return "'" + str(path).replace("\\", "/").replace("'", "'\\''") + "'"


def script(launcher: Path) -> str | None:
    """The `ccx` for Bash that starts what this ccx.cmd starts; None when its text is not the plain form."""
    lines = [line for line in _read(launcher).splitlines() if not _NOISE.match(line)]
    m = _LINE.match(lines[0]) if len(lines) == 1 else None
    if not m:
        return None
    first, target = m[1] or m[2], m[4] or m[5]
    python, flags = (first, " -X utf8" if m[3] else "") if target else ("", "")
    file = _path(target or first, launcher)
    if file is None:
        return None
    name, clone = file.name.lower(), file.parent
    if not python and name == "ccx.exe":
        return HEAD + f'exec {_word(file)} "$@"\n'
    if not python and name in ("ccx.cmd", "ccx") and clone.name.lower() == "bin":           # a clone's own bin/
        file, clone = clone / "ccx", clone.parent
    elif not python or name != "ccx.py":
        return None
    if not all(os.path.isfile(x) for x in (file, clone / "ccx.py", clone / "ccx" / "cli.py")):
        return None
    if python and not re.fullmatch(r"(?:python3?|py)(?:\.exe)?", python, re.I):
        exe = _path(python, launcher)
        if exe is None or not re.fullmatch(r"python[\d.]*(?:\.exe)?", exe.name, re.I):
            return None
        return HEAD + f'exec {_word(exe)}{flags} {_word(file)} "$@"\n'
    # `python` alone is whatever PATH has: the clone's bin/ccx looks for one that is new enough
    own = clone / "bin" / "ccx"
    return HEAD + f'exec /bin/sh {_word(own)} "$@"\n' if os.path.isfile(own) else None


def _path(text: str, launcher: Path) -> Path | None:
    """A file named in a ccx.cmd, as cmd.exe reads the name; None when it is not there or cannot be told."""
    text = os.path.expandvars(re.sub(r"%~dp0\\?", lambda _: str(launcher.parent) + os.sep, text, flags=re.I))
    if re.search(r"[%^&|<>!]", text) or not os.path.isabs(text) or not os.path.isfile(text):
        return None
    return Path(os.path.normpath(text))


def look(p) -> list[tuple[str, Path, str]]:
    """What to do for Bash: ("drop", a file of ours that no longer fits, why), ("write", the file, its text), or
    ("leave", the file, why ccx does not write it)."""
    folders = _folders() if _here(p) else []
    launcher = next((f / n for f in folders for n in ("ccx.exe", "ccx.bat", "ccx.cmd") if os.path.isfile(f / n)), None)
    if launcher is None:
        return []
    made = launcher.suffix.lower() != ".exe"
    want, text = launcher.parent / "ccx", script(launcher) if made else None
    # only one that Bash takes now can be wrong; further down PATH it hides nothing, and it is right again when this
    # session's PATH (a virtual environment or a clone's bin/ in front, say) is gone
    at, end = folders.index(launcher.parent), next((i for i, f in enumerate(folders) if _theirs(f)), len(folders))
    near = folders[:min(end, at if text else end if made else at + 1)]
    old = [f for f in near if ours(f / "ccx") and not (text and _same(f, want.parent))]
    steps = [("drop", f / "ccx", f"PowerShell and cmd start {launcher}") for f in old]
    first = next((f for f in folders if f not in old and (_theirs(f) or ours(f / "ccx"))), None)
    if not made or first and _theirs(first):
        return steps
    mine = ours(want)
    if text is None or not mine and os.path.lexists(want):
        why = f"ccx cannot tell what {launcher} starts" if text is None else "something else has that name"
        return [*steps, ("leave", want, f"{why}. In Git Bash type `{launcher.name}`")]
    return steps if mine and _read(want) == text else [*steps, ("write", want, text)]


def add(p, plan) -> None:
    """`ccx sync`: write the missing file, or put right what an earlier one of ours does wrong."""
    for what, path, text in look(p):
        if what == "leave":
            plan.warnings.append(f"Git Bash does not find the `ccx` that PowerShell and cmd do, and {path} is not written: {text}")
        elif what == "drop":
            plan.do(f"remove {path} (the `ccx` for Git Bash; {text})", lambda path=path: _drop(plan, path))
        else:
            plan.do(f"write {path}, so that `ccx` works in Git Bash too", lambda path=path, text=text: _put(plan, path, text))


def _put(plan, path: Path, text: str) -> None:
    try:
        if ours(path):
            path.unlink()
        with open(path, "x", encoding="utf-8", newline="") as fh:       # x: never over a file that came up meanwhile
            fh.write(text)
    except OSError as e:
        plan.warnings.append(f"{path} could not be written ({e.strerror or e}): `ccx` alone does not work in Git Bash")


def remove(p, plan) -> None:
    """`ccx uninstall`: take away what `add` wrote, wherever on PATH it is."""
    for path in (f / "ccx" for f in _folders()) if _here(p) else ():
        if ours(path):
            plan.do(f"remove {path} (the `ccx` for Git Bash)", lambda path=path: _drop(plan, path))
        elif os.path.isfile(path) and _read(path).startswith(HEAD):
            plan.warnings.append(f"{path} was written by ccx and changed since: left alone")


def _drop(plan, path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        plan.warnings.append(f"{path} could not be removed ({e.strerror or e})")


def row(p) -> tuple[str, str] | None:
    """The line of `ccx doctor`, when there is something to say."""
    if not (steps := look(p)):
        return None
    what, path, text = steps[-1]
    if what == "leave":
        return "info", f"not the one PowerShell and cmd find, or none, and ccx does not write {path}: {text}"
    if what == "drop":
        return "missing", f"{path} starts another ccx than PowerShell and cmd do: {text}"
    return "missing", (f"PowerShell and cmd find ccx, Git Bash needs {path}, which is not there or out of date. Where ccx "
                       "may not write there, type the name with its ending, as in `ccx.cmd`")
