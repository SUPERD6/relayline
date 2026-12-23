"""Take back the "deny read" entries that Codex leaves on files on Windows because ccx asked for them (credential guard).

Codex's elevated Windows sandbox closes a file to its accounts with an entry in the file's permissions, and leaves it
there. ccx writes down, before a run, which files it names and whether they had such an entry already; switching the
guard off takes away only the ones it caused. Permissions are looked at and changed with Windows' own `icacls`; what is
in a file is never read."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

GROUP = "CodexSandboxUsers"          # the group the elevated sandbox's accounts are in (codex-cli 0.164.0)


def _folder(state: Path) -> Path:
    return state / "credential-guard"          # one small file per path: runs that start together cannot lose one


def _icacls(path: Path, *more: str) -> subprocess.CompletedProcess:
    return subprocess.run(["icacls", str(path), *more], capture_output=True, timeout=300, stdin=subprocess.DEVNULL)


def _files(path: str) -> list[Path]:
    """What a path or a pattern (only its last part can be one) stands for now."""
    p = Path(path)
    return sorted(p.parent.glob(p.name)) if "*" in p.name else [p] if os.path.lexists(p) else []


def marked(path: Path) -> bool | None:
    """The file denies Codex's sandbox accounts something; None = Windows did not say."""
    try:
        got = _icacls(path)
    except (OSError, subprocess.SubprocessError):
        return None
    if got.returncode:
        return None
    return any(GROUP.encode() in line and b"(DENY)" in line for line in got.stdout.splitlines())


def remember(state: Path, paths: list[str]) -> None:
    """Before Codex is started with these paths denied. A path already written down keeps what was found the first time."""
    folder = _folder(state)
    folder.mkdir(parents=True, exist_ok=True)
    for path in paths:
        note = folder / (hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:32] + ".json")
        if note.exists():
            continue
        before = any(marked(f) is not False for f in _files(path))       # not sure counts as there: then it is left alone
        tmp = note.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"path": path, "before": before}), encoding="utf-8")
        os.replace(tmp, note)


def take_back(state: Path) -> dict:
    """Remove the entries ccx caused: {"removed": n files, "left": [paths that had one before ccx], "failed": [paths]};
    {} when nothing was written down. What failed stays written down, so doing it again tries again."""
    out: dict = {"removed": 0, "left": [], "failed": []}
    notes = sorted(_folder(state).glob("*.json"))
    for note in notes:
        try:
            said = json.loads(note.read_text(encoding="utf-8"))
            path, before = said["path"], said["before"]
        except (OSError, ValueError, KeyError, TypeError):
            out["failed"].append(str(note))
            continue
        ok = True
        for f in _files(path):
            was = marked(f)
            if was is False:
                continue
            if before:
                out["left"].append(str(f))
                continue
            try:
                _icacls(f, "/remove:d", GROUP, *(["/T"] if f.is_dir() and not f.is_symlink() else []), "/C", "/Q")
            except (OSError, subprocess.SubprocessError):
                pass
            if marked(f) is False:
                out["removed"] += 1
            else:
                ok = False
                out["failed"].append(str(f))
        if ok:
            note.unlink(missing_ok=True)
    return out if notes else {}
