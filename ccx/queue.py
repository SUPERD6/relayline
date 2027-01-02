"""A durable work queue for one project: the lead's split of a big job, shared by every agent that works on it.

Stored in <project>/.ccx/queue/queue.jsonl as append-only events (add / update), so a crash loses nothing and any
agent (or the next lead) sees the same state. What counts is ccx's own copy of the lines it wrote, outside the project
(ccx/queuecopy.py); a line only the project's file has does nothing until `ccx q confirm`. Each item: id, parent, title,
brief, deps, kind, minutes, mode, check, to/model (optional pins), status, run (last ccx run id), owner agent, cost,
summary, depth.

status: todo -> doing -> done | unverified | failed | blocked | needs_write | split (waits for its children) ; review is set by
the lead's verdict through `ccx q done`. A run that reports status partial leaves its item blocked with
why "partial" (not done). Ready = todo with every dependency done (and accepted by the lead when the
dependency's work is in a worktree, or under `q run --gate`). A todo item whose dependency did not finish (failed,
blocked, needs_write) becomes dep_blocked, and todo again once that dependency is settled. Layered splitting: a sub-agent that
finds its piece too big returns status blocked with a summary starting SPLIT: and the pieces as JSON in next_step;
ccx adds them as children (depth + 1, at most MAX_DEPTH), and the parent is done when all of them are.

A run the person or the lead said is wrong (`ccx verify <run> --ok 0`) releases nothing, even though its item still
says done (#1224): see judged(), which marks such items on what was just loaded (never written), so nothing built on
them starts or lands until the verdict is changed or a newer run of the piece passes."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, localcontext
from functools import lru_cache
from pathlib import Path

MAX_DEPTH = 3
SPLIT = "SPLIT"
STOPPED = "stopped"      # an item's `why`: blocked because its run was ended with `ccx stop`; it starts again only by name
TERMINAL = ("done", "failed", "unverified")  # execution ended; only accepted() can release dependencies
QUESTION_STATES = ("todo", "dep_blocked", "failed")


def qdir(root: Path) -> Path:
    return root / ".ccx" / "queue"


def _file(root: Path) -> Path:
    return qdir(root) / "queue.jsonl"


def journal(root: Path, p=None) -> Path:
    """The file with the lines that count, for who reads it a few new lines at a time (`read_event` for each)."""
    from . import queuecopy
    from .config import paths
    return queuecopy.read_from(p or paths(), root)


def journal_source(root: Path, p) -> tuple[Path, bool, bool]:
    """The readable journal, whether the source could be checked and whether it is still the project's own file (before
    takeover, so no header gives the folder's number)."""
    from . import queuecopy
    f, checked = queuecopy.journal_status(p, root)
    return f, checked, f == _file(root)


_WINDOWS = os.name == "nt"


def _can_create(d: Path) -> bool:
    """Can this process create a file in d at all? Tells a lock file that is busy (Windows "delete pending") from a
    folder it may not write (read-only, an ACL), where waiting would never help."""
    # unique per call: threads of one process probing within one clock tick (monotonic_ns is ~15 ms coarse on Windows
    # before 3.13) drew the same name, and one thread's create then hit the other's just-deleted probe ("delete
    # pending": PermissionError) and took a busy lock for a folder it may not write (CI, windows-latest 3.12)
    probe = d / f"queue.probe.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}"
    try:
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except PermissionError:
        return False
    except OSError:
        return True
    try:
        probe.unlink()
    except OSError:
        pass
    return True


def _stale(lock: Path, timeout: float, seen: dict | None = None) -> bool:
    """Is the lock older than any holder keeps it (a crashed writer's)? Judged by the lock file itself, not by how
    long this waiter has waited, so a lock another writer has just taken is never taken over: stale when its mtime is
    more than timeout ago, or when this waiter has watched the very same lock file (inode, mtime, size) sit unchanged
    for more than timeout on its own monotonic clock. The second rule needs no agreement between clocks, so a lock
    whose mtime is in the future (a file server's clock ahead, a copied or restored file) is still taken over."""
    try:
        st = lock.stat()
    except OSError:
        return False                   # gone (try again) or cannot be read (delete pending): not stale
    if time.time() - st.st_mtime > timeout:
        return True
    if seen is None:
        return False
    sig, now = (st.st_ino, st.st_mtime_ns, st.st_size), time.monotonic()
    if seen.get("sig") != sig:         # a different lock (taken again since): start watching this one
        seen["sig"], seen["since"] = sig, now
        return False
    return now - seen["since"] > timeout


class _Turns:
    """This process's threads take turns on one queue folder's lock file through this; n counts the turns taken, so
    a waiter sees whether the lock is changing hands or one holder has hung."""

    def __init__(self):
        self.lock, self.n = threading.Lock(), 0


_LOCAL: dict[str, _Turns] = {}     # one per queue folder
_LOCAL_GUARD = threading.Lock()


def _local_lock(lock: Path) -> _Turns:
    key = os.path.normcase(os.path.abspath(lock))
    with _LOCAL_GUARD:
        return _LOCAL.setdefault(key, _Turns())


class LockBusy(RuntimeError):
    """Another writer held the queue lock all the time we may wait: nothing was read or written."""


def _wait_turn(turns: _Turns, lock: Path, timeout: float, t0: float) -> None:
    """Take this process's turn: the same deadline rules as the file (2 * timeout since the last time a turn was
    taken, MAX_WAIT_FACTOR * timeout in all), so a thread that hangs holding the lock stalls the others no longer than
    a hung holder in another process would."""
    seen, progress = turns.n, t0
    while not turns.lock.acquire(timeout=min(0.1, timeout)):
        now = time.time()
        if turns.n != seen:
            seen, progress = turns.n, now
        if now - progress > 2 * timeout or now - t0 > MAX_WAIT_FACTOR * timeout:
            raise LockBusy(f"queue lock {lock} still busy in this process after {now - t0:.1f}s")
    turns.n += 1


def _holder(lock: Path):
    """Which lock file this is (not how old): a new holder creates a new file and writes its own token into it, so
    this changes when the lock changed hands; touching the same file does not. The token matters where a freed inode
    number is reused at once and there is no birth time (Linux ext4/tmpfs). None when there is none to look at."""
    try:
        st = lock.stat()
        body = lock.read_bytes()[:200]
    except OSError:
        return None
    return st.st_ino, getattr(st, "st_birthtime_ns", None), body


@contextmanager
def _lock(root: Path, timeout: float = 10.0):
    """Hold the queue lock. Waits for a held one; takes over one older than timeout (a crashed writer's); gives up
    when the lock has not changed hands for 2 * timeout (a lock that cannot be taken over, e.g. held open by a hung
    writer on Windows) with PermissionError when the last attempt was denied, else RuntimeError; and after
    MAX_WAIT_FACTOR * timeout in all (the in-process wait below included). Never waits forever, and below that cap
    never fails only because other writers kept it busy.

    Threads of this process first take turns on an in-process lock, so they never poll against each other for the
    file (polling is unfair: a writer that just released takes it again before a sleeping waiter wakes; CI windows
    3.12 saw a thread wait out the old 2 * timeout in all while others wrote). That wait has the same rules: it fails
    after 2 * timeout without a turn changing hands (a thread hung holding the lock). Other processes still meet at
    the file; there the 2 * timeout counts from when this thread got its turn, and restarts whenever it sees the lock
    file change hands."""
    from . import queuecopy
    from .config import paths
    _begin(root)
    writable(root)
    d = qdir(root)
    d.mkdir(parents=True, exist_ok=True)
    lock = d / "queue.lock"
    token = f"{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}".encode()
    t0 = time.time()
    turns = _local_lock(lock)
    _wait_turn(turns, lock, timeout, t0)
    local = turns.lock
    try:
        fd = _take(lock, d, timeout, t0, start=time.time())    # the file's deadline counts from here, not t0
    except BaseException:
        local.release()
        raise
    try:
        try:
            token = token[:os.write(fd, token)]    # whose lock it is: a release removes only its own
        except OSError:
            token = b""                        # unmarked: ours only while it stays empty (a takeover marks it)
        start = time.monotonic()

        def still_held() -> bool:
            # A grant can wait on another lock. Never append on a stale or replaced queue lock.
            try:
                return bool(token and lock.read_bytes() == token and not _stale(lock, timeout)
                            and time.monotonic() - start < timeout - 1)
            except OSError:
                return False

        # The file can be taken away while this writes; the system's lock in ccx's own folder cannot.
        try:
            own = queuecopy.lock_for(paths(), root)
        except OSError as exc:
            raise _unreadable(root, exc) from exc
        with queuecopy.hold(own, timeout / 2, lambda: LockBusy(f"another ccx is writing to the queue of {root}")):
            yield still_held
    finally:
        try:
            os.close(fd)
            _unlink(lock, token)
        finally:
            local.release()


MAX_WAIT_FACTOR = 30            # a waiter that keeps seeing progress still gives up after this many timeouts


def _take(lock: Path, d: Path, timeout: float, t0: float, start: float | None = None) -> int:
    """Create the lock file (O_EXCL) -> its fd; the waiting and takeover rules of _lock. The 2 * timeout deadline
    counts from start (when this thread got its in-process turn) or the last change of hands; t0 is only for the
    MAX_WAIT_FACTOR * timeout cap on the whole wait."""
    probed, seen, holder, progress, pause = False, {}, None, (t0 if start is None else start), 0.002
    while True:
        try:
            return os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError) as e:
            last = e
            if isinstance(e, PermissionError):
                # Windows: a lock file the last holder just unlinked stays "delete pending" for a moment, and creating
                # it then is denied, not FileExistsError: busy, so wait. Anywhere else, or when no file at all can be
                # created here, the denial is real and lasting: say so at once.
                if not _WINDOWS:
                    raise
                if not probed:
                    probed = True
                    if not _can_create(d):
                        raise
            now_holder = _holder(lock)
            if now_holder is not None:
                if holder is not None and now_holder != holder:
                    progress, pause = time.time(), 0.002     # changed hands: others are writing, not stuck
                holder = now_holder
            if _stale(lock, timeout, seen):    # a crashed writer left it: take it over
                try:
                    lock.unlink()
                    continue
                except FileNotFoundError:
                    continue
                except PermissionError as e2:  # held open (a hung writer, Windows): wait, up to the deadline
                    last = e2
            now = time.time()
            if now - progress > 2 * timeout or now - t0 > MAX_WAIT_FACTOR * timeout:
                msg = f"queue lock {lock} still busy after {now - t0:.1f}s ({type(last).__name__}: {last})"
                raise (PermissionError(msg) if isinstance(last, PermissionError) else LockBusy(msg)) from last
            time.sleep(pause * (0.5 + random.random()))       # short at first, jittered: waiters do not move in step
            pause = min(0.05, pause * 1.5)


def _unlink(lock: Path, token: bytes | None = None, tries: int = 100) -> None:
    """Release the lock file, if it is still ours (token): one taken over from us belongs to the next writer now.
    On Windows the unlink can be denied for a moment (another writer's create racing with it, a virus scanner
    holding it open): retry for up to about 2 s, since a lock left behind stalls every other writer until it is
    stale (timeout). Left behind anyway, it is taken over then, so a release never fails the write it guarded.
    The check and the unlink are two steps: a takeover landing between them (only after we held the lock past
    timeout, and only where an open file can be deleted, i.e. not Windows) can still lose the new holder's lock;
    closing that needs OS file locking, which a plain lock file does not have."""
    for _ in range(tries):
        try:
            if token is not None and lock.read_bytes() != token:
                return
            lock.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.02)
        except OSError:
            return


def _begin(root: Path) -> None:
    """The first time, reading every known queue can take longer than a queue lock lasts: so before it is taken."""
    from . import queuecopy
    from .config import paths
    try:
        queuecopy.begin(paths(), root)
    except OSError:
        pass                                # the write itself asks again, and says what is wrong


WAITS = ("ccx cannot write its own folder from here, so this waits until the person takes it over: `ccx q confirm`, "
         "outside the sandbox")


def _append(root: Path, ev: dict) -> None:
    _append_many(root, [ev])


def update_of_run(root: Path, item_id: str, run_id: str | None, change) -> bool:
    """Under the queue's lock: write what `change(item)` returns (fields; None = nothing) on the item, as long as its run is
    still `run_id` (None: whichever it is). True when something was written."""
    with _lock(root):
        it = load(root)["items"].get(item_id, {})
        fields = change(it) if it and run_id in (None, it.get("run")) else None
        if fields:
            _append(root, {"ev": "update", "id": item_id, **fields})
    return bool(fields)


def _append_many(root: Path, events, check=None, *, check_source=None) -> bool:
    """One write and sync while the caller owns the queue lock, even for a batch of verdicts. The one place that writes
    to a queue. False when the pieces it adds wait for `ccx q confirm`: ccx's own folder cannot be written here."""
    # Local, as every relative import in this file: a worker launched by filename imports it as top-level "queue".
    from . import queuecopy
    from .config import paths
    events = list(events)
    rows = [json.dumps({**ev, "ts": time.time()}, ensure_ascii=False).encode("utf-8") for ev in events]
    return queuecopy.append(paths(), root, rows, check, may_wait=all(ev.get("ev") == "add" for ev in events),
                            check_source=check_source)


class QueueUnreadable(ValueError):
    """The queue file is there and could not be opened: what is in the queue is not known (#1580)."""


def _unreadable(root: Path, exc: OSError) -> QueueUnreadable:
    return QueueUnreadable(f"cannot read the work queue {exc.filename or _file(root)} ({exc.strerror or exc}), so what is in "
                           "it is not known. Close the program that has it open, then try again")


def writable(root: Path) -> None:
    """Raises when something in the project is in the way of writing its queue: for a caller that writes something else
    first and would then be left with half of it."""
    from . import queuecopy
    try:
        queuecopy.own_folder(root)
    except queuecopy.Blocked as exc:
        raise QueueUnreadable(str(exc)) from exc


def _seen(root: Path, wait: float = 3.0, *, sources=None):
    """queuecopy.look. A file that is refused (Windows, another program has it open) is asked for again for `wait`
    seconds; still refused, it is an error: taken for empty, the next piece got an id already in use."""
    from . import queuecopy
    from .config import paths
    try:
        return queuecopy.look(paths(), root, wait, sources=sources)
    except OSError as exc:
        raise _unreadable(root, exc) from exc


def _that_count(seen, *, skip_damaged=True):
    # a byte that is not UTF-8 makes its line a damaged one, not the whole queue unreadable (memory.loads_line)
    return _events([line.decode("utf-8", "surrogateescape") for line in seen.lines], skip_damaged=skip_damaged,
                   file=seen.source)


def journal_events(root: Path) -> tuple[os.stat_result | None, list[dict], list[bytes]]:
    """For a locked answer, keep the open file's identity and the lines that yielded the events."""
    sources = {}
    seen = _seen(root, sources=sources)
    events = list(_that_count(seen))
    if seen.head.get("ev") == "queue":
        events.insert(0, seen.head)
    return sources.get(seen.source), events, seen.lines


def load(root: Path, wait: float = 3.0) -> dict:
    """-> {"items": {id: item}, "order": [ids], "budget_usd": float|None, "meta": {...}, "taken": {id: its line} of pieces
    that wait for `ccx q confirm`}; QueueUnreadable when the file is there and cannot be read."""
    seen = _seen(root, wait)
    return {**from_events(root, _that_count(seen)), "taken": {
        i: add for i, found in _strays(seen).items() if (add := next((ev for _, ev in found if ev["ev"] == "add"), None))}}


def items_or(root: Path, so: str) -> dict:
    """load()'s items; ValueError naming the file, and `so`, when an entry in it has a form this ccx does not know."""
    try:
        return load(root)["items"]
    except (KeyError, TypeError, AttributeError) as exc:      # an event without its time, or of another shape
        raise ValueError(f"an entry in {journal(root)} has a form this ccx does not know ({type(exc).__name__}: "
                         f"{exc}), {so}") from exc


def _place(file: Path | None, line: str) -> str:
    """Where a person finds `line`: the file that was read is the one to mend."""
    try:
        there = [x.strip() for x in file.read_bytes().split(b"\n")] if file else []
        return f"{file} line {there.index(line.strip().encode('utf-8', 'surrogateescape')) + 1}"
    except (OSError, ValueError):
        return str(file or "queue.jsonl")


def _events(lines, *, skip_damaged=True, file: Path | None = None):
    # The lines are split at CR/LF only. Other splitlines() boundaries can be part of a JSON string.
    for line in lines:
        if not line.strip():
            continue
        try:
            if not line.isascii():
                line.encode("utf-8")
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeEncodeError):
            if skip_damaged:
                continue
            raise
        except (ValueError, RecursionError):
            # Integer and nesting limits can stop the decoder even on a complete record.
            raise ValueError(f"check {_place(file, line)}: cannot decode event object") from None
        if not isinstance(event, dict):
            raise ValueError(f"check {_place(file, line)}: expected an event object")
        yield event


def runs_named(root: Path) -> set[tuple[str, str]]:
    """(piece, run) for every run the queue itself noted for one of its pieces, now or before; not what a brief or a summary
    mentions, nor a piece whose first line cannot be read, nor a line that waits for `ccx q confirm`."""
    pieces, out = set(), set()
    for ev in _that_count(_seen(root)):
        if ev.get("ev") == "add":
            pieces.add(ev["id"])
        elif ev.get("ev") == "update" and ev.get("id") in pieces:
            out |= {(ev["id"], ev[k]) for k in ("live", "run", "latest_run", "verdict_run") if isinstance(ev.get(k), str)}
    return out


def _finite(v) -> bool:
    from .ledger import is_finite_num
    return is_finite_num(v)


def read_event(line: str) -> dict | None:
    """One queue line for a reader that shows the rest and counts what it could not read (the page, the workbench,
    `ccx now`): an event `from_events` can replay, or None. `load`, which writers trust, refuses instead (#1447)."""
    from .memory import loads_line
    try:
        ev = loads_line(line.strip())
    except json.JSONDecodeError:
        return None
    if not isinstance(ev, dict) or not _finite(ev.get("ts")) or not _finite(ev.get("updated", 0)):
        return None
    if (ev.get("cost_usd") is not None and not _finite(ev["cost_usd"])
            or any(not isinstance(ev.get(k), (str, type(None))) for k in ("run", "worktree"))):
        return None                     # it would stop whoever adds the costs up or looks the run or its folder up (#1667)
    known = ev.get("ev") in ("meta", "queue") or ev.get("ev") in ("add", "update") and isinstance(ev.get("id"), str)
    return ev if known else None


ORDINARY = {"status": "todo", "failures": 0, "deps": [], "parent": None, "depth": 0}       # not worth a word in the list
# What a queue command takes for granted about a piece: in a line ccx did not write it can be anything.
MUST = {"title": str, "brief": str, "deps": [str], "status": str, "failures": int, "depth": int}
MAY = {**dict.fromkeys(("parent", "run", "live", "latest_run", "verdict_run", "verified_run", "worktree", "branch",
                        "check_from", "mode", "mode_from", "kind", "to", "agent", "why", "summary", "request_id",
                        "request_digest", "cap_line", "cap_of_line", "no_start", "from_branch", "from_ref"), str),
       **dict.fromkeys(("budget_usd", "cost_usd", "max_usd", "cap_share", "cap_of", "cap_of_at", "cap_at", "cap_now"), float), "files": [str], "uses": [str], "apart": [str], "added": float,
       **dict.fromkeys(("verdict", "cap_own", "cap_within", "adopted", "cost_unknown", "part"), bool),
       "cuts": int, "tries": [{"why": str}], "tries_incomplete": bool,
       "blocked_by": [str], "check": (str, dict), "questions": [{"id": str, "question": str, "options": [str],
                                                                                    "answer?": str}],
       "cap_hit": {"said": str, "day?": bool, "on?": str, "usd?": float, "tokens?": int},
       "built_on": [{"id": str, "run": str, "sha": str}],
       "left_branches": [{"id": str, "status": str, "worktree": str, "run?": str}]}
STATUSES = ("todo", "doing", "blocked", "needs_write", "dep_blocked", "split", *TERMINAL)


def _fits(v, kind) -> bool:
    """`kind`: a type or several, a list of one kind, or an object with these fields ("run?": it can be missing).
    Nothing ccx counts is below 0."""
    if isinstance(kind, list):
        return isinstance(v, list) and all(_fits(x, kind[0]) for x in v)
    if isinstance(kind, dict):
        return isinstance(v, dict) and all(
            _fits(v.get(k.rstrip("?")), x) or k.endswith("?") and v.get(k[:-1]) is None for k, x in kind.items())
    if kind in (int, float):
        return (type(v) is int or kind is float) and _finite(v) and v >= 0
    return isinstance(v, kind)


def from_later(it: dict) -> bool:
    """Is the time this piece was added one that has not come yet, or none at all?"""
    return it.get("added") is not None and not (_finite(it["added"]) and it["added"] <= time.time() + 0.5)


def _unsound(it: dict, items: dict, new) -> str | None:
    """Why the piece `it`, with the fields `new` from lines ccx did not write, would stop the queue's own commands; None
    when it is an ordinary one."""
    for k, kind in {**MUST, **MAY}.items():
        if k in new and not (_fits(it.get(k), kind) or k in MAY and it.get(k) is None):
            return f"its `{k}` is missing or not of the kind it has to be"
    if it["status"] not in STATUSES:
        return "ccx has no such `status`"
    near = [d for d in [*it.get("deps", []), it.get("parent")] if d]
    if lost := [d for d in near if d not in items]:
        return f"it names a piece that is not in the queue ({', '.join(lost)}): take that one over first, or both together"
    if late := [d for d in near if int(d[1:]) >= int(it["id"][1:])]:             # a circle has one of these somewhere
        return f"it waits for, or is part of, a piece that was added after it ({', '.join(late)})"
    return None


PIECE = re.compile(r"q\d{1,6}")                  # the numbers ccx gives


def _nested(v, left: int = 20) -> bool:
    """Lists or objects in each other, more than `left` deep?"""
    if not isinstance(v, (dict, list)):
        return False
    return not left or any(_nested(x, left - 1) for x in (v.values() if isinstance(v, dict) else v))


def _strays(seen) -> dict[str, list[tuple[bytes, dict]]]:
    """The lines ccx did not write, by the piece (or "budget") they are about. A line that could not do anything if it
    counted (damaged, or of a kind or for a number that ccx does not have) is left out."""
    from .queuecopy import OWN
    out: dict[str, list] = {}
    for line in seen.strays:
        ev = read_event(line.decode("utf-8", "surrogateescape"))
        if ev is None or ev["ev"] == "queue" or ev["ev"] == "meta" and ("budget_usd" not in ev or OWN & ev.keys()):
            continue
        i = "budget" if ev["ev"] == "meta" else ev["id"]
        if _nested(ev):
            continue                                         # ccx writes nothing like it, and could not even show it
        if b"\\u" in line and re.search("[\ud800-\udfff]", json.dumps(ev, ensure_ascii=False)):
            continue                                         # half a character: it could not be printed or written
        if i == "budget" and ev["ev"] == "meta" or PIECE.fullmatch(i):
            out.setdefault(i, []).append((line, ev))
    return out


def _to_confirm(root: Path, seen) -> list[dict]:
    """`to_confirm`, and for `confirm` "lines" and "pieces" (how many pieces of that number the lines have)."""
    if seen.gone or seen.was:
        was, lines = seen.was, seen.was.lines if seen.was else seen.lines
        q = from_events(root, [ev for x in lines if (ev := read_event(x.decode("utf-8", "surrogateescape")))])
        open_ = [it for it in q["items"].values() if it["status"] not in TERMINAL + ("split",)]
        what = "moved" if was else "deleted"
        return [{"id": what, "what": what, "title": None, "lines": lines, "pieces": 0,
                 "says": {**({"was": was.root, "known_by": was.by, "missing_lines": was.missing,
                             **({"others": was.others} if was.others else {})} if was else {}),
                          "pieces": len(q["items"]), "open": len(open_),
                          "budget_usd": q["budget_usd"], "spent_usd": spent(q)}}]
    events = list(_that_count(seen))
    q = from_events(root, events)
    rows, strays = [], _strays(seen)
    # What there would be, from the same replay as after the yes: that is what the person says yes to.
    would = from_events(root, [*events, *(ev for found in strays.values() for _, ev in found)])
    for i, found in strays.items():
        adds = sum(ev["ev"] == "add" for _, ev in found)
        if i != "budget" and not adds and i not in q["items"]:
            continue                                         # a change to no piece
        was, now = (q["meta"], would["meta"]) if i == "budget" else (
            {} if adds else q["items"][i], would["items"][i])
        says = {k: now.get(k) for k in [*now, *(k for k in was if k not in now)]
                if k not in ("id", "updated", *(["title", *([] if from_later(now) else ["added"])] if adds else []))
                and (adds or now.get(k) != was.get(k) or k == "budget_usd")}
        if adds:
            says = {k: v for k, v in says.items() if k not in ORDINARY or v != ORDINARY[k]}
        rows.append({"id": i, "what": "budget" if i == "budget" else "piece" if adds else "change", "pieces": adds,
                     "title": None if i == "budget" else str((now if adds else was).get("title") or ""), "says": says,
                     "lines": [line for line, _ in found]})
    return rows


def _shown(rows: list[dict]) -> list[dict]:
    """For the person's eyes: a character that cannot be seen, or turns the text around it, is written as its number."""
    import unicodedata

    def plain(v):
        if isinstance(v, str):
            return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in ("Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp")
                           and c not in "\n\t" else c for c in v) if not v.isascii() or "\x7f" in v or "\x1b" in v else v
        if isinstance(v, dict):
            return {plain(k): plain(x) for k, x in v.items()}
        return [plain(x) for x in v] if isinstance(v, list) else v
    return [{k: plain(v) for k, v in r.items() if k not in ("lines", "pieces")} for r in rows]


def to_confirm(root: Path, wait: float = 3.0) -> list[dict]:
    """What waits for the person's word (`ccx q confirm`) because ccx did not write it: [{"id": piece, "budget" or
    "deleted" or "moved", "what": "piece" | "change" | "budget" | "deleted" | "moved", "title", "says"}]. A piece, a change
    or a limit that is only in the project's queue file does nothing until then; "says" is what there would be.
    "deleted": that file is gone from the project, and the queue goes on as ccx has it. "moved": this may be a
    folder that had a queue ("was"), renamed or made anew; until the answer it has no queue and nothing is written to one."""
    seen = _seen(root, wait)
    return _shown(_to_confirm(root, seen)) if seen.strays or seen.gone or seen.was else []


def confirm(root: Path, ids, ok: bool = True, code: str | None = None, by: str = "line", may=None) -> dict:
    """Take over (or, with ok=False, set aside) what `to_confirm` lists: all of it, or what is about `ids`. For a deleted
    queue file ok means a new, empty queue, and ok=False that the file is put back; for a folder that may have moved ok
    means that its queue goes on here, and ok=False that this one has nothing to do with it. Nothing is written unless
    `code` is the one for exactly these lines, which the answer without it gives: what the person looked at is what they
    say yes to, also when somebody changes the file in between. `may(now, q)` is given the queue as it is and as it would be, and raises
    where that is not for whoever asks."""
    from . import queuecopy
    from .config import paths
    p = paths()
    with _lock(root) as held:
        seen = _seen(root)
        rows = _to_confirm(root, seen)
        if ids:
            ids = [norm_id(i, {r["id"]: r for r in rows}) for i in ids]
            if unknown := [i for i in ids if i not in {r["id"] for r in rows}]:
                raise ValueError(f"nothing to confirm about {', '.join(unknown)}")
            rows = [r for r in rows if r["id"] in ids]
        lines = {x for r in rows for x in r["lines"]}
        of = seen.was.lines if seen.was else seen.lines if seen.gone else seen.strays
        lines = [x for x in of if x in lines]                                                # in the order of the file
        want = hashlib.sha256(b"\n".join([f"{ok} {rows and rows[0]['what']}".encode(), *lines])).hexdigest()[:32]
        if not rows or code != want:
            return {"to_confirm": _shown(rows), "code": want if rows else None, "changed": bool(rows and code)}
        have = {} if seen.gone or seen.was else from_events(root, _that_count(seen))["items"]
        if ok and (twice := [r["id"] for r in rows if r["pieces"] + (r["pieces"] and r["id"] in have) > 1]):
            raise ValueError(f"{', '.join(twice)}: there is more than one piece of that number. Add the one you want "
                             "again with `ccx q add`, and set these lines aside with `--ok 0`")
        if ok and not (seen.gone or seen.was):
            chosen = [ev for r in rows for x in r["lines"] if (ev := read_event(x.decode("utf-8")))]
            after = from_events(root, [*_that_count(seen), *chosen])
            for r in rows:
                if r["id"] == "budget":
                    b = after["budget_usd"]
                    why = None if b is None or _finite(b) and b >= 0 else "it is not an amount"
                else:
                    new = MUST if r["pieces"] else {k for ev in chosen if ev.get("id") == r["id"] for k in ev}
                    why = _unsound(after["items"][r["id"]], after["items"], {*new, *MAY} if new is MUST else new)
                if why:
                    raise ValueError(f"{r['id']} cannot be taken over: {why}. Nothing was changed; to set it aside: "
                                     f"ccx q confirm {r['id']} --ok 0")

        if may and ok and not seen.was:
            may(from_events(root, _that_count(seen)), from_events(root, []) if seen.gone else after)

        def check():
            if not held():
                raise RuntimeError("queue lock lost, nothing was changed: try again")
        note = json.dumps({"ev": "meta", "confirmed": {"ids": [r["id"] for r in rows], "ok": ok, "by": by},
                           "ts": time.time()}, ensure_ascii=False).encode("utf-8")
        if seen.was:
            queuecopy.settle_moved(p, root, seen.was, ok, note, check)
        elif not seen.gone:
            if not queuecopy.settle_strays(p, root, lines, ok, note, check):
                return {"set_aside": _shown(rows), "note": f"another program has {_file(root)} open, so the lines are still "
                        "in it. They do nothing, and are asked about again: close that program first"}
        elif ok:
            queuecopy.begin_anew(p, root, note, check)
        else:
            queuecopy.append(p, root, [note], check)             # any write puts the file back
        return {"confirmed" if ok else "set_aside": _shown(rows)}


def from_events(root: Path, events, *, question_events: dict | None = None) -> dict:
    """Replay the queue. For an answer, also remember which change of each piece's questions supplied them."""
    items, order, meta = {}, [], {}
    judged_ok, taken_back, n = {}, {}, 0         # {id: at which update} as it stands now, see _pending_repairs and _behind
    for ev in events:
        if question_events is not None and "questions" in ev and ev.get("ev") in ("add", "update"):
            i = ev.get("id")
            if ev["ev"] == "add" or i in items and ev["questions"] != items[i].get("questions"):
                # A repeated question can have the very same timestamp. Headers and unrelated updates don't count.
                question_events[i] = (question_events.get(i, (0,))[0] + 1, ev["ts"])
        if ev.get("ev") == "add":
            it = {k: v for k, v in ev.items() if k not in ("ev", "ts")}
            it.setdefault("status", "todo")
            it.setdefault("failures", 0)
            it["added"] = ev["ts"]
            items[it["id"]] = it
            order.append(it["id"])
        elif ev.get("ev") == "update" and ev.get("id") in items:
            it = items[ev["id"]]
            if "verdict" in ev or ("run" in ev and ev["run"] != it.get("run")):
                it.pop("verdict_run", None)  # a retry or an older writer must not inherit a prior binding
                judged_ok.pop(ev["id"], None)
            was_done = it.get("status") == "done"
            it.update({k: v for k, v in ev.items() if k not in ("ev", "ts", "id")})
            it["updated"] = ev["ts"]
            n += 1
            if ev.get("verdict") is True:
                judged_ok[ev["id"]] = n
                taken_back.pop(ev["id"], None)
            elif ev.get("verdict") is False and was_done and it.get("status") == "failed":
                taken_back[ev["id"]] = n
        elif ev.get("ev") == "meta":
            said, nod = ev.get("confirmed"), meta.get("nod")
            if isinstance(said, dict) and said.get("ok") and isinstance(nod, dict):
                # lines that ccx did not write came in: the yes to the list (ccx/nod.py) was not to these pieces, and to
                # nothing any more when it is about the budget
                ids, out = said.get("ids"), nod.get("not")          # the page reads a file that ccx has no copy of too
                known = isinstance(ids, list) and all(isinstance(i, str) and i in items for i in ids)
                meta["nod"] = {**nod, "not": [*(out if isinstance(out, list) else ()), *ids]} if known else {**nod, "pieces": {}}
            meta.update({k: v for k, v in ev.items() if k not in ("ev", "ts")})
    return {"items": items, "order": order, "budget_usd": meta.get("budget_usd"), "meta": meta, "root": str(root),
            "judged_ok": judged_ok, "taken_back": taken_back}


def norm_id(x, items: dict | None = None) -> str:
    """An item id as people type it: `1` (or ` q1 `) means q1. With items given, a bare number that is not an id
    of its own is read as q<n>; without them, always."""
    s = str(x).strip()
    if s.isdigit() and (items is None or s not in items):
        return "q" + s
    return s


def _parent_id(parent: str | None, items: dict) -> str | None:
    """Resolve shorthand the same way for a new piece and for an older row compared with it."""
    if parent is not None and (key := norm_id(parent, items)) in items:
        return key
    return parent


def request_digest(content) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode(
        "utf-8", "surrogatepass")).hexdigest()


def _own_id(request_id: str) -> str:
    from .handoff_store import KEY          # one rule for a caller's own ids, also over MCP
    if not re.fullmatch(KEY, request_id):
        raise ValueError(f"request id {request_id[:60]!r}: use 1 to 64 letters, digits or . _ - and start with a letter "
                         "or digit")
    return request_id


def _asked_before(q: dict, request_id: str, digest: str) -> dict | None:
    """The piece an earlier add with this id made (#1573), or None. ValueError when that one asked for something else."""
    def key(o) -> str:                      # a plan's pieces share the id: "KEY#<plan id>"
        return str(o or "").partition("#")[0]

    same = [o for o in q["items"].values() if o.get("request_id") and key(o["request_id"]) == key(request_id)]
    if other := next((o for o in same if o.get("request_digest") != digest), None):
        raise ValueError(f"request id {key(request_id)!r} was used for other work ({other['id']}, "
                         f"{str(other.get('title'))[:60]!r}); nothing was added: use a new id for new work")
    return next((o for o in same if o["request_id"] == request_id), None)


def add(root: Path, title: str, brief: str, deps=(), parent: str | None = None, request_id: str | None = None,
        **extra) -> dict:
    """`request_id`: the caller's own name for this request. Asked again with the same content, the piece already
    there is returned with `already_queued` (#1573)."""
    if request_id is not None:
        _own_id(request_id)
    with _lock(root):
        it = new_item(load(root), title, brief, deps, parent, request_id, **extra)
        if it.get("already_queued"):
            return it
        counts = _append_many(root, [{"ev": "add", **it}])
        return {**it, "status": "todo", **({} if counts else {"to_confirm": WAITS})}


def put(root: Path, make) -> bool:
    """`make(q)` looks at the queue as it is now and gives the lines to add; both under one hold of the lock, in one write.
    False when they wait for `ccx q confirm`."""
    with _lock(root) as held:
        def check():
            if not held():
                raise RuntimeError("queue lock lost, run the command again")
        lines = make(load(root))
        return not lines or _append_many(root, lines, check)


def _waiting_twin(q: dict, want: dict) -> dict | None:
    """The piece `want` among what waits for `ccx q confirm`: the same request was sent before from a sandbox. The whole
    content is compared: whoever wrote another one there cannot keep a new piece out of the queue."""
    def body(it: dict) -> dict:
        return {k: v for k, v in it.items() if k not in ("ev", "ts", "id", "status")}
    twin = next((ev for ev in q.get("taken", {}).values() if ev.get("request_id") and body(ev) == body(want)), None)
    return twin and {**body(twin), "id": twin["id"], "status": "todo", "to_confirm": WAITS}


def _title(brief, size: int = 60) -> str:
    """The beginning of a brief, for a piece that was given no title; secrets are masked before the cut, not after."""
    from .transcript import redact_words
    return redact_words(str(brief)[:4000], commits=True)[:size]


def _budget(piece: str, raw):
    """A piece's own budget, as the plan has it. One that is no amount (nan, inf) would hold nothing."""
    try:
        if raw is None or not isinstance(raw, bool) and 0 <= float(raw) < float("inf"):
            return raw
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError(f"plan task {piece}: budget_usd = {str(raw)[:40]} is no amount: write a number of USD, 0 or more")


def new_item(q: dict, title: str, brief: str, deps=(), parent: str | None = None, request_id: str | None = None,
              piece_of: tuple[str, str, str] | None = None, once: bool = False, among=None, **extra) -> dict:
    """The next piece of the queue `q`, put into `q` and returned as the fields of its "add" row, not yet written: the
    caller holds the lock from before it loaded `q` until it has written all its new pieces at once (#1639). For a
    request asked before (see add()), the piece already there, with `already_queued`: nothing to write.
    `piece_of`: (the plan's request id and digest, this piece's id in the plan), given by add_plan.
    `once`: so is one that asks for the same as a piece still to be done; under a request id of its own only within the plan.
    `among`: only the pieces with these ids are looked at."""
    deps = [norm_id(d, q["items"]) for d in deps]           # `--dep 1` means q1
    typed_parent = parent
    parent = _parent_id(parent, q["items"])
    n = 1 + max((int(i[1:]) for i in q["items"] if i[1:].isdigit()), default=0)
    while f"q{n}" in q.get("taken", {}):                    # one that waits for `ccx q confirm` keeps its number
        n += 1
    depth = (q["items"][parent]["depth"] + 1) if parent in q["items"] else 0
    legacy = None
    if request_id is not None or piece_of:
        if piece_of:
            request_id, digest = f"{piece_of[0]}#{piece_of[2]}", piece_of[1]
        else:
            fields = {k: v for k, v in extra.items() if v is not None}
            digest = request_digest([title, brief, deps, parent, fields])
            if parent != typed_parent:
                # Before #2152 a shorthand parent was stored verbatim, at depth zero.
                legacy = request_digest([title, brief, deps, typed_parent, fields])
                if any(o.get("request_id") == request_id and o.get("request_digest") == legacy
                       for o in q["items"].values()):
                    digest = legacy
        extra = {**extra, "request_id": request_id, "request_digest": digest}
    it = {"id": f"q{n}", "title": title, "brief": brief, "deps": list(deps), "parent": parent, "depth": depth,
          **{k: v for k, v in extra.items() if v is not None}}
    if request_id is not None:
        old = _asked_before(q, request_id, digest) or _waiting_twin(q, it)
        if not old and legacy:
            old = _waiting_twin(q, {**it, "parent": typed_parent, "depth": 0, "request_digest": legacy})
        if old:
            q["items"].setdefault(old["id"], old)          # the next piece of the plan may wait for it
            return {**old, "already_queued": True}
    if once and (old := _twin(q, it, piece_of and f"{piece_of[0]}#", among)):
        return {**old, "already_queued": True, "twin": True}
    if unknown := [d for d in deps if d not in q["items"]]:
        raise ValueError(f"unknown dependencies: {', '.join(unknown)}")
    # A parent waits for all its parts. Check only new work, before publishing it even in memory.
    up, seen, required = parent, set(), set(deps)
    while required and up is not None:
        up = norm_id(up, q["items"])
        if up not in q["items"] or up in seen:
            break
        if up in required:
            raise ValueError(f"dependency cycle: {up} is an ancestor and already waits for this piece")
        seen.add(up)
        up = q["items"][up].get("parent")
    q["items"][it["id"]] = {"status": "todo", **it}
    return it


# what a second piece may differ in and still be the same work
NOT_THE_WORK = ("id", "ts", "ev", "status", "depth", "minutes", "budget_usd", "request_id", "request_digest", "mode_from", "to_confirm")


def _twin(q: dict, want: dict, plan: str | None, among=None) -> dict | None:
    """The piece that asks for the very same (title, words, check, files, what it waits for...) and will be done by itself or is
    at work: not a finished one, nor one that was stopped or waits for the lead. What waits for `ccx q confirm` may never count."""
    def work(it: dict) -> dict:
        fields = {k: v for k, v in it.items() if k in asked and v not in (None, [], "")}
        if isinstance(fields.get("deps"), list):
            fields["deps"] = sorted(map(str, fields["deps"]))
        if "parent" in fields:
            fields["parent"] = _parent_id(fields["parent"], q["items"])
        return fields
    asked = {*want, "to", "mode", "kind", "check", "check_from", "files", "uses", "parent", "deps", "from_branch", "from_ref"} - {*NOT_THE_WORK}
    mine = [] if want.get("request_id") and not plan else [q["items"][i] for i in (q["items"] if among is None else among)]
    return next((it for it in mine if (               # that plan was asked for once, however long ago
        str(it.get("request_id") or "").startswith(plan) if plan else it["status"] in ("todo", "doing", "split", "dep_blocked"))
        and work(it) == work(want)), None)


def open_question(item: dict) -> dict | None:
    # Older queues may retain an unanswered question after the piece was settled.
    # A fix with a broken link must stay blocked on its files even while it asks (#1179).
    if item.get("status") not in QUESTION_STATES and not (
            item.get("status") == "blocked" and item.get("tries_incomplete") is True):
        return None
    questions = item.get("questions")
    return questions[-1] if questions and "answer" not in questions[-1] else None


class StartRefused(Exception):
    """A batch lost permission to start this item. No attempt was made."""


class StartBlocked(StartRefused):
    """The piece has used up its money. Record just the stop instead of a dispatch."""

    def __init__(self, **fields):
        self.fields = {"status": "blocked", **fields}
        super().__init__(fields.get("summary") or "spending cap reached")


CAP_WAIT_S = 3.0        # well below what the queue's own lock is good for (_lock): it is held meanwhile, and the others wait


@contextmanager
def _cap_lock():
    """Serialize the last cap check and queue write with `ccx config set`, never with the work itself."""
    from . import oslock
    from .config import paths
    try:
        lock = oslock.take(paths().state / "settings.lock", CAP_WAIT_S,
                           lambda: LockBusy("ccx's settings are busy, check the spending cap and try again"))
    except oslock.Unlockable as exc:
        raise LockBusy(f"cannot lock ccx's settings to check the spending cap: {exc}") from exc
    try:
        yield
    finally:
        oslock.let_go(lock)


def update(root: Path, item_id: str, *, starting: bool = False, can_start=None, **fields) -> list[dict] | None:
    """At dispatch, recheck under the lock in case a question arrived after ready().
    A successful can_start may return the cap fields calculated under both locks instead of True.
    Return the latest answers to send, or None if the start was refused."""
    with _lock(root) as held, ExitStack() as locks:
        answers = None
        if starting:
            q = load(root)
            if can_start and item_id not in q["items"]:
                raise StartRefused("piece no longer in the queue")
            item = q["items"][item_id]
            if open_question(item):
                return None
            if can_start:
                locks.enter_context(_cap_lock())
                try:
                    allowed = can_start(q, item)
                except StartBlocked as stop:
                    if not held():
                        raise StartRefused("queue lock lost, run the batch again") from None
                    _append(root, {"ev": "update", "id": item_id, **stop.fields})
                    raise
                if not allowed:
                    raise StartRefused("needs approval")
                if isinstance(allowed, dict):
                    fields.update(allowed)
                if not held():
                    raise StartRefused("queue lock lost, run the batch again")
            answers = item.get("questions", [])
        _append(root, {"ev": "update", "id": item_id, **fields})
        return answers


class BudgetRaise(ValueError):
    """Report the limit seen under the lock, even if another writer changes it later."""

    def __init__(self, current: float | None):
        super().__init__("cannot raise the queue budget with --lower-only")
        self.current = current


def current_budget(root: Path) -> float | None:
    # load() tolerates damaged rows for display. They do not prove there is no limit.
    seen = _seen(root)
    try:
        return from_events(root, _that_count(seen, skip_damaged=False))["budget_usd"]
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValueError("cannot read the queue budget") from exc


def set_budget(root: Path, usd: float | None, lower_only: bool = False) -> None:
    """`lower_only`: never above the one that is there when it is written."""
    with _lock(root):
        if lower_only:
            current = current_budget(root)
            if usd is None or not math.isfinite(usd) or (current is not None and usd > current):
                raise BudgetRaise(current)
        _append(root, {"ev": "meta", "budget_usd": usd})


def set_meta(root: Path, key: str, make) -> tuple[dict, object]:
    """Write `make(the queue as it is now)` as the queue's own `key`, under its lock; None writes nothing.
    -> (that queue, what was written)."""
    with _lock(root):
        q = load(root)
        value = make(q)
        if value is not None:
            _append(root, {"ev": "meta", key: value})
        return q, value


def spent(q: dict) -> float:
    return round(sum(float(it.get("cost_usd") or 0) for it in q["items"].values()), 6)


def cost_open(q: dict) -> int:
    """How many pieces have a cost that is not (all) known (#1564)."""
    return sum(bool(it.get("cost_unknown")) for it in q["items"].values())


def spent_unknown(q: dict) -> dict:
    """What an answer adds after its `spent_usd` when some pieces' cost is not (all) known: how many, and null instead
    of a $0 that would read as free."""
    n = cost_open(q)
    return {**({} if spent(q) else {"spent_usd": None}), "spent_unknown_pieces": n} if n else {}


def awaiting_merge(it: dict) -> bool:
    """A verdict confirms the work. A prior merge can still leave a later repair in its worktree."""
    verified = it.get("verified_run")
    if it.get("status") != "done" or not it.get("worktree") or not verified:
        return False
    if it.get("merged"):
        return verified != it.get("run") and verified == it.get("verdict_run")
    return verified == it.get("run")


def settled_run(it: dict) -> str | None:
    """The run a piece was settled with. Older queues may only name the original run."""
    return it.get("verdict_run") or it.get("run")


def verdict_binding(it: dict, run: str) -> dict:
    """A new delivery starts without its own merge, even when its first verdict is a no.
    Changing the verdict on the same delivery preserves any hand confirmation."""
    fields = {"verdict_run": run}
    if it.get("merged") and it.get("worktree") and run != settled_run(it):
        fields["verified_run"] = run
    return fields


def verdict_fields(it: dict, ok: bool) -> dict:
    """The exact q done update, apart from a merge that must be checked in Git."""
    fields = {"status": "done" if ok else "failed", "verdict": ok}
    if ok and it.get("tries_incomplete") is True:
        fields["tries_incomplete"] = False
    if it.get("why"):
        fields["why"] = None  # your verdict settles why it was stuck (#1053)
    if it.get("run"):
        fields.update(verdict_binding(it, it.get("latest_run") or it["run"]))
    if it["status"] == "unverified" and ok:
        fields["verified_run"] = it.get("run")
    return fields


def accepted(it: dict, gate: bool = False, q: dict | None = None) -> bool:
    """Does a finished item release the items that wait on it? Done, and, when its work sits in a worktree (not in
    the project folder, so a dependent started now would not see it), merged, or under `q run --gate` accepted by
    the lead (`ccx q done <id> --ok 1`). A split item (q given) releases
    them when every part does: its parts' work may sit in worktrees too."""
    if it.get("status") != "done" or it.get("rejected") or awaiting_merge(it):
        return False
    if it.get("worktree") and repair_to_judge(it):
        return False
    judged_run, latest = settled_run(it), it.get("latest_run")
    if it.get("verdict") is False and judged_run and latest in (None, judged_run):
        return False
    if gate and (it.get("newer_run") or it.get("verdict") is True and latest not in (None, judged_run)):
        return False                             # that yes was to an older run than the one the piece is now
    kids = children(q, it["id"]) if q else []
    if kids:
        return all(accepted(k, gate, q) for k in kids)
    return it.get("verdict") is True if (gate or it.get("worktree")) else True


def repair_to_judge(it: dict) -> str | None:
    """The repair still needing a verdict, or confirmation of its hand merge after the original landed."""
    if it.get("status") != "done" or it.get("rejected"):
        return None
    # Older queues can still say yes to the original when only a resume's record has the no.
    new = it.get("latest_run")
    if new and new != settled_run(it) and (it.get("verdict") is not None or it.get("worktree")):
        return new
    if it.get("merged") and it.get("verdict") is True and awaiting_merge(it):
        return it["verdict_run"]
    return None


def run_that_counts(it: dict) -> str | None:
    """The run whose evidence speaks for a piece: after a rejection the newer one, and where nobody said yes or no yet, the
    one in which its work went on last."""
    return it.get("latest_run") or it.get("verdict") is None and it.get("newer_run") or it.get("run")


def why_not_tested(p, it: dict) -> str:
    """The same in a few words, for one that `not_tested` names."""
    from . import ledger
    from .assessment import missed_by_script
    from .wholejob import whole
    try:
        why = missed_by_script(whole(p, ledger.load_run(p, run_that_counts(it))))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        why = ""
    return why or "its check passes without its change too"


def not_tested(p, it: dict) -> str:
    """assessment.not_verified for a finished piece that nobody accepted and that is not merged yet, "" for any other: its check
    misses its change. What builds on such a piece goes on all the same. `it`: marked by `judged`."""
    from . import ledger
    from .assessment import not_verified
    from .wholejob import whole
    if it.get("status") != "done" or it.get("verdict") is True or it.get("merged") or it.get("rejected") or not it.get("run"):
        return ""
    try:
        return not_verified(whole(p, ledger.load_run(p, run_that_counts(it))))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):     # a damaged record
        return ""


def yes_is_older(it: dict) -> str | None:
    """The run in which the work went on after the one that has the yes (#2322); None when there is no such run."""
    return it.get("newer_run") if it.get("verdict") is True and not it.get("rejected") else None


def how_to_take(it: dict) -> list[str]:
    """The commands by which the person takes a finished piece that nobody judged yet: work that went on in a newer run is judged
    there first; then one on a branch of its own is landed, one in the project folder is judged. `it`: marked by `judged`."""
    new = it.get("newer_run") if it.get("verdict") is None and not it.get("latest_run") else None
    return ([f"ccx verify {new} --ok 1"] if new else []) + (
        [f"ccx q accept {it['id']}"] if it.get("worktree") else [] if new else [f"ccx q done {it['id']} --ok 1"])


def look_again(it: dict) -> str:
    """What to do about a piece that went on in a run nobody looked at (`newer_run`, see judged). Its yes stays with the run that
    it was given to (#2296, #2322)."""
    from .lang import say
    return say("hint_queue_newer_run" + ("_yes" if it.get("verdict") is True else ""), run=settled_run(it), new=it["newer_run"]) + (
        say("hint_queue_repair_land", id=it["id"]) if it.get("worktree") else "")


def newer_runs(p, q: dict, rows=None, recs=None) -> dict[str, str]:
    """Piece -> the run in which its work went on after the yes, by the same rule as `ccx q ls`. For a page: `q` is not marked.
    `rows`, `recs`: the ledger and the run records that it has read already."""
    yes = {i: dict(it) for i, it in q["items"].items() if it.get("verdict") is True and it.get("status") == "done"}
    try:
        return {i: run for i, it in judged(p, {"items": yes}, rows=rows, recs=recs)["items"].items() if (run := yes_is_older(it))} if yes else {}
    except (OSError, ValueError, RecursionError):
        return {}


def yes_to_older_runs(p, root: Path, ids) -> dict:
    """What the answer to a yes adds when the work had gone on already in a run that nobody looked at (#2296). {} where that
    cannot be read now: the yes is written, and the list says it."""
    try:
        items = [it for i, it in judged(p, load(root))["items"].items() if i in ids and yes_is_older(it)]
    except (OSError, ValueError):
        return {}
    return {"not_looked_at": {"ids": [it["id"] for it in items], "why": "; ".join(
        f"the yes to {it['id']} is written down for run {settled_run(it)}; its work went on in {it['newer_run']}" for it in items),
        "next": ". ".join(look_again(it) for it in items)}} if items else {}


def merged_repair_hint(it: dict, run: str, *, by_run: bool = False) -> tuple[str, dict]:
    """The CLI and page give the same steps for a piece ccx already merged once. A repair that has its yes lands with
    `ccx q accept`, while its worktree is there (#1649)."""
    branch = f" {it['branch']}" if it.get("branch") else ""
    confirm = f"ccx verify {run} --ok 1" if by_run else f"ccx q done {it['id']} --ok 1"
    words = {"run": run, "confirm": confirm, "branch": branch}
    if awaiting_merge(it) and it["verdict_run"] == run and Path(it["worktree"]).exists():
        return "hint_queue_repair_accept", {**words, "id": it["id"], "confirm": f"ccx q done {it['id']} --ok 1"}
    return "hint_queue_repair_merged", words


def repair_by_hand(it: dict, run: str) -> str:
    """The steps for a repair of a merged piece that `ccx q accept` cannot land."""
    from .lang import say
    _, words = merged_repair_hint({**it, "verified_run": None}, run)
    return say("hint_queue_repair_merged", **words)


def repair_next(it: dict, run: str | None = None, *, by_run: bool = False) -> str:
    """What to do about it. ccx merges a piece once: what the repair changed after that merge is for the lead to merge.
    Keep a verify receipt's confirmation tied to the named repair. One still in its worktree is landed after
    the yes; what waits on it waits for that."""
    from .lang import say
    run = run or repair_to_judge(it)
    if it.get("merged"):
        key, words = merged_repair_hint(it, run, by_run=by_run)
        return say(key, **words)
    return say("hint_queue_repair", run=run, id=it["id"]) + (
        say("hint_queue_repair_land", id=it["id"]) if it.get("worktree") else "")


def _hold_redo(q: dict, it: dict, run: str, detail: str) -> None:
    """#2303: hold all downstream work, even through an already accepted piece. Only a pending branch
    can still supply evidence via q accept --check, so leave that piece itself open to the joint check."""
    from .lang import current, say
    lang = current()
    pending = it.get("worktree") and not it.get("merged") and not accepted(it)
    if pending:
        action = say("hint_queue_redo_joint", lang=lang, id=it["id"])
    elif it.get("merged"):
        action = repair_next(it, run)
    else:
        action = say("hint_queue_redo_verify", lang=lang, run=run)
    reason = detail or say("hint_queue_redo_missing", lang=lang)
    explanation = say("hint_queue_redo_hold", lang=lang, run=run, action=action, reason=reason)
    if not pending:
        it["rejected"] = explanation
    # Only the details view may name a program from the task directory or quote a check's output.
    notice = explanation
    if detail:
        notice = (say("hint_queue_redo_weak_merged", lang=lang) if it.get("merged")
                  else say("hint_queue_redo_weak", lang=lang))
    q.setdefault("unverified_redos", {})[it["id"]] = {"why": explanation, "notice": notice}


def built_on(it: dict) -> list[str]:
    """The pieces whose branches this one started from although nobody had accepted them yet (ccx/handon.py), those of what it has in
    its copy now: one that begins again starts from what is there then."""
    here = it.get("status") not in ("todo", "dep_blocked") or it.get("resume") and it.get("worktree")
    return [b["id"] for b in it.get("built_on") or ()] if here else []


def _comes_with(q: dict, it: dict) -> tuple:
    """The finished pieces that this one starts from, whether they are accepted or not: marked by handon.mark, in memory only."""
    return (q.get("starts") or {}).get(it.get("id"), {}).get("on", ())


def _let(it: dict, gate: bool, q: dict, on) -> bool:
    """accepted, or one of `on`; for one that was split, each of its parts."""
    kids = children(q, it["id"]) if it and on else []
    return accepted(it, gate, q) or it.get("id") in on or bool(kids) and it["status"] == "done" and not it.get("rejected") and all(
        _let(k, gate, q, on) for k in kids)


def accepted_with(q: dict, i: str, coming) -> bool:
    """Is piece `i` accepted once those in `coming` are?"""
    return _let(q["items"][i], False, q, coming)


def _unaccepted(it: dict, gate: bool, q: dict) -> list[dict]:
    """The finished pieces behind `it` (it, or its parts) that still wait for the lead's verdict."""
    kids = children(q, it["id"])
    if kids and not it.get("rejected"):
        return [x for k in kids for x in _unaccepted(k, gate, q)]
    return [] if accepted(it, gate, q) else [it]


def held_by(q: dict, it: dict, gate: bool = False) -> list[str]:
    """Items that name a common file (task-split `files`) never run side by side, and one never starts from code
    that lacks the other's change: it waits while the other runs, while the other is finished but not accepted
    (its work still in a worktree), while the other is `blocked` with why "partial" (only part of it is done; the
    rest is the lead's to settle, #1079) or was stopped in the middle, or while the other is earlier in the queue and
    still todo. A failed or otherwise blocked other does not hold it. Items without `files` are never held (as before).
    #1259: items that name a common resource (`uses`: a port, a database) never run side by side either, but only
    while the other one runs (or is earlier in the queue and still todo): its finished work is no reason to wait."""
    if not (it.get("files") or it.get("uses")):
        return []
    out, line, on = [], in_line(q), _comes_with(q, it)
    for j in q["order"]:
        o = q["items"][j]
        if j == it["id"] or j in on or it["id"] in built_on(o):      # what was built on this one waits for it, not it for that
            continue
        st, first = o["status"], line[j] < line.get(it["id"], 0)
        if overlaps(it, o, q.get("root")):
            if (st in ("doing", "unverified") or (st == "done" and not accepted(o, gate, q)) or (first and st == "todo")
                    or (st == "blocked" and (o.get("why") in ("partial", STOPPED) or open_question(o)))):
                out.append(j)
        elif (st == "doing" or (first and st == "todo")) and shared_uses(it, o, q.get("root")):
            out.append(j)
    return out


@dataclass(frozen=True)
class DecisionRuns:
    """The runs to lock, and the particular run whose verdict the piece uses (#1414)."""
    ids: frozenset[str]
    target: str
    verdict: dict | None
    error: str | None
    aside: dict | None = None           # `ccx verify --dismiss`, of the `run` named in it: an accept goes over one from before it, not one given meanwhile
    last: str | None = None             # the run in which the work went on last, after the one that the verdict is about


def judge_runs(p, q: dict, ids, *, dry_run=False) -> dict[str, DecisionRuns]:
    """Annotate only the named items, using the same rule for q done and ordinary q accept."""
    relevant = {i: q["items"][i] for i in ids if i in q["items"]}
    runs: dict[str, DecisionRuns] = {}
    judged(p, {"items": relevant}, also=relevant, decision_runs=runs, dry_run=dry_run)
    return runs


class ResumeNotStarted(ValueError):
    """The parent lock failed before publication of this queue resume."""

    def __init__(self, parent, child, message):
        super().__init__(message)
        self.parent, self.child = parent, child


def note_resume(p, parent: str, child: str, *, publish=None) -> None:
    """Publish a queue resume and its parent link together, or backfill a confirmed older link."""
    from . import ledger
    from .printed import _is_run_id

    if not _is_run_id(parent) or not _is_run_id(child):
        raise ValueError("cannot record an invalid resume identifier")
    # A decision can lock the parent before it knows the child exists. Take that same
    # lock before archive.start_resumed takes the archive lock, as verify_locked does.
    with ExitStack() as stack:
        try:
            stack.enter_context(ledger.verdict_lock(p, parent))
        except ValueError as exc:
            if publish is None:
                raise
            raise ResumeNotStarted(parent, child, str(exc)) from exc
        if publish is not None:
            publish()
        try:
            (p.runs / parent / f"q-resume.{child}").touch(exist_ok=False)
        except FileExistsError:
            pass  # immutable, including when two readers identify the same older resume


@contextmanager
def decision_lock(p, root: Path, runs):
    """Take verdict locks in a fixed order, then the queue lock, for the last read and write only."""
    from . import ledger
    from .printed import _is_run_id

    def check():
        if not held():
            raise RuntimeError("queue lock lost")

    with ExitStack() as stack:
        for rid in sorted(runs):
            if not _is_run_id(rid):
                raise ValueError("cannot recheck an invalid run identifier")
            stack.enter_context(ledger.verdict_lock(p, rid))
        held = stack.enter_context(_lock(root))
        yield check


def judged(p, q: dict, also=(), *, decision_runs: dict[str, DecisionRuns] | None = None, dry_run=False,
           only=None, rows=None, recs=None) -> dict:
    """#1224: read what was said about each done item's run and mark q (from load(); in memory only, never written).

    `rejected` (a done item): why nothing may build on it, with what to do. The newest run of the piece (the item's
    run, or a later `ccx resume` of it) is one the person or the lead said is wrong, or it redoes such a run and has
    not passed (assessment.why_stop). A write must also have evidence of its own to release other pieces.
    ccx's own soft verdicts never count.
    `latest_run`: the newer run whose verdict counts after a rejection, or the one that went on where the first gave no result. An explicit queue decision on a
    resume stays with it even when approving it cleared the only rejection.
    `no_result_in`: that first one, where a word on the piece is therefore to `latest_run` (queuerules.finish_done says so).
    `newer_run`: the work went on (`ccx resume`) after the run that the verdict is about, and nobody said that this last run
    is right, also while it is still at work: that yes was not to what the piece is now (#2296, #2322).
    `unverified_redos`: holds on downstream work, with a short reason safe for a batch notice. An outstanding
    worktree can still supply its own evidence at merge time. Returns q.

    Normally reads the ledger and each done item's run record, looking for redos only after a rejection, or when the
    ledger or a link that a resume left (note_resume) names one.
    Explicit decisions (also) include unfinished pieces and look for rejections in the run records
    even if the ledger append failed. Ordinary accept, q done and its preview must agree on the latest run.
    For a decision, report the runs we could confirm per piece, even before a rejection. This lets the
    caller detect a lost resume on a later read and lock just the runs involved in each decision. Check their
    records too: a verdict can be saved before its ledger entry (#1414).
    `only`: mark no other pieces. `rows`, `recs`: the ledger and the records by run, where the caller has them already."""
    from . import ledger, notin
    from .assessment import MUTUAL, assess, check_not_counted, unverified_write, why_stop
    from .wholejob import only_an_answer, said as said_of, whole, work_in

    also = set(also)
    items = {i: it for i, it in q["items"].items() if it.get("run") and (only is None or i in only) and (it.get("status") == "done" or i in also)}
    if not items:
        return q
    deciding = bool(also) or decision_runs is not None
    rec = _records(p, confirm=deciding, known=recs)
    locations = {} if deciding else None
    resumed: dict[str | None, list[str]] = {}
    said, labels = _ledger_says(p, locations, resumed, rows)

    def parent_run(r):
        """The run this one redoes: not one it only shares a session with for a new piece (`continued`)."""
        up = (r or {}).get("resumed_from")
        return up if isinstance(up, str) and not r.get("continued") else None

    def redoes(run_id, first, missing=None):
        """Is run_id a redo of `first`, directly or through other redos?"""
        seen: set = set()
        while run_id and run_id not in seen and len(seen) < 50:
            seen.add(run_id)
            record = rec(run_id)
            if record is None and missing is not None and _not_older(run_id, first):
                missing.add(run_id)
            run_id = parent_run(record)
            if run_id == first:
                return True
        return False

    unbooked: list | None = None          # runs without a ledger row yet (still running), listed once, if at all

    def redos(item_id, first, linked):
        nonlocal unbooked
        if unbooked is None:
            unbooked = [d.name for d in (p.runs.iterdir() if p.runs.exists() else [])
                        if d.name not in labels and not (d / "final.row").exists()]
        label = f"q:{item_id}"
        mine = [r for r in labels if labels[r] == label]
        found, missing, cut_off = [], set(), []
        cwd = (rec(first) or {}).get("cwd")
        for r in {*mine, *unbooked, *linked, *(r for r in resumed.get(cwd, ()) if goes_on(r, item_id))}:
            if r == first or not _not_older(r, first):
                continue
            # A resume keeps the label and cwd. Either its row or a readable child can
            # identify an unreadable link. A q1 in a different project cannot.
            record = rec(r) or {}
            if label != (its := str(record.get("label") or "")) and its.startswith("q:"):
                continue                             # another piece, that went on in the same session
            same = cwd and locations is not None and (
                locations.get(r) == cwd or (record.get("label") == label and record.get("cwd") == cwd))
            gap: set[str] = set()
            if redoes(r, first, gap):
                ts = record.get("ts")
                found.append((float(ts) if isinstance(ts, (int, float)) else 0.0, r))
            elif gap and same:
                missing |= gap
            if gap and (its == label or r in linked or r in resumed.get(cwd, ())) and record.get("cwd") == cwd:
                cut_off.append(r)
        return found, min(missing, default=None), cut_off

    def latest(first, found):
        if not found:
            return first
        ups = {parent_run(rec(r)) for _, r in found}       # same time: the run nothing else redid is the later one
        return max(found, key=lambda x: (x[0], x[1] not in ups, x[1]))[1]

    def at(run_id):
        ts = (rec(run_id) or {}).get("ts")
        return float(ts) if isinstance(ts, (int, float)) else 0.0

    def last_after(judged_run, first, did, ids):
        """The last run that went on with the work after the judged one. Not one that ended before its AI was asked anything,
        or that left no change and was put aside or did nothing else either (a question); one whose record is there and cannot be read may be such a run."""
        later = [(ts, r) for ts, r in did if r != judged_run and not redoes(judged_run, r)
                 and (redoes(r, judged_run) or _not_older(r, judged_run) and ts > at(judged_run))
                 and (rec(r).get("state") == "running" or not ledger.never_sent(rec(r)))
                 and not ((notin.aside(rec(r)) or rec(r).get("kind") == "no_changes" and it["status"] != "doing")
                          and not notin.stands(p.runs / r, rec(r)))]
        lost = next((c for c in sorted(_resumes(p, ids)) if c not in ids and _not_older(c, judged_run) and not rec(c)
                     and ledger.look_record(p.runs / c / "run.json")[1] != ledger.MISSING), None)
        return lost or (latest(first, later) if later else None)

    def gave_nothing(run_id, it):
        """Is there nothing in this first run that a yes can be for? It was to change files, its AI said itself that it could not, or
        said nothing, no file changed as far as git can tell, and nobody judged it. Not known, or a noted try before it: no."""
        r, snap = rec(run_id) or {}, notin.snapshot(p.runs / run_id)
        after, said = snap.get("after"), r.get("result")
        told = said.get("status") if isinstance(said, dict) else None
        return (r.get("mode") == "write" and r.get("state") != "running" and r.get("diffstat") == "no changes" and said_of(r) is None
                and told in (None, "blocked", "failed") and not r.get("plain_reply")
                and isinstance(after, dict) and isinstance(after.get("untracked"), list) and bool(snap.get("head")) and after.get("head") == snap["head"]
                and notin.not_ccx(after.get("untracked")) == notin.not_ccx(snap.get("untracked"))
                and all(t.get("run") == run_id for t in it.get("tries") or ()))

    def goes_on(run_id, item_id):
        """Can this run, that went on with an earlier one, be the work of that piece? Also under another label (#2322). Not for
        the row of a run that was not queued: which later run speaks for that one is for ccx/adopt.py to say."""
        its = labels.get(run_id, "")
        return its == f"q:{item_id}" or not its.startswith("q:") and not items[item_id].get("adopted")

    def lost_resume(first, ids):
        """Links can stop a decision, never supply a verdict or establish a target on their own."""
        from .printed import _is_run_id
        linked = set()
        for parent in sorted(ids):
            if not _is_run_id(parent):
                return parent
            for path in (p.runs / parent).iterdir():
                if path.name.startswith("q-resume."):
                    child = path.name.removeprefix("q-resume.")
                    if child not in ids or parent_run(rec(child)) != parent:
                        return child or parent
                    linked.add(child)
        # Only a row with this piece's label AND cwd can flag a missing record in redos().
        # Preserve every other confirmed edge across a preview, lock acquisition and a later command.
        if not dry_run:
            cwd = rec(first).get("cwd")
            for child in sorted(ids - {first} - linked):
                if not cwd or locations.get(child) != cwd:
                    note_resume(p, parent_run(rec(child)), child)
        return None

    for item_id, it in items.items():
        first = it["run"]
        bound = it.get("verdict_run", first)
        # A yes on an older run can be recorded without lifting the queue's rejection (not_updated).
        rejected = (it.get("verdict") is False or assess(rec(first))["decision"] == "rejected"
                    or any(redoes(r, first) for r in _later_said_no(said, labels, item_id, first)))
        judged_run = bound if isinstance(bound, str) else first
        known = {first, judged_run}
        linked = {r for r in _resumes(p, known) if goes_on(r, item_id)}
        went_on = bool(linked - known) or any(r not in known and goes_on(r, item_id) and _not_older(r, first)
                                              for r in resumed.get((rec(first) or {}).get("cwd"), ()))
        if not rejected and not went_on and bound == first and decision_runs is None and item_id not in also:
            continue
        found, missing, cut_off = redos(item_id, first, linked)
        work = work_in(p, rec(first), (rec(r) for _, r in found))
        did = [x for x in found if not only_an_answer(rec(x[1]), work)]
        rejected = rejected or any(assess(rec(r))["decision"] == "rejected" for _, r in did)
        ids = frozenset(r for _, r in found) | {first}
        if not isinstance(bound, str) or bound not in ids:
            missing = bound or first
            bound = first
        new = latest(first, did) if rejected else bound
        last_run = last_after(judged_run, first, did, ids) or max(     # or one behind a record that is gone
            (r for r in cut_off if r != judged_run and _not_older(r, judged_run)), default=None)
        if (last_run and deciding and it.get("verdict") is None and (rec(last_run) or {}).get("state", "running") != "running"
                and (it["status"] == "doing" or it["status"] in ("todo", "failed", "blocked") and gave_nothing(first, it)
                     and [r for _, r in did if not ledger.never_sent(rec(r))] == [last_run])):
            new = last_run                       # the only result there is to look at is of the run that went on
            if said_of(rec(first) or {}) is None:
                it["no_result_in"] = first
        if decision_runs is not None or item_id in also:
            if not rec(first):
                missing = first
            if not missing:
                try:
                    missing = lost_resume(first, ids)
                except (OSError, ValueError):
                    missing = first
            error = f"cannot confirm run {missing} for {item_id}, check its record and retry" if missing else None
            if decision_runs is not None:
                mine = [x for _, r in sorted(did, reverse=True) if (x := rec(r)) and (said_of(x) or notin.stands(p.runs / r, x))]
                out = notin.put_aside(x for x in (*mine, rec(first)) if x)         # not a leftover that changed nothing
                aside = {**notin.aside(out), "run": out.get("run_id")} if out else None
                decision_runs[item_id] = DecisionRuns(ids, new, (rec(new) or {}).get("verdict"), error, aside, last_run)
            elif error:  # q done preview
                raise ValueError(error)
        if new != first:
            it["latest_run"] = new
        # A repair of a merged piece lands by the yes to the piece: one that is only in the run's own record would lose it.
        seen = last_run and said_of(rec(last_run) or {}) is True and (
            not it.get("merged") or last_run in cut_off or not Path(it.get("worktree") or "?").exists()
            or notin.merged(p.runs / last_run) or at(last_run) < _merged_at(p, first))     # an older ccx: the merge had it
        if last_run and last_run != new and it.get("verdict") is not False and not seen:
            it["newer_run"] = last_run
        if not rejected or it["status"] != "done":
            continue
        last = whole(p, rec(new))
        said_now, by = assess(last), (last or {}).get("work_run") or new
        if said_now["decision"] == "rejected":
            it["rejected"] = (f"you rejected this run (`ccx verify {by} --ok 0`): send it back "
                              f"(`ccx resume {new} --brief-file FILE`) or verify it ok first")
        elif new != first:
            why = why_stop(said_now, ok=_run_ok(last))
            if not why and said_now["review"] == "mutual" and said_now["decision"] != "accepted":
                why = f"only {MUTUAL}"           # as for one never rejected (verdicts.how_it_ended): the person decides
            if not why and unverified_write(last):
                _hold_redo(q, it, new, check_not_counted(last))
            elif why:
                why = why.replace("the previous step's", "its").replace("the previous step", "it")
                it["rejected"] = (f"an earlier run of it was rejected and the newer run {new} has not passed ({why}): "
                                  f"wait for it or go on with `ccx resume {new} --brief-file FILE`; once you checked the "
                                  f"work, `ccx verify {new} --ok 1`")
    return q


def _records(p, *, confirm=False, known=None):
    """run id -> its record (None when missing or unreadable), each read once. `known`: those the caller has read already."""
    from . import ledger
    cache: dict = dict(known or {})

    def rec(run_id):
        if run_id not in cache:
            try:
                got = ledger.load_run(p, run_id)
                if not isinstance(got, dict) or (confirm and got.get("run_id") != run_id):
                    got = None
                cache[run_id] = got
            except (OSError, ValueError):
                cache[run_id] = None
        return cache[run_id]
    return rec


def _resumes(p, runs) -> set[str]:
    """The runs that went on with these, one after the other, as the links beside them say (note_resume). Reads their folders,
    no record."""
    from .printed import is_run_id
    out, todo = set(), list(runs)
    while todo:
        try:
            more = {c for f in (p.runs / todo.pop()).glob("q-resume.*") if is_run_id(c := f.name.removeprefix("q-resume."))} - out
        except (OSError, ValueError):
            continue
        out |= more
        todo += more
    return out


def _ledger_says(p, locations=None, resumed=None, rows=None) -> tuple[dict, dict]:
    """Last explicit verdicts and run labels by ID. For decisions, collect working directories in the same read.
    `resumed`: gets the runs that went on with an earlier one, by the folder they worked in."""
    from . import ledger
    said: dict = {}
    labels: dict = {}
    for row in ledger.rows(p) if rows is None else rows:
        run_id = row.get("run_id")
        if not isinstance(run_id, str):
            continue
        if row.get("type") == "verify" and not row.get("soft"):
            said[run_id] = row.get("ok")
        elif not row.get("type"):
            labels[run_id] = str(row.get("label") or "")
            if resumed is not None and row.get("resume_chain"):
                resumed.setdefault(row.get("cwd") if isinstance(row.get("cwd"), str) else None, []).append(run_id)
            if locations is not None and labels[run_id].startswith("q:"):
                locations[run_id] = row.get("cwd")
    return said, labels


def _not_older(run_id: str, than: str) -> bool:
    """Run ids start with the second they were made in (ledger.new_run_id): a redo is never from before its run."""
    return run_id[:15] >= than[:15]


def _merged_at(p, run_id: str) -> float:
    """When ccx merged the work of this run, 0 when it did not or that cannot be read."""
    from .jsonfile import read_json
    row, _ = read_json(p.runs / run_id / "merge.json")
    ts = row.get("ts") if isinstance(row, dict) else None
    return float(ts) if isinstance(ts, (int, float)) else 0.0


def _later_said_no(said: dict, labels: dict, item_id: str, first: str) -> list[str]:
    """The rejected runs that could be a redo of the item's run: not older, and labelled for it (`ccx resume` keeps
    the label) or without a row."""
    return [r for r, ok in said.items() if ok is False and r != first and _not_older(r, first)
            and labels.get(r, f"q:{item_id}") == f"q:{item_id}"]


def _maybe_rejected(p, q: dict) -> bool:
    """Could judged() mark anything? Check the queue and ledger without reading run records."""
    items = [(i, it["run"]) for i, it in q["items"].items() if it.get("run") and it.get("status") == "done"]
    if not items:
        return False
    said, labels = _ledger_says(p)
    return any(q["items"][i].get("verdict") is False or said.get(run) is False or _later_said_no(said, labels, i, run)
               for i, run in items)


def _run_ok(record: dict) -> bool:
    """The `ok` of the run's receipt, as receipt.compact gives it (why_stop asks for it)."""
    from .assessment import receipt_ok
    try:
        return receipt_ok(record)
    except (KeyError, TypeError, AttributeError):
        return False


def rejection(q: dict, item_id: str, *, notice: bool = False) -> str | None:
    """What stops work downstream of this item. A batch notice must not quote the check."""
    if redo := q.get("unverified_redos", {}).get(item_id):
        return redo["notice" if notice else "why"]
    return q["items"][item_id].get("rejected")


def rejected_behind(q: dict, item_id: str) -> list[str]:
    """#1224: rejected pieces and unverified redos that item_id builds on: what it waits for, directly or through
    others, the parts of those, and what the piece it was split from waits for."""
    if not q.get("unverified_redos") and not any(it.get("rejected") for it in q["items"].values()):
        return []
    deps = prerequisites(q, item_id)
    return [i for i in q["order"] if i in deps and rejection(q, i)]


def given_up(it: dict | None) -> bool:
    """Somebody said that this piece is not to be: nothing comes of it any more unless it is taken up anew."""
    return not it or it.get("status") == "failed" and it.get("verdict") is False


def waits_for(q: dict, it: dict) -> list[str]:
    """What this piece names and was built on, then what the piece it was split from names, and so on up. One that is still to go on
    does not wait for what was given up under it: it begins again without (handon.outdated)."""
    items, up, chain = q["items"], it.get("parent"), {it.get("id")}
    under = [i for i in built_on(it) if it.get("status") not in ("todo", "dep_blocked") or not given_up(items.get(i))]
    out = [*(it.get("deps") or []), *under]
    while up in items and up not in chain:
        chain.add(up)
        out += items[up].get("deps") or []
        up = items[up].get("parent")
    return [d for d in dict.fromkeys(out) if d != it.get("id")]                 # `q add --parent` takes any id


def _pending_repairs(q: dict) -> list[str]:
    """#2303: indirect readers wait for the same repair as direct ones, even after a no via q done."""
    def pending(it):
        # q done --ok 0 leaves a failed piece, outside judged()'s scan of completed work. One that never got done was
        # given up: nothing was built on it, and whoever did the next piece without it does not wait for it.
        if it.get("status") == "failed" and it.get("verdict") is False:
            return it["id"] in q.get("taken_back", {})
        latest = it.get("latest_run") or it.get("verdict_run")
        return it.get("worktree") and latest not in (None, it.get("run")) and not accepted(it)

    return [i for i, it in q["items"].items() if pending(it)]


def _dispatch_deps(q: dict, it: dict, repairs: list[str]) -> list[str]:
    """A finished middle piece can predate a repair. Wait for its files too, without extending --gate."""
    deps = waits_for(q, it)
    if deps and repairs:
        deps.extend(i for i in repairs if i not in deps and i in _behind(q, it["id"], i))
    return deps


def _behind(q: dict, item_id: str, repair: str) -> set[str]:
    """prerequisites, but not past a piece that somebody judged right after `repair` was judged wrong with `q done`: that
    yes was given knowing it, to the run that the piece still is."""
    since, items = q.get("taken_back", {}).get(repair), q["items"]
    return prerequisites(q, item_id, () if since is None else {
        i for i, n in q.get("judged_ok", {}).items()
        if n > since and items[i].get("latest_run") in (None, settled_run(items[i]))})


def not_accepted(q: dict, it: dict, gate: bool = False, *, repairs: list[str] | None = None) -> list[str]:
    """What this piece still waits for."""
    deps = _dispatch_deps(q, it, _pending_repairs(q) if repairs is None else repairs)
    on = _comes_with(q, it)
    return [d for d in deps if not _let(q["items"].get(d, {}), gate, q, on)]


def prerequisites(q: dict, item_id: str, settled=()) -> set[str]:
    """Dependencies of this piece, including split parts and inherited dependencies; nothing behind one of `settled`."""
    items = q["items"]
    seen, todo = {item_id}, [item_id]
    while todo:
        x = todo.pop()
        if x in settled and x != item_id:
            continue
        nxt = waits_for(q, items.get(x) or {})
        if x != item_id:
            nxt += [k["id"] for k in children(q, x)]
        for d in nxt:
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen - {item_id}


def in_line(q: dict) -> dict[str, int]:
    """Each piece's place in the line for a file or a port: as they were added, but none before what it waits for, and the
    parts of a split piece where that one stood. Waiting only for who is earlier in one line, no two wait for each other."""
    items, kids, line, seen = q["items"], {}, {}, set()
    for i in q["order"]:
        kids.setdefault(items[i].get("parent"), []).append(i)

    def before(x: str) -> list[str]:
        out, todo = [], [*waits_for(q, items[x]), *(kids.get(x, []) if items[x]["status"] == "split" else [])]
        for d in todo:                          # with the parts of each, and theirs
            if d in items and d not in out:
                out.append(d)
                todo += kids.get(d, [])
        return out
    for top in q["order"]:
        stack = [top]
        while stack:
            x = stack[-1]
            if x in seen:
                line.setdefault(stack.pop(), len(line))
            else:
                seen.add(x)
                stack += [d for d in reversed(before(x)) if d not in seen]
    return line


def failure_limit(cfg: dict) -> int:
    limit = cfg.get("defaults", {}).get("queue_failure_limit", 3)
    if type(limit) is not int or limit < 1:
        raise ValueError("defaults.queue_failure_limit must be a positive integer")
    return limit


def outcome(it: dict, status: str, cfg: dict) -> dict:
    """The attempt still reports failed. Only the next queue invocation may try it again."""
    if status == "failed":
        failures = it.get("failures", 0) + 1
        return {"failures": failures, "status": "failed" if failures >= failure_limit(cfg) else "todo"}
    return {"status": status, **({"failures": 0} if status in ("done", "unverified") else {})}  # #1339: it ran to the end


def is_stopped(it: dict | None) -> bool:
    """Its run was ended with `ccx stop`: no `q run` or `q resume` starts it, only `ccx q run --retry ID`."""
    return bool(it) and it.get("status") == "blocked" and it.get("why") == STOPPED


def token_stop(hit: dict) -> bool:
    """Older queue entries kept only the formatted token amounts. Never infer a new limit from that text."""
    return not hit.get("day") and "usd" not in hit and (
        "tokens" in hit or str(hit.get("said")).endswith(" tokens)"))


def ready(q: dict, gate: bool = False) -> list[dict]:
    items = q["items"]
    repairs = _pending_repairs(q)
    return [items[i] for i in q["order"] if items[i]["status"] == "todo"
            and not open_question(items[i])
            and not not_accepted(q, items[i], gate, repairs=repairs)
            and not held_by(q, items[i], gate) and not rejected_behind(q, i)]


def waiting(q: dict, gate: bool = False) -> list[dict]:
    """Todo items whose dependencies are all done but not yet accepted (see accepted), or that share a file with a
    finished piece not yet accepted or a partial one (see held_by): they wait on the lead. `partial` names, among
    `on`, the pieces that are only part done (settle one with `ccx q done <id> --ok 1`, or run it again)."""
    items = q["items"]
    repairs = _pending_repairs(q)
    out = []
    for i in q["order"]:
        it = items[i]
        if it["status"] != "todo":
            continue
        deps, own = [items.get(d, {}) for d in _dispatch_deps(q, it, repairs)], waits_for(q, it)
        if not all(d.get("status") in ("done", "unverified") or d.get("status") == "failed" and d["id"] not in own
                   for d in deps):               # one it names that failed: it is dep_blocked, which says so
            continue
        on = [x for d in deps for x in ([d] if d.get("status") == "failed" else _unaccepted(d, gate, q))]
        on += [items[j] for j in held_by(q, it, gate) if items[j]["status"] in ("done", "blocked", "unverified")]
        on += [items[j] for j in rejected_behind(q, i)]
        if not on:
            continue
        row = {"id": i, "on": list(dict.fromkeys(x["id"] for x in on))}
        part = list(dict.fromkeys(x["id"] for x in on if x["status"] == "blocked"))
        if part:
            row["partial"] = part
        no = [j for j in row["on"] if rejection(q, j)]
        if no:
            row["rejected"] = no
        trees = {x["id"]: x["worktree"] for x in on if x.get("worktree")}
        if trees:
            row["worktrees"] = trees                 # merge each branch into the project first, then accept it
        out.append(row)
    return out


def unmerged(q: dict) -> list[dict]:
    """Finished pieces whose work sits in a worktree branch the lead has not accepted yet (merge it, then
    `ccx q done <id> --ok 1`), so a branch nothing waits on is not forgotten."""
    items = q["items"]
    return [{"id": i, "branch": items[i].get("branch"), "worktree": items[i]["worktree"]} for i in q["order"]
            if items[i]["status"] == "done" and items[i].get("worktree")
            and not items[i].get("merged") and (items[i].get("verdict") is not True or awaiting_merge(items[i]))]


def _branch(it: dict) -> dict:
    return {k: it.get(k) for k in ("id", "status", "branch", "worktree", "run", "why")}


def preserve_branch(it: dict) -> dict:
    """Move the last failed attempt's branch aside before a new run can replace its run id."""
    if not it.get("worktree") or it.get("merged") or it.get("verdict") is not None:
        return {}
    previous = {**_branch(it), "status": "failed", "previous": True}
    return {"left_branches": [*it.get("left_branches", []), previous], "worktree": None, "branch": None}


def unfinished(q: dict) -> list[dict]:
    """Branches of unfinished attempts, including earlier attempts of a retried piece.
    workqueue._unfinished checks whether the worktree still exists and holds changes (#1070)."""
    out = []
    for i in q["order"]:
        it = q["items"][i]
        out.extend(it.get("left_branches", []))
        pending = it["status"] in ("todo", "dep_blocked") and (it.get("failures") or not it.get("resume"))
        if ((pending or it["status"] in ("failed", "blocked")) and it.get("worktree")
                and not it.get("merged") and it.get("verdict") is None):
            out.append(_branch(it))
    return out


# a dependency in one of these will not release what waits on it until the lead settles it
STUCK = ("failed", "blocked", "needs_write")


def stuck_on(q: dict) -> dict[str, list[str]]:
    """Map waiting items to their direct or transitive causes. A failed attempt awaiting automatic
    retry (todo with failures) holds dependents just like failed, blocked or needs_write."""
    items, memo = q["items"], {}

    def causes(i: str) -> list[str]:
        if i not in memo:
            memo[i] = []                        # a guard; add() and add_plan never make a cycle
            out = []
            for d in waits_for(q, items.get(i, {})):
                st = items.get(d, {}).get("status")
                if st in STUCK or (st == "todo" and items[d].get("failures")):
                    out.append(d)
                elif st in ("todo", "dep_blocked"):
                    out += causes(d)
            memo[i] = list(dict.fromkeys(out))
        return memo[i]
    return {i: causes(i) for i in q["order"] if items[i]["status"] in ("todo", "dep_blocked") and causes(i)}


def _at_limit(q: dict, limit: int):
    # The limit may have been lowered since the previous dispatch.
    return [i for i, it in q["items"].items() if it["status"] in ("todo", "dep_blocked")
            and it.get("failures", 0) >= limit]


def view(q: dict, limit: int | None = None) -> dict:
    """The queue as propagate would leave it, without writing (`q ls` / `q tree` only read)."""
    if limit is not None:
        q = {**q, "items": q["items"].copy()}
        for i in _at_limit(q, limit):
            q["items"][i] = {**q["items"][i], "status": "failed"}
    stuck = stuck_on(q)
    items = {}
    for i, it in q["items"].items():
        if i in stuck:
            it = {**it, "status": "dep_blocked", "blocked_by": stuck[i]}
        elif it["status"] == "dep_blocked":
            it = {**it, "status": "todo", "blocked_by": []}
        items[i] = it
    return {**q, "items": items}


def propagate(root: Path, limit: int | None = None) -> dict:
    """A dependency that did not finish (failed, blocked, needs_write) can never release its dependents: mark them
    (and theirs) dep_blocked with the piece to fix in blocked_by, so a run ends with an answer instead of leaving
    them todo forever. Once the lead settles it (`ccx q done <id> --ok 1`), they go back to todo. One read and its
    writes under the queue lock; the summary is left alone. -> {"dep_blocked": [ids], "unblocked": [ids]}"""
    out: dict[str, list[str]] = {"dep_blocked": [], "unblocked": []}
    with _lock(root):
        q = load(root)
        if limit is not None:
            for i in _at_limit(q, limit):
                _append(root, {"ev": "update", "id": i, "status": "failed"})
                q["items"][i]["status"] = "failed"
        stuck = stuck_on(q)
        for i in q["order"]:
            it = q["items"][i]
            if it["status"] == "todo" and i in stuck:
                _append(root, {"ev": "update", "id": i, "status": "dep_blocked", "blocked_by": stuck[i]})
                out["dep_blocked"].append(i)
            elif it["status"] == "dep_blocked" and i not in stuck:
                _append(root, {"ev": "update", "id": i, "status": "todo", "blocked_by": []})
                out["unblocked"].append(i)
            elif it["status"] == "dep_blocked" and it.get("blocked_by") != stuck[i]:
                _append(root, {"ev": "update", "id": i, "blocked_by": stuck[i]})
    return out


def children(q: dict, item_id: str) -> list[dict]:
    return [q["items"][i] for i in q["order"] if q["items"][i].get("parent") == item_id]


def _closable(q: dict, failed: bool = True) -> list[tuple[str, str, str]]:
    """The split pieces whose parts now decide them: (id, status, summary)."""
    out = []
    for it in q["items"].values():
        kids = children(q, it["id"]) if it["status"] == "split" else []
        # #1366: a part judged wrong keeps its parent open until a repair of it is right
        if kids and all(k["status"] == "done" and k.get("verdict") is not False for k in kids):
            out.append((it["id"], "done", f"all {len(kids)} parts done"))
        elif failed and any(k["status"] == "failed" for k in kids):
            out.append((it["id"], "failed", "a part failed"))
    return out


def close_parents(root: Path, *, failed: bool = True, closed: list[str] | None = None) -> list[str]:
    """A split item is done when every child is; failed when a child failed (not with failed=False). Repeats up the
    tree. `closed`: the list to fill, for a caller that wants to know what was closed when a write fails."""
    closed = [] if closed is None else closed
    while found := _closable(load(root), failed):
        for i, status, summary in found:
            update(root, i, status=status, summary=summary)
            if status == "done":
                closed.append(i)
    return closed


def with_parents_closed(q: dict) -> dict:
    """The queue as the start of `ccx q run` leaves it (close_parents), without writing."""
    q = {**q, "items": dict(q["items"])}
    while found := _closable(q, failed=False):
        for i, status, _ in found:
            q["items"][i] = {**q["items"][i], "status": status}
    return q


def settle(root: Path) -> dict:
    """After a verdict or a merge that is already written: bring the split parents and what waits on the pieces up to
    date. A queue that cannot be written now fails nothing that was asked for (#1629): `not_updated` says so, and the
    next `ccx q run` does this part. -> {"closed_parents": [ids], "dep_blocked": [ids], "unblocked": [ids]}, the last
    two only when there are any"""
    out: dict = {"closed_parents": []}
    try:
        close_parents(root, closed=out["closed_parents"])
        out.update({k: v for k, v in propagate(root).items() if v})
    except (OSError, RuntimeError, QueueUnreadable) as e:            # what _lock, the write and load raise
        out["not_updated"] = {"why": str(e), "next": "this command did what it was asked and wrote it down; only "
                              "split parents and the pieces that wait on these are not up to date yet: the next "
                              "`ccx q run` does that, do not run this command again for it"}
    return out


def parse_split(result: dict | None) -> list[dict] | None:
    """The pieces a sub-agent proposes (summary starts with SPLIT:, pieces as a JSON list in next_step). A `check` a
    piece carries is dropped: a part takes its parent's check (add_split), never one the sub-agent wrote."""
    r = result or {}
    if not str(r.get("summary") or "").lstrip().upper().startswith(SPLIT):
        return None
    try:
        pieces = json.loads(r.get("next_step") or "[]")
    except ValueError:
        return None
    out = []
    for p in pieces if isinstance(pieces, list) else []:
        if isinstance(p, dict) and p.get("brief"):
            out.append({"title": str(p.get("title") or _title(p["brief"])), "brief": str(p["brief"]),
                        "deps": [int(d) for d in p.get("deps", []) if isinstance(d, int)]})
    return out or None


LEAST_CAP = 0.000001


def named_cap(it: dict, typed: float | None, since: float | None = None) -> float | None:
    """The cap named for this piece (0: no limit), None when nobody named one. `ccx q run --max-usd` (`typed`) is for every
    piece it starts. `since`: when `typed` was said, if ccx says it again now; what a person named for this piece after that
    (`cap_at`) holds. For a part of a split piece see `may_cost`."""
    return it.get("max_usd") if typed is None or since is not None and (it.get("cap_at") or 0) > since else typed


def _cost(q: dict, it: dict) -> float:
    """What this piece and its parts have cost."""
    return float(it.get("cost_usd") or 0) + sum(_cost(q, k) for k in children(q, it["id"]))


def _unknown(q: dict, it: dict) -> bool:
    """Has this piece, or one of its parts, cost something nobody knows?"""
    return bool(it.get("cost_unknown")) or any(_unknown(q, k) for k in children(q, it["id"]))


def payer(q: dict, it: dict, own: bool = True) -> dict:
    """Whose cap pays for this part: the piece that was split first, however often its parts were split again; or, with
    `own`, a part on the way there (itself too) that a person gave a cap of its own (`--retry ID --max-usd N`)."""
    while it.get("part") and not (own and it.get("cap_own")) and (up := q["items"].get(it.get("parent") or "")):
        it = up
    return it


def before_typed(q: dict, it: dict, line: str | None = None) -> tuple[dict, dict]:
    """The queue and this piece as they were before this very `ccx q run --max-usd` (`line`, the same when ccx says it again)
    wrote down its amount where no cap had been named, also for the pieces this one was split from. A line that may only
    lower a cap is held to what counts now without it: its own amount, once kept, is no cap that somebody named. Without
    `line`: before any of those."""
    items, at = {**q["items"], it["id"]: it}, it
    while at:
        kept = {k: None for key, both in (("cap_line", ("max_usd", "cap_at")), ("cap_of_line", ("cap_of", "cap_of_at")))
                if at.get(key) and line in (None, at[key]) for k in both}
        if kept:
            items[at["id"]] = {**at, **kept}
        at = items.get(at.get("parent") or "") if at.get("part") else None
    return {**q, "items": items}, items[it["id"]]


def shared_cap(q: dict, it: dict, usual: float | None, typed: float | None = None, since: float | None = None) -> float | None:
    """What this part may cost together with all that is paid from the same cap. 0: no limit; None: none was ever said.
    It is the cap of the piece that was split, or the `--max-usd` last typed for the list (`cap_of`, kept on the piece that
    was split first) when that is lower or the piece had none; else `[run] max_usd`. `typed`: as if that were typed for
    the list now, or, when ccx says it again, at `since`."""
    who, first = payer(q, it), payer(q, it, own=False)
    listed, at = first.get("cap_of"), first.get("cap_of_at") or 0
    if typed is not None and (since is None or since >= at):
        listed, at = typed, math.inf if since is None else since
    if (who.get("cap_at") or 0) > at:
        listed = None                                                   # a person gave the piece or the part its own after that
    caps = [x for x in (who.get("max_usd"), listed) if x is not None]
    while listed is None and first.get("cap_of") is None and it["id"] != who["id"]:      # typed under an older ccx, which wrote
        if it.get("max_usd") not in (None, it.get("cap_share")):                         # it on each part (or its share, no more)
            caps.append(it["max_usd"])
        it = q["items"][it["parent"]]
    return min(filter(None, caps), default=0) if caps else usual


def given_more(it: dict) -> bool:
    """A person gave this part a cap of its own that is money beside what the parts share (`cap_within`: it is no more than it
    could have had of that anyway, and it is paid from there)."""
    return bool(it.get("cap_own") and not it.get("cap_within"))


def without_own(it: dict) -> dict:
    """This part as if nobody had given it a cap of its own."""
    return {**it, "cap_own": False, "cap_within": False, "max_usd": None}


def _paid_with(q: dict, payer: dict):
    """The parts that use the cap of this piece, also the parts of parts."""
    for k in children(q, payer["id"]):
        if k.get("part"):
            yield k
            if not given_more(k):
                yield from _paid_with(q, k)


def may_cost(q: dict, it: dict, usual: float | None, held: bool = True) -> float | None:
    """What this part may cost in all if it starts now (`LEAST_CAP`: nothing is left; else as `shared_cap`). What the others have
    cost is gone, one that is at work keeps what it was started with (not with `held` False), and what is left is divided
    among this one and those that can come to work beside it. One that comes after it, or waits for the same file, gets
    what this one leaves."""
    caps = [x for x, _ in _left_over(q, it, usual, held)]
    return min(filter(None, caps), default=caps[0])


def used_up(q: dict, it: dict, usual: float | None) -> dict:
    """The piece whose cap leaves the least for this part."""
    both = zip(_left_over(q, it, usual, True), _left_over(q, it, usual, False))        # held by a part at work is not used up
    return min(((x, free, who) for (x, who), (free, _) in both if x), key=lambda x: x[:2], default=(0, 0, payer(q, it)))[2]


def _left_over(q: dict, it: dict, usual: float | None, held: bool) -> list[tuple[float | None, dict]]:
    """`caps_over` with what of each is there for this piece."""
    return [(whole if not whole or who["id"] == it["id"] else _rest(q, it, who, whole, held), who) for whole, who in caps_over(q, it, usual)]


def caps_over(q: dict, it: dict, usual: float | None):
    """Every cap that holds for this piece, the nearest first: (`shared_cap`, the piece whose cap that is)."""
    while True:
        yield shared_cap(q, it, usual), (who := payer(q, it))
        it = without_own(who)                                          # its own cap gave it nothing more: the one above holds too
        if not who.get("cap_within") or payer(q, it)["id"] == who["id"]:
            return


def _rest(q: dict, it: dict, who: dict, whole: float, held: bool) -> float:
    """What of `whole`, the cap of `who`, is there for this part, with what it has cost."""
    parts = list(_paid_with(q, who))
    split, own, others = {k["parent"] for k in parts}, float(it.get("cost_usd") or 0), [k for k in parts if k["id"] != it["id"]]
    ends = [k for k in others if k["id"] not in split]
    left = whole - float(who.get("cost_usd") or 0)
    even = max(0.0, left) / (len(ends) + sum(bool(k.get("cost_unknown")) for k in others if k["id"] in split) + 1)
    for k in others:
        used = _cost(q, k) if given_more(k) else float(k.get("cost_usd") or 0)
        if k["status"] == "doing":
            used = max(used, held and k.get("cap_now") or 0)
        elif _unknown(q, k) if given_more(k) else k.get("cost_unknown"):       # no less than its equal share
            used = max(used, even)
        left -= min(used, even) if given_more(k) else used       # a person gave it more: not from the others'
    beside = [k for k in ends if k["status"] in ("todo", "dep_blocked") and not clash(k, it, q.get("root"))
              and it["id"] not in prerequisites(q, k["id"]) and k["id"] not in prerequisites(q, it["id"])]
    return max(LEAST_CAP, own + max(0.0, left - own) / (len(beside) + 1))


def is_capped(it: dict) -> bool:
    """Does a cap typed for the list say something about this piece? About a part also when it failed: it is one cap for all."""
    return it["status"] not in ("done", "split") if it.get("part") else it["status"] not in (*TERMINAL, "split")


def typed_for_list(root: Path, typed: float, since: float | None, may, line=lambda q, parts: None) -> None:
    """`ccx q run --max-usd` begins: keep the amount (0: no limit) for the parts of each split piece that are not done, where
    they all find it, unless one was typed after `since`. `may(q, parts)`: may it be kept for these? `line(q, parts)`: the
    line that says it (`before_typed`), where it only lowers their cap."""
    with _lock(root) as held:
        q, left = load(root), {}
        for it in q["items"].values():
            if it.get("part") and is_capped(it):
                left.setdefault(payer(q, it, own=False)["id"], []).append(it)
        if not left:
            return
        with _cap_lock():
            for i, parts in left.items():
                if (since is None or since >= (q["items"][i].get("cap_of_at") or 0)) and may(q, parts):
                    if not held():
                        raise LockBusy("queue lock lost, run the batch again")
                    first = q["items"][i]
                    unnamed = first.get("cap_of") is None or first.get("cap_of_line")
                    _append(root, {"ev": "update", "id": i, "cap_of": typed, "cap_of_at": time.time() if since is None else since,
                                   "cap_of_line": line(q, parts) if unnamed else None})


def _share(amount, spent, n: int) -> float | None:
    """What each of a piece's `n` parts gets of a budget or a cap: an equal share of what the piece has left of it."""
    if amount is None:
        return None
    amount = Decimal(str(amount))
    with localcontext() as ctx:
        # Keep space for the integer digits plus six decimal places, including large finite budgets.
        ctx.prec = max(ctx.prec, amount.adjusted() + 8)
        ctx.rounding = ROUND_DOWN
        per_part = max(Decimal(0), amount - Decimal(str(spent or 0))) / max(1, n)
        each = per_part.quantize(Decimal("0.000001")) if per_part.is_finite() else per_part
        share = float(each)
        # The queue stores JSON numbers. Conversion to float can round a large share back up.
        return math.nextafter(share, 0.0) if Decimal(str(share)) > each else share


def add_split(root: Path, parent: dict, pieces: list[dict], still=None, **fields) -> list[str] | None:
    """Children of `parent`, their deps given as indexes into the pieces list; the parent waits on them. Each part
    takes the parent's check and where it came from (ccx/plan_check.py: a check typed as `ccx q add --check` runs as
    given, one from a plan runs only a listed command); with none, the parts have none (not verified).
    The parts and the parent's own row (split, plus `fields`) are written in one step, so a refused write leaves the
    parent as it was (#1639). Two that ask for the same work are one, so fewer ids may come back. `still(parent as it is
    now)` is asked under the lock: False -> None, nothing written."""
    ids: list[str] = []
    with _lock(root):
        q = load(root)
        if still and not still(q["items"][parent["id"]]):
            return None
        rows = []
        for p in pieces:
            deps = [ids[d] for d in p["deps"] if 0 <= d < len(ids)]
            it = new_item(q, p["title"], p["brief"], deps=deps, parent=parent["id"], check=parent.get("check"),
                           check_from=parent.get("check_from"), kind=parent.get("kind"), mode=parent.get("mode"),
                           from_branch=parent.get("from_branch"), from_ref=parent.get("from_ref"),
                           to=parent.get("to"), files=parent.get("files"), uses=parent.get("uses"),
                           once=True, among=tuple(ids))         # a part named twice is one part
            ids.append(it["id"])
            if not it.get("twin"):
                rows.append({"ev": "add", **it, "part": True})  # ccx split it, nobody typed `q add --parent`
        share = _share(parent.get("budget_usd"), parent.get("cost_usd"), len(rows))      # of the cap: worked out at each start, may_cost
        rows = [{**r, "budget_usd": share} for r in rows] if share is not None else rows
        _append_many(root, [*rows, {"ev": "update", "id": parent["id"], **fields, "status": "split",
                                    "summary": f"split into {', '.join(dict.fromkeys(ids))}"}])
    return list(dict.fromkeys(ids))


def _piece_brief(t: dict, plan_title: str, titles: dict[str, str], deps: list[str]) -> str:
    """A task-split piece has a title, not a brief: give the sub-agent what the plan knows about it."""
    lines = [str(t["title"]).rstrip(".") + "."]
    if plan_title:
        lines.append(f"This is one piece of a larger plan: {plan_title}.")
    if t.get("files"):
        lines.append("Files: " + ", ".join(str(f) for f in t["files"]) + ".")
    done_before = [titles[d] for d in deps if d in titles]
    if done_before:
        lines.append("Already done before this piece: " + "; ".join(done_before) + ".")
    return "\n".join(lines)


# per-task fields of a `ccx batch` plan that a queue item does not keep (add_plan warns when a plan names one)
NOT_KEPT_FIELDS = ("cwd", "tier", "model", "effort", "review", "reviewer")


def add_plan(root: Path, plan, request_id: str | None = None, once: bool = False) -> dict:
    """Queue a whole plan: `{"tasks": [...]}` (same task shape as `ccx batch`, plus ids + deps, which only the queue
    waits for: `ccx batch` ignores them and says so), task-split's `{"pieces": [...]}`
    (ids + depends_on + files; a piece without a brief gets one from its title, the plan's title, its files and
    what comes before it, and its read/write mode is inferred from its own title) or a bare list. Dependencies may
    name any piece of the plan, earlier or later, or an item already in the queue (a plan id wins over a queue id
    of the same name); they are resolved once every id is known, and an unknown id or a cycle is an error before
    anything is added (it used to be dropped silently, so a piece ran before what it needed). All pieces are written
    in one step: after an error none is in (#1639).
    With a `request_id` (#1573) the same plan asked again adds only the pieces that are not there yet. `once`: a piece that asks
    for the same as one still to be done is that one, unless it says `"again": true`.
    -> {"added": [queue ids in plan order], "ids": {plan id: queue id}, "already_queued": [queue ids] and
    "warnings": [...] when there are any}"""
    tasks = plan if isinstance(plan, list) else (plan.get("tasks") or plan.get("pieces") or [])
    plan_title = "" if isinstance(plan, list) else str(plan.get("title") or "")
    if not tasks:
        raise ValueError('the plan has no tasks: give {"tasks": [...]} or task-split\'s {"pieces": [...]}')
    digest = None
    if request_id is not None:
        _own_id(request_id)
        digest = request_digest(plan)
    with _lock(root):
        return _add_plan(root, tasks, plan_title, request_id, digest, once)


def _add_plan(root: Path, tasks: list[dict], plan_title: str, request_id: str | None, digest: str | None, once: bool) -> dict:
    """add_plan, under the queue lock."""
    q = load(root)
    existing = dict(q["items"])
    if digest:
        _asked_before(q, request_id, digest)               # refused before anything is added
    keys: list[str] = []
    for n, t in enumerate(tasks):
        if not (t.get("brief") or t.get("title")):
            raise ValueError(f"plan task {t.get('id') or n}: needs a brief or a title")
        k = str(t.get("id") or f"#{n}")
        if k in keys:
            raise ValueError(f"plan id {k!r} is used twice")
        keys.append(k)
        if t.get("uses"):                       # #1259: a port, database or file the piece uses; checked before adding
            from . import resources
            try:
                resources.keys(t["uses"], root)
            except ValueError as e:
                raise ValueError(f"plan task {k}: {e}") from None
    deps: dict[str, list[str]] = {}
    unknown = []
    for k, t in zip(keys, tasks):
        named = [str(d) for d in [*(t.get("deps") or []), *(t.get("depends_on") or [])]]
        deps[k] = list(dict.fromkeys(named))
        unknown += [f"{k} -> {d}" for d in deps[k] if d not in keys and d not in existing]
    if unknown:
        raise ValueError(f"unknown dependencies in the plan: {', '.join(unknown)} (plan ids: {', '.join(keys)})")
    warnings = [f"plan id {k!r} is also a queue item: inside this plan it means the plan's piece"
                for k in keys if k in existing and any(k in deps[o] for o in keys)
                and not (digest and existing[k].get("request_digest") == digest)]          # its own, asked again
    order, placed = [], set()
    while len(order) < len(keys):              # earlier pieces first, each after what it waits for
        nxt = next((k for k in keys if k not in placed and all(d in placed or d not in keys for d in deps[k])), None)
        if nxt is None:
            raise ValueError("the plan's dependencies form a cycle: " + ", ".join(k for k in keys if k not in placed))
        order.append(nxt)
        placed.add(nxt)
    titles = {k: _title(t.get("title") or t.get("brief") or "", 80) for k, t in zip(keys, tasks)}
    thin = [k for k, t in zip(keys, tasks) if not t.get("brief")]
    if thin:
        warnings.append(f"{', '.join(thin)}: no brief, so each one's brief was built from its title, the plan's "
                        "title, its files and what comes before it; give a brief where that is not enough")
    named = {k: [f for f in NOT_KEPT_FIELDS if t.get(f) not in (None, "")] for k, t in zip(keys, tasks)}
    dropped = [f"{k}: {', '.join(fs)}" for k, fs in named.items() if fs]
    if dropped:                               # #941: `ccx batch` reads these per task, the queue does not
        warnings.append("these plan fields are not kept by the queue and were dropped (" + "; ".join(dropped) + "): "
                        "`ccx q run` picks each piece's tier, model and effort by routing, runs it in the project "
                        "folder and reviews it by the default (auto), not by the plan's `review` or `reviewer`; only `ccx batch` "
                        "reads them per task")
    ids: dict[str, str] = {}
    rows = []
    before = list(q["items"])
    way = {k: json.dumps([t.get(f) for f in NOT_KEPT_FIELDS], default=str) for k, t in zip(keys, tasks)}
    there: set[str] = set()
    twins: list[str] = []
    for k in order:
        t = tasks[keys.index(k)]
        own = str(t.get("brief") or t["title"])
        brief = own if t.get("brief") else _piece_brief(t, plan_title, titles, deps[k])
        files = [str(f) for f in t.get("files") or []] or None
        uses = ([str(t["uses"])] if isinstance(t.get("uses"), str) else [str(u) for u in t.get("uses") or []]) or None
        others = {o for o, u in zip(keys, tasks) if (u.get("brief"), u.get("title")) == (t.get("brief"), t.get("title")) and way[o] != way[k]}
        it = new_item(q, str(t.get("title") or _title(own)), brief,
                       deps=[ids.get(d, d) for d in deps[k]], check=t.get("check"), minutes=t.get("minutes"),
                       check_from="plan" if t.get("check") not in (None, "") else None,   # ccx/plan_check.py
                       mode=t.get("mode"), kind=t.get("kind"), to=t.get("to"), files=files, uses=uses,
                       from_branch=t.get("from_branch"), from_ref=t.get("from_ref") if "from_branch" in t else None,
                       mode_from=None if t.get("brief") else own,     # read or write: from the piece's own words
                       budget_usd=_budget(k, t.get("budget_usd", t.get("budget"))),
                       piece_of=(request_id, digest, k) if digest else None, once=once and not t.get("again"),
                       # told apart in this plan by what was dropped: no two of those are the same piece, here or on the list
                       among=[*(ids[o] for o in ids if way[o] == way[k]), *(i for i in before if i not in ids.values())] if others else None)
        ids[k] = it["id"]
        if it.get("already_queued"):
            there.add(k)
            if it.get("twin"):
                twins.append(f"{k} is {it['id']}")
        else:
            rows.append({"ev": "add", **it})
    if rows and not _append_many(root, rows) or any(q["items"][i].get("to_confirm") for i in ids.values()):
        warnings.append(WAITS)
    out = {"added": [ids[k] for k in keys if k not in there], "ids": {k: ids[k] for k in keys if not k.startswith("#")}}
    if twins:
        warnings.append(f"{', '.join(twins)}: the same work, word for word, as a piece that is still to be done, so it is done once; "
                        '`"again": true` in the plan has it done again')
    if there:
        out["already_queued"] = [ids[k] for k in keys if k in there]
    if warnings:
        out["warnings"] = warnings
    return out


def overlaps(a: dict, b: dict, root=None) -> bool:
    """Two items that name a common file (`files`, from task-split) must not run side by side; `root` as in shared_uses."""
    base = str(root or os.getcwd())
    def names(it: dict) -> set[str]:                    # one where the system makes no difference of case
        full = {_file_name(f, base) for f in it.get("files") or []}
        return {n.lower() for n in full} if os.name == "nt" or sys.platform == "darwin" else full
    return bool(names(a) & names(b))


@lru_cache(4096)                                # each piece is compared with each other one, every round
def _file_name(file: str, root: str) -> str:
    """One name for a file, relative to the project or absolute."""
    full = os.path.join(root, os.path.expanduser(file.replace("\\", "/")))
    try:
        return os.path.realpath(full)
    except (OSError, ValueError):               # no name a file can have
        return full


def shared_uses(a: dict, b: dict, root=None) -> list[str]:
    """#1259: the resources (port, database, file: ccx/resources.py) two items both name; relative paths are read from
    the project folder `root` (the queue's, as load() records it; the current folder when not given)."""
    if not (a.get("uses") and b.get("uses")):
        return []
    from . import resources
    return resources.shared(a, b, root or os.getcwd())


def clash(a: dict, b: dict, root=None) -> bool:
    """A common file or a common resource: the two must not run side by side."""
    return overlaps(a, b, root) or bool(shared_uses(a, b, root))


SPLIT_HINT = ("If this piece is clearly too big to finish well in one go, don't do half of it: stop with status "
              "blocked, start the summary with SPLIT: and put the parts in next_step as a JSON list of "
              '{"title", "brief", "deps": [indexes of earlier parts], "check"}. ccx queues and routes each part.')


def tree(q: dict) -> list[str]:
    from .transcript import redact_words
    items = q["items"]
    lines = []

    def walk(i: str, depth: int) -> None:
        it = items[i]
        deps = f"  after {', '.join(it['deps'])}" if it.get("deps") else ""
        who = f"  [{it.get('agent')} {it.get('run')}]" if it.get("run") else ""
        if it["status"] == "dep_blocked" and it.get("blocked_by"):
            who += f"  (fix {', '.join(it['blocked_by'])} first)"
        elif it.get("rejected"):
            who += "  (judged wrong: see `ccx q ls`)"
        elif (it["status"] == "done" and it.get("worktree") and not it.get("merged")
              and (it.get("verdict") is not True or awaiting_merge(it))):
            who += f"  (unmerged: {it.get('branch') or it['worktree']})"
        lines.append(f"{'  ' * depth}{it['id']} {it['status']:<11} {redact_words(it['title'], commits=True)}{deps}{who}")
        for k in children(q, i):
            walk(k["id"], depth + 1)
    for i in q["order"]:
        if not items[i].get("parent"):
            walk(i, 0)
    return lines


def unfinished_line(root: Path) -> str:
    """For the session-start hook: one line when this project's queue has open work, else ''."""
    try:
        q = load(root, wait=0.2)                  # a hook has 2 s for everything
        waits = [w for w in to_confirm(root, wait=0.2) if w["what"] != "deleted"]
    except QueueUnreadable:                       # said, not raised: a handoff is written with this line in it
        from .lang import say
        return say("hint_queue_unreadable")
    open_ = [it for it in q["items"].values() if it["status"] not in TERMINAL + ("split",)]
    pending = [i for i in q["order"] if q["items"][i]["status"] == "unverified"]
    questions = [question["id"] for it in q["items"].values() if (question := open_question(it))]
    if not open_ and not pending and not questions and not waits:
        return ""
    from .config import paths
    from .lang import say
    go = ready(q)
    if go and _maybe_rejected(paths(), q):        # #1224; a session start reads no more than that when nothing was
        go = ready(judged(paths(), q))
    hints = [say("hint_queue", n=len(open_), r=len(go))] if open_ else []
    if questions:
        hints.append(say("hint_queue_held", n=len(questions), first=questions[0]))
    if waits:
        hints.append(say("hint_queue_moved") if waits[0]["what"] == "moved" else say("hint_queue_confirm", n=len(waits)))
    if pending:
        hints.append(say("hint_queue_unverified", n=len(pending), ids=" ".join(pending)))
    return " ".join(hints)
