"""The session-start line's count of what waits for the person, from a small cache in the hub (#1520).

Moved out of ccx/ui.py (#1686) so a session start whose cache is fresh does not import the web UI (http.server,
email, ssl, the console panels); counting again still goes through `needsyou.waiting_runs`
and `waiting.asks`, imported only then."""
from __future__ import annotations

import contextlib
import json
import time

WAITING_TTL_S = 600     # the session-start line may be this old: counting reads every recent run record
START_SHARE_S = 0.6     # of the start hook's 2 s, what counting on the spot may take before the last count is shown
FILE = "waiting-count.json"


def waiting_hint(p: Paths, ttl: float = WAITING_TTL_S) -> int:
    """`waiting_count(p, ttl)`'s number."""
    return waiting_count(p, ttl)[0]


def book(p: Paths) -> list | None:
    """What the count depends on that a start can see cheaply: the ledger (a run ended, a verdict or a dismissal
    was recorded), and where ccx/waiting.py reads: jobs put off, holds and issues come and go as files. A run
    just started is running, which is not counted, so the runs folder is not looked at."""
    from .ledger import side_stamp
    try:
        st = p.ledger.stat()
        seen = [st.st_mtime_ns, st.st_size]
    except OSError:
        seen = None
    side = side_stamp(p)                         # #1679: rows kept in side files (rare) change it as well
    from .holds import FOLDERS
    asked = []
    for f in (p.state / "put-off", p.state / "only-person", *(p.state / x for x in FOLDERS), p.state / "intake.json"):
        try:
            asked.append(f.stat().st_mtime_ns)
        except OSError:
            asked.append(None)
    side = list(side) if side else None
    return [seen, side, asked] if any(asked) else [seen, side] if side else seen


def cached(p: Paths, ttl: float | None) -> tuple[int, float] | None:
    """(n, when it was counted) from the cache while it is younger than `ttl` and nothing it depends on changed;
    else None. `ttl=None`: the last count whatever its age and the ledger (#1746), still not one dated ahead of the
    clock. Never raises on a broken cache."""
    try:
        c = json.loads((p.state / FILE).read_text(encoding="utf-8"))
        n, at = (c.get("n"), float(c.get("at", 0))) if isinstance(c, dict) else (None, 0.0)
        age = time.time() - at
        if (type(n) is int and n >= 0 and at > 0 and 0 <= age
                and (ttl is None or (c.get("ledger") == book(p) and age < ttl))):
            return n, at
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


def outdated(p: Paths) -> None:
    """Something that `book` does not see was settled (`ccx q confirm`): the next start counts again, and a hook that has
    no time for it still has the last count."""
    from .tailread import write_json
    with contextlib.suppress(OSError, ValueError, TypeError, RecursionError):
        write_json(p.state / FILE, {**json.loads((p.state / FILE).read_text(encoding="utf-8")), "ledger": "outdated"})


def recount(p: Paths, write=None) -> tuple[int, float]:
    """Count now and keep the answer in the cache; `write` (default: tailread.write_json, which never fails) lets
    the start summary's process see a cache it could not write (#1689)."""
    if write is None:
        from .tailread import write_json as write
    ledger = book(p)              # before counting: a change while it counts is seen by the next start
    from . import needsyou        # only to count again: the cache answered every other start
    from . import viewdata, waiting
    runs = needsyou.waiting_runs(p)                 # with no reader: only verdicts are parsed, and a closed ledger raises (#1567)
    asks = [x for x in waiting.asks(p, scratch=viewdata.scratch_roots(p))[0] if not x["test"]]
    stopped = {rid for rid, stop in runs.items() if stop}
    n = len(runs) + sum(not waiting.told(x, stopped) for x in asks)
    at = time.time()
    write(p.state / FILE, {"n": n, "at": at, "ledger": ledger})
    return n, at


def waiting_count(p: Paths, ttl: float = WAITING_TTL_S, share: float | None = None) -> tuple[int, float]:
    """(n, when it was counted): `needsyou.waiting_runs` and `waiting.asks` for the session-start line, from a small
    cache in the hub when it is younger than `ttl`. Counting reads every run record of the last 7 days; several
    sessions starting at once on a cold disk ran past the start hook's 2 s on it (#1520). The cache is counted again
    when it is older, or when anything `book` looks at changed (the ledger: a run ended, a verdict or a dismissal
    was recorded; a job put off, a hold, the issues). Other changes show up at most `ttl` late: a put-off job
    started or withdrawn since, a line in a work queue that ccx did not write, a run folder deleted or edited by hand, a project root removed, a run passing 7
    days, a resume just started (its run.json is written at once, the ledger line only when it ends). The start
    summary's process (#1689) counts again after every start, so the cache is usually a few seconds old.
    `share` (in a hook): counting on the spot may take this long; past it, the last count and its time, whatever its
    age, and the start summary's process writes a new one (#1746). With no count at all yet it counts in full."""
    hit = cached(p, ttl)
    if hit is not None:
        return hit
    last = cached(p, None) if share is not None else None
    if last is None:
        return recount(p)
    from .hookbudget import Late, within
    try:
        with within(share):
            return recount(p)
    except Late:
        return last
