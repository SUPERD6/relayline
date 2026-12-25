"""#1228: a read-only run is held to it by its CLI's own settings, and not every CLI's are a guarantee. So ccx looks
itself: size and time of the files git knows of (tracked, or untracked and not ignored), of git's settings and its hooks,
before an attempt and once it ended. A notice only: someone else may be at work in the same folder, so it says what was
written meanwhile, not who did it, and puts nothing back. What git would start by itself is not left at a notice:
`gitconfig.py` compares that, for every run. Not seen: what .gitignore leaves out, another repository inside
this one, `.ccx/`, anything outside the repository, a folder that is no git repository.

git is only asked for the names, with the read-mode guard on (#766), so that it starts no program the folder names."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import time
from pathlib import Path

from . import holds
from .git_pending import guard_env
from .gitpaths import canonical, places
from .runners import git_exe
from .workspace import record_name, run_tree

TIMEOUT = 20.0          # for one look; past it nothing is claimed
FILES_MAX = 8
BRANCH = re.compile(rb'\[\s*branch\s*"(?:[^"\\]|\\.)*"\s*\]\s*(?:[#;].*)?', re.I)     # nothing else on that line
CLOCK = 2.0             # seconds: how coarse a file system's times may be


def look(cwd: Path, scratch: Path) -> dict | None:
    """{"at", "head", "files": {name: (its path, its mark)}}; None when git cannot tell, or not in time. Changes no file
    of the project; `scratch`: a folder ccx owns."""
    at, until = time.time(), time.monotonic() + TIMEOUT
    try:
        if holds.held(cwd, "git"):                       # #1656
            return None
        env = guard_env(scratch)

        def git(where: Path, *args: str) -> bytes | None:
            r = run_tree([git_exe(where), *args], cwd=where, capture_output=True, stdin=subprocess.DEVNULL, env=env,
                          timeout=max(0.1, until - time.monotonic()))
            return r.stdout if r.returncode == 0 else None

        def say(*args: str) -> str | None:
            return os.fsdecode(out) if (out := git(cwd, *args)) else None
        found = places(say, cwd, ("--show-toplevel",), ("--git-common-dir",), ("--git-dir",))
        if found is None:
            return None
        repo, *found = found
        # by its name in the project where it is that one: a `.git` that is a link may lead elsewhere at the next look
        link = repo / ".git"
        shared, own = (link if x == canonical(link) else x for x in found)
        names = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        if names is None:
            return None
        hooks = [f for f in (shared / "hooks").rglob("*") if not f.is_dir()]
        files = {b".git/config": (shared / "config", _settings(shared / "config")),
                 b".git/config.worktree": (own / "config.worktree", _mark(own / "config.worktree"))}
        files.update((os.fsencode(f".git/{f.relative_to(shared).as_posix()}"), (f, _mark(f)))
                     for f in (shared / "info" / "attributes", shared / "info" / "exclude", *hooks))
        for raw in names.split(b"\0"):
            if time.monotonic() > until:
                return None
            if raw and b"/.ccx/" not in b"/" + raw:
                try:
                    path = repo / os.fsdecode(raw)
                except UnicodeDecodeError:               # Windows, a name that is not UTF-8
                    continue
                files[raw] = (path, _mark(path))
        return {"at": at, "head": git(repo, "rev-parse", "--verify", "--quiet", "HEAD"), "files": files}
    except Exception:  # noqa: BLE001 - a look that fails never fails the run
        return None


def _mark(path: Path) -> tuple | None:
    try:
        st = path.lstat()                                # a link is not followed, no text is read
    except OSError:
        return None
    return ("folder",) if stat.S_ISDIR(st.st_mode) else (st.st_size, st.st_mtime_ns)


def _settings(path: Path) -> bytes | None:
    """The git settings without their `[branch ...]` sections: git writes those whenever anybody makes, pushes or deletes
    a branch, and rewrites the file for it. A digest, since the text can hold a password."""
    try:
        if not stat.S_ISREG(path.stat().st_mode):        # reading a pipe would never end
            return None
        text = path.read_bytes()
    except OSError:
        return None
    kept, branch = [], False
    for line in text.splitlines():
        if line.lstrip().startswith(b"["):               # another section may start on the same line
            branch = bool(BRANCH.fullmatch(line.strip()))
        if not branch:
            kept.append(line.strip())
    return hashlib.sha256(b"\n".join(kept)).digest()


def _written(was: dict, now: dict) -> set[bytes]:
    """A name that only left git's list or came into it (.gitignore, the index) is no write: the file itself says."""
    old, new = was["files"], now["files"]
    out = {n for n, (path, mark) in old.items() if (new[n][1] if n in new else _mark(path)) != mark}
    for n in new.keys() - old.keys():
        try:
            st = new[n][0].lstat()
        except OSError:
            continue
        if max(st.st_mtime, st.st_ctime) > was["at"] - CLOCK:       # ctime: a copy that kept its old time
            out.add(n)
    return out


def _again(was: dict) -> dict:
    """The same files once more without git, for a repository where git waits for a person: no new name is found."""
    return {**was, "files": {n: (path, (_settings if n == b".git/config" else _mark)(path))
                             for n, (path, _) in was["files"].items()}}


class Watch:
    """One run's looks: `start` before an attempt, `stop` once it ended. What happens in between (ccx's own check, say)
    is not the run's."""

    def __init__(self, cwd: Path, scratch: Path):
        self.cwd, self.scratch, self.was, self.written, self.moved = cwd, scratch, None, set(), False
        self.known_only = False

    def start(self) -> None:
        self.was = look(self.cwd, self.scratch)

    def stop(self) -> dict | None:
        """For the record, over all attempts so far: {"files": the first names, "count": all of them, "head": True when
        HEAD moved, "known_only": True when git waits for a person, so that new files and HEAD were not looked at}; None
        when nothing was written or it cannot be told."""
        was, self.was = self.was, None
        now = look(self.cwd, self.scratch) if was else None
        if was and now is None and holds.held(self.cwd, "git"):         # the run itself was held just now (#1656)
            now, self.known_only = _again(was), True
        if was and now:
            self.written |= _written(was, now)
            self.moved |= was["head"] != now["head"]
        if not (self.written or self.moved or self.known_only):
            return None
        return {"files": [record_name(n) for n in sorted(self.written)[:FILES_MAX]], "count": len(self.written),
                **({"head": True} if self.moved else {}), **({"known_only": True} if self.known_only else {})}


def said(found: dict) -> str:
    """For the receipt's last line."""
    from .printed import spaced
    n, names = found["count"], [spaced(x) for x in found["files"][:3]]
    names += [f"+{n - len(names)} more"] if n > len(names) else []
    what = [f"{n} file{'s were' if n != 1 else ' was'} written or removed ({', '.join(names)})"] if n else []
    what += ["HEAD moved to another commit"] if found.get("head") else []
    line = f"{' and '.join(what)} while this read-only run worked: by it, or by someone else here" if what else ""
    if not found.get("known_only"):
        return line
    return (line or "no file git knew of was written while this read-only run worked") + (
        "; new files and HEAD were not looked at, since git waits for a person here")
