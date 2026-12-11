"""#904 step 2: what each compressed Codex session file (rollout-*.jsonl.zst) says about usage, kept in
<hub>/ccx/codex-zst-usage/ so that a file is decoded once. Experimental (docs/DESIGN.md).

One small JSON per file, keyed by its path under sessions/, its modification time and size. It holds numbers, session
ids, model names and times only: no session text and no absolute path. Anything wrong with it (damaged, an older
layout, a hub that cannot be written) means "not cached", never an error.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Iterator

from . import zstdlines
from .usage import RolloutFolder

FOLD_VERSION = 1          # the folding (usage.RolloutFolder) or the stored layout changed
LIMITS_VERSION = 1        # a limit in zstdlines.Limits changed: a file that was too big or too slow is tried again
NEEDLES = ('"session_meta"', '"turn_context"', '"token_count"')
RETRY_TRIES = 3           # a file that timed out or crashed the decoder is tried again this many times in a row,
RETRY_AFTER_S = 86400     # and after that once a day
NOTICE_FILES, NOTICE_BYTES = 20, 200 * 1000 * 1000      # more than this to decode: say so on stderr
_RANK = {"ok": 2, "partial": 1, "fail": 0}              # a result never replaces a better one of the same file
_SLOW = ("file_timeout", "crash")                       # may go better next time
_NOT_KEPT = ("no_decoder", "total_timeout", "unreadable")   # about this run or this machine, not about the file
_STEM = ".jsonl.zst"
_memo: dict[tuple, dict] = {}   # in this process: `ccx trial report` asks once per delegated run


def forget() -> None:
    """Drop what this process remembers (a test standing in for the next command)."""
    _memo.clear()


def _fail(why: str) -> dict:
    return {"status": "fail", "why": why, "events": [], "quota": []}


def _fold(res: zstdlines.RolloutResult) -> dict:
    """A decoded file as a record. One without a session_meta line is not read: its usage cannot be attributed."""
    if res.status == "fail":
        return _fail(res.why)
    name = res.path.name
    folder = RolloutFolder(name[:-len(_STEM)] if name.endswith(_STEM) else res.path.stem)
    try:
        for line in res.lines:
            folder.feed(line)
    except (AttributeError, TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return _fail("bad_record")           # JSON, but not the shape Codex writes: this file only
    rec = {"status": res.status, "why": res.why, "events": folder.events, "quota": folder.quota}
    if not folder.seen_meta:
        return _fail("no_meta")
    return rec if _well_formed(rec) else _fail("bad_record")


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _well_formed(rec: dict) -> bool:
    """The shape of a record's rows; also what keeps anything but ids, model names and numbers out of the file."""
    return all(len(e) == 7 and _number(e[0]) and isinstance(e[1], str) and (e[2] is None or isinstance(e[2], str))
               and isinstance(e[3], str) and all(_number(v) for v in e[4:]) for e in rec["events"]) and all(
        len(q) == 5 and _number(q[0]) and isinstance(q[1], str) and all(v is None or _number(v) for v in q[2:])
        for q in rec["quota"])


def _load(file: Path, key: list) -> dict | None:
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        if [d["v"], d["limits"], d["rel"], d["mtime_ns"], d["size"]] != [FOLD_VERSION, LIMITS_VERSION, *key]:
            return None
        if d["status"] not in _RANK or not isinstance(d["why"], str) or not _well_formed(d):
            return None
        return d
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _usable(d: dict) -> bool:
    """Whether a stored result stands, or the file is to be decoded again."""
    if d["status"] != "fail" or d["why"] not in _SLOW:
        return True
    try:
        return d["tries"] >= RETRY_TRIES and time.time() - d["last_ts"] <= RETRY_AFTER_S
    except (KeyError, TypeError):
        return False


def _save(file: Path, key: list, rec: dict) -> None:
    if rec["why"] in _NOT_KEPT:
        return
    old = _load(file, key)
    if old and _RANK[rec["status"]] < _RANK[old["status"]]:
        return                               # e.g. another ccx read it while this one gave up
    data = {"v": FOLD_VERSION, "limits": LIMITS_VERSION, "rel": key[0], "mtime_ns": key[1], "size": key[2], **rec}
    if rec["why"] in _SLOW:
        tries = old.get("tries", 0) if old and old["why"] in _SLOW else 0
        data |= {"tries": (tries if isinstance(tries, int) else 0) + 1, "last_ts": time.time()}
    from .ledger import replace
    tmp = file.with_name(f"{file.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        replace(tmp, file)
    except OSError:                          # a hub that cannot be written, or a reader holding the file: not cached
        with contextlib.suppress(OSError):
            tmp.unlink()


def _sweep(cache: Path) -> None:
    """Remove half-written files a killed run left, once they are a day old."""
    with contextlib.suppress(OSError):
        for f in cache.glob("*.tmp"):
            with contextlib.suppress(OSError):
                if f.stat().st_mtime < time.time() - 86400:
                    f.unlink()


def _say(text: str) -> None:
    with contextlib.suppress(OSError, ValueError, AttributeError):
        print(f"ccx: {text}", file=sys.stderr, flush=True)


def read(root: Path, files: list[Path], cache: Path) -> Iterator[tuple[Path, dict]]:
    """(file, record) for every file, remembered ones first. A record is {status, why, events, quota}; status "ok"
    means the file was read in full, "partial" that what is in it may be missing something, "fail" that nothing was
    read. Rows are as usage.RolloutFolder makes them, not yet filtered by time or by excluded sessions."""
    todo: list[tuple[Path, tuple, list | None, Path | None]] = []
    for f in files:
        try:
            st = os.stat(f)
        except OSError:
            yield f, _fail("unreadable")
            continue
        try:
            rel = f.relative_to(root).as_posix()
        except ValueError:                   # e.g. only one of the two has the Windows \\?\ prefix: not cached
            rel = None
        mkey = (str(root), rel or str(f), st.st_mtime_ns, st.st_size)
        if mkey in _memo:
            yield f, _memo[mkey]
            continue
        key = file = None
        if rel is not None:
            key = [rel, st.st_mtime_ns, st.st_size]
            file = cache / (hashlib.sha1(rel.encode("utf-8", "surrogatepass")).hexdigest() + ".json")
            d = _load(file, key)
            if d and _usable(d):
                _memo[mkey] = d
                yield f, d
                continue
        todo.append((f, mkey, key, file))
    if not todo:
        return
    _sweep(cache)
    total = len(todo)
    loud = total > NOTICE_FILES or sum(m[3] for _, m, _, _ in todo) > NOTICE_BYTES
    if loud:
        _say(f"reading {total} compressed Codex session file(s): slow the first time, the results are cached")
    batch = zstdlines.Limits().batch
    with contextlib.closing(zstdlines.iter_rollouts([t[0] for t in todo], NEEDLES)) as results:
        for n, ((f, mkey, key, file), res) in enumerate(zip(todo, results), 1):
            rec = _fold(res)
            if file is not None:
                _save(file, key, rec)        # one by one: an interrupted command keeps what it has decoded
            _memo[mkey] = rec
            if loud and n % batch == 0 and n < total:
                _say(f"{n} of {total} compressed session files read")
            yield f, rec
