"""The lines ccx itself wrote to a project's work queue, kept where the project's files cannot reach them.

A project's queue is <project>/.ccx/queue/queue.jsonl, and whoever works in the project can write there. So ccx keeps
every line it writes a second time, in <hub>/ccx/queues/<key>.jsonl (the same idea as plan_check.mark_typed, for the
whole line), and that copy is what counts:

  * both the same (nearly always): nothing else to do,
  * a line only in the project's file ("stray"): it has no effect until the person takes it over (`ccx q confirm`),
  * a line only in the copy, or no project file at all: it counts, and the next write puts it back into the project.

The project's file stays complete, so an older ccx still works with it. The first line of a copy says whose it is:
{"ev": "queue", "fmt": 1, "ccx": version, "root": folder, "node": the folder's number on its disk, "ts": when it was begun,
"no": [number, path] of folders of which the person said that this is not their queue, "twin": see `_twins`,
"origin": the earlier journal's identity, "origin_file": the file ccx carried it into}.

The queues that were there before this version are copied as they are, once, for every project ccx knows (`begin`),
before anything is written or an agent is started; queues/begun.json says that this was done. A queue ccx meets later
without a copy came from somewhere else (a clone, an older ccx, another hub): all its lines are strays.

A copy belongs to a folder, by its number on the disk; the path is where to look first (`copy_of`). A folder that was
moved, renamed, swapped or made anew is recognised, and asked about when anything is not as it was left (`_moved`).

One writer at a time: the queue lock is in the project, where anybody can take it away, so `hold` is held as well.

queues/old/ has copies that were given up (a queue begun anew), queues/set-aside/ the strays the person did not want.

What this does not do: a program that can write the hub can write the copy too."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, jsonfile, ledger, oslock, ownwrites, projects
from .logfile import append_separator, replace
from .project import find_root
from .runroot import project_root

FMT = 1
OWN = {"nod", "confirmed", "stopped"}         # what only ccx itself notes about a queue: from elsewhere such a line is nothing


def in_project(root: Path) -> Path:
    return root / ".ccx" / "queue" / "queue.jsonl"


def folder(p) -> Path:
    return p.state / "queues"


def _key(root) -> str:
    try:
        return os.path.normcase(str(Path(root).resolve()))
    except RuntimeError:                            # a link that leads to itself (Python 3.12 and before)
        return os.path.normcase(os.path.abspath(root))


def file_for(p, root: Path) -> Path:
    return folder(p) / f"{hashlib.sha256(_key(root).encode('utf-8', 'surrogatepass')).hexdigest()}.jsonl"


def begun(p) -> bool:
    return (folder(p) / "begun.json").exists()


# ---- reading

def _read(f: Path, wait: float = 3.0, sources=None) -> bytes | None:
    """None when there is no such file. One that is refused (Windows: another program has it open) is asked for again
    for `wait` seconds, then it is an error: nothing is concluded from a file that was not read."""
    left = round(wait / 0.05)
    while True:
        try:
            if sources is None:
                return f.read_bytes()
            with f.open("rb") as fh:
                sources[f] = os.fstat(fh.fileno())
                return fh.read()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except PermissionError:
            if left <= 0:
                raise
        left -= 1
        time.sleep(0.05)


def _lines(data: bytes) -> list[bytes]:
    return [x for line in data.split(b"\n") if (x := line.rstrip(b"\r")).strip()]


def _event(line: bytes) -> dict:
    try:
        ev = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return ev if isinstance(ev, dict) else {}


def _body(copy: bytes) -> list[bytes]:
    """The lines of a copy after its first. One at the end that was cut off while it was written never counted."""
    lines = _lines(copy.partition(b"\n")[2])
    return lines[:-1] if lines and not copy.endswith(b"\n") and not _event(lines[-1]) else lines


def _from_before(lines: list[bytes]) -> list[bytes]:
    """The lines of a queue ccx has no copy of yet. No ccx wrote one of its own notes (OWN) before it had copies."""
    return [x for x in lines if not OWN & _event(x).keys()]


def _is_link(f: Path) -> bool:
    """Another name of some file: a link, or one of several hard ones. What is written there would land elsewhere."""
    try:
        st = os.lstat(f)
    except OSError:
        return False
    return not stat.S_ISREG(st.st_mode) or st.st_nlink > 1


class Blocked(ValueError):
    """Something in the project is in the way of its queue file; nothing was written."""


def own_folder(root: Path) -> None:
    """Blocked when the queue file of `root` cannot be written as a file of this project: <project>/.ccx/queue leads out
    of it (a link to a folder), or a folder has the file's name."""
    f = in_project(root)
    # up to three looks: on Windows realpath writes the same place another way (\\?\C:...) while someone else makes the folder
    if all(os.path.normcase(os.path.realpath(f.parent)) !=
           os.path.normcase(os.path.join(os.path.realpath(root), ".ccx", "queue")) for _ in range(3)):
        raise Blocked(f"{f.parent} is a link to another folder, so ccx writes no queue there. Nothing was written: make it "
                      "a folder of the project again")
    if f.is_dir() and not f.is_symlink():
        raise Blocked(f"{f} is a folder, and ccx keeps the queue in a file of that name. Nothing was written: move the "
                      "folder away")


def _node(root) -> int:
    try:
        return os.stat(root).st_ino                 # the same after a rename or a move on one disk
    except OSError:
        return 0


def _same(a, b) -> bool:
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def _is_file(f: Path) -> bool:
    """Something else under the queue file's name (a folder, a pipe, a link to nowhere) is no queue file."""
    return f.is_file() or not os.path.lexists(f)


_heads_of: dict[Path, tuple] = {}


def _file_id(source: os.stat_result) -> list:
    return [source.st_dev, source.st_ino, getattr(source, "st_birthtime_ns", None)]


def journal_id(source: os.stat_result | None, head: dict) -> tuple:
    """A fresh copy (including one without an origin) belongs to the file we read. Carry that identity across
    takeover and header rewrites only. A replacement can have the same folder, time and every event."""
    if source is None:
        return head.get("node"), head.get("ts")
    current = _file_id(source)
    if head.get("origin_file") == current and isinstance(origin := head.get("origin"), list):
        return tuple(origin)
    return head.get("node"), head.get("ts"), *current


def _first(f: Path, wait: float) -> tuple[dict, bytes]:
    """The first line of a copy and the first line of the queue in it; ({}, b"") when it is not there. A file that is
    refused is asked for again for `wait` seconds, then it is an error: a copy that is not seen would not count."""
    left = round(wait / 0.05)
    while True:
        try:
            with open(f, "rb") as fh:
                return _event(fh.readline()), fh.readline().rstrip(b"\r\n")
        except FileNotFoundError:
            return {}, b""
        except PermissionError:
            if left <= 0:
                raise
        left -= 1
        time.sleep(0.05)


def _heads(p, wait: float = 3.0) -> list[tuple[Path, dict, bytes]]:
    """(file, *_first) of every copy, kept while the folder is unchanged."""
    d = folder(p)
    try:
        at = os.stat(d).st_mtime_ns
    except OSError:
        return []
    if d in _heads_of and _heads_of[d][0] == at:
        return _heads_of[d][1]
    out = []
    for f in d.glob("*.jsonl"):
        if re.fullmatch("[0-9a-f]{64}", f.stem):
            head, one = _first(f, wait)
            if head.get("ev") == "queue" and isinstance(head.get("root"), str):
                out.append((f, head, one))
    # not kept: a change in the same tick of the clock could go unseen, and a copy's first event is added in place
    if time.time_ns() - at > 2 * 10 ** 9 and all(one for *_, one in out):
        _heads_of[d] = (at, out)
    return out


def copy_of(p, root: Path, wait: float = 3.0) -> Path | None:
    """The copy for the folder `root`: the one under its path, unless that is about another folder which had this path
    before, or one from when it was named in another way (upper and lower case, a mount). None also when one can only be
    told by its lines (`_moved`)."""
    f, node = file_for(p, root), _node(root)

    def plain(head: dict) -> bool:
        return not head.get("twin") and not _said_no(head, root)
    if f.exists() and plain(head := _first(f, wait)[0]) and (not node or head.get("node") in (node, 0, None)):
        return f
    return next((other for other, head, _ in _heads(p, wait)
                 if node and head.get("node") == node and plain(head) and _same(head["root"], root)), None)


def _said_no(head: dict, root: Path) -> str:
    """Did the person say that this copy is not the queue of the folder `root`? "here": to a question about it as it is,
    also when it was renamed since. "elsewhere": to one about a folder with its number, and now it is where the copy
    belongs, so it can be the one that was away then (a disk that was not plugged in)."""
    node, here, out = _node(root), _key(root), ""
    for number, path in head.get("no") or ():
        if number != node or _key(path) != here and _node(path) == number and not _same(path, root):
            continue                                                            # that one is another folder, still there
        if _key(path) == here or _key(head.get("root") or "") != here:
            return "here"
        out = "elsewhere"
    return out


@dataclass
class Seen:
    """A queue as it is on disk: `lines` count, `strays` do not."""
    lines: list[bytes] = field(default_factory=list)
    strays: list[bytes] = field(default_factory=list)
    source: Path | None = None          # the file `lines` are in, None when there is none
    gone: bool = False                  # the queue has pieces and its file in the project was deleted
    even: bool = True                   # the project's file needs nothing
    head: dict = field(default_factory=dict)       # the first line of the copy
    was: "Was | None" = None            # perhaps the queue of this folder under another name: the person is asked


@dataclass
class Was:
    """A copy that may be of this folder, from when it had another name or number."""
    file: Path
    root: str
    lines: list[bytes]
    by: str                             # what it is known by: the folder's "number", its "name", or the first of the "lines"
    missing: int                        # lines ccx wrote that are not in the project's file here
    others: int = 0                     # copies that it could be as well
    sure: bool = False                  # taken without a question
    head: dict = field(default_factory=dict, compare=False)


def look(p, root: Path, wait: float = 3.0, *, sources: dict[Path, os.stat_result] | None = None) -> Seen:
    """Reads only. OSError when a file is there and cannot be read. For an answer, keep the open copies' identities."""
    there = in_project(root)
    data = None                                         # first: a line is written to the copy before it is here
    if _is_file(there):
        data = _read(there, wait)
    taken_over = begun(p)                               # before the copy: `begin` can end in between
    for _ in range(2):                                  # again when it got another name in between
        mine = copy_of(p, root, wait)
        copy = mine and _read(mine, wait, sources)
        if not mine or copy is not None:
            break
    data = data if data is None else data.replace(b"\r\n", b"\n")               # an older ccx on Windows
    if copy is None:
        shown = _lines(data or b"")
        if not taken_over:                                                      # as an older ccx read it
            return Seen(_from_before(shown), source=there if data is not None else None)
        old = _moved(p, root, shown, wait, sources)
        return (_compare(old.lines, shown, old.file, there, old.head) if old and old.sure else
                Seen([], shown, was=old, even=not _is_link(there)))
    lines, head = _body(copy), _event(copy.partition(b"\n")[0])
    if data is None:
        return Seen(lines, source=mine, gone=any(_event(x).get("ev") == "add" for x in lines), even=False, head=head)
    if data == copy.partition(b"\n")[2]:
        return Seen(lines, source=mine, even=not _is_link(there), head=head)
    return _compare(lines, _lines(data), mine, there, head)


def read_from(p, root: Path) -> Path:
    """The file to read the queue of `root` from, for a page that reads only what is new in it."""
    return journal_status(p, root)[0]


def journal_status(p, root: Path) -> tuple[Path, bool]:
    """The journal and whether its selection succeeded. A fallback can be readable even if the other file is locked."""
    f = file_for(p, root)
    try:
        source = look(p, root, 0).source
        return source or (in_project(root) / "none" if f.exists() else f), True       # not another folder's
    except OSError:
        return (f if f.exists() else in_project(root)), False


def is_journal(p, f: Path) -> bool:
    return f.parent == folder(p) or f.parts[-3:] == in_project(Path()).parts


def _compare(lines: list[bytes], shown: list[bytes], source: Path, there: Path, head=None) -> Seen:
    left, strays = Counter(lines), []
    for x in shown:
        if left[x]:
            left[x] -= 1
        else:
            strays.append(x)
    return Seen(lines, strays, source, even=not any(left.values()) and not _is_link(there), head=head or {})


def _moved(p, root: Path, shown: list[bytes], wait: float, sources=None) -> Was | None:
    """The copy that may be of the folder `root` although `copy_of` found none. It is known by the folder's number when
    that folder is not where it was, by the path when another folder is there now, or by the first line of the queue
    file when there is nothing where it was.

    `sure` only when all that ccx wrote is in the queue file here, and it is the one copy with the number of this folder or
    the only one it can be. Anything less can be another folder (a disk gives a number out again, a project is cloned
    anew) or a queue that lost lines, so the person is asked, about the likeliest one first. One that the person said is
    not of this folder still makes the others less sure."""
    node, have, found, own, rest = _node(root), Counter(shown), [], 0, 0
    for f, head, one in _heads(p, wait):
        if node and head.get("node") == node and _node(head["root"]) != node:
            by = "number"
        elif _same(head["root"], root):
            by = "name"
        elif one and one in have and not os.path.lexists(head["root"]):
            by = "lines"
        else:
            continue
        copy = _read(f, wait, sources) or b""
        lines = _body(copy)
        if not _worth_asking(lines, bool(shown)):
            continue
        its = by == "number" and not head.get("twin")
        own, rest, no = own + its, rest + (not its), _said_no(head, root)
        if no != "here":
            old = Was(f, head["root"], lines, by, sum((Counter(lines) - have).values()))
            if sources is not None:              # the cached header may predate the copy we just read
                old.head = _event(copy.partition(b"\n")[0])
            found.append(((not its, f != file_for(p, root), old.missing, -len(lines), f.name), old,
                          by != "lines" and not old.missing and not no, its))
    if not found:
        return None
    _, best, whole, its = min(found, key=lambda x: x[0])
    best.others = len(found) - 1
    best.sure = whole and own + rest * (not its) == 1
    return best


def _worth_asking(lines: list[bytes], shown: bool) -> bool:
    """Has this queue a piece or a limit? When there is no queue file here, as in a new clone: is anything of it open?"""
    status, limit = {}, None
    for ev in map(_event, lines):
        i = ev.get("id")
        if isinstance(i, str) and (ev.get("ev") == "add" or "status" in ev and i in status):
            status[i] = ev.get("status", "todo")
        limit = ev.get("budget_usd", limit) if ev.get("ev") == "meta" else limit
    return limit is not None or any(shown or st not in ("done", "failed", "split") for st in status.values())


# ---- writing

def lock_for(p, root: Path) -> Path:
    return folder(p) / f"{(copy_of(p, root) or file_for(p, root)).stem}.lock"


@contextmanager
def hold(lock: Path, wait: float, busy):
    """The one writer of the copy (`lock_for`), in ccx's own folder and let go by the system when the process ends. `busy()`
    is raised when another one has it for `wait` seconds. Where there can be no lock (a sandbox, some network disks) the
    queue lock in the project is all there is."""
    try:
        f = oslock.take(lock, wait, busy)
    except oslock.Unlockable:
        f = None
    try:
        yield
    finally:
        if f is not None:
            oslock.let_go(f)


def _head(root: Path, no=None, *, origin=None) -> dict:
    return {"ev": "queue", "fmt": FMT, "ccx": __version__, "root": str(Path(root).resolve()),
            "node": _node(root), "ts": time.time(), **({"no": no} if no else {}),
            **({"origin": origin} if origin else {})}


def _name(root: str) -> str:
    return root.encode("utf-8", "replace").decode("utf-8")


def _joined(lines: list[bytes]) -> bytes:
    return b"".join(x + b"\n" for x in lines)


def _put(fh, data: bytes) -> None:
    """All of `data` at the end of an unbuffered file and onto the disk, or nothing of it."""
    size = fh.seek(0, os.SEEK_END)
    try:
        rest = memoryview(data)
        while rest:
            rest = rest[fh.write(rest):]
        os.fsync(fh.fileno())
    except BaseException:
        try:
            os.ftruncate(fh.fileno(), size)
        except OSError:
            pass
        raise


def same_version(before: os.stat_result, now: os.stat_result) -> bool:
    """A sync can replace a copy or append to the very same file while it is being checked."""
    return (os.path.samestat(before, now) and before.st_size == now.st_size
            and before.st_mtime_ns == now.st_mtime_ns)


class _SourceChanged(ValueError):
    """A sync changed the bytes or file we were about to accept."""

    def __init__(self):
        super().__init__("answer_conflict")


def _there(f: Path, fh) -> bool:
    try:
        return os.path.samestat(os.fstat(fh.fileno()), f.stat())
    except (FileNotFoundError, NotADirectoryError):
        return False


def _check_path(f: Path, opened: os.stat_result) -> None:
    try:
        if same_version(opened, f.stat()):
            return
    except (FileNotFoundError, NotADirectoryError):
        pass
    raise _SourceChanged()


def _check_snapshot(f: Path, opened: os.stat_result, expected: bytes) -> None:
    """Recheck the bytes as well as identity. A sync can preserve both size and mtime."""
    try:
        with f.open("rb") as current:
            if not same_version(opened, os.fstat(current.fileno())) or current.read() != expected:
                raise _SourceChanged()
    except (FileNotFoundError, NotADirectoryError):
        raise _SourceChanged() from None
    _check_path(f, opened)


def _replace(f: Path, data: bytes, check_source=None, *, head=None, takeover=None) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    # The 64-character queue key already takes much of a Windows path budget.
    tmp = f.with_name(f"{uuid.uuid4().hex}.tmp")
    out = open(tmp, "xb", buffering=0)
    try:
        with out:
            if head is not None:
                if "origin" in head:  # only this file may carry the previous journal's identity
                    head = {**head, "origin_file": _file_id(os.fstat(out.fileno()))}
                data = (json.dumps(head, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass") + data
            _put(out, data)
            rewritten = os.fstat(out.fileno()) if check_source else None

        if check_source is None and takeover is None:
            replace(tmp, f)
            return

        def check():
            if takeover is not None:
                return _check_snapshot(*takeover)
            # Share the replacement's retry limit even when a reader holds the file.
            sources = {}
            current = _read(f, 0, sources) or b""
            opened = sources.get(f)
            check_source(opened, _event(current.partition(b"\n")[0]), _body(current), rewritten=rewritten)
            _check_snapshot(f, opened, current)

        replace(tmp, f, check=check)
    finally:
        tmp.unlink(missing_ok=True)


def _old(f: Path) -> str:
    """The name of what is kept from a copy and counts no more."""
    return f"{f.stem}.{time.strftime('%Y%m%d-%H%M%S')}.{uuid.uuid4().hex[:6]}.jsonl"


def _walled(d: Path) -> bool:
    """Can this process write nothing in the folder `d` (a sandbox)? A single file that is refused can be in use."""
    while not d.is_dir() and d != d.parent:
        d = d.parent
    probe = d / f"{uuid.uuid4().hex}.tmp"
    try:
        open(probe, "xb").close()
        probe.unlink()
    except OSError as e:
        return e.errno in (errno.EACCES, errno.EPERM, errno.EROFS)
    return False


def _own_file(name: str, flags: int) -> int:
    """`opener` for the file in the project: never through a link that was put there."""
    try:
        fd = os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o666)
    except OSError as e:
        if _is_link(Path(name)):
            raise Blocked(f"{name} is not a file of its own; nothing was written") from e
        raise
    if _is_link(Path(name)):
        os.close(fd)
        raise Blocked(f"{name} is a link to another file; nothing was written")
    return fd


def _add(f: Path, data: bytes, check_source=None) -> None:
    """Add to a copy. What a cut-off write left at its end goes first."""
    for left in range(60, -1, -1):
        try:
            fh = open(f, "r+b", buffering=0)
            break
        except PermissionError:                      # Windows: another program has it open for a moment
            if not left or left == 60 and _walled(f.parent):
                raise
            time.sleep(0.05)
    with fh:
        whole = fh.read()
        if check_source:
            opened = os.fstat(fh.fileno())
            check_source(opened, _event(whole[:whole.find(b"\n") + 1]), _body(whole))
            _check_snapshot(f, opened, whole)
        if not whole.endswith(b"\n"):
            cut = whole.rfind(b"\n") + 1
            if _event(whole[cut:]):
                data = b"\n" + data
            else:
                os.ftruncate(fh.fileno(), cut)
        _put(fh, data)
        if check_source and not _there(f, fh):      # just the file: more lines behind this one are fine
            raise _SourceChanged()


def begin(p, root: Path | None = None, cwd: Path | str | None = None) -> None:
    """Once per hub: copy the queues that are there now, of `root`, of the project `cwd` is in and of every project ccx
    knows. What an older ccx or anybody else wrote until now counts as it did. A queue that cannot be read now is left
    out (but for the one of `root`, which is about to be written): its lines are strays later on, nothing of it is lost."""
    if begun(p):
        return
    here = root and Path(root).resolve()
    with _naming(p):
        if begun(p):
            return
        left = []
        for r in {*([here] if here else []), *_known(p, cwd)}:
            try:
                _take_over(p, r)
            except (OSError, Blocked) as e:
                if r == here or getattr(e, "errno", None) in (errno.ENOSPC, errno.EROFS):
                    raise
                left.append(str(r))
        jsonfile.atomic_json(folder(p) / "begun.json", {"fmt": FMT, "ccx": __version__, "ts": time.time(),
                                                        **({"not_read": left} if left else {})})


def _take_over(p, root: Path) -> None:
    there = in_project(root)
    for _ in range(20):                                 # again when somebody wrote to it in between
        sources = {}
        if copy_of(p, root) is not None or not _is_file(there) or (data := _read(there, 3.0, sources)) is None:
            return
        try:
            return _replace(_room(p, root), _joined(_from_before(_lines(data))), takeover=(there, sources[there], data),
                            head=_head(root, origin=journal_id(sources[there], {"node": _node(root)})))
        except _SourceChanged:
            time.sleep(0.05)
    raise Blocked(f"another program keeps writing to {there}. Nothing was written: try again in a moment")


def with_a_queue(p):
    """One after the other, some twice, each with the file of ccx's copy: the folders whose queue ccx has a copy of (None for
    a copy that is refused at the moment) and the projects in the catalog that have a queue file. Reads only."""
    for f in folder(p).glob("*.jsonl"):
        if re.fullmatch("[0-9a-f]{64}", f.stem):
            try:
                head = _first(f, 0)[0]
            except OSError:
                yield None, f
                continue
            if head.get("ev") == "queue" and isinstance(head.get("root"), str):
                yield Path(head["root"]), f
    catalog = projects.load(p)
    if isinstance(catalog, dict) and isinstance(catalog.get("projects"), list):
        yield from ((r, file_for(p, r)) for r in map(Path, projects.by_folder(catalog)) if os.path.isfile(in_project(r)))


def changed(root: Path) -> float | None:
    """When the project's queue file was last written to."""
    try:
        return in_project(root).stat().st_mtime
    except OSError:
        return None


def _text(x) -> str:
    return x if isinstance(x, str) else ""              # a damaged record


def _known(p, cwd=None) -> set[Path]:
    """The project of `cwd`, of every run on record and of every folder in the catalog."""
    catalog = projects.load(p)
    listed = catalog.get("projects") if isinstance(catalog, dict) else None
    where, booked = {str(cwd or ""), *(projects.by_folder(catalog) if isinstance(listed, list) else ())}, set()
    if cwd:
        where.add(str(find_root(Path(cwd)) or ""))       # where `ccx q` keeps the queue for a linked worktree
    for row in ledger.rows(p):
        if one := _text(row.get("cwd")):
            where.add(one)
            booked.add(_text(row.get("run_id")))
    patience = ledger.Patience()                         # for one that is being written at this moment
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        if d.name not in booked:                         # still going, or it ended without a row
            where.add(_text((ledger.look_record(d / "run.json", patience=patience)[0] or {}).get("cwd")))
    out = set()
    for one in where:
        if one:
            try:
                out |= {Path(one).resolve(), project_root(one).resolve()}
            except (OSError, ValueError, RuntimeError):
                continue
    return out


def append(p, root: Path, rows: list[bytes], check=None, *, may_wait: bool = False, check_source=None) -> bool:
    """Write `rows` to the copy and to the project's file; the caller holds the queue lock. True when they count from
    now on. Where ccx's folder cannot be written (a sandbox), rows that `may_wait` go to the project's file alone, as
    strays (False), and others are an error with nothing written. For an answer, check the open source before
    moving a copy, replacing its header and appending to it."""
    there, data = in_project(root), _joined(rows)
    try:
        begin(p, root)
        mine = _settle(p, root, check, check_source)
    except OSError as e:
        if not may_wait or isinstance(e, TimeoutError) or not _walled(folder(p)):
            raise
        mine = None
    with open(there, "ab", buffering=0, opener=_own_file) as f:         # first: refused here, nothing is written anywhere
        if check:
            check()
        if mine:
            try:
                _add(mine, data, check_source)
            except OSError:
                if not may_wait or not _walled(folder(p)):
                    raise
                mine = None
        try:
            _put(f, append_separator(there).encode() + data)
        except OSError:
            if not mine:
                raise                            # else they count already, and the next write puts them there
    return mine is not None


def _for_write(p, root: Path, check_source=None) -> Seen:
    """If this write moves a queue, carry the identity of the file that supplied its lines."""
    sources = {}
    seen = look(p, root, sources=sources)
    head, source = (seen.was.head, seen.was.file) if seen.was else (seen.head, seen.source)
    if check_source:
        check_source(sources.get(seen.source), seen.head, seen.lines)
    if source in sources:
        head["origin"] = journal_id(sources[source], head if head.get("ev") == "queue" else {"node": _node(root)})
    return seen


def _settle(p, root: Path, check=None, check_source=None) -> Path:
    """The copy for `root`, made or brought up to date, and the project's file with every line that counts."""
    own_folder(root)
    with nullcontext() if copy_of(p, root) else _naming(p):
        seen = _for_write(p, root, check_source)
        mine = _copy_for(p, root, seen, check, check_source)
    if not seen.even:
        if check_source and check:
            check()
        _mirror(root, [*seen.lines, *seen.strays])
    return mine


def _naming(p):
    """Copies get and change their names one at a time: folders that were swapped take each other's."""
    return oslock.hold(p.state / "queues.lock", 30, "the record of the work queues")


def _copy_for(p, root: Path, seen: Seen, check, check_source=None) -> Path:
    mine, node = copy_of(p, root), _node(root)
    if seen.was:
        raise ValueError(f"this may be the folder {_name(seen.was.root)}, which had a queue. Nothing was written: "
                         "`ccx q confirm` shows it and asks whether it goes on here")
    if check:
        check()                                  # still the only writer? before anything is replaced
    if mine:
        if node and seen.head.get("node") != node:       # begun where folders had no number
            _replace(mine, _joined(seen.lines), check_source, head=_head(root, seen.head.get("no"), origin=seen.head["origin"]))
    elif seen.source and seen.source != in_project(root):
        mine = _rename(p, root, seen.source, seen.lines, seen.head, check_source)
    else:
        _twins(p, root)
        mine = _room(p, root)
        _replace(mine, _joined(seen.lines), head=_head(root))
    return mine


def _twins(p, root: Path, but: Path | None = None) -> None:
    """Before a copy becomes the one of `root`: a disk gives the number of a deleted folder out again, and two disks can
    give the same one. Any other copy with it is marked, so that it is not taken by its name and number alone."""
    for f, head, _ in _heads(p):
        if f != but and head.get("node") == _node(root) != 0 and not (
                _node(head["root"]) == head["node"] and not _same(head["root"], root)):       # there it is, on another disk
            _mark(f, twin=True)


def _mark(f: Path, **what) -> None:
    sources = {}
    data = _read(f, 3.0, sources)
    if data is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), f)
    head, _, rest = data.partition(b"\n")
    new = {**(old := _event(head)), **what}
    if new != old:
        new["origin"] = journal_id(sources[f], old)
        _replace(f, rest, head=new)


def _room(p, root: Path) -> Path:
    """`file_for`, free: the copy of another folder that had this path gets a name that says nothing. It is found by the
    number of its folder."""
    f = file_for(p, root)
    if f.exists():
        replace(f, f.with_name(f"{hashlib.sha256(uuid.uuid4().bytes).hexdigest()}.jsonl"))
    return f


def _rename(p, root: Path, old: Path, lines: list[bytes], head: dict, check_source=None) -> Path:
    """The copy of a folder that has a new name: in one step, so there is never one under each name."""
    _twins(p, root, old)
    f = file_for(p, root)
    no = [x for x in head.get("no") or () if x[0] != _node(root)]               # the person has said yes since
    if old != f:
        replace(old, _room(p, root))
    _replace(f, _joined(lines), check_source, head=_head(root, no, origin=head["origin"]))
    return f


def _mirror(root: Path, lines: list[bytes]) -> bool:
    try:
        _replace(in_project(root), _joined(lines))
    except OSError:
        return False                             # open in another program: the copy counts, the next write tries again
    return True


def settle_strays(p, root: Path, lines: list[bytes], ok: bool, note: bytes, check) -> bool:
    """The person's word on some strays, the caller holding the queue lock: from now on they count (ok), or they go to
    queues/set-aside/. `note` is written either way. False when they are still in the project's file."""
    begin(p, root)
    mine = _settle(p, root, check)
    check()
    if ok:
        _add(mine, _joined([*lines, note]))
        _settle(p, root)
        return True
    _replace(folder(p) / "set-aside" / _old(mine), _joined(lines))
    _add(mine, _joined([note]))
    seen, gone, left = look(p, root), Counter(lines), []
    for x in seen.strays:
        if gone[x]:
            gone[x] -= 1
        else:
            left.append(x)
    return _mirror(root, [*seen.lines, *left])


def begin_anew(p, root: Path, note: bytes, check) -> None:
    """The person's word on a queue file that was deleted: the queue is empty from now on, the old copy is kept."""
    mine = copy_of(p, root)
    head = _head(root, _first(mine, 3.0)[0].get("no"))
    # A later reset can reuse both the file number and the timestamp. Carry a fresh origin as on a move.
    head["origin"] = (head["node"], uuid.uuid4().hex)
    check()
    _replace(folder(p) / "old" / _old(mine), _read(mine) or b"")
    ownwrites.put_in_order(mine, p.state)
    _replace(mine, _joined([note]), head=head)
    _mirror(root, [note])


def settle_moved(p, root: Path, was: Was, ok: bool, note: bytes, check) -> None:
    """The person's word on `Seen.was`: the queue goes on here (ok), or that copy is never again taken for the queue of
    this folder, whatever its name is then."""
    own_folder(root)
    with _naming(p):
        if (now := _for_write(p, root).was) != was:
            raise ValueError("the folder or its queue changed in the meantime. Nothing was written: look again")
        check()
        if ok:
            _rename(p, root, was.file, [*was.lines, note], now.head)
        else:
            _mark(was.file, no=[*(_first(was.file, 3.0)[0].get("no") or ()), [_node(root), str(Path(root).resolve())]])
    if ok:
        seen = look(p, root)
        _mirror(root, [*seen.lines, *seen.strays])
