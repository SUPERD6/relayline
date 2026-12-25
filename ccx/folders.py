"""Copies of a folder that is not in git (`[snapshots] no_git`, off), so that `ccx undo` works there too.

The copies go into a git repository of ccx's own, one for each folder, in the hub (`state/folders/<key>/`); nothing is put
into the folder itself. A write run there starts from a copy of the whole folder, and when that cannot be made it does not
start: nothing would tell what it changed. `--no-copy` starts it without one.

Each run has a git folder of its own in the store, as a linked worktree has: its HEAD is the copy it started from. With it
(keptgit.kept) the code that undoes a run in a git project does the same here. That code asks git for what it calls untracked:
here these are the files the copy leaves out (snapshots.sort_out) and what the run made."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from . import diskroom, holds, oslock, snapshots, untracked, workspace
from .config import Paths
from .gitpaths import canonical
from .keptgit import env_for, kept, reading
from .logfile import replace
from .osproc import git_exe
from .snapshots import Failed, Store

WHOLE_S, PACK_S = 900.0, 120.0       # seconds for all git calls of one copy, of putting the store's files together
ROOM = 64 << 20                      # bytes that a copy leaves free on its disk
LOOSE_MAX = 2000                     # over this many small files the store is packed
# made again by the tools that made them, and often larger than all the rest
LEFT_OUT = (".ccx/", "node_modules/", "__pycache__/", ".venv/", "venv/", ".tox/", ".mypy_cache/", ".pytest_cache/",
            ".ruff_cache/")
# written by hand and not by `git init`, which would look at the disk of the hub, not at that of the folder
CONFIG = """[core]
\trepositoryformatversion = 0
\tbare = false
\tfilemode = {filemode}
\tignorecase = {ignorecase}
\tprecomposeunicode = {precompose}
\tautocrlf = false
\tsafecrlf = false
\tlongpaths = true
\tquotepath = false
\tfsmonitor = false
\tlooseCompression = 1
[user]
\tname = ccx
\temail = ccx@localhost
[commit]
\tgpgSign = false
[gc]
\tauto = 0
\tpruneExpire = never
[maintenance]
\tauto = false
"""


class NoCopy(diskroom.NotStarted):
    """The run did not start: the folder could not be copied first."""


def in_git(cwd: Path) -> bool:
    """Is this folder in a git project? Told without git, which may be what is missing."""
    cwd = canonical(cwd)
    return any(os.path.lexists(d / ".git") for d in (cwd, *cwd.parents))


def _own_files(p: Paths, top: Path) -> list[str]:
    """ccx's records and these copies, when they are in the folder (a home folder, the hub): never copied, never moved."""
    try:
        rel = canonical(p.state).relative_to(top).as_posix()
    except ValueError:
        return []
    return ["/" + re.sub(r"([\\*?\[\] !#])", r"\\\1", rel) + "/"]


def _case_is_one(top: Path) -> bool:
    """Are `A` and `a` the same file on the disk of this folder?"""
    for d in (top, *top.parents):
        if (other := d.name.swapcase()) != d.name:
            try:
                return os.path.samefile(d, d.with_name(other))
            except OSError:
                return False
    return os.name == "nt"


def _store(p: Paths, top: Path) -> Path:
    """The repository with the copies of `top`; made when there is none, in one step."""
    store = p.state / "folders" / snapshots.key_of(top)
    if (store / "HEAD").is_file():
        return store
    store.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="new-", dir=store.parent))
    try:
        for d in ("objects/info", "objects/pack", "refs/ccx", "refs/heads", "info", "runs"):
            (tmp / d).mkdir(parents=True)
        for name, text in {
                "config": CONFIG.format_map({k: str(v).lower() for k, v in {
                    "filemode": os.name != "nt", "ignorecase": _case_is_one(top),
                    "precompose": sys.platform == "darwin"}.items()}),
                "HEAD": "ref: refs/heads/none\n",
                "info/attributes": "* -text -filter -ident !eol -working-tree-encoding\n",      # byte for byte
                "info/exclude": "".join(f"{x}\n" for x in (*LEFT_OUT, *_own_files(p, top))),
                "README.txt": f"Copies that ccx made of {top} before its runs there changed files. `ccx undo` goes by them; "
                              "ccx never deletes them. Delete this folder to have the space back: these runs can then no "
                              "longer be undone.\n"}.items():
            (tmp / name).write_text(text, encoding="utf-8", newline="")
        try:
            os.rename(tmp, store)
        except OSError:                             # another run made it meanwhile
            if not (store / "HEAD").is_file():
                raise
    finally:
        snapshots.wipe(tmp)
    return store


def _readable(f: Path) -> bool:
    try:
        if f.is_file() and not f.is_symlink():
            with workspace.undo_path(f).open("rb"):
                pass
        return True
    except OSError:
        return False


def _new_files(g: snapshots.Git, store: Path, top: Path) -> tuple[list[bytes], list[dict]]:
    """(the files the index does not have, whatever a .gitignore says, the folders nobody can look into)."""
    rc, out, err = g.run("ls-files", "-z", "--others", f"--exclude-from={store / 'info' / 'exclude'}")
    if rc:
        raise Failed(f"git ls-files failed: {err or f'exit {rc}'}")
    names, shut = [x for x in out.split(b"\0") if x], []
    if err:                                         # git only warns of a folder it cannot open
        for here, dirs, _ in os.walk(top, onerror=lambda e: shut.append(Path(e.filename))):
            dirs[:] = [d for d in dirs if f"{d}/" not in LEFT_OUT and Path(here, d) != canonical(store.parent.parent)]
    rows = [{"path": d.relative_to(top).as_posix() + "/", "why": "locked"} for d in shut if d != top]
    if top in shut:
        raise Failed("it cannot be read")
    # below a junction (Windows): the files of another folder
    behind = untracked.behind_link(top, [os.fsdecode(n) for n in names if not n.endswith(b"/")])
    rows += [{"path": f"{d}/", "why": "behind_link"} for d in untracked.blocked_parents(top, sorted(behind))]
    return [n for n in names if os.fsdecode(n) not in behind], rows


def _whole(g: snapshots.Git, store: Path, top: Path, look: bool = False) -> tuple[str, list[dict]]:
    """Bring the index up to the folder as it is -> (its tree, the files left out). Raises Failed. `look`: only see whether
    it can be done."""
    new, rows = _new_files(g, store, top)
    gone = set(g.names("ls-files", "-z", "--deleted"))
    other = [n for n in dict.fromkeys(g.names("ls-files", "-z", "--modified")) if n not in gone]
    linked = untracked.behind_link(top, [os.fsdecode(n) for n in other])
    for n in [n for n in other if os.fsdecode(n) in linked or (top / os.fsdecode(n)).is_dir()]:
        other.remove(n)                             # its folder is a link now, or a folder is there in its place
        gone.add(n)
    take, skip, total = snapshots.sort_out(top, [*new, *other])
    for raw in [n for n in take if not _readable(top / os.fsdecode(n))]:
        take.remove(raw)
        skip.append((raw, {"path": workspace.record_name(raw), "why": "locked"}))
    held = len(g.names("ls-files", "-z", "--cached")) - len(gone) + len(set(take) - set(other))
    if held > snapshots.FILES_MAX:
        raise Failed(f"it has {held} files, over {snapshots.FILES_MAX}")
    if total > snapshots.BYTES_MAX:
        raise Failed(f"there are {total >> 20} MB to copy, over {snapshots.BYTES_MAX >> 20}")
    if total + ROOM > (free := shutil.disk_usage(store).free):
        raise Failed(f"not enough space: {total >> 20} MB to copy, {free >> 20} MB free")
    if look:
        return "", []
    if out := [*gone, *(raw for raw, _ in skip if raw in set(other))]:
        g.get("update-index", "--force-remove", "-z", "--stdin", data=b"\0".join(out) + b"\0")
    if take:
        g.get("update-index", "--add", "--remove", "--replace", "-z", "--stdin", data=b"\0".join(take) + b"\0")
    return g.line("write-tree"), rows + [row for _, row in skip]


def _copy(p: Paths, run_dir: Path, cwd: Path, look: bool = False) -> tuple[dict, dict]:
    """Copy the whole folder -> (the snapshot for undo.json, the record for events.jsonl); with `look` two empty ones, and
    nothing is copied."""
    git_exe(cwd)                                    # an OSError that names it
    top = canonical(cwd)
    if top.is_relative_to(canonical(p.state)):
        raise Failed("it is where ccx keeps its own records")
    store = _store(p, top)
    own = store / "runs" / run_dir.name
    done = None
    try:
        done = _copy_into(p, own, store, top, run_dir.name, look)
        return done
    finally:
        if look or not done:                        # nothing of half a copy stays, least of all on a full disk
            snapshots.wipe(own)


def _copy_into(p: Paths, own: Path, store: Path, top: Path, run: str, look: bool) -> tuple[dict, dict]:
    objects = own / "objects"                       # moved to the others when all are written
    (objects / "info").mkdir(parents=True)
    for name, text in {"commondir": "../..\n", "HEAD": f"ref: refs/ccx/{run}\n",
                       "objects/info/alternates": f"{(store / 'objects').as_posix()}\n"}.items():
        (own / name).write_text(text, encoding="utf-8", newline="")
    last = store / "index"                          # with the times of the files, by which git knows what to read again
    if last.is_file():
        shutil.copy2(last, own / "index")
    env = env_for(own, top)
    with reading({**env, "GIT_OBJECT_DIRECTORY": str(objects)}):
        g = snapshots.Git(Store(top), WHOLE_S)
        if g.run("update-index", "-q", "--refresh")[0] not in (0, 1):       # damaged: 1 only says that files changed
            (own / "index").unlink(missing_ok=True)
        tree, left_out = _whole(g, store, top, look)
        if look:
            return {}, {}
        commit = g.line("commit-tree", tree, "-m", f"before ccx run {run}")
    for f in objects.glob("[0-9a-f][0-9a-f]/*"):
        to = store / "objects" / f.parent.name / f.name
        to.parent.mkdir(exist_ok=True)
        try:
            if not to.exists():
                os.replace(f, to)
        except PermissionError:                     # Windows: a run beside this one put it there, or it is being scanned
            if not to.exists():
                replace(f, to)
    snapshots.wipe(objects)
    with reading(env):
        snapshots.Git(Store(top), WHOLE_S).get("update-ref", f"refs/ccx/{run}", commit)
        snap = workspace.undo_snapshot(top)
    if not snap:
        raise Failed("git could not say how the files are")
    part = store / f"index-{run}"
    with suppress(OSError):                         # the next copy only takes longer without it
        shutil.copy2(own / "index", part)
        os.replace(part, last)
    snap["store"] = str(own)
    snap["untracked"] += [r["path"] for r in left_out if r["path"].endswith("/") and r["path"] not in snap["untracked"]]
    return snap, _record(snap, tree, left_out)


def _record(snap: dict, tree: str, left_out: list[dict]) -> dict:
    return {"commit": snap["base"], "store": "ccx", "folder": snap["repo"], "tree": tree, "in_copy": False,
            "not_saved": sorted(left_out, key=lambda r: r["why"] != "secret_name")}


def _goes_on(p: Paths, run_dir: Path, cwd: Path, prev: str) -> tuple[dict, dict | None]:
    """The same for a run that goes on where run `prev` left the folder: the copy that one started from. When somebody was
    at the files since: what the undo of `prev` has to know of that, and None. {} and None when there is no such copy."""
    try:
        before = json.loads((p.runs / prev / "undo.json").read_text(encoding="utf-8"))
        with kept(before):
            snap = workspace.chain_snapshot(p, {"run_id": run_dir.name, "resumed_from": prev}, cwd, prev)
            if not before.get("store") or not snap:
                return {}, None
            if not snap.get("chain_from"):
                return {k: v for k, v in snap.items() if k.startswith("chain_")}, None
            own, top = Path(before["store"]), Path(snap["repo"])
            g = snapshots.Git(Store(top), WHOLE_S)
            new, rows = _new_files(g, own.parent.parent, top)
            _, skip, _ = snapshots.sort_out(top, new)
            return snap, _record(snap, g.line("rev-parse", f"{snap['base']}^{{tree}}"), rows + [row for _, row in skip])
    except (OSError, ValueError, Failed):
        return {}, None


def _why_not(e: Exception) -> str:
    said = snapshots.why_of(e)
    if diskroom.is_full(e) or "no space left" in said.lower() or "not enough space" in said.lower():
        return f"the disk is full ({said})"
    if isinstance(e, FileNotFoundError) and "git" in str(e):
        return "git is not installed: ccx keeps the copies with it"
    return said


def _started_without(p: Paths, prev: str | None) -> bool:
    """Was the run this one goes on from (a follow-up, a round of fixes) told to start without a copy?"""
    return bool(prev and (snapshots.copies(p.runs / prev)[0] or {}).get("no_copy"))


def _wanted(cfg: dict, mode: str, cwd: Path) -> bool:
    return bool(mode == "write" and (cfg.get("snapshots") or {}).get("no_git") and not in_git(cwd))


def before_a_yes(p: Paths, cfg: dict, mode: str, no_copy: bool, cwd: Path, prev: str | None = None) -> None:
    """Before a one-time yes is spent on a run that `begin` will copy the folder for: raise its NoCopy now, for all that can
    be known without copying (git, the size, the space, the place for it). Not the copy itself: the yes could expire meanwhile."""
    if not _wanted(cfg, mode, cwd) or no_copy or _started_without(p, prev):
        return
    first = Path(f"look-{os.getpid()}-{time.time_ns()}")            # the name of no run
    try:
        with _or_no_copy(p, cwd):
            if not (prev and _goes_on(p, p.runs / first, cwd, prev)[1]):
                _copy(p, first, cwd, look=True)
    except NoCopy as e:
        raise NoCopy(f"{e}. A one-time yes (`--grant`) that came with this was not used now: if it was good, it is until it "
                     "expires; with `--no-copy` it is another command and needs a new one (这次没有动用一次性的同意，它要是有效，过期前还能用；"
                     "加上 --no-copy 就是另一条命令，要重新要一个)") from e


def begin(p: Paths, cfg: dict, req, run_dir: Path, cwd: Path, prev: str | None) -> dict | None:
    """Before anything of a write run is sent: copy the folder -> the record of the copy; None where there is nothing to
    do (the switch is off, a run that only reads, a project in git). Raises NoCopy. `prev`: the run it goes on from."""
    if not _wanted(cfg, req.mode, cwd):
        return None
    if req.no_copy or _started_without(p, prev):
        return snapshots.write_down(run_dir, "start", {"store": "ccx", "no_copy": True})
    with _or_no_copy(p, cwd):
        snap, rec = _goes_on(p, run_dir, cwd, prev) if prev else ({}, None)
        if not rec:
            broken = snap
            snap, rec = _copy(p, run_dir, cwd)
            snap.update(broken)
        workspace.keep_snapshot(run_dir, snap)
    rec = snapshots.write_down(run_dir, "start", rec)
    snapshots.tell_left_out(rec)
    return rec


@contextmanager
def _or_no_copy(p: Paths, cwd: Path):
    try:
        yield
    except holds.Held:
        raise
    except Exception as e:                          # noqa: BLE001 — whatever it is: without a copy nothing starts
        raise NoCopy(
            f"not started, no sub-agent ran: this folder is not in git, and ccx could not copy it first: {_why_not(e)}. "
            f"Folder: {canonical(cwd)}; the copies are kept in {p.state / 'folders'}. Without the copy nothing the run changes "
            "could be undone. To run it all the same: `--no-copy` with `ccx run` or `ccx resume` "
            "(没开工：这个文件夹没用 git，开工前的副本没存成；确定不要副本就加 --no-copy)") from e


def finish(p: Paths, run_dir: Path, cwd: Path, both: bool, first: dict | None) -> dict:
    """At the end of a write run -> what its receipt says about the copies. Never raises. `first`: what `begin` or
    snapshots.start returned."""
    out = snapshots.finish(p, run_dir, cwd, both, first)
    if (first or {}).get("no_copy"):
        return {"no_copy": "started without a copy (--no-copy): what this run changed cannot be undone (这次退不回去)", **out}
    if (first or {}).get("store") != "ccx":
        return out
    with suppress(Exception):                       # noqa: BLE001 — the copies are as good in many small files
        own = Path(json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))["store"])
        (own / "index").unlink(missing_ok=True)     # keptgit.kept makes it again
        store = own.parent.parent
        size = _tidy(p, store, Path(first["folder"]))
        if size > snapshots.TELL_BYTES and snapshots.tell_once(p, Path(first["folder"])):
            out["copies_size"] = (
                f"ccx keeps {size >> 20} MB of copies of this folder in {store} and never deletes them; tell the person once. "
                "Deleting that folder gives the space back, and the runs so far can then no longer be undone "
                "(副本占地方了；删掉那个文件夹就清了，之前的活也就撤不了了)")
    return out


def _tidy(p: Paths, store: Path, top: Path) -> int:
    """Put many small files together, clear away what copies that were cut off left -> the bytes the copies take."""
    for half in (*store.parent.glob("new-*"), *store.glob("runs/*/objects")):
        if time.time() - half.stat().st_mtime > 86400:
            snapshots.wipe(half)
    with reading(env_for(store, top)):
        g = snapshots.Git(Store(top), PACK_S)

    def count() -> dict:
        return {k: int(v) for k, _, v in (x.partition(": ") for x in g.line("count-objects", "-v").splitlines())
                if v.isdigit()}
    n = count()
    if n.get("count", 0) > LOOSE_MAX:
        try:
            lock = oslock.take(p.state / f"folder-{store.name}.lock", 0, lambda: oslock.Busy("at it already"))
        except (oslock.Busy, oslock.Unlockable):
            lock = None
        if lock:
            try:
                g.get("repack", "-a", "-d", "-k", "-q")
            finally:
                oslock.let_go(lock)
            n = count()
    return (n.get("size", 0) + n.get("size-pack", 0)) << 10
