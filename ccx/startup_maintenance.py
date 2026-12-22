"""Quiet SessionStart maintenance, independent of how much context is printed."""
from __future__ import annotations

import os
import stat as statmod
import time

from . import hooktimeout, oslock

# #1288: the two steps below read the whole history of runs (each unjudged run's record; two `stat`s per run), so
# their time grows without limit with the ledger, and they ran at every session start. The ability table is
# refreshed by each reader on its own (`ccx ability`, routing, roles), so only the probable verdicts are late. The one
# thing a start prints that depends on them is the "N runs wait for you" count (`ui.waiting`): a run that has just
# passed the 12-hour line is counted as waiting for up to this many seconds longer than before. Doing the steps again
# within that time costs time (and, at a few thousand runs, the whole hook budget); `ccx verify --sweep` does the
# verdicts at once, and deleting the stamp file makes the next start do both.
UPKEEP_EVERY_S = 600


def stamp_file(p):
    return p.state / "startup-upkeep.stamp"


def _claim_upkeep(p) -> bool:
    """True when the history-wide upkeep is due now, and then marks it as started. The mark is written before the
    work: a start cut off by the hook's time limit must not make the next start begin the same work again at once.
    A mark that is missing, dated in the future (a restored file, a clock set back) or cannot be read or written
    counts as due, so the worst case is the old behaviour: it runs at every start."""
    f = stamp_file(p)
    try:
        st = f.stat()
        if statmod.S_ISREG(st.st_mode) and 0 <= time.time() - st.st_mtime < UPKEEP_EVERY_S:
            return False
    except OSError:
        pass
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass
    return True


def maintain(p) -> None:
    """Keep the existing order, guards and failure isolation for startup upkeep."""
    from .hookbudget import check

    check()
    try:
        if _claim_upkeep(p):
            from .delegate import soft_verdicts
            from .verdicts import learn_pending_sweep
            try:                    # #1526: lead verdicts left unlearned (busy state); still busy: they wait
                learn_pending_sweep(p)
            except Exception as e:  # noqa: BLE001 — a bad pending record never stops the probable verdicts
                hooktimeout.note(e, "pending learning")
            soft_verdicts(p)
            from .ability import after_verdict
            after_verdict(p)
    except oslock.Busy as e:    # #1526: the learned state was busy: that run and the rest wait for a later sweep
        hooktimeout.busy("implicit verdicts", e)
    except Exception as e:  # noqa: BLE001 — never break session start
        hooktimeout.note(e, "implicit verdicts")
    if os.environ.get("CCX_NO_START_ARCHIVE") != "1":
        try:
            check()
            from .archive_worker import schedule
            schedule(p)
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, "archive scheduling")
    try:
        check()
        from . import projects
        from .config import load_config
        projects.refresh_later(p, load_config(p))
    except Exception as e:  # noqa: BLE001
        hooktimeout.note(e, "project catalog refresh")
    if os.environ.get("CCX_NO_BENCH_REFRESH") != "1":
        check()
        try:
            from . import learn
            learn.refresh_benchmarks_later(p)
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, "benchmark refresh")
