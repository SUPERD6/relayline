"""Take back the "deny read" entries that Codex leaves on files on Windows because ccx asked for them (credential guard).

Codex's elevated Windows sandbox closes a file to its accounts with an entry in the file's permissions, and leaves it
there. ccx writes down, before a run, what it names and which of those files had such an entry already; switching the
guard off takes away the others. Permissions are looked at and changed with Windows' own `icacls`; what is in a file is
never read."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
from itertools import islice
from pathlib import Path

from .osproc import exe_path

GROUP = "CodexSandboxUsers"          # the group the elevated sandbox's accounts are in (codex-cli 0.164.0)
MOST = 200                           # files one pattern may stand for: Windows is asked about each, one at a time


def _folder(state: Path) -> Path:
    return state / "credential-guard"          # one small file per path, kept: jobs that start together lose none


def _icacls(path: str, *more: str) -> subprocess.CompletedProcess:
    return subprocess.run([exe_path("icacls"), path, *more], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)


def _files(path: str, most: int | None = None) -> list[str]:
    """What a path or a pattern stands for now. ValueError for more than `most`."""
    found = [path]
    if "*" in path:
        found = list(islice(glob.iglob(path, recursive=True, include_hidden=True), most and most + 1))
    if most and len(found) > most:
        raise ValueError(f"credential guard: {path} stands for more than {most} files; name the folder instead")
    return sorted(str(Path(f)) for f in found if os.path.lexists(f))


def marked(path: str) -> bool | None:
    """The file itself denies Codex's sandbox accounts something (not only the folder it is in); None = Windows did not
    say."""
    try:
        got = _icacls(path)
    except (OSError, subprocess.SubprocessError):
        return None
    if got.returncode:
        return None
    rights = [line.split(GROUP.encode() + b":", 1)[-1] for line in got.stdout.splitlines() if GROUP.encode() in line]
    return any(b"(DENY)" in x and b"(I)" not in x for x in rights)


def _one(f: str) -> str:
    """The same text for every way to write one file."""
    return os.path.normcase(os.path.realpath(f))


def _notes(state: Path) -> tuple[dict[str, str], set[str], list[str], list[str]]:
    """(every file ccx named, by `_one`; those of them that had an entry before ccx; notes that cannot be read; paths
    that stand for nothing now)."""
    named, had, bad, gone = {}, set(), [], []
    for note in sorted(_folder(state).glob("*.json")):
        try:
            said = json.loads(note.read_text(encoding="utf-8"))
            path, before = str(said["path"]), [str(f) for f in said["had"]]
        except (OSError, ValueError, KeyError, TypeError):
            bad.append(str(note))
            continue
        files = _files(path)
        named.update({_one(f): f for f in files})
        had.update(map(_one, before))
        if not files and "*" not in path:
            gone.append(path)
    return named, had, bad, gone


def remember(state: Path, paths: list[str]) -> None:
    """Before Codex is started with these paths denied. What was found the first time stands, also for a file that a
    new path names again: later the entries can be ccx's own."""
    folder = _folder(state)
    folder.mkdir(parents=True, exist_ok=True)
    ours = None
    for path in paths:
        note = folder / (hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:32] + ".json")
        if note.exists():
            continue
        if ours is None:
            named, before, *_ = _notes(state)
            ours = set(named) - before
        # not sure counts as there: then it is left alone
        had = [f for f in _files(path, MOST) if _one(f) not in ours and marked(f) is not False and os.path.lexists(f)]
        try:
            out = open(note, "x", encoding="utf-8")
        except FileExistsError:                  # a job that started at the same time was first
            continue
        try:
            with out:
                json.dump({"path": path, "had": had}, out)
        except OSError:
            note.unlink(missing_ok=True)         # half a note would stay unreadable
            raise


def take_back(state: Path) -> dict:
    """Remove the entries ccx caused: {"removed": files, "left": those that had one before ccx, "failed": files,
    "not_there": files}; {} when ccx never wrote anything down. The notes stay: a job still running can bring an entry
    back, and a drive that is not there now can come back with one."""
    named, had, bad, gone = _notes(state)
    out: dict = {"removed": [], "left": [], "failed": bad, "not_there": gone}
    for one, f in sorted(named.items()):
        was = marked(f)
        if was is False or not os.path.lexists(f):
            continue
        if one in had:
            out["left"].append(f)
            continue
        try:
            _icacls(f, "/remove:d", GROUP, "/Q")           # a folder's own entry; what its files inherit goes with it
        except (OSError, subprocess.SubprocessError):
            pass
        if marked(f) is False:
            out["removed"].append(f)
        else:
            out["failed"].append(f)
    return out if named or bad or gone else {}
