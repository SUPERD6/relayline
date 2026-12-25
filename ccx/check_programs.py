"""Windows: the program an acceptance check starts by its bare name, and same-named files in the task directory (#774).

cmd.exe looks for a bare name (`ruff`, `git`) in the current directory before PATH, and for a check that is the folder
the sub-agent worked in. `look` reads that folder before the check runs and says two things:

- `skip`: files that came in since the run began and have the name of a program on PATH. The check then runs without
  the current directory in the search (NoDefaultCurrentDirectoryInExePath, for everything it starts), so the program on
  PATH is the one that runs. `[check] skip_new_programs = false` switches this off (then such a file is labelled).
- `label`: files the check may start although they are new or changed since the work began, or nobody can tell: a
  `build.bat` the task asked for, a script the person has not committed. They run as before. A check that starts any
  file of the folder by a name PATH does not have needs the folder in the search, so nothing is passed over then.

Either one makes a passed check weak evidence (assessment.check_status): somebody looks once before it counts.

Only the names are looked at, never what a file does. Not seen: a program that searches the current directory on its
own, a folder of the project that is itself on PATH, a program the check starts in another folder than its own and the
ones named by a `cd` in the command, one named behind `if`, `for` or a `%VARIABLE%`, and what the check's own files (tests, a
Makefile) do."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable, NamedTuple

PATHEXT = ".COM;.EXE;.BAT;.CMD"
PROGRAMS = (".com", ".exe", ".bat", ".cmd")     # started by a bare name from anywhere; other PATHEXT types only by cmd.exe
# what cmd.exe runs itself: the commands `cmd /?` lists (the file that holds them is cmd.exe)
CMD_INTERNAL = frozenset("""assoc break call cd chdir cls color copy date del dir echo endlocal erase exit for ftype goto
    if md mkdir mklink move path pause popd prompt pushd rd ren rename rmdir rem set setlocal shift start time title
    type ver verify vol""".split())
_PART = re.compile(r'(?:"[^"]*"?|[<>]&|[^"&|()\r\n])+')
_WORD = re.compile(r'"[^"]*"|\S+')


class Found(NamedTuple):
    label: str = ""
    skip: tuple[str, ...] = ()


class Start(NamedTuple):
    """What is known of the folder from when the work began."""
    ref: str | None = None                      # a commit or tree
    folder: str = ""                            # the folder whose program files are listed in `programs`
    programs: tuple[str, ...] = ()              # git-ignored ones too
    untracked: tuple[str, ...] | None = None    # from the top of the repository; None: nobody looked
    first: "Start | None" = None                # the start of the work this run goes on with, when that is earlier


def programs_in(cwd: Path) -> dict:
    """For undo.json when a run begins: git says nothing about the files it ignores."""
    return {"folder": _real(cwd), "names": sorted(f for f in _files(Path(cwd)) if os.path.splitext(f)[1] in PROGRAMS)}


def begin(cwd: Path, ref: str | None) -> Start:
    """The start of work that keeps no undo.json, read before it."""
    had = programs_in(cwd)
    return Start(ref, had["folder"], tuple(had["names"]))


def start_of(log_dir: Path | None) -> Start:
    """The start of a run: undo.json in its folder."""
    try:
        snap = json.loads((Path(log_dir) / "undo.json").read_text(encoding="utf-8")) if log_dir else {}
        if snap.get("store"):                       # a folder without git (ccx/folders.py): git here knows no `base`
            return Start()
        first = _read(snap["chain_start"]) if snap.get("chain_start") else None
        return _read(snap)._replace(first=first)
    except (OSError, ValueError, AttributeError, TypeError):
        return Start()


def _read(snap: dict) -> Start:
    had = snap.get("programs") or {}
    return Start(snap.get("start_tree") or snap.get("base"), had.get("folder") or "", tuple(had.get("names") or ()),
                 tuple(snap["untracked"]) if "untracked" in snap else None)


def first_start(snap: dict | None) -> dict | None:
    """For the undo.json of a run that goes on from the one that began with `snap`: where that work began."""
    return snap and (snap.get("chain_start") or
                     {k: snap[k] for k in ("base", "start_tree", "programs", "untracked") if k in snap})


def _real(folder: Path | str) -> str:
    return os.path.normcase(os.path.realpath(folder))


def commands(ran: str, cwd: Path) -> list[tuple[str, Path]]:
    """(the word a part of a cmd.exe line starts with, the folder it is looked up in) for every part between `&`, `|`
    and brackets, after `call`, `start` and `cmd /c`, with the folder a `cd` or `pushd` before it moved to. Paths are
    left out: they name their file."""
    out, here, back = [], Path(cwd), []
    for part in _PART.findall(ran):
        words = [w.strip('"') if w[0] == '"' else re.split("[<>]", w)[0] for w in _WORD.findall(part.strip().lstrip("@"))]
        while words:
            first = words[0].lower()
            if first in ("call", "start") or first.startswith("/") or not first:
                words = words[1:]
            elif first in ("cmd", "cmd.exe") and (shell := re.search(r"(?i)\s/[ck]\b", part)):
                out.append((words[0], here))
                rest = part[shell.end():].strip()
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
        elif not any(c in first for c in "\\/:") and first not in CMD_INTERNAL:
            out.append((words[0], here))
    return out


def _files(folder: Path) -> dict[str, str]:
    out = {}
    try:
        for f in sorted(folder.iterdir()):
            try:
                if f.is_file():
                    out[f.name.lower()] = f.name
            except OSError:                         # this one cannot be read: the others still count
                out[f.name.lower()] = f.name
    except OSError:
        pass
    return out


def _named(word: str, exts: list[str]) -> list[str]:
    """The file names cmd.exe tries for `word`, in its order."""
    return [(word + e).lower() for e in ([""] if "." in word else []) + exts]


def _state(folder: Path, name: str, start: Start, git: Callable) -> str:
    """"new" since the run began (known, not guessed), "late" (new since the work it goes on with began), "changed",
    "same", or "unknown"."""
    state = _since(folder, name, start, git)
    if start.first and state in ("same", "unknown"):
        before = _since(folder, name, start.first, git)
        return "late" if before == "new" else state if before == "same" else before
    return state


def _since(folder: Path, name: str, start: Start, git: Callable) -> str:
    def tree(ref: str | None) -> str | None:
        return ref if ref and git(folder, "rev-parse", "--verify", "-q", f"{ref}^{{tree}}")[0] == 0 else None

    def has(ref: str) -> bool:
        return git(folder, "rev-parse", "--verify", "-q", f"{ref}:./{name}")[0] == 0

    ref = tree(start.ref)
    at = ref or tree("HEAD")
    if at and has(at):
        # `git diff` compares as git does (autocrlf, filters): a CRLF `gradlew.bat` committed under autocrlf=false is
        # unchanged under =true; hash-object would call it changed
        if git(folder, "diff", "--no-ext-diff", "--quiet", at, "--", name)[0] != 0:
            return "changed"
        return "unknown" if start.ref and not ref else "same"       # in HEAD, and since when cannot be read any more
    if start.folder == _real(folder) and os.path.splitext(name)[1].lower() in PROGRAMS:
        return "unknown" if name.lower() in start.programs else "new"
    if not ref:
        return "unknown"
    if has("HEAD"):                                 # it came in with a commit
        return "new"
    if start.untracked is None or git(folder, "check-ignore", "-q", "--", name)[0] == 0:
        return "unknown"
    return "unknown" if git(folder, "rev-parse", "--show-prefix")[1] + name in start.untracked else "new"


def look(ran: str, cwd: Path, env: dict[str, str], git: Callable, start: Start = Start(), *, skip: bool = True,
         cmd_exe: bool = True) -> Found:
    """See the module docstring. `git(folder, *args) -> (exit code, output)`; `cmd_exe` False: another shell runs the
    check, only what it starts may look here."""
    from .osproc import which
    upper = {k.upper(): v for k, v in env.items()}
    exts = [e for e in (upper.get("PATHEXT") or PATHEXT).split(";") if e]
    cwd = Path(os.path.abspath(cwd))
    root = _real(cwd)

    def inside(entry: str) -> bool:
        real = _real(entry.strip().strip('"') or ".")
        return real == root or real.startswith(root.rstrip(os.sep) + os.sep)

    path = os.pathsep.join(e for e in (upper.get("PATH") or "").split(os.pathsep) if e.strip() and not inside(e))

    def on_path(name: str) -> bool:
        return bool(which(name, path=path, exts=tuple(exts)))

    def asked(folder: Path, *args: str) -> tuple[int, str]:
        try:
            return git(folder, *args)
        except OSError:                             # no git here, or ccx holds it: cannot tell
            return -1, ""

    def shown(file: Path) -> str:
        try:
            return os.path.relpath(file, cwd)
        except ValueError:                          # on another drive
            return str(file)

    started: dict[Path, list[str]] = {cwd: []}
    for word, folder in commands(ran, cwd) if cmd_exe else []:
        started.setdefault(folder, []).append(word)
    label, passed, needed = [], [], False
    for folder, names in started.items():
        files = _files(folder)
        used = {next((n for n in _named(w, exts) if n in files), ""): w for w in names}
        used.pop("", None)
        for low, name in files.items():
            if low not in used and not (os.path.splitext(low)[1] in PROGRAMS and on_path(os.path.splitext(low)[0])):
                continue
            state = _state(folder, name, start, asked)
            if state == "new" and (low not in used or on_path(used[low])):
                passed.append(shown(folder / name))
                continue
            needed = needed or low in used
            if state in ("late", "changed") or low in used and state != "same":
                label.append(shown(folder / name))
    # a check that starts a file of this folder (`gradlew build`) cannot do without the current directory
    if passed and (needed or not skip):
        label, passed = label + passed, []
    return Found(", ".join(label), tuple(passed))
