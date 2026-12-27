"""Cooperative hook deadline and a complete output checkpoint for hard timeouts."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_local = threading.local()
_note = None        # hooktimeout.note while a hook command runs (set by hooktimeout.recording), else None


class Exhausted(BaseException):
    """Internal control flow: broad best-effort hook handlers must not swallow it."""


class Budget:
    def __init__(self, seconds, clock=time.monotonic):
        self.clock = clock
        self.deadline = clock() + seconds if seconds > 0 else None
        self.ready = ""
        self.lock = threading.Lock()
        self.closed = False         # set by the hook runner when it prints `ready` at the hard limit
        self.parts: tuple = ()      # `plan`: what this hook says, in order
        self.begun = -1             # `part`: the last of them that began, and whether its text is in `ready`
        self.begun_saved = False
        self.taken_back: set = set()        # `take_back`: said, then taken out of `ready` again

    def left_out(self) -> list[str] | None:
        """The parts that are not in `ready`: not begun, or cut off half-way. None: this hook named no parts."""
        if not self.parts:
            return None
        first = self.begun + 1 if self.begun_saved else max(self.begun, 0)
        return [name for i, name in enumerate(self.parts) if i >= first or name in self.taken_back]

    def take(self) -> str:
        """`ready` for printing at the hard limit; no later `checkpoint` saves anything after this (#1509)."""
        with self.lock:
            self.closed = True
            return self.ready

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


class Late(BaseException):
    """A step's own share of the hook's time (`within`) ran out; the step that asked for the share catches it."""


def check():
    if b := getattr(_local, "budget", None):
        b.check()
        share = getattr(_local, "share", None)
        if share is not None and b.clock() >= share:
            raise Late()


@contextmanager
def within(seconds: float):
    """Give the steps inside at most `seconds` of the running hook's time: past that, `check()` raises Late (#1746).
    Outside a hook command (no budget), or in one without a limit (`[hooks] timeout_s = 0`), it limits nothing."""
    b = getattr(_local, "budget", None)
    old = getattr(_local, "share", None)
    if b is not None and b.deadline is not None:
        end = b.clock() + seconds
        _local.share = end if old is None else min(old, end)
    try:
        yield
    finally:
        _local.share = old


def plan(*names) -> None:
    """The parts the running hook goes through, in order, so that the log of a hook that ran out of time can say which
    ones it left out. `part` names the one that begins; a name that is not planned is passed over."""
    if b := getattr(_local, "budget", None):
        b.parts, b.begun, b.begun_saved = names, -1, False


def part(name: str) -> None:
    """See `plan`. Once the runner has taken `ready`, nothing moves any more: the log says what was printed."""
    if (b := getattr(_local, "budget", None)) and name in b.parts:
        with b.lock:
            if not b.closed:
                b.begun_saved, b.begun = False, b.parts.index(name)


def take_back(name: str) -> None:
    """The text of this part is about to be saved over without it: the log says it is left out (see `plan`)."""
    if (b := getattr(_local, "budget", None)) and name in b.parts:
        with b.lock:
            if not b.closed:
                b.taken_back.add(name)


def checkpoint(text, on_saved=None):
    """Save `text` as what a cut-off hook prints; `on_saved` runs once it is saved, before the deadline check, so
    what it marks as shown (#1509) is marked only when the text is sure to be printed. Once the hook runner has
    taken `ready` at the hard limit, nothing is saved and `on_saved` does not run."""
    if b := getattr(_local, "budget", None):
        with b.lock:
            if b.closed:
                raise Exhausted()
            b.ready = text + "\n" if text else ""
            b.begun_saved = b.begun >= 0
    if on_saved is not None:
        on_saved()
    if b:
        b.check()


def saved() -> str:
    """What `checkpoint` saved last in this hook command ('' for none), for a step that failed after it (#1555)."""
    b = getattr(_local, "budget", None)
    return b.ready.removesuffix("\n") if b else ""


def hook_text(text: str, as_: str | None) -> str:
    """What a session hook prints. Codex (0.164) reads hook output that starts with '[' or '{' as JSON, and when it
    isn't, the hook counts as failed and nothing reaches the conversation (H7: every ccx line starts with '[ccx').
    A plain first line keeps it text."""
    if as_ == "codex" and text.lstrip()[:1] in ("[", "{"):
        return "From ccx (shared memory and delegated work):\n" + text
    return text


def hints(parts, agent, on_saved=None):
    checkpoint(hook_text("\n\n".join(x for x in parts if x), agent), on_saved)


HOOK_LOCK_WAIT_S = 0.5      # #1526: the longest a session hook waits for a busy lock (oslock.hold); then it skips


def in_hook() -> bool:
    """True while a session hook command runs (`ccx mem delta`, `ccx turn`, `ccx lead --hint`): its worker thread has
    a budget, and with `[hooks] timeout_s = 0` (no limit) hooktimeout.run still marks the command."""
    return getattr(_local, "budget", None) is not None or _note is not None


def note(error, step: str) -> None:
    """hooktimeout.note for what it is built on itself (oslock), which cannot import it back; nothing outside a hook."""
    if _note is not None:
        _note(error, step)


def time_left() -> float | None:
    """What is left of the running hook's time; None outside a hook, and in one without a limit."""
    b = getattr(_local, "budget", None)
    return None if b is None or b.deadline is None else max(0.0, b.deadline - b.clock())


def lock_wait(wait: float) -> float:
    """How long a lock may be waited for: `wait` outside a hook; inside one at most HOOK_LOCK_WAIT_S, and never more
    than half of what is left of the hook's time, so a busy lock costs a skipped step, not the whole hook."""
    if not in_hook():
        return wait
    wait = min(wait, HOOK_LOCK_WAIT_S)
    left = time_left()
    return wait if left is None else min(wait, left / 2)
