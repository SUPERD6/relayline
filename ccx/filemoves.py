"""Files that come into the project folder at the person's word: what a job made in a copy of its own (`take`), and what an
undo took away (`bring_back`). What the folder will hold is made beside it first; then every file is looked at once more and
they are all changed (`_swap`), each with a copy of what was there. What goes wrong half-way is put back, and what was cut off
goes on when it is asked for again. Nothing is committed, and no edit made since is written over."""
from __future__ import annotations

import contextlib
import errno
import filecmp
import hashlib
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

from . import holds, landing, ledger, nested
from .gitpaths import unquoted, worktree_repo
from .jsonfile import atomic_json
from .logfile import replace
from .runners import git_exe, real_objects
from .untracked import behind_link, untracked_by_run
from .workspace import _names_of, full_tree, git_base, run_snapshot

TAKEN, ALONG, UNDONE = "taken.json", "taken-with.json", "undone.json"          # ALONG: {run: the later round that took it in}
WAS, NOW = "taken-was", "taken-now"        # folders in the run's own: what the project had, and what it has after a take
NAMES = 200                                # names kept for the page
INNER = "it changed a repository inside this one, which ccx does not bring in; it is still in its copy: "


class Cannot(Exception):
    """Nothing was changed; the words say why."""


class Busy(Cannot):
    """Somebody else is at these files: it can be asked again in a moment."""


class Halfway(Exception):
    """It stopped with some files changed, and they could not all be put back; the words say which."""


def _json(f: Path) -> dict:
    try:
        got = json.loads(f.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _git(cwd: Path, *args: str, data: bytes | None = None, index: Path | None = None) -> bytes:
    env = real_objects({**os.environ, "GIT_INDEX_FILE": str(index)} if index else None)
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, input=data, capture_output=True, env=env,
                       **({"stdin": subprocess.DEVNULL} if data is None else {}))
    if r.returncode:
        said = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
        raise Cannot("git: " + ("; ".join(said[:3])[:400] or f"exit {r.returncode}"))
    return r.stdout


def _top(folder: Path) -> Path:
    return Path(os.fsdecode(_git(folder, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()


def _few(names: list[str]) -> str:
    return ", ".join(names[:5]) + ("\u2026" if len(names) > 5 else "")


@contextlib.contextmanager
def _alone(p, top: Path, what: str, copy: Path | None = None):
    """Nobody else merges, undoes or changes files here, or in the copy they come from, meanwhile."""
    if hold := holds.held(top, "git"):
        raise Cannot(holds.said(hold, "git"))
    try:
        with landing.landing(p, top, what):
            jobs, unread = nested.look(p)
            here = [r["run_id"] for r in jobs if r.get("mode") == "write" and r.get("cwd") and _within(r["cwd"], top, copy)]
            if here or unread:
                raise Busy(f"{(here or unread)[0]} is changing files in this folder, or may be; try again when it has ended")
            yield
    except landing.Busy as exc:
        raise Busy(str(exc)) from None


def _within(cwd: str, top: Path, copy: Path | None) -> bool:
    at = Path(cwd).resolve()
    return copy is not None and at.is_relative_to(copy) or not worktree_repo(cwd) and at.is_relative_to(top)


# ---- change files together ----

def _print(f: Path) -> str | None:
    """What is at this place: None when nothing is, "" when it is neither a file nor a link."""
    try:
        st = os.lstat(f)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(st.st_mode):
        return "link " + os.readlink(f)
    if not stat.S_ISREG(st.st_mode):
        return ""
    with f.open("rb") as text:
        return hashlib.file_digest(text, "sha256").hexdigest() + ("+x" if os.name != "nt" and st.st_mode & 0o100 else "")


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst, follow_symlinks=False)


def _remove(top: Path, f: Path) -> None:
    """The file, and the folders that are empty without it, as git does."""
    f.unlink(missing_ok=True)
    for folder in f.parents:
        if folder == top:
            break
        try:
            folder.rmdir()
        except OSError:
            break


def _beside(target: Path) -> Path:
    return target.with_name(".ccx-" + hashlib.sha256(os.fsencode(target.name)).hexdigest()[:16])


def _place(src: Path, target: Path) -> None:
    if target.is_dir() and not target.is_symlink():        # only empty folders are left in it: `_swap` looked
        for folder, _, _ in os.walk(target, topdown=False):
            os.rmdir(folder)
    new = _beside(target)
    try:
        _copy(src, new)
        if not src.is_symlink() and not filecmp.cmp(src, new, shallow=False):
            raise OSError(errno.EIO, "what was written is not what was kept")
        replace(new, target)
    finally:
        with contextlib.suppress(OSError):
            new.unlink()


def _swap(top: Path, moves: list[tuple]) -> None:
    """moves: (name, what is there, a copy of that, what is to be there, a copy of that) for each file. A file that is as it
    is to be already is one that a call which was cut off had done."""
    def in_way(name: str) -> bool:
        """A folder where a file goes, with something in it that does not go away, or a file where a folder has to be."""
        for up in Path(name).parents:
            if str(up) != "." and os.path.lexists(top / up) and not (top / up).is_dir() and up.as_posix() not in gone:
                return True
        if _print(top / name) != "":
            return False
        return not (top / name).is_dir() or any((Path(at) / x).relative_to(top).as_posix() not in gone
                                                for at, folders, files in os.walk(top / name)
                                                for x in (*files, *(d for d in folders if (Path(at) / d).is_symlink())))
    gone = {n for n, _, _, to, _ in moves if to is None}
    now = {n: _print(top / n) or None for n, *_ in moves}
    linked = behind_link(top, [n for n in now if not any(up.as_posix() in gone for up in Path(n).parents)])
    if other := [n for n, was, _, to, _ in moves if n in linked or now[n] not in (was, to) or to and in_way(n)]:
        raise Cannot("changed since, or in the way: " + _few(other))
    todo = [m for m in moves if now[m[0]] != m[3]]
    if lost := [n for n, was, old, to, new in todo if was and _print(old) != was or to and _print(new) != to]:
        raise Cannot(f"the copy of {lost[0]} is not there any more")
    for name in now:                                       # one that was killed while it wrote a file left this
        with contextlib.suppress(OSError):
            _beside(top / name).unlink()
    begun = []
    try:
        for name, _, _, to, new in sorted(todo, key=lambda m: m[3] is not None):       # what goes away first
            if (_print(top / name) or None) != now[name]:                              # saved while the others were moved
                raise Cannot("changed since: " + name)
            begun.append(name)
            if to:
                _place(new, top / name)
            else:
                _remove(top, top / name)
    except BaseException as exc:
        left = _put_back(top, [m for m in todo if m[0] in begun])
        if left:
            raise Halfway(f"it stopped half-way ({getattr(exc, 'strerror', None) or type(exc).__name__}), and these could not be put back: {_few(left)}; "
                          f"what they held is kept with the records of the job ({todo[0][2].parent.name})") from exc
        if isinstance(exc, OSError):
            raise Cannot(f"{exc.strerror or type(exc).__name__}: {begun[-1]}") from exc
        raise


def _put_back(top: Path, moves: list[tuple]) -> list[str]:
    """What it was again, where nobody has saved something else since; the names of the others."""
    left = []
    for name, was, old, to, _ in sorted(moves, key=lambda m: m[1] is not None):
        try:
            if (there := _print(top / name) or None) == was:
                continue
            if there != to:
                left.append(name)
            else:
                _place(old, top / name) if was else _remove(top, top / name)
        except OSError:
            left.append(name)
    return left


# ---- what a job made in a copy ----

def taken(p, rec: dict) -> dict:
    """{ts, files, names, tree, in, to} of what a job's round left in its copy and was brought into the project. `in`: it is
    there; `to` is only there while files are moved, or when that was cut off; `moved`: when it was taken out or in again;
    `left`: files the person had saved meanwhile, which stayed as they were."""
    return _json(p.runs / str(rec["run_id"]) / TAKEN)


def _move(p, rec: dict, top: Path, state: dict, into: bool) -> None:
    """All of them in or out, with a note beforehand, so that a call that is cut off can be finished."""
    d = p.runs / rec["run_id"]
    moves = [(n, *((was, d / WAS / str(i)), (now, d / NOW / str(i)))[0 if into else 1],
              *((was, d / WAS / str(i)), (now, d / NOW / str(i)))[1 if into else 0]) for i, (n, was, now) in enumerate(state["items"])]
    before = (d / TAKEN).exists()
    maybe = [n for n, *_ in moves] if "to" in state else state.get("left") or []      # it was cut off before: any of them may be the
    left = [n for n, was, _, to, _ in moves if n in maybe and (_print(top / n) or None) not in (was, to)]      # person's by now, and stays
    moves = [m for m in moves if m[0] not in left]
    atomic_json(d / TAKEN, {**state, "to": into})
    try:
        _swap(top, moves)
    except (Cannot, OSError):                              # an OSError here is one from before any file was moved
        with contextlib.suppress(OSError):
            if before:
                atomic_json(d / TAKEN, state)
            else:
                (d / TAKEN).unlink()
        raise
    with _afterwards():
        atomic_json(d / TAKEN, {**{k: v for k, v in state.items() if k not in ("to", "left")}, "in": into, **({"left": left} if left else {}),
                                **({"moved": time.time()} if "moved" in state or not into else {})})


@contextlib.contextmanager
def _afterwards():
    """What is written down once the files are in place."""
    try:
        yield
    except OSError as exc:
        raise Halfway(f"the files are in place, but ccx could not write that down ({exc.strerror or type(exc).__name__}); ask for it again") from exc


def _as_left(copy: Path, base: str, tree: str, snap: dict) -> list[str]:
    """The files that are new in the copy since the job ended (a review that ran its tests leaves some). Cannot when one that
    was there is not as it left it."""
    after, texts = snap["after"], snap.get("end_blobs") or {}
    new = _names_of(after.get("untracked"))
    if new is None:
        raise Cannot("ccx cannot read the names of the files it left")
    diff = _changes(copy, after["tree"], tree)
    there = {n: c for n, c in diff.items() if n in new and c[0] == "000000"}
    texts = {unquoted(n): blob for n, blob in texts.items()}
    edited = [n for n, c in diff.items() if n not in there and c[0] != "000000"
              and not (c[1] == "000000" and (any(x.startswith(n + "/") for x in new)       # git's own note missed that it became a folder,
                                             or any(up.as_posix() in new for up in Path(n).parents)))]                # or its folder a link
    edited += [n for n in new if not n.startswith(".ccx/") and (n not in there or texts.get(n, there[n][3]) != there[n][3])]
    late = [n for n in diff if n not in there and n not in edited]
    if late:                                               # one that the job had deleted is there again
        edited += [n for n, c in _changes(copy, base, after["tree"]).items() if c[1] == "000000" and n in late]
    if inner := [n for n in edited if "160000" in diff.get(n.rstrip("/"), ())[:2]]:
        raise Cannot(INNER + _few(inner))
    if edited:
        raise Cannot(f"changed in its copy after it ended: {_few(sorted(edited))}")
    return late


def _changes(repo: Path, a: str, b: str) -> dict[str, tuple[str, str, str, str]]:
    """{name: (mode, mode, blob, blob)} between two trees."""
    got = _git(repo, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--ignore-submodules=none", a, b, "--").split(b"\0")
    return {os.fsdecode(name): tuple(said.decode("ascii")[1:].split()[:4]) for said, name in zip(got[::2], got[1::2])}


def _in_already(p, rec: dict, landed) -> bool:
    """Are the files of this round in the project, taken in here or merged by git? `landed`: runs a queue says so of."""
    return bool(taken(p, rec).get("in")) or rec["run_id"] in landed or (p.runs / rec["run_id"] / "merge.json").exists()


def _made(p, copy: Path, runs: list[dict], landed) -> tuple[str, str, str, bool]:
    """(the tree before the rounds in this copy that are not in the project yet, the tree with what they changed, all that is
    there now, whether an earlier round is in already)"""
    known = [r for r in runs if (p.runs / r["run_id"] / "undo.json").exists()]
    i = next((i for i in range(len(known) - 1, -1, -1) if _in_already(p, known[i], landed)), -1)
    merged = i >= 0 and not taken(p, known[i]).get("in")
    rounds = known[i + 1:]
    snaps, tree = [run_snapshot(p, r) or {} for r in rounds], full_tree(copy)
    if not snaps or not tree or not isinstance(snaps[-1].get("after"), dict) or not snaps[-1]["after"].get("tree"):
        raise Cannot("ccx cannot tell what it changed; its files are in its copy")
    if subprocess.run([git_exe(copy), "cat-file", "-e", snaps[-1]["after"]["tree"]], cwd=copy, env=real_objects(None), capture_output=True, stdin=subprocess.DEVNULL).returncode:
        raise Cannot("git has cleaned up what was kept to tell what it changed; its files are still in its copy")
    if merged:                                             # new is what the project's history does not have, as it is now
        said = _json(p.runs / known[i]["run_id"] / "merge.json")
        if said.get("result") == "by_hand" and not said.get("at"):         # a squash, on the person's word
            base = git_base(snaps[0])
        else:
            now = _git(_top(worktree_repo(copy)), "rev-parse", "HEAD").decode("ascii").strip()
            both = _git(copy, "merge-base", now, "HEAD").decode("ascii").strip()
            base = _git(copy, "rev-parse", both + "^{tree}").decode("ascii").strip()
    else:
        base = taken(p, known[i])["tree"] if i >= 0 else git_base(snaps[0])
    drop = _as_left(copy, base, tree, snaps[-1])
    if i < 0 or merged:
        given = _names_of(snaps[0].get("untracked") or [])
        if given is None:
            raise Cannot("ccx cannot read the names of the files that were in its copy before")
        for snap in snaps:                                 # there before it began, and not touched by it
            given -= set(untracked_by_run(snap))
        drop += given
    made = tree
    if drop := sorted(set(drop) & set(_changes(copy, base, tree))):
        index = p.runs / rounds[-1]["run_id"] / "taken.index"
        try:
            _git(copy, "read-tree", tree, index=index)
            _git(copy, "update-index", "-z", "--index-info", index=index,
                 data=b"".join(b"0 " + b"0" * len(tree) + b"\t" + os.fsencode(n) + b"\0" for n in drop))
            made = _git(copy, "write-tree", index=index).decode("ascii").strip()
        finally:
            index.unlink(missing_ok=True)
    return base, made, tree, i >= 0


def take(p, runs: list[dict], landed=()) -> int:
    """Bring what the rounds of one job left in its copy into the project folder, as changes that are not committed; how many
    files. Asked again it does nothing more."""
    rec = runs[-1]
    copy, d = Path(rec["cwd"]), p.runs / rec["run_id"]
    if not copy.is_dir() or not (repo := worktree_repo(copy)):
        raise Cannot("the copy it worked in is not there any more")
    top, copy = _top(repo), _top(copy)
    with _alone(p, top, f"taking what {rec['run_id']} made", copy):
        state = taken(p, rec)
        if "to" not in state and not state.get("in"):
            here = [r for r in runs if r.get("mode") == "write" and r.get("cwd") and Path(r["cwd"]).resolve().is_relative_to(copy)]
            for r in here[:-1]:                            # an earlier round's files were cut off on their way: those first
                if "to" in (cut := taken(p, r)):
                    _move(p, r, top, cut, cut["to"])
            base, made, tree, again = _made(p, copy, here, landed)
            items = _stage(d, top, copy, base, made)
            along = []
            for r in reversed(here[:-1]):                  # what is in already is not a part of this
                if _in_already(p, r, landed):
                    break
                if not (p.runs / r["run_id"] / UNDONE).exists():       # else `ccx undo` had put it back in the copy before
                    atomic_json(p.runs / r["run_id"] / ALONG, {"run": rec["run_id"]})
                    along.append(r["run_id"])
            state = {"ts": time.time(), "files": len(items), "names": [n for n, _, _ in items[:NAMES]], "tree": tree, "in": False,
                     "again": again, "with": along, "items": items}
        if not state["in"] or "to" in state:
            _move(p, rec, top, state, True)
        return state["files"] - len(taken(p, rec).get("left") or [])


def _stage(d: Path, top: Path, copy: Path, base: str, made: str) -> list[list]:
    """Put what the project has at the changed places into WAS and what it is to have into NOW: git merges the job's changes
    into copies of the files. [[name, its print in WAS, its print in NOW]]"""
    changes = _changes(copy, base, made)
    if inner := [n for n, c in changes.items() if "160000" in c[:2]]:
        raise Cannot(INNER + _few(inner))
    names, work = sorted(changes), d / "taken-work"
    for folder in (d / WAS, d / NOW, work):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
    try:
        was = []
        for i, name in enumerate(names):
            if there := _print(top / name):
                _copy(top / name, d / WAS / str(i))
                there = _print(d / WAS / str(i))
                _copy(d / WAS / str(i), work / name)
            was.append(there or None)
        for folder in {up for n in names for up in Path(n).parents}:        # how git reads line ends there
            rules = folder / ".gitattributes"
            if rules.as_posix() not in changes and (top / rules).is_file() and not (work / folder).is_file():
                _copy(top / rules, work / rules)
        store = os.fsdecode(_git(top, "rev-parse", "--absolute-git-dir").rstrip(b"\r\n"))
        patch = _git(copy, "diff", "--binary", "-U3", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv",
                     "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/", base, made, "--")
        if patch:
            _git(work, f"--git-dir={store}", f"--work-tree={work}", "apply", "--binary", "--whitespace=nowarn", "-", data=patch)
        items = []
        for i, name in enumerate(names):
            if now := _print(work / name) or None:
                _copy(work / name, d / NOW / str(i))
                if was[i] and not was[i].startswith("link ") and not now.startswith("link "):       # its mode stays the person's
                    mode = stat.S_IMODE(os.lstat(d / WAS / str(i)).st_mode) & ~0o111
                    os.chmod(d / NOW / str(i), mode | ((mode & 0o444) >> 2 if now.endswith("+x") else 0))
            items.append([name, was[i], now])
        return items
    finally:
        shutil.rmtree(work, ignore_errors=True)


def move_taken(p, rec: dict, into: bool) -> int:
    """Take what `take` brought back out of the project folder (into: False), or in once more; how many files."""
    top = _top(Path(worktree_repo(rec["cwd"]) or ""))
    with _alone(p, top, f"moving what {rec['run_id']} made"):
        state = taken(p, rec)
        if state["in"] is not into or "to" in state:
            _move(p, rec, top, state, into)
        return state["files"] - len(taken(p, rec).get("left") or [])


# ---- after `ccx undo` ----

def note_undo(p, run_id: str, out: dict, repo: Path) -> None:
    """Keep what `bring_back` has to know, right after `ccx undo --apply` answered `out`."""
    kept, left = set(out.get("backed_up") or []), set(out.get("not_restored") or [])
    atomic_json(p.runs / run_id / "back.json", {
        "of": _json(p.runs / run_id / UNDONE).get("ts"),
        "repo": str(repo), "copies": out.get("moved_to"), "moved": out["move_aside"], "with": out.get("also_undone") or [],
        "put_back": {n: [n in kept, _print(repo / n)] for n in out["restore"] if n not in left}})


def _undo_note(p, run_id: str) -> dict:
    """What `note_undo` kept, when the last undo was that one."""
    d = p.runs / run_id
    note = _json(d / "back.json")
    return note if note.get("of") and _json(d / UNDONE).get("ts") in (None, note["of"]) else {}


def can_bring_back(p, run_id: str) -> bool:
    return bool(_undo_note(p, run_id)) and (p.runs / run_id / UNDONE).exists()


def bring_back(p, run_id: str) -> int:
    """Take an undo back: the files are again as the job left them; how many."""
    d = p.runs / run_id
    if not (note := _undo_note(p, run_id)):
        raise Cannot("this undo was not made here, so ccx does not know enough to take it back; the copies are under .ccx/undo in the project")
    repo, copies = Path(note["repo"]), Path(note["copies"] or "")
    with _alone(p, repo, f"taking the undo of {run_id} back"):
        if not (d / UNDONE).exists():
            return len(note["put_back"]) + len(note["moved"])
        there = {n: now for n, (_, now) in note["put_back"].items()}
        # not kept: the job had deleted it, and git still has what the undo put there
        kept = [*(n for n, (kept, _) in note["put_back"].items() if kept), *note["moved"]]
        moves = []
        for i, name in enumerate(dict.fromkeys((*there, *note["moved"]))):
            was, old = there.get(name), d / "undone-was" / str(i)
            if was and _print(repo / name) == was != _print(old):
                _copy(repo / name, old)
            if (to := _print(copies / name) if name in kept else None) or name not in kept:
                moves.append((name, was, old, to, copies / name))
            else:
                raise Cannot(f"the copy of {name} is not there any more")
        _swap(repo, moves)
        with _afterwards():
            for rid in (*note["with"], run_id):
                with contextlib.suppress(FileNotFoundError):
                    os.replace(p.runs / rid / UNDONE, p.runs / rid / "undone-before.json")
                ledger.append_event(p, {"type": "undo_back", "run_id": rid, "ts": time.time()})
    return len(moves)
