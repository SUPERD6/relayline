"""Bounded process-local cache of Codex discovery headers, invalidated by stat."""
from __future__ import annotations

from functools import lru_cache

from .config import loads_deep_safe


@lru_cache(maxsize=256)
def _header(path, stamp):
    with path.open(encoding="utf-8", errors="replace") as fh:
        first = loads_deep_safe(fh.readline())
    meta = first.get("payload") if isinstance(first, dict) else None
    if not isinstance(meta, (dict, type(None))) or not isinstance(first, (dict, type(None))):
        raise ValueError("no header of a session")         # as for a line that is no JSON: this file is passed over (#1026)
    return meta or {}


def header(path):
    st = path.stat()
    return _header(path, (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns))
