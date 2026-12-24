"""Copies of a project's files, one from before a write run and (`[snapshots] end`, off) one from after it, so that git's
own clean-up cannot take away what `ccx undo` goes by (#1872).

A copy is a small git pack in the project's own object folder with a `.keep` file beside it, git's own way to say "do not
clean this up". It holds what git does not have already: the base of the run's undo.json, the staged files, and the whole
folder as it was, files git does not track included. No ref points at it: `git log --all`, a push and a fetch do not see it.
What a copy holds is written down in the run's own folder in the hub (snapshot-start.json, snapshot-end.json), never in
the project, where a sub-agent could change it.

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

from . import holds, ledger, oslock, recover
from .config import Paths, load_config
from .gitpaths import canonical, worktree_repo
from .jsonfile import atomic_json
from .keyfiles import is_key
from .runners import git_exe, group_flags, kill_tree, real_objects
from .untracked import _undo_path
from .workspace import _record_name

FMT = 1
KEEP = "ccx-snapshot 1 "             # how a .keep of ours begins; other tools leave .keep files too
START, END = "snapshot-start.json", "snapshot-end.json"
BIG_BYTES = 20 << 20                 # a new file over this is only named
HASH_BYTES = 200 << 20               # read for the fingerprints of the big ones, all together; then size and time only
FILES_MAX, BYTES_MAX = 50_000, 2 << 30          # over this many files, or bytes git does not have: no copy of the folder
COPY_S, MERGE_S = 120.0, 60.0        # seconds for all git calls of one copy, of one merge of packs
PACKS_MAX = 50
TELL_BYTES = 500 << 20               # over this the person is told once
LIST_MAX = 20_000                    # names kept in one list of a record; past it `more` counts the rest
COMMITS_MAX = 500
SHOWN = 5
_CLOUD = 0x1000 | 0x40000 | 0x400000            # Windows: OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
_WHY = {"key": "may hold a key", "big": "over 20 MB", "cloud": "not on this disk", "locked": "could not be read",
        "repo": "a repository of its own"}


class Failed(Exception):
    """No copy, and why."""


@dataclass(frozen=True)
class Store:
    """Where the copies of the folder `top` go."""
    top: Path

    def cmd(self, *args: str) -> list[str]:
        return [git_exe(self.top), "-c", "core.quotepath=off", "-c", "core.safecrlf=false", *args]


class _Git:
    """git in one store, all calls together within `seconds`."""

    def __init__(self, store: Store, seconds: float, env: dict | None = None):
        self.store, self.until, self.seconds = store, time.monotonic() + seconds, seconds
        self.env = real_objects({**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", **(env or {})})

    def but(self, **env: str) -> _Git:
        g = _Git(self.store, 0)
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
            kill_tree(proc)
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


def _objects(g: _Git) -> Path:
    f = Path(g.line("rev-parse", "--git-path", "objects"))
    return f if f.is_absolute() else g.store.top / f


def _wipe(folder: Path) -> None:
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


def _sort_out(top: Path, loose: list[bytes]) -> tuple[list[bytes], list[tuple[bytes, dict]], int]:
    """(those to copy, [(name, its row in the record)] of the others, bytes to copy) of the files git does not have."""
    take, skip, total, budget = [], [], 0, [HASH_BYTES]
    for raw in loose:
        name, row = os.fsdecode(raw), {"name": _record_name(raw)}
        if name.endswith("/"):
            skip.append((raw, {**row, "why": "repo"}))
            continue
        try:
            st = os.lstat(_undo_path(top / name))
        except (OSError, ValueError):
            skip.append((raw, {**row, "why": "locked"}))
            continue
        if is_key(name):
            skip.append((raw, {**row, "why": "key", **_stamp(top / name, st)}))       # not even a hash of it
        elif getattr(st, "st_file_attributes", 0) & _CLOUD:
            skip.append((raw, {**row, "why": "cloud", **_stamp(top / name, st)}))
        elif st.st_size > BIG_BYTES and stat.S_ISREG(st.st_mode):
            skip.append((raw, {**row, "why": "big", **_stamp(top / name, st, budget)}))
        else:
            take.append(raw)
            total += st.st_size
    return take, skip, total


def _listed(rows: list) -> dict:
    return {"names": rows[:LIST_MAX], **({"more": len(rows) - LIST_MAX} if len(rows) > LIST_MAX else {})}


def _exact(g: _Git, tree: str, take: list[bytes], tmp: Path) -> str | None:
    """git changes line ends (or more: a filter) of some files on the way in. The text on disk of the files it does not
    track is kept too, where the two differ, in a tree of its own; None when they are all the same."""
    top = g.store.top
    names = [n for n in take if b"\n" not in n and b"\r" not in n and not n.startswith(b'"')]   # one a line, as git reads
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


def _folder(g: _Git, tmp: Path) -> dict:
    """The whole folder as it is now -> {"tree", "exact"?, "skipped", "ignored"}, or {"tree": None, "no_tree": why,...}."""
    top = g.store.top
    rows = g.names("ls-files", "-z", "-t", "--cached", "--others", "--exclude-standard")
    loose = [r[2:] for r in rows if r.startswith(b"? ") and not (r.startswith(b"? .ccx/") or b"/.ccx/" in r)]
    take, skip, total = _sort_out(top, loose)
    ignored = g.names("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    for raw in ignored:                             # one with keys in it is watched, though nobody expects a copy of it
        name = os.fsdecode(raw)
        if not name.endswith("/") and is_key(name):
            with suppress(OSError, ValueError):
                skip.append((b"", {"name": _record_name(raw), "why": "key", "ignored": True,
                                   **_stamp(top / name, os.lstat(_undo_path(top / name)))}))
    out = {"tree": None, "ignored": _listed([_record_name(x) for x in ignored])}

    def done(**more) -> dict:
        return {**out, **more, "skipped": _listed([row for _, row in skip])}
    held = sum(not r.startswith(b"? ") for r in rows)
    if held + len(take) > FILES_MAX:
        return done(no_tree=f"{held + len(take)} files, over {FILES_MAX}")
    if total > BYTES_MAX:
        return done(no_tree=f"{total >> 20} MB of files git does not have, over {BYTES_MAX >> 20}")
    spec = [b".", b":(exclude,glob)**/.ccx/**", *(b":(exclude,literal)" + raw for raw, _ in skip if raw)]
    rc, _, err = g.run("add", "-A", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul",
                       data=b"\0".join(spec) + b"\0")
    if rc not in (0, 1):
        return done(no_tree=f"git add failed: {err or f'exit {rc}'}")
    if rc == 1:                                     # it went on past the files it could not read
        known = {raw for raw, _ in skip}
        missed = [n for n in g.names("ls-files", "-z", "--others", "--exclude-standard")
                  if n not in known and not n.startswith(b".ccx/") and b"/.ccx/" not in n]
        missed += [n for n in g.names("diff-files", "-z", "--name-only", "--no-renames")
                   if not (n.startswith(b".ccx/") or b"/.ccx/" in n)]
        if not missed:
            return done(no_tree=f"git add failed: {err or 'exit 1'}")
        for raw in missed:
            row = {"name": _record_name(raw), "why": "locked"}
            with suppress(OSError, ValueError):
                row.update(_stamp(top, os.lstat(_undo_path(top / os.fsdecode(raw)))))
            skip.append((raw, row))
        gone = set(missed)
        take = [n for n in take if n not in gone]
    tree = g.line("write-tree")
    exact = _exact(g, tree, take, tmp)
    return done(tree=tree, **({"exact": exact} if exact else {}))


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


def _pack(g: _Git, objects: Path, tmp: Path, ids: list[str], less: list[str], note: str) -> None:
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
    if (base / f"pack-{name}.idx").exists():        # else nothing in it: all of it is kept already
        _install(base / f"pack-{name}", objects / "pack", note)


def _copy(store: Store, ids: list[str], note: str) -> dict:
    """Copy the folder, and what `ids` lead to -> what goes into the record. Raises Failed."""
    g = _Git(store, COPY_S)
    objects = _objects(g)
    # git's own name for a folder of objects on the way in: `git prune` clears one up that a killed ccx leaves here
    tmp = Path(tempfile.mkdtemp(prefix="tmp_objdir-ccx-", dir=objects))
    try:
        real, own = Path(g.line("rev-parse", "--git-path", "index")), tmp / "objects"
        real = real if real.is_absolute() else store.top / real
        own.mkdir()
        if real.is_file():
            shutil.copy2(real, tmp / "index")       # with its time, by which git knows what to read again (#1054)
        rc, head, _ = g.run("rev-parse", "-q", "--verify", "HEAD^{commit}")
        head = head.decode("ascii", "replace").strip() if rc == 0 else None
        # what the copy adds is written aside, not among the project's own loose objects: a copy that fails leaves nothing
        more = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        aside = g.but(GIT_INDEX_FILE=str(tmp / "index"), GIT_OBJECT_DIRECTORY=str(own),
                      GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join([_quoted(objects), *([more] if more else [])]))
        try:
            got = _folder(aside, tmp)
        except Failed as e:                         # what the undo goes by is kept all the same
            got = {"tree": None, "no_tree": str(e)}
        want = list(dict.fromkeys(x for x in (*ids, got["tree"], got.get("exact")) if x and x != head))
        g.until = max(g.until, time.monotonic() + COPY_S / 4)
        _pack(g.but(GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join([_quoted(own), *([more] if more else [])])),
              objects, tmp, want, [head, g.line("rev-parse", f"{head}^{{tree}}")] if head else [], note)
        return {"repo": str(store.top), "head": head, "ids": want, **got}
    finally:
        _wipe(tmp)


def _quoted(folder: Path) -> str:
    """As git reads one of a list of folders in an environment variable."""
    name = str(folder)
    if os.pathsep in name or name.startswith('"'):
        return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return name


# ---- the two copies of a run ----

def _read(f: Path) -> dict | None:
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return rec if isinstance(rec, dict) and rec.get("fmt") == FMT else None


def _write(run_dir: Path, name: str, rec: dict) -> dict:
    out = {"fmt": FMT, "run_id": run_dir.name, "ts": time.time(), **rec}
    atomic_json(run_dir / name, out)
    return out


def _undo_ids(run_dir: Path, end: bool = False) -> list[str]:
    try:
        snap = json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    after = snap.get("after") if isinstance(snap.get("after"), dict) else {}
    ids = [after.get("tree"), snap.get("end_index")] if end else [snap.get(k) for k in ("base", "start_tree", "start_index")]
    return [x for x in ids if isinstance(x, str) and len(x) >= 40 and set(x) <= set("0123456789abcdef")]


def _named(rows: list[dict]) -> str:
    more = f" and {len(rows) - SHOWN} more" if len(rows) > SHOWN else ""
    return holds.plain(", ".join(f"{r['name']} ({_WHY.get(r['why'], r['why'])})" for r in rows[:SHOWN])) + more


def start(run_dir: Path, cwd: Path, undo: bool = True) -> dict | None:
    """Before a write run, after its undo.json is written. Never raises: a copy that could not be kept is on the record
    and in the receipt, and the run goes on. None where there is no git. `undo`: there is an undo.json."""
    try:
        store = open_store(cwd)
        if store is None:
            return None
        rec = _copy(store, _undo_ids(run_dir), f"{run_dir.name} start")
        # not in a worktree of its own: the person may have been at the same files meanwhile
        rec["own_folder"] = worktree_repo(cwd) is not None
        rec["log"] = len(_log(_Git(store, COPY_S)))
        if not undo:
            rec["no_undo"] = True
    except Exception as e:                          # noqa: BLE001 — never the end of a run
        rec = {"error": _why(e)}
    with suppress(OSError):
        rec = _write(run_dir, START, rec)
    new = [r for r in (rec.get("skipped") or {}).get("names", []) if not r.get("ignored")]
    if new:
        print(f"ccx: no copy is kept of {_named(new)}: a change to them cannot be undone "
              "(这几样没有副本，动了退不回去)", file=sys.stderr)
    return rec


def _why(e: Exception) -> str:
    return (str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {' '.join(str(e).split())}")[:300]


def end(run_dir: Path, cwd: Path, *, late: bool = False) -> dict | None:
    """After a write run, once undo.json says how it left the folder: the second copy and what changed between the two.
    `late`: made for a run whose ccx was gone, when somebody next looked. None without a first copy."""
    first = _read(run_dir / START)
    if not first or not first.get("repo"):
        return None
    try:
        store = open_store(cwd)
        if store is None or canonical(store.top) != canonical(Path(first["repo"])):
            raise Failed("the project is not where it was at the start")
        rec = _copy(store, _undo_ids(run_dir, end=True), f"{run_dir.name} end")
        g = _Git(store, COPY_S)
        if first.get("tree") and rec["tree"]:
            rows = g.names("diff-tree", "-r", "-z", "--no-renames", "--name-status", first["tree"], rec["tree"])
            rec["changed"] = _listed([[a.decode("ascii"), _record_name(n)] for a, n in zip(rows[::2], rows[1::2])])
        rec["commits"] = _commits(g, first.get("head"), rec["head"], first.get("log"))
    except Exception as e:                          # noqa: BLE001 — never the end of a run
        rec = {"error": _why(e)}
    if late:
        rec["late"] = True
    with suppress(OSError):
        rec = _write(run_dir, END, rec)
    return rec


def late(p: Paths, run_id: str) -> None:
    """The second copy of a run that was closed without one (recover.close_dead), if they are on. Never raises."""
    with suppress(Exception):                       # noqa: BLE001 — the run is closed either way
        run_dir, rec = p.runs / run_id, ledger.load_run(p, run_id)
        if (rec.get("mode") == "write" and rec.get("cwd") and rec.get("state") != "running"
                and (load_config(p).get("snapshots") or {}).get("end") and not (run_dir / END).exists()
                and Path(rec["cwd"]).is_dir()):
            end(run_dir, Path(rec["cwd"]), late=True)


def sweep(p: Paths) -> list[str]:
    """recover.sweep, and the second copy of the runs it closed."""
    closed = recover.sweep(p)
    for run_id in closed:
        late(p, run_id)
    return closed


def _log(g: _Git) -> list[list[str]]:
    """The folder's own log of HEAD, newest first: [commit, how it came there]."""
    rc, out, _ = g.run("log", "-g", "--no-show-signature", "--no-color", "--format=%H%x09%gs", "HEAD")
    return [(row.split("\t", 1) + [""])[:2] for row in out.decode("utf-8", "replace").splitlines()] if rc == 0 else []


def _commits(g: _Git, was: str | None, now: str | None, had: int | None) -> dict:
    """What came into the branch between the two copies. Once a branch is squashed git drops these commits, and once a
    worktree is gone its log of HEAD, so this is the only time to look. `had`: the entries that log had at the start.
    `own`: committed right there while the run was going, by that log ("commit: ..."; an amended one when what it
    amends was `own`). `moved_to`: where else HEAD went: a merge, a pull, a rebase, a cherry-pick, a reset; some of it
    may be the run's own work written anew. `others`: all other commits that came with those. `brought`: the files of
    `moved_to` and `others`; of a line in one of them nobody can say later that the run wrote it. `unknown`: it cannot
    be told, so that goes for every file."""
    out = {"start": was, "end": now}
    log = _log(g)
    if had is None or len(log) < had:
        return {**out, "unknown": "the log of HEAD is not the one of the start"}
    steps = log[:len(log) - had][::-1]
    if not now or (now == was and not steps):
        return out
    if was:
        out["ancestor"] = g.run("merge-base", "--is-ancestor", was, now)[0] == 0
    own, last = [], was
    for x, how in steps:
        if how.startswith(("commit: ", "commit (initial): ")) or how.startswith("commit (amend): ") and last in own:
            own.append(x)
        last = x
    tips = list(dict.fromkeys([now, *(x for x, _ in steps)]))
    new = g.line("rev-list", f"--max-count={COMMITS_MAX + 1}", "--stdin",
                 data="".join(f"{x}\n" for x in [*tips, *([f"^{was}"] if was else [])]).encode()).split()
    if len(new) > COMMITS_MAX:
        return {**out, "unknown": f"more than {COMMITS_MAX} commits"}
    out["own"], came = [x for x in new if x in own], [x for x in new if x not in own]
    if came:
        names = g.names("diff-tree", "--stdin", "-r", "-c", "--root", "-z", "--no-renames", "--no-commit-id", "--name-only",
                        data="".join(f"{x}\n" for x in came).encode())
        out.update(moved_to=[x for x in came if x in tips], others=[x for x in came if x not in tips],
                   brought=_listed(sorted({_record_name(n) for n in names})))
    return out


def touched(run_dir: Path, cwd: Path) -> list[dict]:
    """The files the first copy left out that are not as they were: these cannot be put back."""
    first = _read(run_dir / START) or {}
    out = []
    for row in (first.get("skipped") or {}).get("names", []):
        if row.get("size") is None or row["name"].startswith('"'):
            continue
        try:
            st = os.lstat(_undo_path(Path(first["repo"]) / row["name"]))
            if (st.st_size, st.st_mtime_ns) == (row["size"], row["mtime_ns"]):
                continue
        except (OSError, ValueError):
            pass
        out.append(row)
    return out


def finish(p: Paths, run_dir: Path, cwd: Path, both: bool) -> dict:
    """At the end of a write run -> what its receipt says about the copies, {} when there is nothing to say."""
    first, out = _read(run_dir / START), {}
    if first is None:
        return out
    if first.get("no_undo"):
        out["undo_not_kept"] = ("git could not say how the files were before this run, so `ccx undo` cannot put them back "
                                "(没有开工前的副本，撤不了)")
    elif first.get("error"):
        out["undo_not_kept"] = (f"the copy `ccx undo` goes by was not kept ({first['error']}): undo works until git cleans "
                                "up, about two weeks (撤回要用的副本没存下，git 清理后就撤不了)")
        return out
    if both:
        last = end(run_dir, cwd)
        if last and last.get("error"):
            out["end_copy"] = f"no copy of how this run left the files: {last['error']}"
    if rows := touched(run_dir, cwd):
        out["cannot_undo"] = f"changed, and no copy was kept: {_named(rows)} (动了，退不回去)"
    with suppress(Exception):                       # noqa: BLE001 — the packs are as good unmerged
        size = tidy(p, cwd)
        if size > TELL_BYTES and _tell_once(p, Path(first["repo"])):
            out["copies_size"] = (
                f"ccx keeps {size >> 20} MB of copies in this project's git folder and never deletes them; tell the person "
                "once. To let git clean them up: delete the pack-*.keep files that begin with `ccx-snapshot` in "
                "`git rev-parse --git-path objects/pack`, never the packs themselves (副本占地方了；要清只删这些 .keep 文件)")
    return out


# ---- many small packs into one ----

def _key(top: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(canonical(top))).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _tell_once(p: Paths, top: Path) -> bool:
    f = p.state / "snapshots-told.json"
    seen = _read(f) or {"fmt": FMT, "told": []}
    if _key(top) in seen["told"]:
        return False
    seen["told"].append(_key(top))
    atomic_json(f, seen)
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
    g = _Git(store, MERGE_S)
    objects = _objects(g)
    packs = objects / "pack"
    sizes = _sizes(_ours(packs))
    if len(sizes) > PACKS_MAX:
        try:
            lock = oslock.take(p.state / f"snap-{_key(objects)}.lock", 0, lambda: oslock.Busy("merging already"))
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


def _in(g: _Git, idx: Path) -> set[bytes]:
    return {x.split()[1] for x in g.get("show-index", data=idx.read_bytes()).splitlines()}


def _merge(g: _Git, objects: Path, sizes: dict[Path, int]) -> None:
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
        _wipe(tmp)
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
    for f in _ours(packs):                          # what an earlier cut left: a pack git cannot see, all of it in another
        with suppress(OSError):                     # a fresh one is another run's, on its way in (_install)
            if f.with_suffix(".idx").exists() or time.time() - f.stat().st_mtime < 3600:
                continue
            for x in (".rev", ".pack", ".keep"):
                with suppress(OSError):
                    f.with_suffix(x).unlink(missing_ok=True)
