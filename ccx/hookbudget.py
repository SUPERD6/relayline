"""Cooperative hook deadline and a complete output checkpoint for hard timeouts."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_local = threading.local()


class Exhausted(BaseException):
    """Internal control flow: broad best-effort hook handlers must not swallow it."""


class Budget:
    def __init__(self, seconds, clock=time.monotonic):
        self.clock = clock
        self.deadline = clock() + seconds if seconds > 0 else None
        self.ready = ""

    def check(self):
        if self.deadline is not None and self.clock() >= self.deadline:
            raise Exhausted()


@contextmanager
def using(budget):
    old = getattr(_local, "budget", None)
    _local.budget = budget
    try:
        yield
    finally:
        _local.budget = old


def check():
    if b := getattr(_local, "budget", None):
        b.check()


def checkpoint(text):
    if b := getattr(_local, "budget", None):
        b.ready = text + "\n" if text else ""
        b.check()


def hints(parts, agent):
    from .commands.common import hook_text
    checkpoint(hook_text("\n\n".join(x for x in parts if x), agent))


HOOK_LOCK_WAIT_S = 0.5      # #1526: the longest a session hook waits for a busy lock (oslock.hold); then it skips


def in_hook() -> bool:
    """True while a session hook command runs (`ccx mem delta`, `ccx turn`, `ccx lead --hint`): its worker thread has
    a budget, and with `[hooks] timeout_s = 0` (no limit) hooktimeout.run still marks the command."""
    if getattr(_local, "budget", None) is not None:
        return True
    from . import hooktimeout
    return hooktimeout._hook is not None


def lock_wait(wait: float) -> float:
    """How long a lock may be waited for: `wait` outside a hook; inside one at most HOOK_LOCK_WAIT_S, and never more
    than half of what is left of the hook's time, so a busy lock costs a skipped step, not the whole hook."""
    if not in_hook():
        return wait
    wait = min(wait, HOOK_LOCK_WAIT_S)
    b = getattr(_local, "budget", None)
    if b is not None and b.deadline is not None:
        wait = min(wait, max(0.0, (b.deadline - b.clock()) / 2))
    return wait
