"""`time.sleep` is one for the whole process: a test that replaces it to count or to skip the waiting would also get what
other threads wait, one left over from an earlier test for instance (#1943)."""
import threading
import time

_real = time.sleep


def own_sleep(then):
    """A `time.sleep` that is `then(seconds)` for the thread that asks for it here and for the one the tests run in;
    every other thread really sleeps."""
    mine = {threading.get_ident(), threading.main_thread().ident}
    return lambda seconds: then(seconds) if threading.get_ident() in mine else _real(seconds)
