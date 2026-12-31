"""Time while the computer is awake. A limit on work (a sub-agent's time, a check's, how long it may be silent) must not
run out because the lid was closed: whether a wait or a clock counts sleep differs between systems and Python versions,
so it is told from the one thing they share, a short wait that took far longer than it should. And `keep`: while work is
going on, the computer is asked not to go to sleep by itself."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

STEP = 1.0              # whoever watches a limit looks at least this often
GAP = 30.0              # a look this late: the computer slept, or this process was held still. Neither is work done
MAINS_LOOK = 30.0       # plugged in or not is looked at this often


def _clock() -> float:
    """Seconds that go on while the computer sleeps and that setting its clock does not move."""
    for name in ("CLOCK_BOOTTIME", "CLOCK_MONOTONIC"):          # Linux; macOS (time.monotonic stands still there)
        if hasattr(time, name):
            return time.clock_gettime(getattr(time, name))
    return time.monotonic()                                     # Windows


def began() -> float:
    """The time of day this computer started at, sleep counted. Not for Windows: runners.clock_base."""
    return round(time.time() - _clock(), 3)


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


def on_mains() -> bool:
    """Is it plugged in? A computer without a battery is; so is one that cannot say."""
    if os.name != "nt":
        return True
    import ctypes
    state = (ctypes.c_ubyte * 12)()                             # SYSTEM_POWER_STATUS; its first byte: 0 = on battery
    return not ctypes.WinDLL("kernel32").GetSystemPowerStatus(state) or state[0] != 0


def keep(until: threading.Event) -> None:
    """Until that is set, the computer does not go to sleep by itself (the screen may, and a person can still send it to
    sleep). Only while plugged in. To be called in a thread of its own: Windows forgets the wish when the thread ends, and
    so does macOS when this process does. Other systems: nothing."""
    if sys.platform == "darwin":
        try:
            holder = subprocess.Popen(["/usr/bin/caffeinate", "-s", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)         # -s: on mains only
        except OSError:
            return
        until.wait()
        holder.terminate()
        holder.wait()
    elif os.name == "nt":
        import ctypes
        wish, held = ctypes.WinDLL("kernel32").SetThreadExecutionState, False
        while not until.is_set():
            if (want := on_mains()) != held:
                wish(0x80000001 if want else 0x80000000)        # ES_CONTINUOUS, with ES_SYSTEM_REQUIRED
                held = want
            until.wait(MAINS_LOOK)
        wish(0x80000000)
