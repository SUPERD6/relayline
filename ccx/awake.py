"""Time while the computer is awake. A limit on work (a sub-agent's time, a check's, how long it may be silent) must not
run out because the lid was closed: whether a wait or a clock counts sleep differs between systems and Python versions,
so it is told from the one thing they share, a short wait that took far longer than it should."""
from __future__ import annotations

import threading
import time

STEP = 1.0              # whoever watches a limit looks at least this often
GAP = 30.0              # a look this late: the computer slept, or this process was held still. Neither is work done


def _clock() -> float:
    """Seconds that go on while the computer sleeps and that setting its clock does not move."""
    for name in ("CLOCK_BOOTTIME", "CLOCK_MONOTONIC"):          # Linux; macOS (time.monotonic stands still there)
        if hasattr(time, name):
            return time.clock_gettime(getattr(time, name))
    return time.monotonic()                                     # Windows


class Awake:
    """`now()`: seconds awake since this was made. Somebody has to ask every STEP seconds or so, or it counts as sleep."""

    def __init__(self, clock=None):
        self._clock, self._lock = clock or _clock, threading.Lock()
        self._last, self._awake, self._slept = self._clock(), 0.0, 0.0

    def now(self) -> float:
        with self._lock:
            at = self._clock()
            late, self._last = max(0.0, at - self._last), at
            if late > GAP:
                self._slept += late
            else:
                self._awake += late
            return self._awake

    def slept(self) -> int:
        """Whole seconds it slept so far; 0 as a rule."""
        self.now()
        return round(self._slept)
