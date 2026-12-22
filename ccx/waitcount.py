"""The session-start line's count of runs that wait for the person, from a small cache in the hub (#1520).

Moved out of ccx/ui.py (#1686) so a session start whose cache is fresh does not import the web UI (http.server,
email, ssl, the console panels); counting again still goes through `ui.waiting`, imported only then."""
from __future__ import annotations

import json
import time

WAITING_TTL_S = 600     # the session-start line may be this old: counting reads every recent run record
FILE = "waiting-count.json"


def waiting_hint(p: Paths, ttl: float = WAITING_TTL_S) -> int:
    """`waiting_count(p, ttl)`'s number."""
    return waiting_count(p, ttl)[0]


def book(p: Paths) -> list | None:
    """What the count depends on that a start can see cheaply: the ledger (a run ended, a verdict or a dismissal
    was recorded). A run just started is running, which is not counted, so the runs folder is not looked at."""
    try:
        st = p.ledger.stat()
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def cached(p: Paths, ttl: float) -> tuple[int, float] | None:
    """(n, when it was counted) from the cache while it is younger than `ttl` and nothing it depends on changed;
    else None. Never raises on a broken cache."""
    try:
        c = json.loads((p.state / FILE).read_text(encoding="utf-8"))
        n = c.get("n") if isinstance(c, dict) else None
        if (type(n) is int and n >= 0 and c.get("ledger") == book(p)
                and 0 <= time.time() - float(c.get("at", 0)) < ttl):
            return n, float(c["at"])
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


def recount(p: Paths, write=None) -> tuple[int, float]:
    """Count now and keep the answer in the cache; `write` (default: tailread.write_json, which never fails) lets
    the start summary's process see a cache it could not write (#1689)."""
    if write is None:
        from .tailread import write_json as write
    ledger = book(p)              # before counting: a change while it counts is seen by the next start
    from . import ui              # only to count again: the cache answered every other start
    n = ui.waiting(p)
    at = time.time()
    write(p.state / FILE, {"n": n, "at": at, "ledger": ledger})
    return n, at


def waiting_count(p: Paths, ttl: float = WAITING_TTL_S) -> tuple[int, float]:
    """(n, when it was counted): `waiting(p)` for the session-start line, from a small cache in the hub when it is
    younger than `ttl`. Counting reads every run record of the last 7 days; several sessions starting at once on a
    cold disk ran past the start hook's 2 s on it (#1520). The cache is counted again when it is older, or when the
    ledger changed (a run ended, a verdict or a dismissal was recorded). Changes that touch run records but not the
    ledger show up at most `ttl` late: a run folder deleted or edited by hand, a project root removed, a run passing
    7 days, a resume just started (its run.json is written at once, the ledger line only when it ends). The start
    summary's process (#1689) counts again after every start, so the cache is usually a few seconds old."""
    return cached(p, ttl) or recount(p)
