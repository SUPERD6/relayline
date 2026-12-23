"""Windows: the program an acceptance check starts by its bare name, and same-named files in the task directory (#774).

cmd.exe looks for a bare name (`ruff`, `git`) in the current directory before PATH, and for a check that is the folder
the sub-agent worked in. `look` reads that folder before the check runs and says two things:

- `skip`: files that came in since the run began and have the name of a program on PATH. The check then runs without
  the current directory in the search (NoDefaultCurrentDirectoryInExePath, for everything it starts), so the program on
  PATH is the one that runs. `[check] skip_new_programs = false` switches this off (then such a file is labelled).
- `label`: a file the check does start by its bare name although it is new, changed or git-ignored since the run began:
  one that is on PATH nowhere (a `build.bat` the task asked for), or one the project already had. It runs as before.

Either one makes a passed check weak evidence (assessment.check_status): somebody looks once before it counts.

Only the names are looked at, never what a file does. Not seen: a program that searches the current directory on its
own, a folder of the project that is itself on PATH, a program the check starts in another folder than its own and the
ones named by a `cd` in the command, and what the check's own files (tests, a Makefile) do."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable, NamedTuple

PATHEXT = ".COM;.EXE;.BAT;.CMD"
PROGRAMS = (".com", ".exe", ".bat", ".cmd")     # started by a bare name from anywhere; other PATHEXT types only by cmd.exe
_PART = re.compile(r'(?:"[^"]*"?|[^"&|()\r\n])+')
_WORD = re.compile(r'"[^"]*"|\S+')


class Found(NamedTuple):
    label: str = ""
    skip: tuple[str, ...] = ()


def base_of(log_dir: Path | None) -> str | None:
    """What git had when the run began: undo.json in the run's folder."""
    try:
        snap = json.loads((Path(log_dir) / "undo.json").read_text(encoding="utf-8")) if log_dir else {}
        return snap.get("start_tree") or snap.get("base")
    except (OSError, ValueError, AttributeError):
        return None


def commands(ran: str, cwd: Path) -> list[tuple[str, Path]]:
    """(the word a part of a cmd.exe line starts with, the folder it is looked up in) for every part between `&`, `|`
    and brackets, after `call`, `start` and `cmd /c`, with the folder a `cd` or `pushd` before it moved to. Paths are
    left out: they name their file."""
    out, here, back = [], Path(cwd), []
    for part in _PART.findall(ran):
        words = [w.strip('"') for w in _WORD.findall(part.strip().lstrip("@"))]
        while words:
            first = words[0].lower()
            if first in ("call", "start") or first.startswith("/") or not first:
                words = words[1:]
            elif first in ("cmd", "cmd.exe") and any(w.lower() in ("/c", "/k") for w in words):
                out.append((words[0], here))
                rest = part[re.search(r"(?i)\s/[ck]\b", part).end():].strip()
                return out + commands(rest[1:-1] if rest[:1] == rest[-1:] == '"' else rest, here) + commands(
                    ran[ran.index(part) + len(part):], here)
            else:
                break
        if not words:
            continue
        first, rest = words[0].lower(), [w for w in words[1:] if w.lower() != "/d"]
        if first in ("cd", "chdir", "pushd"):
            back += [here] if first == "pushd" else []
            here = here / rest[0] if rest else here
        elif first == "popd":
            here = back.pop() if back else here
        elif not any(c in first for c in "\\/:"):
            out.append((words[0], here))
    return out


def _files(folder: Path) -> dict[str, str]:
    try:
        return {f.name.lower(): f.name for f in folder.iterdir() if f.is_file()}
    except OSError:
        return {}


def _named(word: str, exts: list[str]) -> list[str]:
    """The file names cmd.exe tries for `word`, in its order."""
    return [(word + e).lower() for e in ([""] if "." in word else []) + exts]


def _state(folder: Path, name: str, ref: str | None, git: Callable) -> str:
    """"new", "changed" or "same" since `ref`; "unknown" where git cannot tell."""
    if not ref:
        return "unknown"
    if git(folder, "rev-parse", "--verify", "-q", f"{ref}:./{name}")[0] != 0:
        return "new"
    # `git diff` compares as git does (autocrlf, filters): a CRLF `gradlew.bat` committed under autocrlf=false is
    # unchanged under =true; hash-object would call it changed
    return "changed" if git(folder, "diff", "--no-ext-diff", "--quiet", ref, "--", name)[0] != 0 else "same"


def look(ran: str, cwd: Path, env: dict[str, str], git: Callable, base: str | None = None, *, skip: bool = True,
         cmd_exe: bool = True) -> Found:
    """See the module docstring. `git(folder, *args) -> (exit code, output)`; `base`: a commit or tree from when the run
    began, HEAD without one; `cmd_exe` False: another shell runs the check, only what it starts may look here."""
    from .osproc import which
    upper = {k.upper(): v for k, v in env.items()}
    exts = [e for e in (upper.get("PATHEXT") or PATHEXT).split(";") if e]
    cwd = Path(os.path.abspath(cwd))
    root = os.path.normcase(os.path.realpath(cwd))

    def inside(entry: str) -> bool:
        real = os.path.normcase(os.path.realpath(entry.strip().strip('"') or "."))
        return real == root or real.startswith(root.rstrip(os.sep) + os.sep)

    path = os.pathsep.join(e for e in (upper.get("PATH") or "").split(os.pathsep) if e.strip() and not inside(e))

    def on_path(name: str) -> bool:
        return bool(which(name, path=path, exts=tuple(exts)))

    def asked(folder: Path, *args: str) -> tuple[int, str]:
        try:
            return git(folder, *args)
        except OSError:                             # no git here, or ccx holds it: cannot tell
            return -1, ""

    words = commands(ran, cwd) if cmd_exe else []
    started: dict[Path, list[str]] = {cwd: []}
    for word, folder in words:
        started.setdefault(folder, []).append(word)
    label, passed, needed = "", [], False
    for folder, names in started.items():
        files = _files(folder)
        used = {next((n for n in _named(w, exts) if n in files), ""): w for w in names}
        used.pop("", None)
        look_at = [f for f in files if f in used or os.path.splitext(f)[1] in PROGRAMS and on_path(os.path.splitext(f)[0])]
        ref = next((r for r in (base, "HEAD") if r and asked(
            folder, "rev-parse", "--verify", "-q", f"{r}^{{tree}}")[0] == 0), None) if look_at else None
        for low in look_at:
            state = _state(folder, files[low], ref, asked)
            shown = files[low] if folder == cwd else os.path.relpath(folder / files[low], cwd)
            if state == "new" and (low not in used or on_path(used[low])):
                passed.append(shown)
            elif low in used:
                label = label or (shown if state != "same" else "")
                needed = needed or state in ("same", "changed")
    # a check that starts a program the project had here (`gradlew build`) cannot do without the current directory
    if passed and (needed or not skip):
        return Found(label or passed[0])
    return Found("" if passed else label, tuple(passed))
