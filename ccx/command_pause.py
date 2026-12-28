"""One local command decision, for the offline adapter trial only (#2252).

The caller owns both ends of this in-process channel. The worker waits in request() before doing
anything, while the trusted host reads next() and answers the exact preview. A disconnect closes
the channel. Pending requests and replies cannot be restored from a file or from chat text.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from threading import Condition
from typing import Callable

# The fixture has two public operations and takes no arguments. No arbitrary command line, environment
# or tool-supplied title can be presented as an instruction or enter a receipt.
_COMMANDS = (("fixture", "check"), ("fixture", "list"))
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")


def supported(adapter: str) -> bool:
    """No shipping provider has a verified per-command reply channel yet."""
    return type(adapter) is str and adapter == "fixture"


@dataclass(frozen=True, slots=True)
class Preview:
    project: str
    job: str
    argv: tuple[str, ...]
    nonce: str


@dataclass
class _Request:
    preview: Preview
    deadline: float
    seen: bool = False
    answer: bool | None = None


class Channel:
    """One job on one connection. The host supplies public IDs and a check of the existing policy.

    An answer is not permission by itself. The worker must get True from request() on this same
    connection. The provider remains responsible for applying its own restrictions and for
    reporting execution and success separately. Nothing in this module runs a command.
    """
    def __init__(self, adapter: str, *, project: str, job: str, allowed: Callable[[tuple[str, ...]], bool],
                 trial: bool = False):
        if not supported(adapter):
            raise ValueError("this adapter does not support command decisions")
        if trial is not True:
            raise ValueError("per-command decisions require the offline trial")
        if not callable(allowed) or not all(type(x) is str and _ID.fullmatch(x) for x in (project, job)):
            raise ValueError("supply public project and job IDs and a policy check")
        self._project, self._job, self._allowed = project, job, allowed
        self._condition = Condition()
        self._closed = False
        self._used: set[bytes] = set()
        self._pending: _Request | None = None

    def _permits(self, argv: tuple[str, ...]) -> bool:
        try:
            return self._allowed(argv) is True
        except Exception:
            return False

    def request(self, request_id: str, argv: tuple[str, ...], *, timeout: float) -> bool:
        """Ask once, waiting for a decision. Any ambiguous reply or failed recheck is a refusal."""
        if type(request_id) is not str or not _ID.fullmatch(request_id) or request_id.startswith("interaction_"):
            return False
        token = hashlib.sha256(request_id.encode("ascii")).digest()
        with self._condition:
            if self._closed or token in self._used or len(self._used) >= 4096:
                return False
            self._used.add(token)
        if (type(timeout) not in (float, int) or not 0 < timeout <= 300
                or type(argv) is not tuple or len(argv) != 2 or not all(type(x) is str for x in argv)
                or argv not in _COMMANDS):
            return False
        deadline = time.monotonic() + timeout
        if not self._permits(argv):
            return False
        ticket = Preview(self._project, self._job, argv, secrets.token_hex(16))
        req = _Request(ticket, deadline)
        with self._condition:
            if self._closed or self._pending is not None or time.monotonic() >= deadline:
                return False
            self._pending = req
            self._condition.notify_all()
        try:
            with self._condition:
                self._condition.wait_for(lambda: self._pending is not req or req.answer is not None,
                                         timeout=max(0.0, deadline - time.monotonic()))
                if self._pending is not req or req.answer is not True or time.monotonic() >= deadline:
                    return False
            # Keep this call outside the lock. A cancellation or disconnect must be able to
            # invalidate the answer while the adapter is checking its policy.
            if not self._permits(argv):
                return False
            with self._condition:
                if self._pending is not req or time.monotonic() >= deadline:
                    return False
                self._pending = None
                return True
        finally:
            with self._condition:
                if self._pending is req:
                    self._pending = None
                self._condition.notify_all()

    def next(self, *, timeout: float) -> Preview | None:
        """Take the next question for this job. There is at most one outstanding request."""
        if type(timeout) not in (float, int) or not 0 <= timeout <= 300:
            return None
        with self._condition:
            self._condition.wait_for(lambda: self._closed or self._pending is not None and not self._pending.seen,
                                     timeout=timeout)
            req = self._pending
            if req is None or req.seen or time.monotonic() >= req.deadline:
                return None
            req.seen = True
            return req.preview

    def answer(self, question: Preview, *, allow: bool) -> bool:
        """Return whether this answer was recorded, not whether a command ran."""
        with self._condition:
            req = self._pending
            if (req is None or req.preview is not question or not req.seen or req.answer is not None
                    or type(allow) is not bool or time.monotonic() >= req.deadline):
                return False
            req.answer = allow
            self._condition.notify_all()
            return True

    def cancel(self, question: Preview) -> bool:
        with self._condition:
            if self._pending is None or self._pending.preview is not question:
                return False
            self._pending = None
            self._condition.notify_all()
            return True

    def close(self) -> None:
        """A lost connection cancels its request, including an answer not yet handed back."""
        with self._condition:
            self._closed = True
            self._pending = None
            self._condition.notify_all()
