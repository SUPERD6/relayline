"""Shared resources (#1259, experimental): two pieces of work that use the same port, database or file do not run at
the same time, wherever they are on this machine, and ccx says which one waits for which.

A piece says what it uses when it is split (task-split's `uses`): `port:3000`, `db:<name or path>`, `file:<path>`.
Nothing is guessed: no port is probed, no database opened, no brief read for a number. A piece that names nothing is
never held, and no clash is claimed for it.

Inside one queue the existing rule for `files` (ccx/queue.py) takes `uses` too. Across folders, a piece that names
something takes a small claim file in the hub (`<hub>/ccx/resources/<key>.json`) before it starts and removes it
when its piece is over (`q run`: when the item's work, its review fix rounds and retries included, is back). A claim
belongs to the ccx process that made it and its queue item: it counts while that process is the one that made it;
only when the process is gone are the run records asked (is the claim's run, or a later run on it, still going?).
Reading all claims, deciding and writing one's own happen under one OS file lock (ccx/oslock.py), so two folders
cannot both take the same thing; when the lock cannot be had, that is said and no promise is made.

First in time goes first. A piece that has to wait keeps a waiting record with the time it first asked: it holds back
only pieces that asked later for the same thing, never the ones before it, so nobody waits for each other. A waiting
record of a process that is gone counts for nothing. Nothing is ended and nobody else's piece is touched. What cannot
be told (a claim or run record that cannot be read, a claim from another machine, a process whose start cannot be
read) is said as `unknown` and never blocks: ccx neither calls it free nor holds the piece for it."""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import uuid
from contextlib import contextmanager
from hashlib import sha1
from pathlib import Path

from . import oslock
from .runners import ccx_alive, pid_alive, proc_start

SESSION = uuid.uuid4().hex          # this process: its own claims are the queue's / the batch's business, not a clash
POLL = 2.0                          # seconds between two looks while a piece waits for a claim from another process
WAIT_MAX = 2 * 3600                 # `q run` / `batch` wait this long in all (added up), then leave the pieces and say so
LOCK_WAIT = 5.0                     # seconds to get the claims lock before saying it could not be had
GONE_DAYS = 1                       # a claim whose process is certainly gone, or a left `.tmp`, is removed after this
UNSURE_DAYS = 7                     # a claim that cannot be read, or is from another machine (its process cannot be
                                    # asked), is removed after this; one whose process cannot be told is never removed

KINDS = ("port", "db", "file")
HOW = ("write a resource as port:3000, db:<name or file path> or file:<path> (a port is a number from 1 to 65535; "
       "a relative path is read from the project folder; a folder is written as its path, and only the very same "
       "path counts as the same thing)")

_PATHLIKE = re.compile(r"^[A-Za-z]:|[\\/]|^[.~]|\.(db|sqlite3?|sql|mdb)$", re.I)
_OPAQUE = re.compile(r"://|^[\w.-]+:\d+")           # a URL or host:port is a name, not a path


def pause() -> None:
    """The wait between two looks (the one place that sleeps; tests replace it)."""
    time.sleep(POLL)


def _path(value: str, base) -> str:
    full = os.path.realpath(os.path.join(str(base), os.path.expanduser(value)))
    return os.path.normcase(full).replace("\\", "/")


def norm(spec, base) -> str:
    """One name for one thing: `port:3000`, `db:app_test` or `db:<absolute path>`, `file:<absolute path>`. Case,
    `./`, relative or absolute, `\\` or `/`, drive letter case: all one spelling. ValueError (with how to write it)
    for a prefix it does not know, a port that is not a port, or nothing after the prefix."""
    s = str(spec).strip()
    kind, sep, value = s.partition(":")
    kind, value = kind.strip().lower(), value.strip().strip("\"'").strip()
    if not sep or kind not in KINDS or not value:
        raise ValueError(f"unknown resource {s!r}: {HOW}")
    if kind == "port":
        if not value.isdigit() or not 0 < int(value) < 65536:
            raise ValueError(f"port {value!r} is not a number from 1 to 65535: {HOW}")
        return f"port:{int(value)}"
    if kind == "db" and (_OPAQUE.search(value) or not _PATHLIKE.search(value)):
        return "db:" + value.lower()
    return f"{kind}:{_path(value, base)}"


def keys(uses, base) -> list[str]:
    """The canonical resources of a `uses` list (a bare string counts as one); ValueError when one is not valid."""
    if uses in (None, "", []):
        return []
    if isinstance(uses, str):
        uses = [uses]
    if not isinstance(uses, (list, tuple)):
        raise ValueError(f"`uses` is a list of resources: {HOW}")
    return list(dict.fromkeys(norm(u, base) for u in uses))


def item_keys(it: dict, base) -> tuple[list[str], str | None]:
    """(resources, None) of a queue item or plan task, or ([], why) when its `uses` cannot be read: an old or hand
    edited file must not stop a run, it is said as unknown."""
    try:
        return keys(it.get("uses"), base), None
    except ValueError as e:
        return [], str(e)


def shared(a: dict, b: dict, base) -> list[str]:
    """The resources two items both name (empty when either names none or one cannot be read)."""
    ka, kb = item_keys(a, base)[0], item_keys(b, base)[0]
    return [k for k in ka if k in kb]


# --- claims across folders ---------------------------------------------------------------------------------------

def _dir(p) -> Path:
    return Path(p.state) / "resources"


def _write(f: Path, c: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8", newline="")
    os.replace(tmp, f)


class _Busy(Exception):
    pass


@contextmanager
def _locked(p):
    """The claims lock (an OS lock: it goes with the process however it ends). Yields None when held, else why it
    could not be had; the caller then goes on and says there is no promise."""
    try:
        f = oslock.take(_dir(p) / ".lock", LOCK_WAIT, _Busy)
    except (_Busy, oslock.Unlockable) as e:
        yield str(e) or "another process kept the lock"
        return
    try:
        yield None
    finally:
        oslock.let_go(f)


def _chain(p, run: str) -> bool | None:
    """Is the run (or a later run on it: a review's fix round, a retry, a resume) still going? None: a record that
    might belong to the chain cannot be read."""
    ids, unreadable = {run}, False
    try:
        names = sorted(n for n in os.listdir(Path(p.runs)) if n >= run)
    except OSError:
        return None
    from . import ledger
    for n in names:
        try:
            rec = ledger.read_record(Path(p.runs) / n / "run.json")
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unreadable = True
            continue
        if not isinstance(rec, dict):
            unreadable = True
            continue
        if n == run or rec.get("review_of") in ids or rec.get("resumed_from") in ids:
            ids.add(n)
            if rec.get("state") in ("running", "starting") and ccx_alive(rec):
                return True
    return None if unreadable else False


def _gone_process(c: dict) -> bool:
    """Is the process that made this claim certainly not the one running now (on this machine)?"""
    pid = c.get("pid")
    if c.get("host") != socket.gethostname() or type(pid) is not int or pid <= 0:
        return False
    if not pid_alive(pid):
        return True
    from .recover import _start_matches
    return _start_matches(c.get("start"), proc_start(pid)) is False


def _chains(p, wanted: list[str]) -> dict:
    """{run id: _chain(...)} for the claims that name something in `wanted` and whose process is gone: reading the run
    records is the slow part, so it is done before the lock is taken, not under it (a claim whose process is gone
    does not come back). Claims for other things are not looked into."""
    out: dict = {}
    d = _dir(p)
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            c = json.loads((d / n).read_text(encoding="utf-8"))
            run = c.get("run")
            if isinstance(c, dict) and c.get("session") != SESSION and isinstance(run, str) and run \
                    and Path(run).name == run and run not in out and any(k in wanted for k in c.get("uses") or []) \
                    and _gone_process(c):
                out[run] = _chain(p, run)
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _state(p, c: dict, f: Path, chains: dict | None = None) -> tuple[str, str]:
    """("live" | "gone" | "unknown", why) for a claim: the process that made it first, the run records only when that
    process is gone."""
    host = c.get("host")
    if host != socket.gethostname():
        return "unknown", f"claimed on another machine ({host}), whose processes cannot be asked from here"
    pid = c.get("pid")
    if type(pid) is not int or pid <= 0:
        return "unknown", "the claim names no process"
    if pid_alive(pid):
        from .recover import _start_matches
        same = _start_matches(c.get("start"), proc_start(pid))
        if same is True:
            return "live", ""
        if same is None:
            return "unknown", (f"process {pid} is running but ccx cannot read when it started, so it cannot tell whether "
                               f"it is still the ccx that made the claim in {f}; if that ccx has ended, delete the file")
        why = f"process {pid} is another process now"
    else:
        why = f"process {pid} is gone"
    run = c.get("run")
    if isinstance(run, str) and run and Path(run).name == run:
        going = chains[run] if chains is not None and run in chains else _chain(p, run)
        if going:
            return "live", ""
        if going is None:
            return "unknown", f"{why}, and the run records after run {run} cannot all be read, so a later run on it may go on"
    return "gone", why


def _age(f: Path) -> float:
    try:
        return time.time() - f.stat().st_mtime
    except OSError:
        return 0.0


def _tidy(f: Path, days: float) -> None:
    if _age(f) > days * 86400:
        try:
            f.unlink()
        except OSError:
            pass


def holders(p, wanted: list[str], waiting_before: tuple | None = None, chains: dict | None = None,
            clean: bool = True) -> dict:
    """Who holds any of `wanted` now: {"holders": [{item, project, run, resources, pid, waiting}], "unknown": [why]}.
    A going claim always holds. A waiting record holds only when `waiting_before` = (time, key) is given and it asked
    earlier. Ends nothing; removes a claim file only when its piece is certainly over (at once), a left `.tmp`
    (GONE_DAYS), or one that cannot be read / is from another machine and is old (UNSURE_DAYS); `clean=False` (a look,
    as `ccx q ls` does) removes nothing: only a start (`acquire`) cleans up."""
    tidy = _tidy if clean else (lambda f, days: None)
    out: dict = {"holders": [], "unknown": []}
    d = _dir(p)
    try:
        names = sorted(n for n in os.listdir(d) if n != ".lock")
    except FileNotFoundError:
        return out
    except OSError as e:
        out["unknown"].append(f"the claims folder cannot be read ({type(e).__name__})")
        return out
    for n in names:
        f = d / n
        if n.endswith(".tmp"):
            tidy(f, GONE_DAYS)                     # left by a ccx that died between writing and renaming
            continue
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(c, dict):
                raise ValueError("not an object")
            ts = float(c.get("ts"))
            theirs = [k for k in c.get("uses") or [] if k in wanted]
        except (OSError, ValueError, TypeError):
            out["unknown"].append(f"claim {f} cannot be read, so what it holds is not known")
            tidy(f, UNSURE_DAYS)
            continue
        waiting = c.get("state") == "waiting"
        if c.get("session") == SESSION:
            continue
        if not theirs:
            if _gone_process(c):
                tidy(f, GONE_DAYS)                 # an old leftover for something else: cleared, never read into
            continue
        if waiting and not (waiting_before and (ts, n[:-5]) < waiting_before):
            continue
        state, why = _state(p, c, f, chains)
        if state == "live":
            out["holders"].append({"item": c.get("item"), "project": c.get("root"), "run": c.get("run"),
                                   "resources": theirs, "pid": c.get("pid"), "waiting": waiting})
        elif state == "unknown":
            out["unknown"].append(f"{c.get('item') or n} ({', '.join(theirs)}): {why}")
            if c.get("host") != socket.gethostname() or _gone_process(c):
                tidy(f, UNSURE_DAYS)               # cannot be told, and its process is gone or far away: a week
        else:
            try:
                if clean:
                    f.unlink()                      # its piece is certainly over: nothing is left to wait for
            except OSError:
                pass
    return out


def _key(root, item_id: str) -> str:
    return sha1(f"{SESSION}|{os.path.normcase(str(root))}|{item_id}".encode("utf-8")).hexdigest()[:16]


def acquire(p, root, item_id: str, wanted: list[str]) -> dict:
    """Take `wanted` for a piece about to start: {"key": claim key or None, "holders": [...], "unknown": [...]}.
    Reading the others, deciding and writing one's own record are one step under the claims lock (the slow part,
    the run records of claims whose process is gone, is read before it).
    A piece that has to wait leaves a waiting record that keeps the time it first asked (asking again does not move
    it), so a later piece cannot get in front of it; when it can go, the record becomes its claim."""
    key = _key(root, item_id)
    f = _dir(p) / f"{key}.json"
    chains = _chains(p, wanted)
    with _locked(p) as why:
        first = time.time()
        try:
            old = json.loads(f.read_text(encoding="utf-8"))
            if old.get("state") == "waiting":
                first = float(old["ts"])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        got = holders(p, wanted, waiting_before=(first, key), chains=chains)
        c = {"key": key, "session": SESSION, "pid": os.getpid(), "start": proc_start(os.getpid()),
             "host": socket.gethostname(), "root": str(root), "item": item_id, "uses": wanted, "ts": first,
             "run": None, "state": "waiting" if got["holders"] else "active"}
        try:
            _write(f, c)
        except OSError as e:
            got["unknown"].append(f"the claim could not be written ({type(e).__name__})")
            return {**got, "key": None}
    if why:
        got["unknown"].append(f"the claims could not be locked ({why}): two folders could start on the same thing "
                              "at once, and ccx cannot promise otherwise")
    if got["holders"]:
        return {**got, "key": None}
    return {**got, "key": key}


def attach(p, key: str | None, run_id: str) -> None:
    """Tell the claim which run it is for (only read when its process is gone)."""
    if not key:
        return
    f = _dir(p) / f"{key}.json"
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        c["run"] = run_id
        _write(f, c)
    except (OSError, ValueError):
        pass


def release(p, key: str | None) -> None:
    if not key:
        return
    try:
        (_dir(p) / f"{key}.json").unlink()
    except OSError:
        pass


def withdraw(p, root, item_id: str) -> None:
    """Give up this piece's place in the line (it is not being asked about now, so it must not hold others back)."""
    f = _dir(p) / f"{_key(root, item_id)}.json"
    try:
        if json.loads(f.read_text(encoding="utf-8")).get("state") == "waiting":
            f.unlink()
    except (OSError, ValueError, AttributeError):
        pass


def drop_waiting(p) -> None:
    """This process's waiting records: they end with the run that made them (a record of a gone process counts for
    nothing anyway)."""
    d = _dir(p)
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        if n.endswith(".json"):
            try:
                c = json.loads((d / n).read_text(encoding="utf-8"))
                if c.get("session") == SESSION and c.get("state") == "waiting":
                    (d / n).unlink()
            except (OSError, ValueError, AttributeError):
                pass


# --- what is said about it -----------------------------------------------------------------------------------------

def who(h: dict) -> str:
    run = f", run {h['run']}" if h.get("run") else ""
    return f"{h.get('item') or '?'} (project {h.get('project')}{run})"


class Report:
    """What a `q run` or `batch` has to say about resources: who waited for whom, what could not be told. Prints a
    line to stderr when a piece starts to wait (the result comes only at the end), once per piece and holder."""

    def __init__(self, label: str = "ccx", again: str = "`ccx q run`"):
        self.label, self.again = label, again
        self.waited, self.unknown, self.gave_up = {}, {}, []   # id -> {for: [holder]} / id -> [why]
        self.waited_s = 0.0
        self._said: set = set()

    def hold(self, item: str, found: list[dict], *, other_process: bool, will_wait: bool = True) -> None:
        rows = self.waited.setdefault(item, {"for": []})["for"]
        for h in found:
            if h not in rows:
                rows.append(h)
        sig = (item, tuple(sorted(f"{h.get('project')}|{h.get('item')}" for h in found)))
        if other_process and sig not in self._said:
            self._said.add(sig)
            what = "; ".join(who(h) + " uses " + ", ".join(h["resources"]) for h in found)
            tail = ("it starts by itself when that ends (nothing is ended, nothing of the other's is touched)"
                    if will_wait else f"--once does not wait: it stays todo, run {self.again} again later")
            print(f"{self.label}: {item} waits for {what}; {tail}", file=sys.stderr, flush=True)

    def unsure(self, item: str, why: str) -> None:
        if why not in self.unknown.setdefault(item, []):
            self.unknown[item].append(why)

    def peers(self, item: str, n: int) -> None:
        """This piece names what it uses and `n` pieces going at the same time do not."""
        if n:
            self.unsure(item, f"{n} other piece{'s' if n != 1 else ''} going at the same time did not say what "
                        "they use, so it cannot be told whether they clash")

    def pause(self) -> bool:
        """Wait one step; False when the waiting added up is over WAIT_MAX (the pieces stay, said in the result)."""
        if self.waited_s > WAIT_MAX:
            return False
        t0 = time.monotonic()
        pause()
        self.waited_s += time.monotonic() - t0
        return True

    def give_up(self, ids) -> None:
        self.gave_up = sorted(set(self.gave_up) | set(ids))

    def tick(self, seconds: float) -> bool:
        """Count `seconds` of waiting that was spent on something else (a local piece ran meanwhile); False when
        the waiting added up is over WAIT_MAX."""
        self.waited_s += seconds
        return self.waited_s <= WAIT_MAX

    def out(self, started=lambda item: True) -> dict:
        """The `resource_clash` field: {} when there is nothing to say."""
        out: dict = {}

        def then(i: str) -> str:
            if started(i):
                return "started"
            if i in self.gave_up:
                return (f"gave up after waiting {WAIT_MAX // 3600} h: not started, left as it was; "
                        f"run {self.again} again later")
            return f"not started, left as it was (nothing waits any more); run {self.again} again later"

        if self.waited:
            out["waited"] = {i: {**w, "then": then(i)} for i, w in self.waited.items()}
        if self.gave_up:
            out["gave_up"] = {"ids": self.gave_up, "next": f"they waited {WAIT_MAX // 3600} h in all for a run that "
                              f"is still going: {self.again} again when it has ended"}
        if self.unknown:
            out["unknown"] = {i: {"why": w, "meaning": "started without waiting: ccx could not tell whether it clashes; "
                                  "to be safe, wait for the other one yourself or give this piece its own port, "
                                  "database or folder"} for i, w in self.unknown.items()}
        if out:
            out["note"] = ("a piece under `waited` names a port, database or file that another piece going at the time "
                           "also names: the first one in went first, this one was held back; nothing was ended")
        return out


def words(p, root, q: dict, it: dict, wq) -> str:
    """What `ccx q ls` says about a todo piece that names resources ('' when nothing to say); reads, writes nothing."""
    mine, err = item_keys(it, root)
    if err:
        return f"cannot tell what it uses: {err}"
    if not mine:
        return ""
    parts = []
    for j in wq.held_by(q, it):
        other = q["items"][j]
        if other["status"] in ("doing", "todo") and (s := shared(it, other, root)):
            parts.append(f"{j} ({', '.join(s)})")
    found = holders(p, mine, clean=False)
    here = os.path.normcase(os.path.realpath(str(root)))
    parts += [f"{who(h)} ({', '.join(h['resources'])})" for h in found["holders"]
              if os.path.normcase(os.path.realpath(str(h.get("project") or ""))) != here]
    text = f"waits for {'; '.join(parts)}" if parts else ""
    if found["unknown"]:
        text += ("; " if text else "") + "cannot tell: " + "; ".join(found["unknown"][:2])
    return text


def run_gated(p, tasks: list[dict], reqs: list, run_one, width: int) -> tuple[list, dict]:
    """`ccx batch` with `uses`: run `reqs` at most `width` at a time, never two that name the same resource, nor one
    that another process holds; the earlier task in the plan goes first. Waits at most WAIT_MAX in all: tasks not
    run by then come back as {"label", "ok": False, "skipped": why}. -> (records in plan order, resource_clash)."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    wanted = []
    for t in tasks:
        base = Path(t.get("cwd") or os.getcwd())
        wanted.append(keys(t.get("uses"), base))          # a bad one raises here, before anything runs
    ids = [str(t.get("id") or f"#{i}") for i, t in enumerate(tasks)]
    report = Report("ccx batch", "`ccx batch` for them")
    recs, pending, live = [None] * len(reqs), list(range(len(reqs))), {}
    held_by_others: set = set()                       # indexes another process's claim held when last asked

    def job(i: int, key):
        try:
            return run_one(reqs[i])
        finally:
            release(p, key)

    def give_up() -> None:
        """The waiting is over: only the tasks another process's claim holds are given up; the others (they only
        waited for a free place, or behind a given-up task) are looked at again."""
        nonlocal pending
        mine = [i for i in pending if i in held_by_others]
        if not mine and not live:
            mine = list(pending)                    # nothing else can free them: no endless loop
        report.give_up(ids[i] for i in mine)
        for i in mine:
            recs[i] = {"label": ids[i], "ok": False,
                       "skipped": f"waited {WAIT_MAX // 3600} h for a run that is still going: not run"}
            withdraw(p, tasks[i].get("cwd") or os.getcwd(), ids[i])
        pending = [i for i in pending if i not in mine]
        held_by_others.difference_update(mine)

    try:
        with ThreadPoolExecutor(max_workers=max(1, width)) as ex:
            while pending or live:
                claimed, held_back, asked, foreign = [], [], set(), False
                for i in list(pending):
                    if len(live) + len(claimed) >= width:
                        break
                    if wanted[i]:
                        ahead = [j for j in [*live.values(), *[c[0] for c in claimed], *held_back]
                                 if set(wanted[i]) & set(wanted[j])]
                        if ahead:
                            report.hold(ids[i], [{"item": ids[j], "project": str(tasks[j].get("cwd") or os.getcwd()),
                                                  "run": None, "resources": sorted(set(wanted[i]) & set(wanted[j]))}
                                                 for j in ahead], other_process=False)
                            held_back.append(i)
                            continue
                        asked.add(i)
                        got = acquire(p, tasks[i].get("cwd") or os.getcwd(), ids[i], wanted[i])
                        for why in got["unknown"]:
                            report.unsure(ids[i], why)
                        if got["holders"]:
                            report.hold(ids[i], got["holders"], other_process=True)
                            foreign = True
                            held_by_others.add(i)
                            held_back.append(i)
                            continue
                        held_by_others.discard(i)
                        claimed.append((i, got["key"]))
                    else:
                        claimed.append((i, None))
                    pending.remove(i)
                for i in pending:                           # not asked about this time: no place in the line meanwhile
                    if wanted[i] and i not in asked:
                        withdraw(p, tasks[i].get("cwd") or os.getcwd(), ids[i])
                going =[*live.values(), *[c[0] for c in claimed]]
                for i in going:
                    if wanted[i]:
                        report.peers(ids[i], sum(1 for j in going if not wanted[j]))
                for i, key in claimed:
                    live[ex.submit(job, i, key)] = i
                if not live:
                    if pending and not report.pause():      # only another process's claim holds them
                        give_up()
                    continue
                # a task held by another folder is asked about again every POLL seconds, not only when one of ours ends
                t0 = time.monotonic()
                done, _ = wait(list(live), timeout=POLL if foreign else None, return_when=FIRST_COMPLETED)
                for f in done:
                    recs[live.pop(f)] = f.result()
                if foreign and not report.tick(time.monotonic() - t0):
                    give_up()
    finally:
        drop_waiting(p)
    return recs, report.out(lambda item: item not in report.gave_up)
