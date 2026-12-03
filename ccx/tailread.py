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
    """The offset to read from to see every line stamped after `since`, found from the end: step back `chunk` bytes at a
    time until a whole chunk only has older timestamps. Relies on the file being written in time order (an append-only
    log is). A chunk with no timestamp at all is no evidence and is stepped over; the largest timestamp in a chunk
    counts, so a timestamp inside some tool output can only make this read more, never less. The unterminated last line
    is not part of any chunk (it is read, as the rest, by `read_lines`)."""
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
        while end > 0:
            start = max(0, end - chunk)
            fh.seek(start)
            b = fh.read(end - start)
            if start > 0:
                nl = b.find(b"\n")
                if nl < 0:                   # inside one very long line: nothing to judge here
                    end = start
                    continue
                start, b = start + nl + 1, b[nl + 1:]
            stamps = [_iso(m.group(1)) for m in _TS.finditer(b)]
            if stamps and max(stamps) < since:
                return end
            end = start
    return 0


def write_json(path: Path, obj) -> None:
    """Replace `path` in one step, so a reader (or a second hook running at the same time) never sees half a file.
    A folder that cannot be written is not an error: the next turn just reads more."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
