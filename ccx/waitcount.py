"""The session-start line's count of runs that wait for the person, from a small cache in the hub (#1520).

Moved out of ccx/ui.py (#1686) so a session start whose cache is fresh does not import the web UI (http.server,
email, ssl, the console panels); counting again still goes through `ui.waiting`, imported only then."""
from __future__ import annotations

import json
import time

WAITING_TTL_S = 600     # the session-start line may be this old: counting reads every recent run record


def waiting_hint(p: Paths, ttl: float = WAITING_TTL_S) -> int:
    """`waiting(p)` for the session-start line, from a small cache in the hub when it is younger than `ttl`.
    Counting reads every run record of the last 7 days; several sessions starting at once on a cold disk ran past
    the start hook's 2 s on it (#1520). The cache is counted again when it is older, or when the ledger changed
    (a run ended, a verdict or a dismissal was recorded). Changes that touch run records but not the ledger show
    up at most `ttl` late: a run folder deleted or edited by hand, a project root removed, a run passing 7 days, a
    resume just started (its run.json is written at once, the ledger line only when it ends). Never raises on a broken cache: it is counted again."""
    from .tailread import write_json
    f = p.state / "waiting-count.json"
    try:
        st = p.ledger.stat()
        book = [st.st_mtime_ns, st.st_size]
    except OSError:
        book = None
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        n = c.get("n") if isinstance(c, dict) else None
        if (type(n) is int and n >= 0 and c.get("ledger") == book
                and 0 <= time.time() - float(c.get("at", 0)) < ttl):
            return n
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    from . import ui              # only to count again: the cache answered every other start
    n = ui.waiting(p)
    write_json(f, {"n": n, "at": time.time(), "ledger": book})
    return n
