"""What a run left in the repository's git config (#1656): a warning, or a stop until a person has looked. A read-only
run as well: nothing but the settings of its CLI keeps it from writing there.

`.git/config` is in no diff, and some of its keys name programs git starts by itself, say where a push goes or who a
commit is by. Codex keeps `.git` read-only in its workspace-write sandbox; Claude's edit tools do too, but ccx lets its
write runs call `git` and `python`. Blocking the file is no way out: `git push -u`, `git checkout --track` and `git
branch -m` write it and fail when they cannot. So it is read before and after, and what those commands do not write is
named. Key names only: a value can hold a token, and so can the middle part of a key (`url.https://<token>@…`).

The hooks folder is compared the same way (#1674): git starts what is in it with no setting at all. So are the config
and the hooks of the submodules, which `git status` out here goes into: those git keeps in `modules/`, and
every repository the index or `.gitmodules` names, wherever its git folder is.

A few keys make git start a program by itself, or read its settings or an address from somewhere else (`RISKY`). When
one of those changed, the next git command in that repository could run what the sub-agent wrote, so the run ends
there: no check, no review, and `runners.git_exe` gives ccx no git in that repository until a person has looked and
said so (`holds.py`, `ccx held --kind git --ok`). ccx never puts the file back.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import stat
import struct
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Set
from contextlib import suppress
from itertools import takewhile
from pathlib import Path

from . import holds
from .runners import exe_path, git_exe, real_objects

# what `git push -u`, `git checkout --track`, `git branch -m`, `git submodule add` / `init` and editors write
ORDINARY = re.compile(r"branch\..+\.(?:merge|rebase|description|vscode-merge-base)|submodule\..+\.(?:url|active)",
                      re.I | re.S)
REMOTE = re.compile(r"branch\..+\.(?:push)?remote", re.I | re.S)    # ordinary with the name of a remote, not an address
UPDATE = re.compile(r"submodule\..+\.update", re.I | re.S)          # ordinary with one of git's words, not a command
UPDATES = {"checkout", "rebase", "merge", "none"}
# Every key in git's own documentation (git-config, 2.54) whose value is a program git starts, or that sends git to
# other settings, another address or another working tree; and git-lfs's two that name programs.
RISKY = re.compile(r"""
    alias\..+ | hook\..+ | pager\..+
  | core\.(?:alternaterefscommand|askpass|editor|fsmonitor|gitproxy|hookspath|pager|sshcommand|worktree)
  | sequence\.editor | interactive\.difffilter | init\.templatedir | gc\.recentobjectshook
  | uploadpack\.packobjectshook | imap\.tunnel
  | credential\.(?:.+\.)?helper
  | diff\.external | diff\..+\.(?:command|textconv) | merge\..+\.driver | filter\..+\.(?:clean|smudge|process)
  | (?:diff|merge)tool\..+\.(?:cmd|path) | guitool\..+\.cmd
  | gpg\.(?:.+\.)?program | gpg\.ssh\.defaultkeycommand
  | (?:browser|man)\..+\.(?:cmd|path) | (?:web|help)\.browser | man\.viewer
  | instaweb\.(?:browser|httpd|modulepath)
  | sendemail\.(?:.+\.)?(?:smtpserver|sendmailcmd|tocmd|cccmd|headercmd)
  | tar\..+\.command | trailer\..+\.(?:command|cmd)
  | remote\..+\.(?:receivepack|uploadpack|vcs) | submodule\..+\.update
  | include\.path | includeif\..+\.path | url\..+\.(?:push)?insteadof | protocol\.(?:.+\.)?allow
  | lfs\.(?:customtransfer|extension)\..+
""", re.I | re.S | re.X)
PLAIN = re.compile(r"[\w./+-]{1,60}")     # a middle part shown as it is; anything else becomes "…"
UNREADABLE = "(git cannot read this file)"
MOVED = "(`.git` leads to another repository)"
NOT_KEPT = "(ccx could not write down that it stopped here)"
NOT_READ = "(ccx cannot read what it stopped earlier)"
KEPT = 50
_SAID: dict[bytes, bytes] = {}  # what is in a config file -> what git lists of it
WAITS = (0.1, 0.3, 0.6)         # Windows: while another process writes a file, nobody can open it for a moment (#1840)
HOOK_BYTES = 4 * 1024 * 1024    # a hook larger than this is known by its size and date
GIT_READS = ("HEAD", "commondir", "config", "config.worktree", "gitdir", "index", "objects", "refs")       # in a git folder, beside the hooks
MANY = 4000                     # places where a file that is included can be


class Cut(KeyboardInterrupt):
    """Ctrl+C while a file was waited for: settle writes down that nobody has looked before it goes on."""


Hooks = dict[str, str]          # file name -> its content \0 the links on the way \0 where they end \0 its own link
CLOSED = "cannot be looked at"  # ... or this: a broken link, say
FOLDER = "a folder"             # ... or this: a link to one
ELSEWHERE = "as ccx sees it: "  # ... with this in front: ccx cannot say what git finds there
Dirs = tuple[Path, Path]        # (the git folder the worktrees share, this working tree's own one)


class State(dict):
    """config file -> its keys, None when it cannot be read. Of every git folder from the run's folder up, `taken` (the
    one git goes by) first: a run can make git pass over that one and take another. `asked`: what git itself says."""
    taken: Dirs | None = None
    asked: Dirs | None = None
    ids: Set[str] = frozenset()     # of `taken`: a run can rename the folder around it
    leads: dict[Path, Dirs | None] = {}     # the other working trees of that repository (holds.leads)
    hooks: dict[Path, Hooks | None] = {}    # hooks folder -> what is in it; None when it cannot be read
    hooks_at: Path | None = None    # the folder git takes (core.hooksPath)
    hooks_of: dict[Path, Path] = {} # a folder core.hooksPath names, in any working tree -> the shared git folder there
    hooks_all: str = ""             # core.hooksPath for every repository: the person's own config, the system's
    trees: dict[Path, bool] = {}    # every working tree of these repositories -> has it a `.git`
    modules: dict[Path, bytes | None] = {}  # a submodule's config file as it is; git reads it only once it changed
    astray: dict[Path, tuple[tuple[str, str], Path]] = {}       # files git reads where a link leads every program elsewhere (_astray)


def _files(common: Path, own: Path) -> tuple[Path, Path, Path]:
    # the main working tree's own file too: a run in a linked one can write it
    return common / "config", common / "config.worktree", own / "config.worktree"


def _worktrees(taken: Dirs | None) -> list[Path]:
    """The own files of all its linked worktrees: a run in one of them, or in the main one, can write another one's."""
    try:
        return sorted(taken[0].glob("worktrees/*/config.worktree")) if taken else []
    except OSError:
        return []


def _folders(cwd: Path) -> tuple[Dirs | None, list[Dirs]]:
    """(the one git takes, every one from `cwd` up)."""
    try:
        found = holds.repo_dirs(cwd)
        return found and found[1:], holds.git_folders(cwd)
    except (OSError, ValueError, RuntimeError):
        return None, []


def _decoded(names: list[bytes]) -> list[str]:
    """Without those that are no name on this system (Windows): one of them hides no other."""
    out = []
    for name in names:
        with suppress(ValueError):
            out.append(os.fsdecode(name))
    return out


def _values(key: bytes, text: bytes) -> list[str]:
    """What a config file gives this key as a path, read without git."""
    return _decoded([re.sub(rb'\\(["\\])', rb"\1", said.strip(b'"')) for said in
                     re.findall(rb"(?im)^[ \t]*" + key + rb"[ \t]*=[ \t]*(.+?)[ \t\r]*$", text)])


def _index_links(index: bytes) -> list[str]:
    """The paths where this index says "a repository of its own" (gitlinks), read without git: `git status` goes into
    them, listed in `.gitmodules` or not. [] for a file that is no index git could read."""
    if index[:4] != b"DIRC" or b"\0\0\xe0\0" not in index:      # that mode is nowhere in it: the usual case
        return []
    version, count = struct.unpack(">II", index[4:12].ljust(8, b"\0"))
    for size in (20, 32):                                    # a SHA-1 or a SHA-256 repository
        try:
            return _decoded(_entries(index, version, count, size))
        except (IndexError, ValueError):
            pass
    return []


def _entries(index: bytes, version: int, count: int, size: int) -> list[bytes]:
    out, at, name = [], 12, b""
    for _ in range(count):
        kind = index[at + 26] >> 4                           # of the mode: file, link, gitlink, folder (sparse)
        if index[at + 24:at + 26] != b"\0\0" or kind not in (8, 10, 14, 4):
            raise ValueError("not an entry")
        length = int.from_bytes(index[at + 40 + size:at + 42 + size], "big") & 0xFFF
        text = at + 42 + size + (2 if version > 2 and index[at + 40 + size] & 0x40 else 0)
        if version == 4:                                     # how much of the last name goes, then what comes after it
            cut = index[text] & 127
            while index[text] & 128:
                text += 1
                cut = ((cut + 1) << 7) | (index[text] & 127)
            text += 1
            end = index.index(b"\0", text)
            name, at = name[:len(name) - cut] + index[text:end], end + 1
        else:
            end = index.index(b"\0", text)
            name, at = index[text:end], at + ((end - at + 8) & ~7)
        if min(len(name), 0xFFF) != length:                  # hashes of the other size
            raise ValueError("not an entry")
        if kind == 14:
            out.append(name)
    return out


def _real_folder(path: Path) -> bool:
    """Not a link, nor what Windows calls a junction: one can lead round in a circle, or to the whole disk."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400


def _trees(taken: tuple[Path, Path, Path] | None) -> list[tuple[Path, Path, Path]]:
    """(folder, the shared git folder, its own one) of every working tree of the repository git takes."""
    if not taken:
        return []
    common = taken[1]
    out = [taken, *([(common.parent, common, common)] if common.name == ".git" else [])]
    for linked in common.glob("worktrees/*"):
        with suppress(OSError, ValueError):
            out.append(((linked / holds.path_in(linked / "gitdir")).parent, common, linked))
    return out


def _submodules(cwd: Path, all_of_them: list[Dirs]) -> tuple[list[Path], list[Path], list[tuple[Path, Path, Path]]]:
    """(the git folders of the submodules and of theirs, the `.git` of those that have files here, the working trees of
    all as in `_trees`): first those the working trees have, wherever their git folder is, then all that git keeps in
    `modules/` (a name can have slashes)."""
    found: set[Path] = set()
    places: list[Path] = []
    trees, seen = [], {}
    with suppress(OSError, ValueError, RuntimeError):
        trees = _trees(holds.repo_dirs(cwd))
    for tree, common, own in trees:                          # grows while it is gone through
        with suppress(OSError, ValueError, RuntimeError):
            tree = tree.resolve()
            if (tree, own) in seen:                          # two entries can name one folder
                continue
            seen[tree, own] = (tree, common, own)
            links = [x for f in (own / "index", *own.glob("sharedindex.*")) for x in _index_links(_bytes(f) or b"")]
            for path in dict.fromkeys([*links, *_values(b"path", _bytes(tree / ".gitmodules") or b"")]):
                with suppress(OSError, ValueError, RuntimeError):       # one that leads nowhere hides no other
                    inner = (tree / path).resolve()
                    if inner != tree and inner.is_relative_to(tree) and os.path.lexists(inner / ".git"):
                        places.append(inner / ".git")
                        dirs = holds.follow(inner / ".git")
                        found.update(dirs)
                        trees.append((inner, *dirs))
    kept = {*found, *(x for dirs in all_of_them for x in dirs)}
    for common, _ in all_of_them:
        with suppress(OSError, ValueError, RuntimeError):    # a run can write where this leads: into a closed folder
            kept.update(common.glob("worktrees/*"))
    todo = [x / "modules" for x in kept]
    while todo:
        if not _real_folder(at := todo.pop()):               # what a link leads to counts where a working tree uses it
            continue
        for top, folders, files in os.walk(at):
            if "HEAD" in files or "config" in files:
                found.add(Path(top))
                todo.append(Path(top) / "modules")
                folders.clear()
            folders[:] = [x for x in folders if _real_folder(Path(top, x))]
    return sorted(found), places, list(seen.values())


def _own_places(modules: dict[Path, bytes | None]) -> list[Path]:
    """The `.git` in the working tree of each of these submodules, which leads git to the submodule's folder."""
    return [f.parent / path / ".git" for f, text in modules.items() for path in _values(b"worktree", text or b"")]


def _hook_files(folder: Path) -> Hooks | None:
    """What git could start in a hooks folder: all but the samples it comes with, those a hook may call included. One
    that cannot be looked at (a link that leads nowhere, say) hides no other. Where a link leads counts as well: what is
    there can become a hook by an ordinary merge. `.` is the folder itself, when it is a link or behind one."""
    out = {}
    way, end, other = _way(folder)
    if way:
        out["."] = f"{ELSEWHERE * other}{FOLDER}\0{way}\0{end}\0"
    try:
        with os.scandir(folder) as found:
            entries = [x for x in found if not x.name.endswith(".sample")]
    except OSError as e:
        if os.name == "nt" and os.path.isdir(_as_written(os.path.abspath(folder.parent), folder.name)):
            return None                                  # a folder that has the name of a device
        with suppress(OSError):                          # `nul`, for no hooks: Python 3.13 has another error for it
            return None if stat.S_ISDIR(os.stat(folder).st_mode) else out
        return out if isinstance(e, (FileNotFoundError, NotADirectoryError)) else None
    for x in entries:
        link = False
        try:
            link = x.is_symlink()
            if x.is_file():
                st = x.stat()
                # by size and date too when it is closed to ccx: that hides no other hook
                what = (_bytes(Path(x.path)) if st.st_size <= HOOK_BYTES else None) or (
                    f"{st.st_size} {st.st_mtime_ns}".encode() if st.st_size else b"")
                # being executable counts: git passes over one that is not (Windows cannot say)
                seen = f"{bool(st.st_mode & 0o111)} {hashlib.sha256(what).hexdigest()}"
            elif link:
                seen = FOLDER if x.is_dir() else CLOSED
            else:
                continue
        except FileNotFoundError:                        # taken out just now
            continue
        except OSError:
            seen = CLOSED
        there = _way(Path(x.path)) if link else (way, os.path.join(end, x.name), other)
        out[x.name] = f"{ELSEWHERE * there[2]}{seen}\0{there[0]}\0{there[1]}\0{_led_to(x.path) if link else ''}"
    return out


def _known(before: State, common: Path, trees: Iterable[Path], folder: Path, name: str, old: str | None, new: str) -> bool:
    """Was the very same hook in another folder core.hooksPath names in this repository before the run? Then it is
    installed in this one, too: the same file, or the one in the same place of its working tree, and no link on the way
    is news, for a merge can change it. So is a link to what is not in this one (yet), node_modules say. But one that was
    here and leads elsewhere now, or to no file, was changed."""
    what, way, end, to = new.split("\0")
    was, old_way = (old or "\0").split("\0")[:2]
    nothing = what in (CLOSED, FOLDER)
    if what.startswith(ELSEWHERE) or nothing and (not to and name != "." or old is not None) or (
            old is not None and way != old_way and was != CLOSED):      # a broken one that works now was installed
        return False
    real = {str(t): os.path.realpath(t) for t in trees}

    def top(at: Path) -> str:
        return max((real[str(t)] for t in trees if at.is_relative_to(t)), key=len, default="")

    def place(path: str, tree: str) -> str:
        """In that working tree, or as it is when it is not there."""
        path = os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))
        tree = os.path.normcase(tree)
        return os.path.relpath(path, tree) if tree and Path(path).is_relative_to(tree) else path

    mine = top(folder)
    links = [(place(at, mine), at, led) for at, led in json.loads(way or "[]")]
    for f in (f for f, c in before.hooks_of.items() if c == common):
        there = ((before.hooks.get(f) or {}).get(name) or "\0\0\0").split("\0")
        its = top(f)
        same = {(place(at, tree), led) for at, led in json.loads(there[1] or "[]") for tree in (its, "")}
        end_there = there[2] and place(there[2], its)
        way_there = [Path(x) for x in (end_there, *(at for at, _ in same)) if x]

        def news(at: str, path: str, led: str) -> bool:
            if (at, led) in same:
                return False
            if os.path.isabs(at):                        # no merge gets there, but to another working tree
                return any(Path(at).is_relative_to(os.path.normcase(t)) for t in real.values())
            if not any(x.is_relative_to(at) for x in way_there):
                return True                              # that hook does not come through there
            here, that = os.path.realpath(path), os.path.realpath(os.path.join(its, at))
            return not its or here != that and place(here, mine) != place(that, its)
        if way != old_way and any(news(*x) for x in links):
            continue
        if nothing and (place(str(folder / name), mine), to) in same or there[0] == what and (
                os.path.realpath(there[2]) == os.path.realpath(end) or end_there == place(end, mine)):
            return True
    return False


def _way(path: Path) -> tuple[str, str, bool]:
    """(the links on the way to `path` as JSON: where each is and what it says, where the way ends, does one of them lead
    every program elsewhere). Those are all in /proc: `/proc/self/cwd`, `/dev/fd`."""
    at, left, links, other = path.anchor, [*path.parts[:0:-1]], [], False
    while left and len(links) < 41:                      # Linux gives up there, too
        part = left.pop()
        here = os.path.join(at, part)
        to = _led_to(here) if part != ".." else ""
        if not to:
            at = os.path.dirname(at) if part == ".." else here
            continue
        with suppress(OSError):
            other = other or os.name != "nt" and os.lstat(here).st_dev == os.stat("/proc").st_dev != os.stat("/").st_dev
        links.append((here, to))
        there = Path(to)
        at = os.path.join(at, there.anchor) if there.anchor else at
        left += there.parts[:0:-1] if there.anchor else there.parts[::-1]
    return json.dumps(links) if links else "", at, other


def _astray(configs: dict[Path, dict[str, list[str]] | None], trees: list[tuple[Path, Path, Path]],
            places: Iterable[Path]) -> dict[Path, tuple[tuple[str, str], Path]]:
    """Of the files that say what git is to do or where it goes on, those a link leads every program elsewhere for, as
    `_way` tells: ccx may read another file there than git, or none. file -> (the way there, where a person looks).
    `configs`: as far as they are known, with what they include. `trees`: as from `_trees`; `places`: the `.git` of more."""
    if os.name == "nt" or not os.path.isdir("/proc/self"):
        return {}
    dots = {*places, *(t / ".git" for t, *_ in trees)}
    folders = dict.fromkeys([*(f.parent for f in configs), *(own for *_, own in trees)])  # -> the `.git` that names it
    for f in dots:                                       # also where a run took away what led ccx there
        with suppress(OSError, ValueError):
            if f.is_file():
                folders.setdefault(f.parent / holds.path_in(f).removeprefix("gitdir: "), f)
    for f, dot in [*folders.items()]:
        with suppress(OSError):
            for x in f.glob("worktrees/*"):
                folders.setdefault(x, dot)
    links = {*dots, *(f / "commondir" for f in folders)}
    files = {f: f for f in (*configs, *dots, *(t / ".gitmodules" for t, *_ in trees))}
    for f, dot in folders.items():
        for name in GIT_READS:
            files.setdefault(f / name, dot or f / name)
        with suppress(OSError):
            for x in f.glob("sharedindex.*"):
                files.setdefault(x, dot or x)
    for f in links:                                      # and what is written in them
        with suppress(OSError, ValueError):
            if f.is_file():
                files.setdefault(f.parent / holds.path_in(f).removeprefix("gitdir: "), files.get(f, f))
    out = {}
    for f, keys in configs.items():
        named = {os.path.expanduser(v[1:]) for k, vs in (keys or {}).items()
                 if re.fullmatch(r"include(?:if\..+)?\.path", k, re.I | re.S) for v in vs if v[1:]}
        at, new = set(), {str(f.parent)} if named else set()
        while new:                                       # one that is included names the next from where it is itself
            at |= new
            if len(at) * len(named) > MANY:              # more than a person writes, and each could be the one
                out[f], at = ((str(len(named)), ""), f), {f.parent}
                break
            new = {d for x in new for n in named if os.path.isdir(d := _way(Path(x, n).parent)[1])} - at
        for x in at:
            for n in named:
                files.setdefault(Path(x, n), f)
    for f, said in files.items():
        way, end, other = _way(f)
        if other:
            own = [*takewhile(lambda at: not re.match("/+(?:proc|dev)/", at), (at for at, _ in json.loads(way)))]
            out[f] = (way, end), Path(own[-1]) if own else said
    return out


def _as_written(folder: str, name: str) -> str:
    """For Windows: `name` in `folder` (a whole path) as a name like any other, also when it is that of a device."""
    if not folder.startswith("\\\\?\\"):
        folder = "\\\\?\\" + ("UNC" + folder[1:] if folder.startswith("\\\\") else folder)
    return ntpath.join(folder, name)


def _led_to(path: str | Path) -> str:
    try:
        to = os.readlink(path)
    except (OSError, ValueError):
        return ""
    return to[4:] if os.name == "nt" and re.match(r"\\\\\?\\[A-Za-z]:", to) else to


def _hooks(all_of_them: list[Dirs], modules: list[Path], named: Iterable[Path]) -> dict[Path, Hooks | None]:
    folders = [*(common / "hooks" for common, _ in all_of_them), *(x / "hooks" for x in modules)]
    return {f: _hook_files(f) for f in dict.fromkeys([*folders, *named])}


def _named_hooks(now: State, trees: list[tuple[Path, Path, Path]], of: dict[Path, Path] | None = None) -> dict[Path, Path]:
    """`hooks_of`: a relative core.hooksPath is another folder in every working tree, and a submodule has its own
    setting. As git does, by the path as it is written: it can go through a link that leads elsewhere later.
    `of`: gets the working tree that names each first; that of the run comes before those written down in the git folder."""
    out: dict[Path, Path] = {}
    for tree, common, own in trees:
        paths = [now.hooks_all]
        for f in dict.fromkeys(_files(common, own)):
            paths += [v[1:] for v in (now.get(f) or {}).get("core.hookspath", [])]
        for path in filter(None, paths):
            with suppress(OSError, ValueError, RuntimeError):
                folder = tree / os.path.expanduser(path)
                out.setdefault(folder, common)
                if of is not None:
                    of.setdefault(folder, tree)
    return out


def _bytes(path: Path) -> bytes | None:
    """b"" when there is none, None when it cannot be read (reading a pipe would never end)."""
    try:
        return path.read_bytes() if stat.S_ISREG(path.stat().st_mode) else None
    except FileNotFoundError:
        return b""
    except OSError:
        return None


def _again(found: dict, read: Callable, was: dict | None = None) -> None:
    """Look once more at those that could not be read (None), without those that could not be before the run (`was`)."""
    try:
        for wait in WAITS:
            closed = [k for k, v in found.items() if v is None and (was or {}).get(k, k) is not None]
            if not closed:
                return
            time.sleep(wait)
            for k in closed:
                found[k] = read(k)
    except KeyboardInterrupt:
        raise Cut from None
    except holds.Held:
        raise
    except (OSError, subprocess.SubprocessError):
        pass                                             # git did not start or did not end: that stays unread


def _ask(cwd: Path) -> tuple[Dirs, Path] | None:
    """(`taken`, the hooks folder) in git's own words, None when it takes none or refuses. ccx reads the folders by
    itself as well, for it has to know them where it must not start git; this is for what git reads in another way.
    These questions start no program, whatever the config says: no index, no working tree, no alias, no pager."""
    cwd = next((x for x in (cwd, *cwd.parents) if os.path.isdir(x)), cwd)         # a run can move the folder it started in
    r = subprocess.run([git_exe(cwd), "rev-parse", "--git-common-dir", "--absolute-git-dir", "--git-path", "hooks"],
                       cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
    said = [os.fsdecode(x.rstrip(b"\r")) for x in r.stdout.split(b"\n")]
    try:
        if r.returncode == 0 and len(said) == 4:
            return ((cwd / said[0]).resolve(), Path(said[1]).resolve()), (cwd / said[2]).resolve()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _ask_all(cwd: Path) -> str:
    """core.hooksPath as git takes it where no repository is around: a repository's own setting hides that one."""
    r = subprocess.run([exe_path("git"), "config", "--get", "-z", "--type=path", "core.hooksPath"], cwd=cwd.anchor or None,
                       capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
    return os.fsdecode(r.stdout.rstrip(b"\0")) if r.returncode == 0 else ""


def _same(a: Dirs | None, b: Dirs | None) -> bool:
    try:
        return a == b or bool(a and b) and all(os.path.samefile(x, y) for x, y in zip(a, b, strict=True))
    except OSError:
        return False


def _read(path: Path, text: bytes | None = None) -> dict[str, list[str]] | None:
    """`text`: what was in the file before (without what it includes)."""
    try:
        if text is None and not path.exists():
            return {}
    except OSError:                                      # in a folder that is closed to us (Python up to 3.13)
        return None
    if text is None:
        text = _whole(path)
    if text is not None and (said := _SAID.get(text)) is not None:
        return _keys(said)
    # from the top of the drive: inside a repository git reads that one's config first, and stops if it is broken.
    # With the files it includes: a change there counts as much, and only `include.path` would show
    r = subprocess.run([exe_path("git"), "config", "--file", str(path) if text is None else "-",
                        "--includes" if text is None else "--no-includes", "--list", "-z"],
                       cwd=path.anchor or None, capture_output=True, env=real_objects(), timeout=20,
                       **({"stdin": subprocess.DEVNULL} if text is None else {"input": text}))
    if r.returncode != 0:
        return None
    if text is not None:
        if len(_SAID) > 99:                              # `ccx ui` runs for days
            _SAID.clear()
        _SAID[text] = r.stdout
    return _keys(r.stdout)


def _whole(path: Path) -> bytes | None:
    """What is in a file that includes no other: whenever the same is in it git says the same, and is asked once (a job
    looks some ten times). None for any other, for a large one, and where ccx and git may not find the same file: git
    runs in another folder, and a link in /proc can lead each program elsewhere. Git reads those itself, every time."""
    try:
        if not 0 < path.stat().st_size <= HOOK_BYTES or _way(path)[2]:             # what the system makes up says 0
            return None
    except OSError:
        return None
    text = _bytes(path)
    return text if text is not None and b"include" not in text.lower() else None


def _keys(listed: bytes) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for item in listed.decode("utf-8", "replace").split("\0"):
        if item:
            key = item.partition("\n")[0]
            out.setdefault(key, []).append(item[len(key):])       # "\n…"; "" for a key without `=`, which means true
    return out


def state(cwd: Path) -> State | None:
    """The repository's own config files as they are now; empty outside a repository, None when git cannot be run. It
    holds the values: keep it in memory, never write it to a record."""
    taken, all_of_them = _folders(cwd)
    try:
        out = State({f: _read(f) for dirs in ([taken] if taken else []) + all_of_them for f in _files(*dirs)})
        out |= {f: _read(f) for f in _worktrees(taken) if f not in out}
        _again(out, _read)
    except (OSError, subprocess.SubprocessError):
        return None
    out.taken, out.ids = taken, holds.ids_of(taken or ())
    subs, places, trees = _submodules(cwd, all_of_them)
    out.modules = {f: _bytes(f) for x in subs for f in _files(x, x)[:2] if f not in out}
    out.leads = holds.leads(taken[0], [*places, *_own_places(out.modules)]) if taken else {}
    try:
        # one that includes another file: a change there counts, too. And one that says where its hooks are
        more = {f: _read(f) for f, text in out.modules.items()
                if text is None or any(x in text.lower() for x in (b"include", b"hookspath"))}
        _again(more, _read)
        out |= more
    except (OSError, subprocess.SubprocessError):
        return None
    out.hooks_at = None
    try:
        said = {cwd: _ask(cwd)}
        if taken and None not in [out[f] for f in _files(*taken)]:              # else that is why git has no answer
            _again(said, _ask)
        out.asked, out.hooks_at = said[cwd] or (None, None)
        out.hooks_all = _ask_all(cwd)
    except holds.Held:
        pass                                             # nothing goes on here either way
    except (OSError, subprocess.SubprocessError):
        return None if out else out                      # without git there is nothing to compare outside a repository
    out.trees = {tree: os.path.lexists(tree / ".git") for tree, *_ in trees}
    out.hooks_of = _named_hooks(out, trees)
    if out.hooks_at and taken and out.hooks_at != taken[0] / "hooks":       # git knows more: `includeIf`, say
        out.hooks_of.setdefault(out.hooks_at, taken[0])
    # for a repository made during the run
    mine = Path(os.path.realpath(cwd), out.hooks_all) if out.hooks_all and not taken else None
    out.hooks = _hooks(all_of_them, subs, [*filter(None, (out.hooks_at, mine)), *out.hooks_of])
    _again(out.hooks, _hook_files)
    out.astray = _astray({**dict.fromkeys(out.modules), **out}, trees, places)
    return out


def _shown(key: str) -> str:
    section, _, rest = key.partition(".")
    middle, dot, name = rest.rpartition(".")
    return f"{section}.{middle if PLAIN.fullmatch(middle) else '…'}.{name}" if dot else key


def _ordinary(key: str, values: list[str], remotes: set[str]) -> bool:
    if REMOTE.fullmatch(key):
        return {v.strip() for v in values} <= remotes
    if UPDATE.fullmatch(key):
        return {v.strip() for v in values} <= UPDATES
    return bool(ORDINARY.fullmatch(key))


def _kept_here(git: Path, common: Path) -> bool:
    """Is it the git folder of a submodule that this repository keeps itself?"""
    return git.is_relative_to(common) and "modules" in git.relative_to(common).parts


def _still_ours(place: Path, now: Path, before: State) -> bool:
    """A submodule's `.git` that leads to another submodule's folder this repository keeps, as after `git submodule
    absorbgitdirs` or one that took another's place: what is in there is compared all the same."""
    common, was = before.taken[0], before.leads.get(place)
    if not was or place == common or not _kept_here(now, common):
        return False
    return was == (place, place) or any(_kept_here(was[0], x) for x, led in before.leads.items() if led == (x, x))


def _leads_back(own: Path, tree: str) -> bool:
    """Does git, in the working tree a submodule names, take that submodule's own folder?"""
    try:
        return os.path.samefile(holds.follow(own / tree / ".git")[1], own)
    except (OSError, ValueError, RuntimeError):
        return False


def _changes(before: State | None, cwd: Path | None) -> tuple[set[str], set[str], list[tuple[Path, Path | None]]]:
    """(all names, those of them git would act on by itself, for those: the file to look at and its git folder)."""
    names: set[str] = set()
    risky: set[str] = set()
    look_at: list[tuple[Path, Path | None]] = []

    def see(path: Path) -> None:
        look_at.append((path, path.parent))
    if before is None:
        return names, risky, look_at
    look = dict(before)
    now, all_of_them = None, []
    led: set[Path] = set()
    if cwd:
        now, all_of_them = _folders(cwd)
        if now and not before.taken:                     # made during the run, or put right: all in it is new to git
            look |= {f: {} for f in _files(*now)}
        elif now != before.taken:
            risky.add(MOVED)
            see(_files(*(now or before.taken))[0])
        if before.taken:                                 # git in another working tree of this repository
            for place, dirs in holds.led_away(before.taken[0], before.leads):
                if not _still_ours(place, dirs[0], before):
                    risky.add(MOVED)
                    see(_files(*dirs)[0])
                else:
                    led |= {*dirs}
            look |= {f: {} for f in _worktrees(before.taken) if f not in look}
    found, places, trees = _submodules(cwd, all_of_them) if cwd else ([], [], [])
    subs = sorted({*found, *led}) if cwd else []
    modules = {**{f: b"" for x in subs for f in _files(x, x)[:2] if f not in look}, **before.modules}
    for path, text in modules.items():
        if path not in look and _bytes(path) != text:        # unchanged, git need not read it
            try:
                look[path] = _read(path, text or b"")
            except (OSError, subprocess.SubprocessError):
                look[path] = None
    mine = _files(*before.taken) if before.taken else ()     # elsewhere only what git acts on is worth a word
    after, hung = State(), []
    for path in look:
        if path in mine or os.path.lexists(path.parent):     # else that repository or worktree is gone
            try:
                after[path] = _read(path)
            except (OSError, subprocess.SubprocessError):
                hung.append(path)                        # each time would take as long
    _again(after, _read, look)
    after |= dict.fromkeys(hung)
    places = [*places, *(tree / ".git" for tree in before.trees)]
    for path, (way, see_there) in sorted(_astray({**dict.fromkeys(modules), **look, **after}, trees, places).items()):
        if way != before.astray.get(path, ("",))[0]:
            risky.add(UNREADABLE)
            look_at.append((see_there, before.taken and before.taken[0]))

    def moved(k: str, both: tuple[Path, ...]) -> bool:   # `git sparse-checkout` takes it out of the one into the other
        one, other = ([v for f in both for v in (x.get(f) or {}).get(k, [])] for x in (look, after))
        if k != "core.worktree" or one == other:
            return k == "core.worktree"
        # `git submodule update --init` says there where a new submodule's files are, `git mv` where they are now, and
        # `deinit` takes it out. A folder that leads git elsewhere is no such case
        return both[0] in modules and (not other or _leads_back(both[0].parent, other[-1].strip()))
    for path, new in after.items():
        old = look[path]
        if new is None:
            if old is not None:
                risky.add(UNREADABLE)
                see(path)
            continue
        only_risky = path not in mine or old is None
        if old is None:                                  # nobody can say what was in it
            names |= {UNREADABLE} if path in mine else set()
            old = {}
        if path not in mine and path.name == "config.worktree":     # `git worktree add` copies what another one has
            old = old | {k: v for f, x in before.items() if f.name == path.name and x for k, v in x.items()
                         if v == new.get(k)}
        remotes = {".", *(k.split(".", 1)[1].rpartition(".")[0] for k in {*old, *new} if k.startswith("remote."))}
        for k in {*old, *new}:
            if old.get(k) != new.get(k) and not _ordinary(k, new.get(k, []), remotes):
                if RISKY.fullmatch(k):
                    both = mine[:2] if path in mine[:2] else _files(path.parent, path.parent)[:2] if path in modules else ()
                    if both and moved(k, both):
                        continue
                    risky.add(_shown(k))
                    see(path)
                elif not only_risky:
                    names.add(_shown(k))
    # once more, for a working tree made during the run, or one that takes its hooks from elsewhere now: git starts what is
    # there as well, and the next run takes it for known
    after.hooks_all = before.hooks_all
    tree_of: dict[Path, Path] = {}
    hooks_of = _named_hooks(after, trees, tree_of) | before.hooks_of
    there = _hooks(all_of_them, subs, [*filter(None, [before.hooks_at]), *hooks_of, *before.hooks])
    _again(there, _hook_files, before.hooks)
    all_trees = {*before.trees, *(tree for tree, *_ in trees)}
    gits = {*subs, *(x for dirs in all_of_them for x in dirs), *hooks_of.values()}
    gone = [tree for tree, had in before.trees.items() if had and not os.path.lexists(tree / ".git")]
    for folder in {**before.hooks, **there}:
        dots = [(x.get(folder) or {}).get(".") for x in (before.hooks, there)]
        if not os.path.lexists(folder.parent) and dots[1] in (None, dots[0]):          # that repository is gone
            continue
        # that working tree is (an empty folder stays of a submodule): so are its hooks, but a new one there counts
        left = folder != before.hooks_at and any(folder.is_relative_to(tree) for tree in gone)
        old, new = before.hooks.get(folder) or {}, there[folder]
        common = hooks_of.get(folder)
        place = folder.parent if folder.name == "hooks" and os.path.isdir(folder.parent / "objects") else common
        if new is None:
            if before.hooks.get(folder, {}) is not None:
                risky.add(UNREADABLE)
                look_at.append((folder, place))
            continue
        # one of the project's own folders: what is in it counts, no matter where it is
        at = Path(os.path.normpath(folder))
        inside = max((x for x in (*all_trees, *gits) if at.is_relative_to(x)), key=lambda x: len(x.parts), default=None)
        # not one that a run added around it
        own_folder = common and inside not in gits and inside == tree_of.get(folder, "")
        for name in sorted({*old, *new}):
            was, now_is = old.get(name), new.get(name)
            if name == "." and own_folder and not (now_is or "").startswith(ELSEWHERE):
                continue
            if was != now_is and not (left and now_is is None) and not (
                    common and now_is is not None and _known(before, common, all_trees, folder, name, was, now_is)):
                risky.add("hooks" if name == "." else f"hooks/{name if PLAIN.fullmatch(name) else '…'}")
                look_at.append((folder / name, place))
    if cwd and not risky:                                # git is asked only where nothing speaks against starting it
        try:
            said = {cwd: _ask(cwd)}
            _again(said, _ask, {cwd: before.asked})
            asked = said[cwd] and said[cwd][0]
        except holds.Held:
            return names, risky, look_at                 # somebody else's run: settle says so
        except (OSError, subprocess.SubprocessError):
            asked = None
        # where git took none before (or refused), it may take what ccx sees there as well
        if not _same(asked, before.asked) and (before.asked or not _same(asked, now)):
            risky.add(MOVED)
            see(_files(*(asked or before.taken or before.asked))[0])
    return names | risky, risky, look_at


def changed(before: State | None, cwd: Path | None = None) -> list[str]:
    """The names of the keys added, changed or removed since `before`, without what ordinary git commands write."""
    return sorted(_changes(before, cwd)[0])[:KEPT]


def settle(before: State | None, cwd: Path, run_id: str | None, record: dict, by: str = "") -> bool:
    """Write what changed since `before` into the run's record (`by`: what did it, when it is no run). True when git
    would act on some of it by itself: the repository is then held (holds.py) until a person has looked. True as well
    when somebody else's run got it held in the meantime: what comes next would start git there all the same."""
    cut = None
    try:
        names, risky, look_at = _changes(before, cwd)
    except (Exception, Cut) as e:  # noqa: BLE001 — whatever a run left that ends the comparison: nobody has looked
        cut = e if isinstance(e, Cut) else None
        config = _files(*(before.taken or before.asked or (cwd / ".git",) * 2))[0]
        names, risky, look_at = {UNREADABLE}, {UNREADABLE}, [(config, config.parent)]
    if names:
        # the ones that stop the run first: they are not what the limit leaves out
        record["git_config_changed"] = [*sorted(risky), *sorted(names - risky)][:KEPT]
    if risky:
        record["git_held"] = sorted(risky)[:KEPT]
        try:
            holds.hold("git", cwd, look_at=look_at[0][0], names=record["git_held"], run_id=run_id,
                       repo=before.taken and before.taken[0], also=[x for _, x in look_at if x], ids=before.ids,
                       why="ccx starts no git and no sub-agent in this repository, and you should run no git there "
                           f"either, because {by or f'run {run_id}'} changed settings or hooks that make git start a "
                           "program or read from another place")
        except OSError:                          # the hub cannot be written: this one ends all the same, and says so
            record["git_held"] = [NOT_KEPT, *record["git_held"]][:KEPT]
            with suppress(OSError, ValueError):      # at once: there may be no receipt. That log can be full as well
                print(f"ccx: {said_held(record['git_held'])}", file=sys.stderr, flush=True)
    elif other := holds.held(cwd, "git"):
        record["git_held"] = [NOT_READ] if other["kind"] is None else (other["names"] or [UNREADABLE])[:KEPT]
        if other.get("unwritten"):
            record["git_held"] = [NOT_KEPT, *record["git_held"]][:KEPT]
    if cut:
        raise cut
    return bool(record.get("git_held"))


def not_kept(record: dict) -> bool:
    """The run was stopped, and ccx could write that down nowhere: its next process would start git there."""
    return (record.get("git_held") or [])[:1] == [NOT_KEPT]


def way_out(record: dict) -> str:
    """What a person does about `git_held`, after "a person": for the lines that point to said_held."""
    if not_kept(record):
        return "looks at .git/config and .git/hooks and lets ccx write to its hub again"
    return "looks at the file `ccx held` names, then types `ccx held --kind git --ok`"


def note(out: dict, names: list[str] | None, held: list[str] | None = None) -> None:
    """Put them on a receipt. Without `held` it is a warning, which changes no result and no gate."""
    if names:
        out["git_config_changed"] = names
    if held:
        out["git_held"] = held
    if names or held:
        out["needs_lead"] = (((out["needs_lead"] + "; ") if out.get("needs_lead") else "")
                             + (said_held(held) if held else said(names)))


def said(names: list[str]) -> str:
    return (f"git_config: the repository's git config or hooks changed during this run ({holds.listed(names)}); it "
            "is in no diff and `ccx undo` does not put it back: look at it before you run git here")


def said_held(names: list[str]) -> str:
    if names[:1] == [NOT_READ]:
        return ("git_config: ccx cannot read one of its own records of what it stopped until a person has looked, so it "
                "starts no git and no sub-agent anywhere, and nothing more was checked, reviewed or accepted: `ccx held` "
                "names the file; ask the person to look at it and then type `ccx held --kind git --ok` in a terminal")
    return (f"git_config: settings or hooks that make git start a program or read from another place changed while this ran "
            f"({holds.listed(names)}); nothing was checked, reviewed or accepted after that, and "
            + ("the next run would not know of it: start no git and no sub-agent in this repository until a person "
               "has opened its .git/config and .git/hooks in an editor and put right what is not wanted" if names[:1] == [NOT_KEPT] else
               "ccx starts no git and no sub-agent in this repository until a person has looked: run no git here "
               "either, ask the person to open the file `ccx held` names in an editor and then type "
               "`ccx held --kind git --ok` in a terminal"))
