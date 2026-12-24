"""Copies of a project's files, one from before a write run and (`[snapshots] end`, off) one from after it, so that git's
own clean-up cannot take away what `ccx undo` goes by (#1872).

A copy is a small git pack in the project's own object folder with a `.keep` file beside it, git's own way to say "do not
clean this up". It holds what git does not have already: the base of the run's undo.json, the staged files, and the whole
folder as it was, files git does not track included. No ref points at it: `git log --all`, a push and a fetch do not see it.
What a copy holds is a `snapshot` line in the run's events.jsonl (ccx/events.py), never in the project, where a sub-agent
could change it.

Not copied, only named: new files that look like they hold a key (ccx/keyfiles.py), that are over BIG_BYTES, that are not
on this disk (a cloud folder's placeholder) or that cannot be read; a repository inside this one; what .gitignore names.

ccx only ever merges its packs into one, never drops what is in them. Never delete such a `.pack` by hand: git may have
found a file of the project's own commits in it and not stored it again. Deleting the `.keep` files is the safe way: git
then keeps what the project uses and cleans up the rest by itself."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import events, holds, ledger, oslock, recover
from .config import Paths, load_config
from .gitpaths import canonical, worktree_repo
from .jsonfile import atomic_json
from .keptgit import BIG_BYTES
from .keyfiles import is_key
from .runners import git_exe, group_flags, kill_tree, real_objects
from .untracked import _undo_path
from .workspace import _record_name

KEEP = "ccx-snapshot 1 "             # how a .keep of ours begins; other tools leave .keep files too
HASH_BYTES = 200 << 20               # read for the fingerprints of the big ones, all together; then size and time only
FILES_MAX, BYTES_MAX = 50_000, 2 << 30          # over this many files, or bytes git does not have: no copy of the folder
COPY_S, MERGE_S = 120.0, 60.0        # seconds for all git calls of one copy, of one merge of packs
PACKS_MAX = 50
INDEX = "copy.index"                 # git's index of the copy a run started from, in the run's folder until the run ends
TELL_BYTES = 500 << 20               # over this the person is told once
COMMITS_MAX = 500
INNER_MAX = 20_000                   # files looked at in the repositories inside this one, to tell whether they changed
_CLOUD = 0x1000 | 0x40000 | 0x400000            # Windows: OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
_WHY = {"secret_name": "may hold a key", "too_big": "over 20 MB", "not_local": "not on this disk",
        "locked": "could not be read", "behind_link": "a link to another folder", "own_repo": "a repository of its own"}


class Failed(Exception):
    """No copy, and why."""


@dataclass(frozen=True)
class Store:
    """Where the copies of the folder `top` go."""
    top: Path

    def cmd(self, *args: str) -> list[str]:
        return [git_exe(self.top), "-c", "core.quotepath=off", "-c", "core.safecrlf=false",
                "-c", "pack.packSizeLimit=0", "-c", "core.ignoreStat=false", *args]


class Git:
    """git in one store, all calls together within `seconds`."""

    def __init__(self, store: Store, seconds: float, env: dict | None = None):
        self.store, self.until, self.seconds = store, time.monotonic() + seconds, seconds
        self.env = real_objects({**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", **(env or {})})

    def but(self, **env: str) -> Git:
        g = Git(self.store, 0)
        g.until, g.seconds, g.env = self.until, self.seconds, {**self.env, **env}
        return g

    def run(self, *args: str, data: bytes = b"") -> tuple[int, bytes, str]:
        """-> (exit code, what it printed, its last words on stderr)."""
        rest = self.until - time.monotonic()
        if rest <= 0:
            raise Failed(f"it took longer than {self.seconds:g} s")
        proc = subprocess.Popen(self.store.cmd(*args), cwd=self.store.top, env=self.env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_flags())
        try:
            out, err = proc.communicate(data, timeout=rest)
        except BaseException as e:                  # with all it started: on Windows git.exe is only a launcher
            kill_tree(proc.pid)
            with suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=5)
            if isinstance(e, subprocess.TimeoutExpired):
                raise Failed(f"it took longer than {self.seconds:g} s") from None
            raise
        return proc.returncode, out, " ".join(err.decode("utf-8", "replace").split())[-200:]

    def get(self, *args: str, data: bytes = b"") -> bytes:
        rc, out, err = self.run(*args, data=data)
        if rc != 0:
            raise Failed(f"git {args[0]} failed: {err or f'exit {rc}'}")
        return out

    def line(self, *args: str, data: bytes = b"") -> str:
        return self.get(*args, data=data).decode("utf-8", "surrogateescape").strip()

    def names(self, *args: str, data: bytes = b"") -> list[bytes]:
        return [x for x in self.get(*args, data=data).split(b"\0") if x]


def open_store(cwd: Path) -> Store | None:
    """The store for the project `cwd` is in; None where there is no git repository."""
    if holds.held(cwd, "git"):                      # #1656
        raise Failed("git is stopped in this project until someone looks at its settings (`ccx held`)")
    r = subprocess.run([git_exe(cwd), "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="surrogateescape", stdin=subprocess.DEVNULL, env=real_objects())
    return Store(Path(r.stdout.strip())) if r.returncode == 0 and r.stdout.strip() else None


def _objects(g: Git) -> Path:
    f = Path(g.line("rev-parse", "--git-path", "objects"))
    return f if f.is_absolute() else g.store.top / f


def wipe(folder: Path) -> None:
    def again(fn, path, _):                         # git's object files are read-only, which Windows will not delete
        with suppress(OSError):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            fn(path)
    shutil.rmtree(folder, onerror=again)


# ---- what goes into a copy ----

def _stamp(f: Path, st: os.stat_result, budget: list[int] | None = None) -> dict:
    out = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    if budget and st.st_size <= budget[0]:
        budget[0] -= st.st_size
        with suppress(OSError), _undo_path(f).open("rb") as h:
            out["sha256"] = hashlib.file_digest(h, "sha256").hexdigest()
    return out


def _inner(folder: Path, left: list[int]) -> str | None:
    """What tells whether a repository inside this one is still the same: the names, sizes and times of its files and its
    log of HEAD. No git is started in there. None when it cannot be read, or has more files than are `left` to look at."""
    h = hashlib.sha256()

    def bad(e: OSError):
        raise e
    try:
        for top, dirs, files in os.walk(_undo_path(folder), onerror=bad):
            if ".git" in dirs:
                dirs.remove(".git")
                files += [os.path.join(".git", x) for x in ("HEAD", os.path.join("logs", "HEAD"))
                          if os.path.lexists(os.path.join(top, ".git", x))]
            dirs.sort()
            left[0] -= len(files)
            if left[0] < 0:
                return None
            for x in sorted(files):
                st = os.lstat(os.path.join(top, x))
                h.update(os.fsencode(os.path.join(top, x)) + f"\0{st.st_size} {st.st_mtime_ns}\n".encode())
    except (OSError, ValueError):
        return None
    return h.hexdigest()


def sort_out(top: Path, loose: list[bytes]) -> tuple[list[bytes], list[tuple[bytes, dict]], int]:
    """(those to copy, [(name, its row in the record)] of the others, bytes to copy) of the files git does not have."""
    take, skip, total, budget, inner = [], [], 0, [HASH_BYTES], [INNER_MAX]
    for raw in loose:
        name, row = os.fsdecode(raw), {"path": _record_name(raw)}
        if name.endswith("/"):
            skip.append((raw, {**row, "why": "own_repo", "state": _inner(top / name, inner)}))
            continue
        try:
            st = os.lstat(_undo_path(top / name))
        except (OSError, ValueError):
            skip.append((raw, {**row, "why": "locked"}))
            continue
        if is_key(name):
            skip.append((raw, {**row, "why": "secret_name", **_stamp(top / name, st)}))       # not even a hash of it
        elif getattr(st, "st_file_attributes", 0) & _CLOUD:
            skip.append((raw, {**row, "why": "not_local", **_stamp(top / name, st)}))
        elif st.st_size > BIG_BYTES and stat.S_ISREG(st.st_mode):
            skip.append((raw, {**row, "why": "too_big", **_stamp(top / name, st, budget)}))
        else:
            take.append(raw)
            total += st.st_size
    return take, skip, total


def _exact(g: Git, tree: str, take: list[bytes], tmp: Path) -> str | None:
    """git changes line ends of some files on the way in. The text on disk of the files it does not
    track is kept too, where the two differ, in a tree of its own; None when they are all the same. Not of a file that a
    filter of the project's own changes: only what the filter lets into git."""
    top = g.store.top
    names = [n for n in take if b"\n" not in n and b"\r" not in n and not n.startswith(b'"')]   # one a line, as git reads
    if names:                                       # a filter may be there to keep the text out of git (git-crypt, LFS)
        said = g.get("check-attr", "-z", "--stdin", "filter", data=b"\0".join(names) + b"\0").split(b"\0")
        names = [n for n, x in zip(said[::3], said[2::3]) if x in (b"unspecified", b"unset")]
    if not names:
        return None
    kept = g.get("cat-file", "--batch-check=%(objectname) %(objecttype)",
                 data=b"".join(tree.encode() + b":" + n + b"\n" for n in names)).splitlines()
    data = [n + b"\n" for n, row in zip(names, kept) if row.endswith(b" blob") and not (top / os.fsdecode(n)).is_symlink()]
    if len(kept) != len(names) or not data:
        return None
    was = {n: row.split()[0] for n, row in zip(names, kept)}
    now = g.get("hash-object", "--no-filters", "--stdin-paths", data=b"".join(data)).split()
    other = [n for n, x in zip(data, now) if x != was[n[:-1]]]
    if len(now) != len(data) or not other:
        return None
    ids = g.get("hash-object", "-w", "--no-filters", "--stdin-paths", data=b"".join(other)).split()
    own = g.but(GIT_INDEX_FILE=str(tmp / "index-exact"))
    own.get("update-index", "-z", "--index-info", data=b"".join(
        b"100644 " + x + b"\t" + n[:-1] + b"\0" for n, x in zip(other, ids)))
    return own.line("write-tree")


def _new_keys(g: Git, head: str | None, tree: str | None = None) -> list[bytes]:
    """The files that look like they hold a key and are in `tree` (else in the index), but not in the last commit."""
    if head:
        names = g.names(*(["diff-tree", "-r", head, tree] if tree else ["diff-index", "--cached", head]), "-z",
                        "--no-renames", "--diff-filter=A", "--name-only")
    else:
        names = g.names("ls-tree", "-r", "-z", "--name-only", tree) if tree else g.names("ls-files", "-z", "--cached")
    return [n for n in names if is_key(os.fsdecode(n))]


def _folder(g: Git, tmp: Path, head: str | None, skip: list[tuple[bytes, dict]]) -> dict:
    """The whole folder as it is now -> {"tree", "exact"?}, or {"tree": None, "no_tree": why}. What is left out goes into
    `skip`: [(name, its row in the record)]."""
    top = g.store.top
    if keys := _new_keys(g, head):                  # staged, never committed: as new as one that was not staged
        g.get("update-index", "--force-remove", "-z", "--stdin", data=b"\0".join(keys) + b"\0")
    rows = g.names("ls-files", "-z", "-t", "--cached", "--others", "--exclude-standard")
    loose = [r[2:] for r in rows if r.startswith(b"? ") and not (r.startswith(b"? .ccx/") or b"/.ccx/" in r)]
    loose += [n for n in keys if n not in loose and os.path.lexists(_undo_path(top / os.fsdecode(n)))]    # or an ignored one
    take, left_out, total = sort_out(top, loose)
    skip += left_out
    for raw in g.names("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"):
        # one with keys in it is watched, though nobody expects a copy of it
        name = os.fsdecode(raw)
        if not name.endswith("/") and is_key(name) and raw not in keys:
            with suppress(OSError, ValueError):
                skip.append((b"", {"path": _record_name(raw), "why": "secret_name", "ignored": True,
                                   **_stamp(top / name, os.lstat(_undo_path(top / name)))}))

    held = sum(not r.startswith(b"? ") for r in rows)
    if held + len(take) > FILES_MAX:
        return dict(tree=None, no_tree=f"{held + len(take)} files, over {FILES_MAX}")
    if total > BYTES_MAX:
        return dict(tree=None, no_tree=f"{total >> 20} MB of files git does not have, over {BYTES_MAX >> 20}")
    spec = [b".", b":(exclude,glob)**/.ccx/**", *(b":(exclude,literal)" + raw for raw, _ in skip if raw)]
    rc, _, err = g.run("add", "-A", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul",
                       data=b"\0".join(spec) + b"\0")
    if rc not in (0, 1):
        return dict(tree=None, no_tree=f"git add failed: {err or f'exit {rc}'}")
    if rc == 1:                                     # it went on past the files it could not read
        known = {raw for raw, _ in skip}
        missed = [n for n in g.names("ls-files", "-z", "--others", "--exclude-standard")
                  if n not in known and not n.startswith(b".ccx/") and b"/.ccx/" not in n]
        missed += [n for n in g.names("diff-files", "-z", "--name-only", "--no-renames")
                   if not (n.startswith(b".ccx/") or b"/.ccx/" in n)]
        if not missed:
            return dict(tree=None, no_tree=f"git add failed: {err or 'exit 1'}")
        for raw in missed:
            row = {"path": _record_name(raw), "why": "locked"}
            with suppress(OSError, ValueError):
                row.update(_stamp(top, os.lstat(_undo_path(top / os.fsdecode(raw)))))
            skip.append((raw, row))
        gone = set(missed)
        take = [n for n in take if n not in gone]
    tree = g.line("write-tree")
    exact = _exact(g, tree, take, tmp)
    return {"tree": tree, **({"exact": exact} if exact else {})}


# ---- packs that git leaves alone ----

def _ours(packs: Path) -> list[Path]:
    """The `.keep` files of ccx's own packs."""
    out = []
    with suppress(OSError):
        for f in packs.glob("pack-*.keep"):
            with suppress(OSError), f.open("rb") as h:
                if h.read(len(KEEP)) == KEEP.encode():
                    out.append(f)
    return sorted(out)


def _install(made: Path, packs: Path, note: str) -> None:
    """Move the pack `made` (its path without the ending) in among the project's: the .keep first and the .idx, by which
    git finds it, last, so git never sees it without its .keep."""
    to = packs / made.name

    def end(p: Path, x: str) -> Path:
        return p.with_name(p.name + x)
    if not (end(to, ".keep").exists() and end(to, ".idx").exists()):
        if not end(to, ".keep").exists():
            end(to, ".keep").write_text(f"{KEEP}{note}\n", encoding="utf-8", newline="")
        if end(to, ".idx").exists():
            return                                  # the very same objects: the pack that is there will do
        for x in (".pack", ".rev", ".idx"):
            if end(made, x).exists():
                try:
                    os.replace(end(made, x), end(to, x))
                except PermissionError:             # Windows: another run put the same pack there and git has it open
                    if not end(to, x).exists():
                        raise


def _pack(g: Git, objects: Path, tmp: Path, ids: list[str], less: list[str], note: str) -> None:
    """Put the objects that `ids` lead to, without those of `less` and those in a pack that has a .keep already, into a
    pack of their own."""
    data = "".join([f"{x}\n" for x in ids] + [f"^{x}\n" for x in less]).encode()
    base, name = tmp / "pack", ""
    base.mkdir(exist_ok=True)
    for again in (True, False):
        rc, out, err = g.run("pack-objects", "-q", "--revs", "--non-empty", "--honor-pack-keep", str(base / "pack"), data=data)
        if rc == 0:
            name = out.decode("ascii", "replace").strip()
            break
        if not again:                               # once more: another run may have merged the packs meanwhile
            raise Failed(f"git pack-objects failed: {err or f'exit {rc}'}")
    if name:                                        # else nothing in it: all of it is kept already
        if not (base / f"pack-{name}.idx").exists():
            raise Failed(f"git did not write the pack it named: {name[:100]}")
        _install(base / f"pack-{name}", objects / "pack", note)


def _head(g: Git) -> str | None:
    rc, out, _ = g.run("rev-parse", "-q", "--verify", "HEAD^{commit}")
    return out.decode("ascii", "replace").strip() if rc == 0 else None


def _less(g: Git, head: str | None) -> list[str]:
    return [head, g.line("rev-parse", f"{head}^{{tree}}")] if head else []


def _allowed(g: Git, head: str | None, ids: list[str]) -> tuple[list[str], list[str]]:
    """-> (those of `ids`, what the undo goes by, that may be kept for good, the keys the others hold): a key that was
    staged is in them, and then git's own clean-up is to have them, as it always did."""
    ok, keys = [], set()
    for x in dict.fromkeys(ids):
        found = _new_keys(g, head, x) if x != head else []
        rc, staged, _ = g.run("rev-parse", "-q", "--verify", f"{x}^2^{{tree}}")     # a stash has the index beside it
        if rc == 0 and x != head:
            found += _new_keys(g, head, staged.decode("ascii").strip())
        keys.update(found)
        ok += [] if found else [x]
    return ok, sorted(_record_name(n) for n in keys)


def _keep(store: Store, ids: list[str], note: str) -> list[str]:
    """Keep what `ids` lead to and no more -> the keys because of which some of them are not kept. Raises Failed."""
    g = Git(store, COPY_S)
    objects, head = _objects(g), _head(g)
    ids, keys = _allowed(g, head, ids)
    if want := [x for x in ids if x != head]:
        tmp = Path(tempfile.mkdtemp(prefix="tmp_objdir-ccx-", dir=objects))
        try:
            _pack(g, objects, tmp, want, _less(g, head), note)
        finally:
            wipe(tmp)
    return keys


def _copy(store: Store, ids: list[str], note: str, index: Path | None = None) -> dict:
    """Copy the folder, and what `ids` lead to -> what goes into the record. Raises Failed. `index`: where to leave git's
    index of the copy."""
    g = Git(store, COPY_S)
    objects = _objects(g)
    # git's own name for a folder of objects on the way in: `git prune` clears one up that a killed ccx leaves here
    tmp = Path(tempfile.mkdtemp(prefix="tmp_objdir-ccx-", dir=objects))
    try:
        real, own = Path(g.line("rev-parse", "--git-path", "index")), tmp / "objects"
        real = real if real.is_absolute() else store.top / real
        own.mkdir()
        if real.is_file():
            shutil.copy2(real, tmp / "index")       # with its time, by which git knows what to read again (#1054)
        head, skip = _head(g), []
        # what the copy adds is written aside, not among the project's own loose objects: a copy that fails leaves nothing
        more = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        aside = g.but(GIT_INDEX_FILE=str(tmp / "index"), GIT_OBJECT_DIRECTORY=str(own),
                      GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join([_quoted(objects), *([more] if more else [])]))
        try:
            got = _folder(aside, tmp, head, skip)
        except Failed as e:                         # what the undo goes by is kept all the same
            got = {"tree": None, "no_tree": str(e)}
        rows = [row for _, row in skip]             # keys first: a line of events.jsonl has room for 200
        got["not_saved"] = sorted(rows, key=lambda r: r["why"] != "secret_name")
        ids, keys = _allowed(g, head, ids)
        if keys:
            got["keys_in_undo"] = keys
        want = list(dict.fromkeys(x for x in (*ids, got["tree"], got.get("exact")) if x and x != head))
        g.until = max(g.until, time.monotonic() + COPY_S / 4)
        _pack(g.but(GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join([_quoted(own), *([more] if more else [])])),
              objects, tmp, want, _less(g, head), note)
        if index and got["tree"]:
            with suppress(OSError):                 # _loose_changed then has nothing to go by, and says so
                shutil.copy2(tmp / "index", index)
        return {"commit": head, "store": "repo", "folder": str(store.top), **got}
    finally:
        wipe(tmp)


def _quoted(folder: Path) -> str:
    """As git reads one of a list of folders in an environment variable."""
    name = str(folder)
    if os.pathsep in name or name.startswith('"'):
        return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return name


# ---- the two copies of a run ----

def copies(run_dir: Path) -> tuple[dict | None, dict | None]:
    """What events.jsonl says of the copy from before the run and of the one from after it, each None when there is none."""
    if events.refused(run_dir):                     # of a newer ccx: not guessed at
        return None, None
    got = {r["data"].get("when"): r["data"] for r in events.read(run_dir)[0]
           if r["kind"] == "snapshot" and isinstance(r.get("data"), dict)}
    return got.get("start"), got.get("end") or got.get("late")


def write_down(run_dir: Path, when: str, rec: dict) -> dict:
    """-> the whole of it (a line has room for 200 names of a list), and `unwritten`, why, when it was not written."""
    try:
        events.append(run_dir, "snapshot", "ccx", events.capped({"when": when, **rec}))
    except (OSError, events.Refused) as e:
        print(f"ccx: the copy of the files ({when}) could not be written down: {why_of(e)}", file=sys.stderr)
        rec = {**rec, "unwritten": why_of(e)}
    return {"when": when, **rec}


def _undo_json(run_dir: Path) -> dict:
    try:
        snap = json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return snap if isinstance(snap, dict) else {}


def _undo_ids(run_dir: Path, end: bool = False) -> list[str]:
    snap = _undo_json(run_dir)
    after = snap.get("after") if isinstance(snap.get("after"), dict) else {}
    ids = [after.get("tree"), snap.get("end_index")] if end else [snap.get(k) for k in ("base", "start_tree", "start_index")]
    return [x for x in ids if isinstance(x, str) and len(x) >= 40 and set(x) <= set("0123456789abcdef")]


def _named(rows: list[dict]) -> str:
    return holds.listed([f"{r['path']} ({_WHY.get(r['why'], r['why'])})" for r in rows])


def start(run_dir: Path, cwd: Path, undo: bool = True) -> dict | None:
    """Before a write run, after its undo.json is written. Never raises: a copy that could not be kept is on the record
    and in the receipt, and the run goes on. None where there is no git. `undo`: there is an undo.json."""
    try:
        store = open_store(cwd)
        if store is None:
            return None
        rec = _copy(store, _undo_ids(run_dir), f"{run_dir.name} start", run_dir / INDEX)
        # not in a worktree of its own: the person may have been at the same files meanwhile
        rec["in_copy"] = worktree_repo(cwd) is not None
        rec["head_log"] = len(_log(Git(store, COPY_S)))
    except Exception as e:                          # noqa: BLE001 — never the end of a run
        rec = {"error": why_of(e)}
    if not undo:
        rec["no_undo"] = True
    rec = write_down(run_dir, "start", rec)
    tell_left_out(rec)
    return rec


def tell_left_out(rec: dict) -> None:
    """Before the run starts, once: the files that a change to cannot be undone."""
    new = [r for r in rec.get("not_saved", []) if not r.get("ignored")]
    if new:
        print(f"ccx: no copy is kept of {_named(new)}: a change to them cannot be undone "
              "(这几样没有副本，动了退不回去)", file=sys.stderr)


def why_of(e: Exception) -> str:
    return (str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {' '.join(str(e).split())}")[:300]


def end(run_dir: Path, cwd: Path, *, late: bool = False, first: dict | None = None) -> dict | None:
    """After a write run, once undo.json says how it left the folder: the second copy and what changed between the two.
    `late`: made for a run whose ccx was gone, when somebody next looked. None without a first copy."""
    first = first or copies(run_dir)[0]
    if not first or not first.get("folder"):
        return None
    try:
        store = open_store(cwd)
        if store is None or canonical(store.top) != canonical(Path(first["folder"])):
            raise Failed("the project is not where it was at the start")
        rec = _copy(store, _undo_ids(run_dir, end=True), f"{run_dir.name} end")
    except Exception as e:                          # noqa: BLE001 — never the end of a run
        rec = {"error": why_of(e)}
    try:                                            # the copy is there, whatever comes of these
        g = Git(store, COPY_S) if "error" not in rec else None
        if g and first.get("tree") and rec["tree"]:
            rec["files_changed"] = [_record_name(n) for n in g.names(
                "diff-tree", "-r", "-z", "--no-renames", "--name-only", first["tree"], rec["tree"])]
        if g:
            rec.update(_commits(g, first.get("commit"), rec["commit"], first.get("head_log")))
    except Exception as e:                          # noqa: BLE001
        rec["merged_unknown"] = why_of(e)
    return write_down(run_dir, "late" if late else "end", {**rec, "in_copy": first.get("in_copy")})


def late(p: Paths, run_id: str) -> None:
    """The second copy of a run that was closed without one (recover.close_dead), if they are on. Never raises."""
    with suppress(OSError):
        (p.runs / run_id / INDEX).unlink(missing_ok=True)
    with suppress(Exception):                       # noqa: BLE001 — the run is closed either way
        run_dir, rec = p.runs / run_id, ledger.load_run(p, run_id)
        if (rec.get("mode") == "write" and rec.get("cwd") and rec.get("state") != "running"
                and (load_config(p).get("snapshots") or {}).get("end") and not copies(run_dir)[1]
                and Path(rec["cwd"]).is_dir()):
            end(run_dir, Path(rec["cwd"]), late=True)


def sweep(p: Paths) -> list[str]:
    """recover.sweep, and the second copy of the runs it closed."""
    closed = recover.sweep(p)
    for run_id in closed:
        late(p, run_id)
    return closed


def _log(g: Git) -> list[list[str]]:
    """The folder's own log of HEAD, newest first: [commit, how it came there]."""
    rc, out, _ = g.run("log", "-g", "--no-show-signature", "--no-color", "--format=%H%x09%gs", "HEAD")
    return [(row.split("\t", 1) + [""])[:2] for row in out.decode("utf-8", "replace").split("\n") if row] if rc == 0 else []


def _commits(g: Git, was: str | None, now: str | None, had: int | None) -> dict:
    """What came into the branch between the two copies. Once a branch is squashed git drops these commits, and once a
    worktree is gone its log of HEAD, so this is the only time to look. `had`: the entries that log had at the start.
    `own_commits`: made right there while the run was going, by that log ("commit: ..."; an amended one when what it
    amends was one of them). `merged_in`: all others, by a merge, a pull, a rebase, a cherry-pick, a reset; `merged_files`:
    the files of those: nobody can say later that the run wrote such a file. `merged_unknown`: it cannot be told, so that
    goes for every file."""
    log = _log(g)
    steps = log[:len(log) - (had or 0)][::-1]
    if not now or (now == was and not steps):
        return {}
    if (had is None or len(log) < had or (steps[-1][0] if steps else was) != now       # none is kept, or some are gone
            or had and log[len(steps)][0] != was):
        return {"merged_unknown": "the log of HEAD does not say how it got here"}
    own, last = [], was
    for x, how in steps:
        if how.startswith(("commit: ", "commit (initial): ")) or how.startswith("commit (amend): ") and last in own:
            own.append(x)
        last = x
    new = g.line("rev-list", f"--max-count={COMMITS_MAX + 1}", "--stdin",
                 data="".join(f"{x}\n" for x in [now, *(x for x, _ in steps), *([f"^{was}"] if was else [])]).encode()).split()
    if len(new) > COMMITS_MAX:
        return {"merged_unknown": f"more than {COMMITS_MAX} commits"}
    came = [x for x in new if x not in own]
    names = g.names("diff-tree", "--stdin", "-r", "-c", "--root", "-z", "--no-renames", "--no-commit-id", "--name-only",
                    data="".join(f"{x}\n" for x in came).encode()) if came else []
    return {"own_commits": [x for x in new if x in own],
            **({"merged_in": came, "merged_files": sorted({_record_name(n) for n in names})} if came else {})}


def touched(first: dict) -> tuple[list[dict], list[str]]:
    """Of the files the first copy left out: those that are not as they were, which cannot be put back, and those of which
    that cannot be told."""
    out, unknown, inner = [], [], [INNER_MAX]
    for row in first.get("not_saved", []):
        f = Path(first["folder"]) / row["path"]
        if row["why"] == "own_repo" and not row["path"].startswith('"'):
            now = _inner(f, inner) if row.get("state") else None
            if now is None and (not row.get("state") or os.path.lexists(_undo_path(f))):
                unknown.append(row["path"])
            elif now != row["state"]:
                out.append(row)
            continue
        if row["path"].startswith('"') or row.get("size") is None:
            unknown.append(row["path"])
            continue
        try:
            st = os.lstat(_undo_path(f))
            if (st.st_size, st.st_mtime_ns) == (row["size"], row["mtime_ns"]):
                continue
        except (OSError, ValueError):
            pass
        out.append(row)
    return out, unknown


def _loose_changed(run_dir: Path, first: dict) -> list[str]:
    """The files that git did not track, that this run changed or removed and that the undo leaves alone. Told by the copy
    this very run started from, whatever ran before it. Raises Failed."""
    snap = _undo_json(run_dir)
    if not (run_dir / INDEX).is_file():
        raise Failed("the list of the copied files is gone")
    g = Git(Store(Path(first["folder"])), COPY_S, {"GIT_INDEX_FILE": os.path.abspath(run_dir / INDEX)})
    g.run("update-index", "-q", "--refresh")        # exit 1: some have changed, which is what is asked next
    there = set(snap.get("untracked") or [])        # a new one of an earlier run of the chain is moved aside
    return [x for x in map(_record_name, g.names("diff-files", "-z", "--name-only", "--no-renames")) if x in there]


def _earlier(p: Paths, run_dir: Path) -> dict:
    """{run: what was said at its end} of the runs this one went on from: a fix round's receipt is the only one the lead
    sees."""
    rec, out = ledger.load_run(p, run_dir.name), {}
    for _ in range(50):
        if rec.get("continued") or not rec.get("resumed_from"):      # `continued`: other work in the same session
            break
        try:
            rec = ledger.load_run(p, str(rec["resumed_from"]))
        except (OSError, ValueError) as e:
            return {str(rec["resumed_from"]): {"not_checked": f"its record cannot be read: {why_of(e)}"}, **out}
        if isinstance(rec.get("copies"), dict):
            said = dict(rec["copies"])
            before = said.pop("earlier_runs", {})
            return {**before, **({rec["run_id"]: said} if said else {}), **out}
        if first := copies(p.runs / rec["run_id"])[0]:
            out[rec["run_id"]] = {"not_checked": (
                "it was cut off, and nobody looked at what it changed among the files that git does not track or that have "
                f"no copy. The copy from before it: {('tree ' + first['tree']) if first.get('tree') else 'none'}"
                + ("; `ccx undo` cannot put back what it changed" if first.get("no_undo") or first.get("no_copy") else "") + " "
                "(中途断了，没进 git 的和没存副本的文件动没动，没人看过)")}
    return out


def finish(p: Paths, run_dir: Path, cwd: Path, both: bool, first: dict | None = None) -> dict:
    """At the end of a write run -> what its receipt says about the copies, {} when there is nothing to say. Never raises.
    `first`: what `start` returned, for when it could not be written down."""
    out: dict = {}
    try:
        if said := _earlier(p, run_dir):
            out["earlier_runs"] = said
    except Exception as e:                          # noqa: BLE001 — never the end of a run
        out["earlier_unknown"] = f"what the runs before this one said about their copies could not be read: {why_of(e)}"
    try:
        first = first or copies(run_dir)[0]
        if first is not None:
            _finish(p, run_dir, cwd, both, first, out)
    except Exception as e:                          # noqa: BLE001
        out["copies_unknown"] = f"ccx could not look at the copies of this run: {why_of(e)}"
    with suppress(OSError):
        (run_dir / INDEX).unlink(missing_ok=True)
    return out


def _tell_changed(first: dict, out: dict) -> None:
    rows, unknown = touched(first)
    if rows:
        out["cannot_undo"] = f"changed, and no copy was kept: {_named(rows)} (动了，退不回去)"
    if unknown or first.get("not_saved_more"):
        more = [f"{first['not_saved_more']} more whose names were not written down"] if first.get("not_saved_more") else []
        out["not_checked"] = (f"no copy was kept, and ccx cannot tell whether this run changed them: "
                              f"{', '.join([holds.listed(unknown)] * bool(unknown) + more)} (没有副本，也看不出动没动)")


def _finish(p: Paths, run_dir: Path, cwd: Path, both: bool, first: dict, out: dict) -> None:
    if first.get("unwritten"):
        out["not_written_down"] = f"which copy belongs to this run: {first['unwritten']}"
    if first.get("store") == "ccx":                 # a folder without git: the rest is ccx/folders.py's
        _tell_changed(first, out)
        return
    if first.get("no_undo"):
        out["undo_not_kept"] = ("git could not say how the files were before this run, so `ccx undo` cannot put them back"
                                + (f"; a copy of the whole folder from then is there: tree {first['tree']}"
                                   if first.get("tree") else "") + " (`ccx undo` 撤不了)")
    elif first.get("error") or first.get("keys_in_undo"):
        why = first.get("error") or (f"it would hold a key that is staged and not committed: {holds.listed(first['keys_in_undo'])}; "
                                     "`git rm --cached` takes it out")
        out["undo_not_kept"] = (f"the copy `ccx undo` goes by was not kept ({why}): undo works until git cleans "
                                "up, about two weeks, and only for files git tracks "
                                "(撤回要用的副本没存下：只能撤 git 管的文件，git 清理后就撤不了)")
    if first.get("error"):
        return
    if first.get("no_tree"):
        out["no_folder_copy"] = (f"the folder as a whole was not copied ({first['no_tree']}): files git does not track have "
                                 "no copy (整个文件夹没存成，没进 git 的文件没有副本)")
    # what the undo tells the person's later edits by: without it, it would put those back too
    if both:
        last = end(run_dir, cwd, first=first) or {}
        why, keys = last.get("error"), last.get("keys_in_undo")
        if said := why or last.get("no_tree"):
            out["end_copy"] = f"no copy of how this run left the files: {said}"
        if last.get("unwritten"):
            out["not_written_down"] = f"which copies belong to this run: {last['unwritten']}"
    else:
        why = keys = None
        try:
            store = open_store(cwd)
            keys = _keep(store, _undo_ids(run_dir, end=True), f"{run_dir.name} end") if store else None
        except Exception as e:                      # noqa: BLE001
            why = why_of(e)
    if (why or keys) and not first.get("no_undo"):
        out["undo_soon"] = (
            f"how this run left the files is not kept ({why or 'it would hold a key: ' + holds.listed(keys)}): after about two "
            "weeks `ccx undo` can no longer tell your own later edits from the run's (两周后再撤，会分不清哪些是你后来改的)")
    _tell_changed(first, out)
    with suppress(Exception):                       # noqa: BLE001 — the packs are as good unmerged
        size = tidy(p, cwd)
        if size > TELL_BYTES and tell_once(p, Path(first["folder"])):
            out["copies_size"] = (
                f"ccx keeps {size >> 20} MB of copies in this project's git folder and never deletes them; tell the person "
                "once. To let git clean them up: delete the pack-*.keep files that begin with `ccx-snapshot` in "
                "`git rev-parse --git-path objects/pack`, never the packs themselves (副本占地方了；要清只删这些 .keep 文件)")
    if first.get("tree") and (held := _loose_changed(run_dir, first)):
        out["not_put_back"] = (
            f"not in git, so `ccx undo` leaves them as this run left them: {holds.listed(held)}. Their text from before it is "
            f"in the copy, tree {first['tree']}; how to fetch it: docs/features.md, \"Copies of the files around a write "
            "run\" (没进 git 的，撤回不会动它；原来的内容在副本里)")


# ---- many small packs into one ----

def key_of(top: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(canonical(top))).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def tell_once(p: Paths, top: Path) -> bool:
    f = p.state / "snapshots-told.json"
    try:
        told = json.loads(f.read_text(encoding="utf-8"))["told"]
    except (OSError, ValueError, KeyError, TypeError):
        told = []
    if key_of(top) in told:
        return False
    atomic_json(f, {"fmt": 1, "told": [*told, key_of(top)]})
    return True


def _sizes(keeps: list[Path]) -> dict[Path, int]:
    out = {}
    for f in keeps:
        with suppress(OSError):
            out[f] = f.with_suffix(".pack").stat().st_size + f.with_suffix(".idx").stat().st_size
    return out


def tidy(p: Paths, cwd: Path) -> int:
    """More than PACKS_MAX packs of ccx's become one -> the bytes they all take. One at a time in a project; when
    another ccx is at it, or the lock cannot be had, nothing is merged."""
    store = open_store(cwd)
    if store is None:
        return 0
    g = Git(store, MERGE_S)
    objects = _objects(g)
    packs = objects / "pack"
    sizes = _sizes(_ours(packs))
    if len(sizes) > PACKS_MAX:
        try:
            lock = oslock.take(p.state / f"snap-{key_of(objects)}.lock", 0, lambda: oslock.Busy("merging already"))
        except (oslock.Busy, oslock.Unlockable):
            return sum(sizes.values())
        try:
            sizes = _sizes(_ours(packs))
            if len(sizes) > PACKS_MAX:
                _merge(g, objects, sizes)
        finally:
            oslock.let_go(lock)
        sizes = _sizes(_ours(packs))
    return sum(sizes.values())


def _in(g: Git, idx: Path) -> set[bytes]:
    return {x.split()[1] for x in g.get("show-index", data=idx.read_bytes()).splitlines()}


def _merge(g: Git, objects: Path, sizes: dict[Path, int]) -> None:
    packs, old = objects / "pack", sorted(sizes, key=sizes.get)
    if sizes[old[-1]] > 2 * sum(sizes[f] for f in old[:-1]):
        old.pop()                                   # a big one is copied again only once the others add up to something
    listed = b"".join(f.read_bytes() for f in (packs / "multi-pack-index", *packs.glob("multi-pack-index.d/*")) if f.is_file())
    old = [f for f in old if f.with_suffix(".idx").name.encode() not in listed]    # git finds its files through that list
    if len(old) < 2:
        return
    have = set().union(*(_in(g, f.with_suffix(".idx")) for f in old))
    tmp = Path(tempfile.mkdtemp(prefix="tmp_objdir-ccx-", dir=objects))
    try:
        # by pack (git 2.32+) git also knows the names, by which it finds what is alike; without them the pack is larger
        rc, out, _ = g.run("pack-objects", "-q", "--stdin-packs", str(tmp / "pack"),
                           data=b"".join(f.with_suffix(".pack").name.encode() + b"\n" for f in old))
        if rc != 0:
            out = g.get("pack-objects", "-q", str(tmp / "pack"), data=b"\n".join(sorted(have)) + b"\n")
        made = tmp / f"pack-{out.decode('ascii', 'replace').strip()}"
        g.get("verify-pack", str(made.with_suffix(".idx")))
        if not have <= _in(g, made.with_suffix(".idx")):
            raise Failed("the merged pack lacks something")
        _install(made, packs, "merged")
    finally:
        wipe(tmp)
    for f in old:
        if f.stem == made.name:
            continue
        # the .idx first, as git does: without it git no longer looks here. The .keep last: what a cut leaves is found again
        try:
            for x in (".idx", ".rev", ".pack", ".keep"):
                g_file = f.with_suffix(x)
                if g_file.exists():
                    if os.name == "nt":
                        os.chmod(g_file, stat.S_IWRITE | stat.S_IREAD)
                    g_file.unlink()
        except OSError:                             # Windows: something has it open; it stays, whole or for the next time
            continue
    for f in _ours(packs):                          # what an earlier cut left, or somebody deleted the .idx of: git cannot
        with suppress(OSError):                     # see it. A fresh one is another run's, on its way in (_install)
            if f.with_suffix(".idx").exists() or time.time() - f.stat().st_mtime < 3600:
                continue
            if f.with_suffix(".pack").exists():     # back among the others: the next merge has it
                g.run("index-pack", str(f.with_suffix(".pack")))
                continue
            for x in (".rev", ".keep"):
                f.with_suffix(x).unlink(missing_ok=True)
