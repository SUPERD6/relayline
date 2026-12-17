"""Shared resources (#1259, experimental): two pieces of work that use the same port, database or file do not run at
the same time, wherever they are on this machine, and ccx says which one waits for which.

A piece says what it uses when it is split (task-split's `uses`): `port:3000`, `db:<name or path>`, `file:<path>`.
Nothing is guessed: no port is probed, no database opened, no brief read for a number. A piece that names nothing is
never held, and no clash is claimed for it.

Inside one queue the existing rule for `files` (ccx/queue.py) takes `uses` too. Across folders, a piece that names
something writes a small claim file in the hub (`<hub>/ccx/resources/<key>.json`) before it starts and removes it when
it ends. A claim counts while its run (or, before the run exists, the process that made it) is still going, judged
from ccx's own run records and process numbers only. The first claim in time wins; a later one waits and starts by
itself when the earlier one has ended, failed, been stopped or lost its process. Nothing is ended and nobody else's
piece is touched. What cannot be told (a claim or run record that cannot be read, a claim from another machine, a
process number that proves nothing) is said as `unknown` and never blocks: ccx neither calls it free nor holds the
piece for it."""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path

from .runners import ccx_alive, pid_alive, proc_start, same_process

SESSION = uuid.uuid4().hex          # this process: its own claims are the queue's / the batch's business, not a clash
POLL = 2.0                          # seconds between two looks while a piece waits for a claim from another process
WAIT_MAX = 2 * 3600                 # a `q run` waits this long in all, then leaves the pieces todo and says so
STALE_DAYS = 1                      # a claim that is certainly over and older than this is removed when read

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


def _state(p, c: dict) -> tuple[str, str]:
    """("live" | "gone" | "unknown", why) for a claim, from ccx's own records only."""
    host = c.get("host")
    if host != socket.gethostname():
        return "unknown", f"claimed on another machine ({host}), whose processes cannot be asked from here"
    run = c.get("run")
    if isinstance(run, str) and run and Path(run).name == run:
        from . import ledger
        try:
            rec = ledger.read_record(Path(p.runs) / run / "run.json")
        except FileNotFoundError:
            rec = None
        except (OSError, ValueError):
            return "unknown", f"the record of run {run} cannot be read"
        if rec is not None and not isinstance(rec, dict):
            return "unknown", f"the record of run {run} is not a record"
        if rec:
            if rec.get("state") not in ("running", "starting"):
                return "gone", f"run {run} is {rec.get('state')}"
            if rec.get("ccx_pid"):
                return ("live", "") if ccx_alive(rec) else ("gone", f"the ccx process of run {run} is gone")
    pid = c.get("pid")
    if type(pid) is not int or pid <= 0:
        return "unknown", "the claim names no process"
    if not pid_alive(pid):
        return "gone", f"process {pid} is gone"
    return ("live", "") if same_process(pid, c.get("start")) else ("gone", f"process {pid} is another process now")


def holders(p, wanted: list[str], before: tuple | None = None) -> dict:
    """Who holds any of `wanted` now: {"holders": [{item, project, run, resources, pid}], "unknown": [why]}. `before`
    = (ts, key): only claims made earlier count (the first in time wins). Reads files only; ends nothing."""
    out: dict = {"holders": [], "unknown": []}
    d = _dir(p)
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except FileNotFoundError:
        return out
    except OSError as e:
        out["unknown"].append(f"the claims folder cannot be read ({type(e).__name__})")
        return out
    for n in names:
        f = d / n
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(c, dict):
                raise ValueError("not an object")
            ts = float(c.get("ts"))
            theirs = [k for k in c.get("uses") or [] if k in wanted]
        except (OSError, ValueError, TypeError):
            out["unknown"].append(f"claim {n} cannot be read, so what it holds is not known")
            continue
        if c.get("session") == SESSION or not theirs or (before and (ts, n[:-5]) >= before):
            continue
        state, why = _state(p, c)
        if state == "live":
            out["holders"].append({"item": c.get("item"), "project": c.get("root"), "run": c.get("run"),
                                   "resources": theirs, "pid": c.get("pid")})
        elif state == "unknown":
            out["unknown"].append(f"{c.get('item') or n} ({', '.join(theirs)}): {why}")
        elif time.time() - ts > STALE_DAYS * 86400:
            try:
                f.unlink()                  # over for sure and a day old: housekeeping of ccx's own file
            except OSError:
                pass
    return out


def acquire(p, root, item_id: str, wanted: list[str]) -> dict:
    """Take `wanted` for a piece about to start: {"key": claim key or None, "holders": [...], "unknown": [...]}. The
    claim is written first and the earlier ones read after it, so two that ask together are ordered by their time
    stamps and exactly one of them goes on; the one that lost removes its claim and gets holders."""
    key = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    now = time.time()
    c = {"key": key, "session": SESSION, "pid": os.getpid(), "start": proc_start(os.getpid()),
         "host": socket.gethostname(), "root": str(root), "item": item_id, "uses": wanted, "ts": now, "run": None}
    try:
        _write(_dir(p) / f"{key}.json", c)
    except OSError as e:
        return {"key": None, "holders": [], "unknown": [f"the claim could not be written ({type(e).__name__})"]}
    got = holders(p, wanted, before=(now, key))
    if got["holders"]:
        release(p, key)
        return {**got, "key": None}
    return {**got, "key": key}


def attach(p, key: str | None, run_id: str) -> None:
    """Tell the claim which run it is for (then its state is the run record's)."""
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


# --- what is said about it -----------------------------------------------------------------------------------------

def who(h: dict) -> str:
    run = f", run {h['run']}" if h.get("run") else ""
    return f"{h.get('item') or '?'} (project {h.get('project')}{run})"


class Report:
    """What a `q run` or `batch` has to say about resources: who waited for whom, what could not be told. Prints a
    line to stderr when a piece starts to wait (the result comes only at the end), once per piece and holder."""

    def __init__(self, label: str = "ccx"):
        self.label, self.waited, self.unknown, self.gave_up = label, {}, {}, []   # id -> {for: [holder]} / id -> [why]
        self._said: set = set()
        self._t0: float | None = None

    def hold(self, item: str, found: list[dict], *, other_process: bool) -> None:
        rows = self.waited.setdefault(item, {"for": []})["for"]
        for h in found:
            if h not in rows:
                rows.append(h)
        sig = (item, tuple(sorted(f"{h.get('project')}|{h.get('item')}" for h in found)))
        if other_process and sig not in self._said:
            self._said.add(sig)
            print(f"{self.label}: {item} waits for {'; '.join(who(h) + ' uses ' + ', '.join(h['resources']) for h in found)}"
                  f"; it starts by itself when that ends (nothing is ended, nothing of the other's is touched)",
                  file=sys.stderr, flush=True)

    def unsure(self, item: str, why: str) -> None:
        if why not in self.unknown.setdefault(item, []):
            self.unknown[item].append(why)

    def pause(self) -> bool:
        """Wait one step; False when the total wait is over WAIT_MAX (the pieces stay todo, said in the result)."""
        self._t0 = self._t0 if self._t0 is not None else time.monotonic()
        if time.monotonic() - self._t0 > WAIT_MAX:
            return False
        pause()
        return True

    def out(self, started=lambda item: True) -> dict:
        """The `resource_clash` field: {} when there is nothing to say."""
        out: dict = {}
        if self.waited:
            out["waited"] = {i: {**w, "then": "started" if started(i) else "still waiting"} for i, w in self.waited.items()}
        if self.gave_up:
            out["gave_up"] = {"ids": self.gave_up, "next": f"they waited more than {WAIT_MAX // 3600} h for a run that is "
                              "still going and stay todo: `ccx q run` again when it has ended"}
        if self.unknown:
            out["unknown"] = {i: {"why": w, "meaning": "started without waiting: ccx could not tell whether it clashes; "
                                  "to be safe, wait for the other one yourself or give this piece its own port, "
                                  "database or folder"} for i, w in self.unknown.items()}
        if out:
            out["note"] = ("a piece under `waited` names a port, database or file that another piece going at the time "
                           "also names: the first one in ran, this one waited for it; nothing was ended")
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
    found = holders(p, mine)
    here = os.path.normcase(os.path.realpath(str(root)))
    parts += [f"{who(h)} ({', '.join(h['resources'])})" for h in found["holders"]
              if os.path.normcase(os.path.realpath(str(h.get("project") or ""))) != here]
    text = f"waits for {'; '.join(parts)}" if parts else ""
    if found["unknown"]:
        text += ("; " if text else "") + "cannot tell: " + "; ".join(found["unknown"][:2])
    return text


def run_gated(p, tasks: list[dict], reqs: list, run_one, width: int) -> tuple[list, dict]:
    """`ccx batch` with `uses`: run `reqs` at most `width` at a time, never two that name the same resource, nor one
    that another process holds; the earlier task in the plan goes first. -> (records in plan order, resource_clash)."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    wanted = []
    for t in tasks:
        base = Path(t.get("cwd") or os.getcwd())
        wanted.append(keys(t.get("uses"), base))          # a bad one raises here, before anything runs
    ids = [str(t.get("id") or f"#{i}") for i, t in enumerate(tasks)]
    report, recs, pending, live = Report("ccx batch"), [None] * len(reqs), list(range(len(reqs))), {}

    def job(i: int, key):
        try:
            return run_one(reqs[i])
        finally:
            release(p, key)

    with ThreadPoolExecutor(max_workers=max(1, width)) as ex:
        while pending or live:
            claimed, held_back = [], []
            for i in list(pending):
                if len(live) + len(claimed) >= width:
                    break
                if wanted[i]:
                    ahead = [j for j in [*live.values(), *[c[0] for c in claimed], *held_back] if set(wanted[i]) & set(wanted[j])]
                    if ahead:
                        report.hold(ids[i], [{"item": ids[j], "project": str(tasks[j].get("cwd") or os.getcwd()),
                                              "run": None, "resources": sorted(set(wanted[i]) & set(wanted[j]))}
                                             for j in ahead], other_process=False)
                        held_back.append(i)
                        continue
                    got = acquire(p, tasks[i].get("cwd") or os.getcwd(), ids[i], wanted[i])
                    for why in got["unknown"]:
                        report.unsure(ids[i], why)
                    if got["holders"]:
                        report.hold(ids[i], got["holders"], other_process=True)
                        held_back.append(i)
                        continue
                    claimed.append((i, got["key"]))
                else:
                    claimed.append((i, None))
                pending.remove(i)
            for i, key in claimed:
                live[ex.submit(job, i, key)] = i
            if not live:
                if pending:
                    pause()                 # only another process's claim holds them: look again (no cap: Ctrl+C ends it)
                continue
            done, _ = wait(list(live), return_when=FIRST_COMPLETED)
            for f in done:
                recs[live.pop(f)] = f.result()
    return recs, report.out()
