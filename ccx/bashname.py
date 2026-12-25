"""Git Bash finds ccx too, where only a hand-made `ccx.cmd` is on PATH (#1997, Windows).

PowerShell and cmd find `ccx.cmd`; Bash looks for `ccx` or `ccx.exe` and says "command not found", and Bash is what Claude
Code runs its commands in. `ccx sync --apply` then puts a small `ccx` next to that file, as npm does for its commands: it
starts what the `ccx.cmd` starts, which is read from its text. A name that is taken is left alone; `ccx doctor` shows
what is missing and `ccx uninstall --apply` takes away what this wrote. pip, pipx, uv and the `bin/` of a clone bring
a name of their own for Bash and need nothing."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .wake import trial_hub

HEAD = ("#!/bin/sh\n"
        "# Written by `ccx sync --apply`: Git Bash does not find the ccx.cmd beside it (`ccx uninstall --apply` removes it).\n")
_WORD = r"'(?:[^'\n]|'\\'')*'"
_OURS = re.compile(re.escape(HEAD) + rf'(?:\[ -f {_WORD} \] && exec {_WORD} -X utf8 {_WORD} "\$@"\n)?exec (?:sh )?{_WORD} "\$@"\n')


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


def _read(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if os.name == "nt" else "latin-1", "replace")


def _bash_runs(folder: Path) -> bool:
    """Whether Bash takes a `ccx` from this folder: an .exe, or a file that says what runs it."""
    return (folder / "ccx.exe").is_file() or (folder / "ccx").is_file() and (_read(folder / "ccx") or "")[:2] in ("#!", "MZ")


def ours(path: Path) -> bool:
    """A file this module wrote and nobody has changed since."""
    return path.is_file() and bool(_OURS.fullmatch(_read(path) or ""))


def _starts(launcher: Path) -> Path | None:
    """The ccx.py or ccx.exe that a ccx.cmd starts; None when its text names none that is there, or more than one."""
    text = "\n".join(line for line in (_read(launcher) or "").splitlines() if not re.match(r"\s*@?\s*(?:rem\b|::)", line, re.I))
    text = re.sub(r"%~dp0\\?", lambda _: str(launcher.parent) + os.sep, text, flags=re.I)
    found = {}
    for quoted, bare in re.findall(r'"([^"\n]*)"|([^\s"]+)', text):
        name = os.path.expandvars(quoted or bare)
        if not re.search(r"[\\/]ccx(?:\.(?:py|cmd|exe))?\Z", name, re.I) or not os.path.isabs(name):
            continue
        file = Path(os.path.normpath(name))
        if file.suffix.lower() in ("", ".cmd") and file.parent.name.lower() == "bin":      # a clone's own bin/
            file = file.parent.parent / "ccx.py"
        if file.is_file() and (file.suffix.lower() == ".exe" or (file.parent / "ccx" / "cli.py").is_file()):
            found[os.path.normcase(str(file))] = file
    return next(iter(found.values())) if len(found) == 1 else None


def _word(path) -> str:
    return "'" + str(path).replace("\\", "/").replace("'", "'\\''") + "'"


def script(target: Path) -> str:
    """The text of the `ccx` for Bash. A clone's ccx.py runs with the Python that runs this; when that one is gone,
    the clone's own bin/ccx looks for another."""
    if target.suffix.lower() == ".exe":
        return HEAD + f'exec {_word(target)} "$@"\n'
    py = _word(sys.executable)
    return (HEAD + f'[ -f {py} ] && exec {py} -X utf8 {_word(target)} "$@"\n'
            f'exec sh {_word(target.parent / "bin" / "ccx")} "$@"\n')


def look(p) -> tuple[str, Path, str] | None:
    """What Bash lacks: ("write", the file, its text), or ("leave", the file, why ccx does not write it). None: nothing."""
    if not _here(p):
        return None
    folders = _folders()
    launcher = next((f / n for f in folders for n in ("ccx.exe", "ccx.bat", "ccx.cmd") if (f / n).is_file()), None)
    if launcher is None or launcher.suffix.lower() == ".exe":
        return None
    here = launcher.parent / "ccx"
    first = next((f for f in folders if _bash_runs(f)), None)
    if first is not None and not (first == launcher.parent and ours(here)):
        return None
    target = _starts(launcher)
    if first is None and os.path.lexists(here):
        return "leave", here, f"something else has that name. In Git Bash type `{launcher.name}`"
    if target is None:
        return None if first else ("leave", here, f"ccx cannot tell what {launcher} starts. In Git Bash type `{launcher.name}`")
    text = script(target)
    return None if first and _read(here) == text else ("write", here, text)


def add(p, plan) -> None:
    """`ccx sync`: write the missing file, or bring one of ours up to date."""
    if not (row := look(p)):
        return
    what, path, text = row
    if what == "leave":
        plan.warnings.append(f"Git Bash does not find `ccx`, and {path} is not written: {text}")
        return
    plan.do(f"write {path}, so that `ccx` works in Git Bash too", lambda: _put(plan, path, text))


def _put(plan, path: Path, text: str) -> None:
    try:
        if ours(path):
            path.unlink()
        with open(path, "x", encoding="utf-8", newline="") as fh:       # x: never over a file that came up meanwhile
            fh.write(text)
    except OSError as e:
        plan.warnings.append(f"{path} could not be written ({e.strerror or e}). In Git Bash type `ccx.cmd`")


def remove(p, plan) -> None:
    """`ccx uninstall`: take away what `add` wrote, wherever on PATH it is."""
    for path in (f / "ccx" for f in _folders()) if _here(p) else ():
        if ours(path):
            plan.do(f"remove {path} (the `ccx` for Git Bash)", lambda path=path: _drop(plan, path))
        elif (_read(path) or "").startswith(HEAD):
            plan.warnings.append(f"{path} was written by ccx and changed since: left alone")


def _drop(plan, path: Path) -> None:
    try:
        path.unlink()
    except OSError as e:
        plan.warnings.append(f"{path} could not be removed ({e.strerror or e})")


def row(p) -> tuple[str, str] | None:
    """The line of `ccx doctor`, when there is something to say."""
    if not (found := look(p)):
        return None
    what, path, text = found
    if what == "leave":
        return "info", f"not found there, and ccx does not write {path}: {text}"
    return "missing", f"PowerShell and cmd find ccx, Git Bash does not (or the file there is out of date): {path}"
