"""A durable work queue for one project: the lead's split of a big job, shared by every agent that works on it.

Stored in <project>/.ccx/queue/queue.jsonl as append-only events (add / update), so a crash loses nothing and any
agent (or the next lead) sees the same state. Each item: id, parent, title, brief, deps, kind, minutes, mode,
check, to/model (optional pins), status, run (last ccx run id), owner agent, cost, summary, depth.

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
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, localcontext
from pathlib import Path

MAX_DEPTH = 3
SPLIT = "SPLIT"
TERMINAL = ("done", "failed", "unverified")  # execution ended; only accepted() can release dependencies
QUESTION_STATES = ("todo", "dep_blocked", "failed")


def qdir(root: Path) -> Path:
    return root / ".ccx" / "queue"


def _file(root: Path) -> Path:
    return qdir(root) / "queue.jsonl"


journal = _file             # its public name, for who reads it a few new lines at a time (`read_event` for each)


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


def _append(root: Path, ev: dict) -> None:
    _append_many(root, [ev])


def _append_many(root: Path, events, check=None) -> None:
    """One write and sync while the caller owns the queue lock, even for a batch of verdicts."""
    # A worker launched by filename can import this file as top-level "queue". Keep relative imports local.
    from .memory import append_separator
    lines = "".join(json.dumps({**ev, "ts": time.time()}, ensure_ascii=False) + "\n" for ev in events)
    # open_append would write a separator before the final ownership check. Keep it in this single write.
    if lines:
        lines = append_separator(_file(root)) + lines
    with open(_file(root), "a", encoding="utf-8") as f:
        if check:
            check()
        f.write(lines)
        f.flush()
        os.fsync(f.fileno())


class QueueUnreadable(ValueError):
    """The queue file is there and could not be opened: what is in the queue is not known (#1580)."""


def _journal_lines(root: Path, wait: float = 3.0) -> list[str]:
    """[] only when there is no queue file. A file that is refused (Windows, another program has it open) is asked for
    again for `wait` seconds; still refused, it is an error: taken for empty, the next piece got an id already in use."""
    from .memory import log_lines
    left = round(wait / 0.05)
    while True:
        try:
            return log_lines(_file(root).read_text(encoding="utf-8"))
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as exc:
            if not isinstance(exc, PermissionError) or left <= 0:
                raise QueueUnreadable(f"cannot read the work queue {_file(root)} ({exc.strerror or exc}), so what is in "
                                      "it is not known. Close the program that has it open, then try again") from exc
        left -= 1
        time.sleep(0.05)


def load(root: Path, wait: float = 3.0) -> dict:
    """-> {"items": {id: item}, "order": [ids], "budget_usd": float|None, "meta": {...}}; QueueUnreadable when the file
    is there and cannot be read."""
    return from_events(root, _events(_journal_lines(root, wait)))


def _events(lines, *, skip_damaged=True):
    # read_text normalizes CR/LF. Other splitlines() boundaries can be part of a JSON string.
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            if skip_damaged:
                continue
            raise
        except (ValueError, RecursionError):
            # Integer and nesting limits can stop the decoder even on a complete record.
            raise ValueError(f"check queue.jsonl line {number}: cannot decode event object") from None
        if not isinstance(event, dict):
            raise ValueError(f"check queue.jsonl line {number}: expected an event object")
        yield event


def read_event(line: str) -> dict | None:
    """One queue line for a reader that shows the rest and counts what it could not read (the page, the workbench,
    `ccx now`): an event `from_events` can replay, or None. `load`, which writers trust, refuses instead (#1447)."""
    from .ledger import _is_finite_num
    from .memory import loads_line
    try:
        ev = loads_line(line.strip())
    except json.JSONDecodeError:
        return None
    if not isinstance(ev, dict) or not _is_finite_num(ev.get("ts")) or not _is_finite_num(ev.get("updated", 0)):
        return None
    known = ev.get("ev") == "meta" or ev.get("ev") in ("add", "update") and isinstance(ev.get("id"), str)
    return ev if known else None


def from_events(root: Path, events) -> dict:
    """Replay the queue: the events of `load`, or those `read_event` took."""
    items, order, meta = {}, [], {}
    for ev in events:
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
            it.update({k: v for k, v in ev.items() if k not in ("ev", "ts", "id")})
            it["updated"] = ev["ts"]
        elif ev.get("ev") == "meta":
            meta.update({k: v for k, v in ev.items() if k not in ("ev", "ts")})
    return {"items": items, "order": order, "budget_usd": meta.get("budget_usd"), "meta": meta, "root": str(root)}


def norm_id(x, items: dict | None = None) -> str:
    """An item id as people type it: `1` (or ` q1 `) means q1. With items given, a bare number that is not an id
    of its own is read as q<n>; without them, always."""
    s = str(x).strip()
    if s.isdigit() and (items is None or s not in items):
        return "q" + s
    return s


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
        it = _new_item(load(root), title, brief, deps, parent, request_id, **extra)
        if it.get("already_queued"):
            return it
        _append(root, {"ev": "add", **it})
        return {**it, "status": "todo"}


def _new_item(q: dict, title: str, brief: str, deps=(), parent: str | None = None, request_id: str | None = None,
              piece_of: tuple[str, str, str] | None = None, **extra) -> dict:
    """The next piece of the queue `q`, put into `q` and returned as the fields of its "add" row, not yet written: the
    caller holds the lock from before it loaded `q` until it has written all its new pieces at once (#1639). For a
    request asked before (see add()), the piece already there, with `already_queued`: nothing to write.
    `piece_of`: (the plan's request id and digest, this piece's id in the plan), given by add_plan."""
    deps = [norm_id(d, q["items"]) for d in deps]           # `--dep 1` means q1
    n = 1 + max((int(i[1:]) for i in q["items"] if i[1:].isdigit()), default=0)
    depth = (q["items"][parent]["depth"] + 1) if parent in q["items"] else 0
    unknown = [d for d in deps if d not in q["items"]]
    if unknown:
        raise ValueError(f"unknown dependencies: {', '.join(unknown)}")
    if request_id is not None or piece_of:
        if piece_of:
            request_id, digest = f"{piece_of[0]}#{piece_of[2]}", piece_of[1]
        else:
            digest = request_digest([title, brief, deps, parent, {k: v for k, v in extra.items() if v is not None}])
        if old := _asked_before(q, request_id, digest):
            return {**old, "already_queued": True}
        extra = {**extra, "request_id": request_id, "request_digest": digest}
    it = {"id": f"q{n}", "title": title, "brief": brief, "deps": list(deps), "parent": parent, "depth": depth,
          **{k: v for k, v in extra.items() if v is not None}}
    q["items"][it["id"]] = {"status": "todo", **it}
    return it


def open_question(item: dict) -> dict | None:
    # Older queues may retain an unanswered question after the piece was settled.
    if item.get("status") not in QUESTION_STATES:
        return None
    questions = item.get("questions")
    return questions[-1] if questions and "answer" not in questions[-1] else None


class StartRefused(Exception):
    """A batch lost permission to start this item. No attempt was made."""


def update(root: Path, item_id: str, *, starting: bool = False, can_start=None, **fields) -> list[dict] | None:
    """At dispatch, recheck under the lock in case a question arrived after ready().
    Return the latest answers to send, or None if the start was refused."""
    with _lock(root) as held:
        answers = None
        if starting:
            q = load(root)
            if can_start and item_id not in q["items"]:
                raise StartRefused("piece no longer in the queue")
            item = q["items"][item_id]
            if open_question(item):
                return None
            if can_start:
                if not can_start(q, item):
                    raise StartRefused("needs approval")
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
    lines = _journal_lines(root)
    try:
        return from_events(root, _events(lines, skip_damaged=False))["budget_usd"]
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValueError("cannot read the queue budget") from exc


def set_budget(root: Path, usd: float | None, lower_only: bool = False) -> None:
    with _lock(root):
        if lower_only:
            current = current_budget(root)
            if usd is None or not math.isfinite(usd) or (current is not None and usd > current):
                raise BudgetRaise(current)
        _append(root, {"ev": "meta", "budget_usd": usd})


def spent(q: dict) -> float:
    return round(sum(float(it.get("cost_usd") or 0) for it in q["items"].values()), 6)


def awaiting_merge(it: dict) -> bool:
    """A verdict on an unverified write confirms the run, not the presence of its files in the project."""
    return bool(it.get("status") == "done" and it.get("worktree") and not it.get("merged") and it.get("verified_run")
                and it["verified_run"] == it.get("run"))


def verdict_fields(it: dict, ok: bool) -> dict:
    """The exact q done update, apart from a merge that must be checked in Git."""
    fields = {"status": "done" if ok else "failed", "verdict": ok}
    if it.get("why"):
        fields["why"] = None  # your verdict settles why it was stuck (#1053)
    if it.get("run"):
        fields["verdict_run"] = it.get("latest_run") or it["run"]
    if it["status"] == "unverified" and ok:
        fields["verified_run"] = it.get("run")
    return fields


def check_run_verdict(record: dict, p=None) -> None:
    """Call before a verdict is written: raises when `record_run_verdict` could not read the queue it has to update."""
    for root, item_id in _verdict_queues(record):
        try:
            items = load(root)["items"]
        except (KeyError, TypeError, AttributeError) as exc:      # an event without its time, or of another shape
            raise ValueError(f"an entry in {journal(root)} has a form this ccx does not know ({type(exc).__name__}: "
                             f"{exc}), so the verdict was not written") from exc
        it = items.get(item_id, {})
        if record.get("run_id") in (it.get("run"), _settled(it)) or _redone(p, record, it)[0]:
            return


def _verdict_queues(record: dict) -> list[tuple[Path, str]]:
    """(folder, item id) of each queue that may hold the piece this run was started for."""
    from .gitpaths import worktree_repo

    label, cwd = record.get("label") or "", record.get("cwd")
    if not isinstance(label, str) or not label.startswith("q:") or not cwd or not record.get("run_id"):
        return []
    repo = worktree_repo(cwd)
    roots = dict.fromkeys((repo, Path(cwd), Path.cwd() if repo else None))
    return [(root, label[2:]) for root in roots if root is not None and _file(root).is_file()]


def _redo_of(p, record: dict, first: str | None) -> tuple[bool, str | None]:
    """(is this run a resume of `first`, directly or through other resumes (a fix round is one too)?, why that cannot
    be told). Not one that only goes on in the same session with a new piece (`continued`)."""
    from . import ledger
    up, left = record, 50
    while first and not up.get("continued") and left:
        parent, left = up.get("resumed_from"), left - 1
        if not isinstance(parent, str) or parent == first:
            return parent == first, None
        if not p:
            break
        up, why = ledger.look_record(p.runs / parent / "run.json")
        if up is None:
            return False, (f"there is no record of run {parent} any more" if why == ledger.MISSING
                           else ledger.cannot_read(parent))
    return False, None


def _settled(it: dict) -> str | None:
    """The run a piece was settled with; an item of an older ccx may not name it."""
    return it.get("verdict_run") or it.get("run")


def _redone(p, record: dict, it: dict) -> tuple[bool, str | None]:
    """_redo_of the run a rejected piece was settled with; nothing else has a repair."""
    return _redo_of(p, record, _settled(it)) if it.get("verdict") is False else (False, None)


def record_run_verdict(record: dict, *, granted: bool = False, p=None) -> dict | None:
    """Persist an explicit verify on the piece of that run: one still unverified, or a later change of the verdict it
    was settled with (by verify or, #1626, by `q done` / the workbench, then without calling it verified: what that
    accept said about its merge stays), or the first word on a resume of the run it was rejected with. The answer is
    None, or what the receipt adds: `not_merged`, what to do when a merge was left out because another one is running;
    `not_updated`, see settle; also when a yes may belong to a repair, but a run between cannot be read."""
    rid, unsure = record.get("run_id"), None
    for root, item_id in _verdict_queues(record):
        from .accept import landed_head
        if granted:
            before = load(root)["items"].get(item_id, {})
            head = (landed_head(root, before) if before.get("run") == rid and record["verdict"]["ok"]
                    and before.get("worktree") and not before.get("merged") else None)
        with _lock(root):
            it = load(root)["items"].get(item_id, {})
            settled, (redo, unknown) = _settled(it), _redone(p, record, it)
            if rid not in (it.get("run"), settled) and not redo:
                if unknown and it["status"] == "done" and record["verdict"]["ok"]:
                    unsure = unsure or {"not_updated": {       # `ccx q done` cannot confirm the piece either
                        "why": f"{unknown}, so ccx cannot tell whether {rid} repairs {item_id} in {root}",
                        "next": f"the verdict on the run is written; {item_id} stays rejected. If that record cannot be "
                                "brought back, queue the work again as a new piece; once it can be read, give the "
                                f"verdict again: ccx verify {rid} --ok 1"}}
                continue                                       # the piece of this run may be in the next folder's queue
            done = it["status"] == "done"
            verified = it.get("run") == rid and (it["status"] == "unverified" or done and it.get("verified_run") == rid
                                                 and it.get("verdict_run", rid) == rid)
            if not verified and not (done and it.get("verdict") is not None and (settled == rid or redo)):
                return None
            event = {"ev": "update", "id": item_id, "status": "done", "verdict_run": rid, "verdict": record["verdict"]["ok"],
                     **({"verified_run": rid} if verified else {})}
            if verified and event["verdict"] and it.get("worktree") and not it.get("merged"):
                if not granted:
                    head = landed_head(root, it)
                if head and (not granted or it == before):
                    event["merged"] = head
            _append(root, event)
        late = settle(root).get("not_updated")
        out = {"not_updated": late} if late else {}
        if verified and event["verdict"] and it.get("worktree") and not it.get("merged") and not event.get("merged"):
            from .accept import merge_running
            if say := merge_running(root, [item_id]):
                out["not_merged"] = {"ids": [item_id], "next": say}
        return out or None
    return unsure


def accepted(it: dict, gate: bool = False, q: dict | None = None) -> bool:
    """Does a finished item release the items that wait on it? Done, and, when its work sits in a worktree (not in
    the project folder, so a dependent started now would not see it) or under `q run --gate`, also accepted by
    the lead (`ccx q done <id> --ok 1`, after merging that worktree's branch). A split item (q given) releases
    them when every part does: its parts' work may sit in worktrees too."""
    if it.get("status") != "done" or it.get("rejected") or awaiting_merge(it):
        return False
    judged_run = it.get("verdict_run") or it.get("run")
    if it.get("verdict") is False and judged_run and it.get("latest_run") in (None, judged_run):
        return False
    kids = children(q, it["id"]) if q else []
    if kids:
        return all(accepted(k, gate, q) for k in kids)
    return it.get("verdict") is True if (gate or it.get("worktree")) else True


def repair_to_judge(it: dict) -> str | None:
    """#1626: the newer run of a piece rejected after its accept, when that run passed and nobody said yes to it."""
    if it.get("status") == "done" and it.get("verdict") is False and not it.get("rejected"):
        new = it.get("latest_run")
        return new if new != it.get("verdict_run") else None
    return None


def repair_next(it: dict, run: str | None = None) -> str:
    """What to do about it. ccx merges a piece once: what the repair changed after that merge is for the lead to merge.
    One still in its worktree is landed after the yes, or what waits on it starts without its work."""
    branch = f", merge what is new on its branch {it['branch']}" if it.get("merged") and it.get("branch") else ""
    return (f"check the repair {run or repair_to_judge(it)}{branch} and confirm it with `ccx q done {it['id']} --ok 1` "
            "if it is right" + (f", then land it with `ccx q accept {it['id']}`"
                                     if it.get("worktree") and not it.get("merged") else ""))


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
    rest is the lead's to settle, #1079), or while the other is earlier in the queue and still todo. A failed or
    otherwise blocked other does not hold it. Items without `files` are never held (as before).
    #1259: items that name a common resource (`uses`: a port, a database) never run side by side either, but only
    while the other one runs (or is earlier in the queue and still todo): its finished work is no reason to wait."""
    if not (it.get("files") or it.get("uses")):
        return []
    out, before = [], True
    for j in q["order"]:
        if j == it["id"]:
            before = False
            continue
        o = q["items"][j]
        st = o["status"]
        if overlaps(it, o):
            if (st in ("doing", "unverified") or (st == "done" and not accepted(o, gate, q)) or (before and st == "todo")
                    or (st == "blocked" and o.get("why") == "partial")):
                out.append(j)
        elif (st == "doing" or (before and st == "todo")) and shared_uses(it, o, q.get("root")):
            out.append(j)
    return out


@dataclass(frozen=True)
class DecisionRuns:
    """The runs to lock, and the particular run whose verdict the piece uses (#1414)."""
    ids: frozenset[str]
    target: str
    verdict: dict | None
    error: str | None


def judge_runs(p, q: dict, ids, *, dry_run=False) -> dict[str, DecisionRuns]:
    """Annotate only the named items, using the same rule for q done and ordinary q accept."""
    relevant = {i: q["items"][i] for i in ids if i in q["items"]}
    runs: dict[str, DecisionRuns] = {}
    judged(p, {"items": relevant}, also=relevant, decision_runs=runs, dry_run=dry_run)
    return runs


def note_resume(p, parent: str, child: str, *, publish=None) -> None:
    """Publish a queue resume and its parent link together, or backfill a confirmed older link."""
    from . import verdicts
    from .autonomy import _is_run_id

    if not _is_run_id(parent) or not _is_run_id(child):
        raise ValueError("cannot record an invalid resume identifier")
    # A decision can lock the parent before it knows the child exists. Take that same
    # lock before archive.start_resumed takes the archive lock, as verify_locked does.
    with verdicts.verdict_lock(p, parent):
        if publish is not None:
            publish()
        try:
            (p.runs / parent / f"q-resume.{child}").touch(exist_ok=False)
        except FileExistsError:
            pass  # immutable, including when two readers identify the same older resume


@contextmanager
def decision_lock(p, root: Path, runs):
    """Take verdict locks in a fixed order, then the queue lock, for the last read and write only."""
    from . import autonomy, verdicts

    def check():
        if not held():
            raise RuntimeError("queue lock lost")

    with ExitStack() as stack:
        for rid in sorted(runs):
            if not autonomy._is_run_id(rid):
                raise ValueError("cannot recheck an invalid run identifier")
            stack.enter_context(verdicts.verdict_lock(p, rid))
        held = stack.enter_context(_lock(root))
        yield check


def judged(p, q: dict, also=(), *, decision_runs: dict[str, DecisionRuns] | None = None, dry_run=False) -> dict:
    """#1224: read what was said about each done item's run and mark q (from load(); in memory only, never written).

    `rejected` (a done item): why nothing may build on it, with what to do. The newest run of the piece (the item's
    run, or a later `ccx resume` of it) is one the person or the lead said is wrong, or it redoes such a run and has
    not passed (assessment.why_stop). ccx's own soft verdicts never count.
    `latest_run`: the newer run whose verdict counts after a rejection. An explicit queue decision on a
    resume stays with it even when approving it cleared the only rejection. Returns q.

    Normally reads the ledger and each done item's run record, looking for redos only after a rejection.
    Explicit decisions (also) include unfinished pieces and look for rejections in the run records
    even if the ledger append failed. Ordinary accept, q done and its preview must agree on the latest run.
    For a decision, report the runs we could confirm per piece, even before a rejection. This lets the
    caller detect a lost resume on a later read and lock just the runs involved in each decision. Check their
    records too: a verdict can be saved before its ledger entry (#1414)."""
    from .assessment import assess, why_stop

    also = set(also)
    items = {i: it for i, it in q["items"].items() if it.get("run") and (it.get("status") == "done" or i in also)}
    if not items:
        return q
    deciding = bool(also) or decision_runs is not None
    rec = _records(p, confirm=deciding)
    locations = {} if deciding else None
    said, labels = _ledger_says(p, locations)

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

    def redos(item_id, first):
        nonlocal unbooked
        if unbooked is None:
            unbooked = [d.name for d in (p.runs.iterdir() if p.runs.exists() else [])
                        if d.name not in labels and not (d / "final.row").exists()]
        label = f"q:{item_id}"
        mine = [r for r in labels if labels[r] == label]
        found, missing = [], set()
        cwd = (rec(first) or {}).get("cwd")
        for r in {*mine, *unbooked}:
            if r == first or not _not_older(r, first):
                continue
            # A resume keeps the label and cwd. Either its row or a readable child can
            # identify an unreadable link. A q1 in a different project cannot.
            record = rec(r) or {}
            same = cwd and locations is not None and (
                locations.get(r) == cwd or (record.get("label") == label and record.get("cwd") == cwd))
            if redoes(r, first, missing if same else None):
                ts = record.get("ts")
                found.append((float(ts) if isinstance(ts, (int, float)) else 0.0, r))
        return found, min(missing, default=None)

    def latest(first, found):
        if not found:
            return first
        ups = {parent_run(rec(r)) for _, r in found}       # same time: the run nothing else redid is the later one
        return max(found, key=lambda x: (x[0], x[1] not in ups, x[1]))[1]

    def lost_resume(first, ids):
        """Links can stop a decision, never supply a verdict or establish a target on their own."""
        from .autonomy import _is_run_id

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
        rejected = (assess(rec(first))["decision"] == "rejected"
                    or any(redoes(r, first) for r in _later_said_no(said, labels, item_id, first)))
        if not rejected and bound == first and decision_runs is None and item_id not in also:
            continue
        found, missing = redos(item_id, first)
        rejected = rejected or any(assess(rec(r))["decision"] == "rejected" for _, r in found)
        ids = frozenset(r for _, r in found) | {first}
        if not isinstance(bound, str) or bound not in ids:
            missing = bound or first
            bound = first
        new = latest(first, found) if rejected else bound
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
                decision_runs[item_id] = DecisionRuns(ids, new, (rec(new) or {}).get("verdict"), error)
            elif error:  # q done preview
                raise ValueError(error)
        if new != first:
            it["latest_run"] = new
        if not rejected or it["status"] != "done":
            continue
        said_now = assess(rec(new))
        if said_now["decision"] == "rejected":
            it["rejected"] = (f"you rejected this run (`ccx verify {new} --ok 0`): send it back "
                              f"(`ccx resume {new} \"...\"`) or verify it ok first")
        elif new != first:
            why = why_stop(said_now, ok=_run_ok(rec(new)))
            if why:
                why = why.replace("the previous step's", "its").replace("the previous step", "it")
                it["rejected"] = (f"an earlier run of it was rejected and the newer run {new} has not passed ({why}): "
                                  f"wait for it or go on with `ccx resume {new} \"...\"`; once you checked the "
                                  f"work, `ccx verify {new} --ok 1`")
    return q


def _records(p, *, confirm=False):
    """run id -> its record (None when missing or unreadable), each read once."""
    from . import ledger
    cache: dict = {}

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


def _ledger_says(p, locations=None) -> tuple[dict, dict]:
    """Last explicit verdicts and run labels by ID. For decisions, collect working directories in the same read."""
    from . import ledger
    said: dict = {}
    labels: dict = {}
    for row in ledger.rows(p):
        run_id = row.get("run_id")
        if not isinstance(run_id, str):
            continue
        if row.get("type") == "verify" and not row.get("soft"):
            said[run_id] = row.get("ok")
        elif not row.get("type"):
            labels[run_id] = str(row.get("label") or "")
            if locations is not None and labels[run_id].startswith("q:"):
                locations[run_id] = row.get("cwd")
    return said, labels


def _not_older(run_id: str, than: str) -> bool:
    """Run ids start with the second they were made in (ledger.new_run_id): a redo is never from before its run."""
    return run_id[:15] >= than[:15]


def _later_said_no(said: dict, labels: dict, item_id: str, first: str) -> list[str]:
    """The rejected runs that could be a redo of the item's run: not older, and labelled for it (`ccx resume` keeps
    the label) or without a row."""
    return [r for r, ok in said.items() if ok is False and r != first and _not_older(r, first)
            and labels.get(r, f"q:{item_id}") == f"q:{item_id}"]


def _maybe_rejected(p, q: dict) -> bool:
    """Could judged() mark anything? From the ledger alone (`ccx verify` writes there too): no run record is read."""
    items = [(i, it["run"]) for i, it in q["items"].items() if it.get("run") and it.get("status") == "done"]
    if not items:
        return False
    said, labels = _ledger_says(p)
    return any(said.get(run) is False or _later_said_no(said, labels, i, run) for i, run in items)


def _run_ok(record: dict) -> bool:
    """The `ok` of the run's receipt, as delegate.compact gives it (why_stop asks for it)."""
    from .assessment import exit_ok
    try:
        return (exit_ok(record) and (record.get("result") or {}).get("status") not in ("blocked", "failed")
                and record.get("kind") != "env")
    except (KeyError, TypeError, AttributeError):
        return False


def rejected_behind(q: dict, item_id: str) -> list[str]:
    """#1224: the pieces marked `rejected` (judged) that item_id builds on: what it waits for, directly or through
    others, the parts of those, and what the piece it was split from waits for."""
    items = q["items"]
    if not any(it.get("rejected") for it in items.values()):
        return []
    deps = prerequisites(q, item_id)
    return [i for i in q["order"] if i in deps and items[i].get("rejected")]


def prerequisites(q: dict, item_id: str) -> set[str]:
    """Dependencies of this piece, including split parts and inherited dependencies."""
    items = q["items"]
    seen, todo = {item_id}, [item_id]
    while todo:
        x = todo.pop()
        it = items.get(x) or {}
        nxt = list(it.get("deps", []))
        if x != item_id:
            nxt += [k["id"] for k in children(q, x)]
        up, chain = it.get("parent"), {x}
        while up in items and up not in chain:
            chain.add(up)
            nxt += items[up].get("deps", [])
            up = items[up].get("parent")
        for d in nxt:
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen - {item_id}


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


def ready(q: dict, gate: bool = False) -> list[dict]:
    items = q["items"]
    return [items[i] for i in q["order"] if items[i]["status"] == "todo"
            and not open_question(items[i])
            and all(accepted(items.get(d, {}), gate, q) for d in items[i].get("deps", []))
            and not held_by(q, items[i], gate) and not rejected_behind(q, i)]


def waiting(q: dict, gate: bool = False) -> list[dict]:
    """Todo items whose dependencies are all done but not yet accepted (see accepted), or that share a file with a
    finished piece not yet accepted or a partial one (see held_by): they wait on the lead. `partial` names, among
    `on`, the pieces that are only part done (settle one with `ccx q done <id> --ok 1`, or run it again)."""
    items = q["items"]
    out = []
    for i in q["order"]:
        it = items[i]
        deps = [items.get(d, {}) for d in it.get("deps", [])]
        if it["status"] != "todo" or not all(d.get("status") in ("done", "unverified") for d in deps):
            continue
        on = [x for d in deps for x in _unaccepted(d, gate, q)]
        on += [items[j] for j in held_by(q, it, gate) if items[j]["status"] in ("done", "blocked", "unverified")]
        on += [items[j] for j in rejected_behind(q, i)]
        if not on:
            continue
        row = {"id": i, "on": list(dict.fromkeys(x["id"] for x in on))}
        part = list(dict.fromkeys(x["id"] for x in on if x["status"] == "blocked"))
        if part:
            row["partial"] = part
        no = list(dict.fromkeys(x["id"] for x in on if x.get("rejected")))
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
        pending = it["status"] in ("todo", "dep_blocked") and it.get("failures")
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
            for d in items.get(i, {}).get("deps", []):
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
        if kids and all(k["status"] == "done" for k in kids):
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
            out.append({"title": str(p.get("title") or p["brief"][:60]), "brief": str(p["brief"]),
                        "deps": [int(d) for d in p.get("deps", []) if isinstance(d, int)]})
    return out or None


def add_split(root: Path, parent: dict, pieces: list[dict], still=None, **fields) -> list[str] | None:
    """Children of `parent`, their deps given as indexes into the pieces list; the parent waits on them. Each part
    takes the parent's check and where it came from (ccx/plan_check.py: a check typed as `ccx q add --check` runs as
    given, one from a plan runs only a listed command); with none, the parts have none (not verified).
    The parts and the parent's own row (split, plus `fields`) are written in one step, so a refused write leaves the
    parent as it was (#1639). `still(parent as it is now)` is asked under the lock: False -> None, nothing written."""
    ids: list[str] = []
    share = None
    if parent.get("budget_usd") is not None:       # each part gets an equal share of what the parent has left
        budget = Decimal(str(parent["budget_usd"]))
        with localcontext() as ctx:
            # Keep space for the integer digits plus six decimal places, including large finite budgets.
            ctx.prec = max(ctx.prec, budget.adjusted() + 8)
            ctx.rounding = ROUND_DOWN
            left = budget - Decimal(str(parent.get("cost_usd") or 0))
            per_part = max(Decimal(0), left) / max(1, len(pieces))
            cap = per_part.quantize(Decimal("0.000001")) if per_part.is_finite() else per_part
            share = float(cap)
            # The queue stores JSON numbers. Conversion to float can round a large share back up.
            if Decimal(str(share)) > cap:
                share = math.nextafter(share, 0.0)
    with _lock(root):
        q = load(root)
        if still and not still(q["items"][parent["id"]]):
            return None
        rows = []
        for p in pieces:
            deps = [ids[d] for d in p["deps"] if 0 <= d < len(ids)]
            it = _new_item(q, p["title"], p["brief"], deps=deps, parent=parent["id"], check=parent.get("check"),
                           check_from=parent.get("check_from"), kind=parent.get("kind"), mode=parent.get("mode"),
                           to=parent.get("to"), budget_usd=share)
            ids.append(it["id"])
            rows.append({"ev": "add", **it})
        _append_many(root, [*rows, {"ev": "update", "id": parent["id"], **fields, "status": "split",
                                    "summary": f"split into {', '.join(ids)}"}])
    return ids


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


def add_plan(root: Path, plan, request_id: str | None = None) -> dict:
    """Queue a whole plan: `{"tasks": [...]}` (same task shape as `ccx batch`, plus ids + deps, which only the queue
    waits for: `ccx batch` ignores them and says so), task-split's `{"pieces": [...]}`
    (ids + depends_on + files; a piece without a brief gets one from its title, the plan's title, its files and
    what comes before it, and its read/write mode is inferred from its own title) or a bare list. Dependencies may
    name any piece of the plan, earlier or later, or an item already in the queue (a plan id wins over a queue id
    of the same name); they are resolved once every id is known, and an unknown id or a cycle is an error before
    anything is added (it used to be dropped silently, so a piece ran before what it needed). All pieces are written
    in one step: after an error none is in (#1639).
    With a `request_id` (#1573) the same plan asked again adds only the pieces that are not there yet.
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
        return _add_plan(root, tasks, plan_title, request_id, digest)


def _add_plan(root: Path, tasks: list[dict], plan_title: str, request_id: str | None, digest: str | None) -> dict:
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
    titles = {k: str(t.get("title") or t.get("brief") or "")[:80] for k, t in zip(keys, tasks)}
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
    there: set[str] = set()
    for k in order:
        t = tasks[keys.index(k)]
        own = str(t.get("brief") or t["title"])
        brief = own if t.get("brief") else _piece_brief(t, plan_title, titles, deps[k])
        files = [str(f) for f in t.get("files") or []] or None
        uses = ([str(t["uses"])] if isinstance(t.get("uses"), str) else [str(u) for u in t.get("uses") or []]) or None
        it = _new_item(q, str(t.get("title") or own[:60]), brief,
                       deps=[ids.get(d, d) for d in deps[k]], check=t.get("check"), minutes=t.get("minutes"),
                       check_from="plan" if t.get("check") not in (None, "") else None,   # ccx/plan_check.py
                       mode=t.get("mode"), kind=t.get("kind"), to=t.get("to"), files=files, uses=uses,
                       mode_from=None if t.get("brief") else own,     # read or write: from the piece's own words
                       budget_usd=t.get("budget_usd", t.get("budget")),
                       piece_of=(request_id, digest, k) if digest else None)
        ids[k] = it["id"]
        if it.get("already_queued"):
            there.add(k)
        else:
            rows.append({"ev": "add", **it})
    if rows:
        _append_many(root, rows)
    out = {"added": [ids[k] for k in keys if k not in there], "ids": {k: ids[k] for k in keys if not k.startswith("#")}}
    if there:
        out["already_queued"] = [ids[k] for k in keys if k in there]
    if warnings:
        out["warnings"] = warnings
    return out


def overlaps(a: dict, b: dict) -> bool:
    """Two items that name a common file (`files`, from task-split) must not run side by side."""
    fa = {f.replace("\\", "/").removeprefix("./") for f in a.get("files") or []}
    return bool(fa & {f.replace("\\", "/").removeprefix("./") for f in b.get("files") or []})


def shared_uses(a: dict, b: dict, root=None) -> list[str]:
    """#1259: the resources (port, database, file: ccx/resources.py) two items both name; relative paths are read from
    the project folder `root` (the queue's, as load() records it; the current folder when not given)."""
    if not (a.get("uses") and b.get("uses")):
        return []
    from . import resources
    return resources.shared(a, b, root or os.getcwd())


def clash(a: dict, b: dict, root=None) -> bool:
    """A common file or a common resource: the two must not run side by side."""
    return overlaps(a, b) or bool(shared_uses(a, b, root))


SPLIT_HINT = ("If this piece is clearly too big to finish well in one go, don't do half of it: stop with status "
              "blocked, start the summary with SPLIT: and put the parts in next_step as a JSON list of "
              '{"title", "brief", "deps": [indexes of earlier parts], "check"}. ccx queues and routes each part.')


def tree(q: dict) -> list[str]:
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
        lines.append(f"{'  ' * depth}{it['id']} {it['status']:<11} {it['title']}{deps}{who}")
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
    except QueueUnreadable:                       # said, not raised: a handoff is written with this line in it
        from .lang import say
        return say("hint_queue_unreadable")
    open_ = [it for it in q["items"].values() if it["status"] not in TERMINAL + ("split",)]
    pending = [i for i in q["order"] if q["items"][i]["status"] == "unverified"]
    questions = [question["id"] for it in q["items"].values() if (question := open_question(it))]
    if not open_ and not pending and not questions:
        return ""
    from .config import paths
    from .lang import say
    go = ready(q)
    if go and _maybe_rejected(paths(), q):        # #1224; a session start reads no more than that when nothing was
        go = ready(judged(paths(), q))
    hints = [say("hint_queue", n=len(open_), r=len(go))] if open_ else []
    if questions:
        hints.append(say("hint_queue_held", n=len(questions), first=questions[0]))
    if pending:
        hints.append(say("hint_queue_unverified", n=len(pending), ids=" ".join(pending)))
    return " ".join(hints)
