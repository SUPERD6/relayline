"""`time.sleep` is one for the whole process: a test that replaces it to count or to skip the waiting would also get what
other threads wait, one left over from an earlier test for instance (#1943)."""
import sys
import threading
import time

_real = time.sleep


def own_sleep(then):
    """A `time.sleep` that is `then(seconds)` for the thread that asks for it here and for the one the tests run in;
    every other thread really sleeps, and so does `subprocess`, which asks again and again until a program with a time limit has ended."""
    mine = {threading.get_ident(), threading.main_thread().ident}

    def sleep(seconds):
        ours = threading.get_ident() in mine and sys._getframe(1).f_globals.get("__name__") != "subprocess"
        return then(seconds) if ours else _real(seconds)
    return sleep
