"""Reading a growing JSON-lines file from where the last read stopped (#842).

A per-turn hook must not re-read a whole session file every turn: the files are tens of MB (up to GB) and the hook has
2 seconds. A reader keeps a small record {off, ino, head, mid} next to what it computed; `fresh()` says whether the
file still is the one that record was made from, `read_lines()` hands back only what was appended since, and
`region_start()` finds where the recent part of a file begins when there is no record yet.

What the record cannot see: a rewrite that keeps the file's size, its inode, its first bytes and the bytes just before
`off` identical, i.e. an in-place edit in the middle. The tools that write these files only append.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

CHUNK = 8 << 20                  # bytes handled between two budget checks / saves
HEAD = 4096                      # the first bytes fingerprinted (fewer when the file was shorter then)
TAIL = 64                        # the bytes just before the offset
_TS = re.compile(rb'"timestamp"\s*:\s*"([^"]{1,64})"')


def _h(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()[:16]


def _iso(s: bytes) -> float:
    try:
        return datetime.fromisoformat(s.decode("ascii", "replace").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def stamp(path, off: int) -> dict:
    """The record for "everything before byte `off` has been read"."""
    st = os.stat(path)
    with open(path, "rb") as fh:
        head = fh.read(min(HEAD, off))
        fh.seek(max(0, off - TAIL))
        mid = fh.read(min(TAIL, off))
    return {"off": off, "ino": st.st_ino, "head": _h(head), "mid": _h(mid)}


def fresh(path, rec) -> bool:
    """Is `path` still the file `rec` was made from, with at least `rec['off']` bytes of it unchanged? Any doubt
    (a smaller file, another inode, other first bytes or other bytes before the offset, a record of the wrong shape)
    says no, and the caller reads again from the start of what it needs."""
    try:
        off = rec["off"]
        if type(off) is not int or off < 0:
            return False
        st = os.stat(path)
        if off > st.st_size or (rec.get("ino") and st.st_ino and rec["ino"] != st.st_ino):
            return False
        with open(path, "rb") as fh:
            head = fh.read(min(HEAD, off))
            fh.seek(max(0, off - TAIL))
            mid = fh.read(min(TAIL, off))
        return rec["head"] == _h(head) and rec["mid"] == _h(mid)
    except (OSError, KeyError, TypeError, AttributeError):
        return False


def read_lines(path, off: int, limit: int = CHUNK) -> tuple[str, int, bool, str]:
    """From byte `off`: (text of the complete lines in about `limit` bytes, the offset after them, more to read,
    the unterminated rest of the file). The rest is only given at the end of the file (a line still being written);
    it is not part of the new offset. Decoding is the whole-file read's: utf-8, bad bytes replaced; a chunk always
    ends at a newline, which no multi-byte character contains."""
    with open(path, "rb") as fh:
        fh.seek(off)
        b = fh.read(limit)
        eof = len(b) < limit
        while not eof and b.rfind(b"\n") < 0:       # one line longer than the chunk: read on to its end
            more = fh.read(limit)
            eof = len(more) < limit
            b += more
        if not eof:
            # a chunk that happens to end exactly at the end of the file is told apart from "more to read" below
            cut = b.rfind(b"\n") + 1
            return b[:cut].decode("utf-8", "replace"), off + cut, True, ""
    cut = b.rfind(b"\n") + 1
    return b[:cut].decode("utf-8", "replace"), off + cut, False, b[cut:].decode("utf-8", "replace")


def region_start(path, size: int, since: float, chunk: int = 1 << 20) -> int:
    """The offset to read from to see every line stamped after `since`, found from the end: step back about `chunk` bytes
    at a time until a window whose lines only have older timestamps. Relies on the file being written in time order (an
    append-only log is). The offset is always the start of a line. A window with no timestamp at all is no evidence and
    is stepped over; the largest timestamp in a window counts, so a timestamp inside some tool output can only make this
    read more, never less. The unterminated last line is not part of any window (`read_lines` gives it as the rest).
    A line longer than the window (a pasted screenshot) widens the window until the line fits. Every round either moves
    `end` strictly back or widens the window, and if `end` ever fails to move, the answer is 0 (read the file from its
    start, which is slow but right) rather than looping."""
    end = size
    with open(path, "rb") as fh:
        while end > 0:                       # the end of the complete lines
            lo = max(0, end - chunk)
            fh.seek(lo)
            k = fh.read(end - lo).rfind(b"\n")
            if k >= 0:
                end = lo + k + 1
                break
            end = lo
        span = chunk
        while end > 0:
            before = end
            lo = max(0, end - span)
            fh.seek(lo)
            b = fh.read(end - lo)
            if lo > 0:
                k = b.find(b"\n")
                if k < 0 or k + 1 >= len(b):   # the line before `end` does not fit in this window: widen it
                    span *= 2
                    continue
                lo, b = lo + k + 1, b[k + 1:]   # whole lines only; the partial first line is for the next window
            stamps = [_iso(m.group(1)) for m in _TS.finditer(b)]
            if stamps and max(stamps) < since:
                return end
            end = lo
            span = chunk
            if end >= before:                  # cannot happen; never spin if it does
                return 0
    return 0


def _sweep(path: Path, keep_s: float | None = None) -> None:
    """Remove `<name>.<pid>.tmp` files whose writer is dead (a hook killed while writing leaves one behind); with
    `keep_s`, also those older than that whatever their pid says (a writer that gives up sooner, its pid reused)."""
    from .osproc import pid_alive
    for old in path.parent.glob(f"{path.name}.*.tmp"):
        try:
            pid = int(old.name[len(path.name) + 1:-4])
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        try:
            if not pid_alive(pid) or (keep_s is not None and time.time() - old.stat().st_mtime > keep_s):
                old.unlink()
        except OSError:
            pass


def read_json(path: Path) -> dict:
    """The JSON object in `path`, for a file that is changed and handed to `save_json`. A missing file is empty, a
    damaged one too (save_json keeps it); one that cannot be read raises, so nothing is written over it."""
    for i in range(3):                # an older ccx writes in place: it may be in the middle of that
        if i:
            time.sleep(0.05)
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
        except FileNotFoundError:
            return {}
        except PermissionError:       # Windows, while another process replaces it
            if i == 2:
                raise
        except (ValueError, RecursionError):
            pass
    return {}


def save_json(path: Path, obj: dict, tries: int = 6) -> None:
    """Replace `path` in one step (under the caller's lock); a damaged file there is first moved to
    `<name>.bad-<time>`. Unlike `write_json` this is for a file worth keeping: OSError when it could not be done, and
    the old file is then as it was. Windows does not replace a file while someone reads it: `tries` times, 0.1 s apart.
    The standalone skills/task-routing/scripts/task_routing.py has its own copy."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    _sweep(path)
    try:
        for i in range(tries):
            try:
                _keep_bad(path)
                tmp.write_text(json.dumps(obj), encoding="utf-8")
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(0.1)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass                      # the next save sweeps it


def damage(path: Path) -> str:
    """Why `path` is not a JSON object; '' when it is one, or is not there. OSError when it cannot be read."""
    why = ""
    for i in range(3):                # looked at again: an older ccx may be in the middle of writing it
        if i:
            time.sleep(0.05)
        try:
            if isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
                return ""
            why = "not a JSON object"
        except FileNotFoundError:
            return ""
        except PermissionError:       # Windows, while another process has it open
            if i == 2:
                raise
        except (ValueError, RecursionError) as e:
            why = type(e).__name__
    return why


def damaged(path: Path) -> list[Path]:
    """`path` when it is damaged, and the damaged ones that `save_json` moved aside. While there is one, "it is not in
    there" is no answer. OSError when `path` cannot be read: that says nothing about what is in it."""
    return ([path] if damage(path) else []) + sorted(f for f in path.parent.glob(f"{path.name}.bad-*") if f.is_file())


def _keep_bad(path: Path) -> None:
    """Move `path` aside when it is damaged."""
    why = damage(path)
    if not why:
        return
    name, n = f"{path.name}.bad-{time.strftime('%Y%m%dT%H%M%S')}", 1
    kept = path.with_name(name)
    while kept.exists():
        n += 1
        kept = path.with_name(f"{name}-{n}")
    os.rename(path, kept)
    print(f"ccx: {path.name} was damaged ({why}); kept as {kept.name}, a new one was started", file=sys.stderr)
    from . import hooktimeout
    hooktimeout.note("Damaged", f"{path.name} kept aside")       # a hook's stderr is rarely seen; `ccx doctor` is


def write_json(path: Path, obj) -> None:
    """Replace `path` in one step, so a reader (or a second hook running at the same time) never sees half a file.
    A folder that cannot be written is not an error: the next turn just reads more."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _sweep(path)
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
