"""Ledger snapshots live for one report call, never across calls or processes."""
import gc
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

_rows = ContextVar("ccx_report_rows", default=None)
_at_it, _was_on, _counted = 0, False, threading.Lock()       # how many are gathering, and whether to switch it on after the last


@contextmanager
def gathering():
    """While thousands of records are read and all of them kept: Python goes through what it has again and again, to find
    rings of things that nobody holds any more. There are none among records, and it takes about an eighth of the time.
    Afterwards it does so as before; with several at once (ccx mcp answers in threads), after the last of them."""
    global _at_it, _was_on
    with _counted:
        if not _at_it:
            _was_on = gc.isenabled()
            gc.disable()
        _at_it += 1
    try:
        yield
    finally:
        with _counted:
            _at_it -= 1
            if not _at_it and _was_on:
                gc.enable()


def read(path, loader):
    cache = _rows.get()
    if cache is None:
        return loader()
    key = path.resolve()
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def held(key, loader):
    """loader()'s result, kept under `key` for the rest of this report call; outside a call (no `once`) it is just
    loader(), so nothing is ever kept across calls or processes. What comes back is shared by every use in the call:
    read it, never change it."""
    cache = _rows.get()
    if cache is None:
        return loader()
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def once(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if _rows.get() is not None:
            return fn(*args, **kwargs)
        token = _rows.set({})
        try:
            return fn(*args, **kwargs)
        finally:
            _rows.reset(token)
    return wrapped
