"""Read-only panel queries. One Context belongs to one UI server, never to the whole process."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from .. import config
from .panels import quota

REGISTRY = {"quota": quota}


class DisplayConfig:
    """Only display reads may fall back. Commands, settings and action checks still use strict load_config."""
    def __init__(self):
        self.last = None

    def read(self, p):
        """Return both values together. A concurrent GET may repair the settings during collection."""
        documents = {}
        try:
            cfg = config.load_config(p, documents=documents)
        except (OSError, ValueError, RecursionError):
            if self.last is not None:
                return self.last, True
            if config.DEFAULT_TIERS not in documents:
                raise
            return documents[config.DEFAULT_TIERS], True
        self.last = cfg
        return cfg, False


@dataclass
class _Slot:
    reader: object = None
    done: threading.Event | None = None
    last: dict | None = None
    answer: dict | None = None      # what the read going on now will say; complete once `done` is set
    started: float = 0


@dataclass(frozen=True)
class Context:
    p: config.Paths
    project: Path | None = None
    days: float = 7
    config: DisplayConfig = field(default_factory=DisplayConfig)
    slots: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    reader: object = None


def run_panel(name: str, ctx: Context, *, timeout: float = 2) -> dict:
    """At most one read at a time: polls that overlap share it, and none waits past `timeout` from its start, so
    once a read is stuck every poll is answered at once with the last snapshot."""
    panel = REGISTRY[name]
    key = name, ctx.project, ctx.days
    base = {"panel": name, "schema": panel.schema, "as_of": None, "stale": False, "data": None}

    def failure(why, state="read_error", *, config_stale=None):
        if config_stale is None:  # timeout: the only known configuration is the retained snapshot's
            config_stale = last["config_stale"] if last else False
        result = {**base, "ok": False, "state": state, "why_code": why,
                  "config_stale": config_stale}
        if last is not None:
            result.update(stale=True, as_of=last["as_of"], data=last["data"])
        return result

    with ctx.lock:
        slot = ctx.slots.setdefault(key, _Slot())
        last = slot.last
        if slot.done is not None and not slot.done.is_set():
            done, answer, start = slot.done, slot.answer, False
            timeout = min(timeout, slot.started + timeout - time.monotonic())
        else:
            # Keep this read's answer even if another one starts before a waiter wakes.
            done, answer, start = threading.Event(), {}, True
            slot.done, slot.answer, slot.started = done, answer, time.monotonic()

    def read():
        why, state, data = "config", "read_error", None
        config_stale = True
        try:
            from ..ui import Reader
            if slot.reader is None:
                slot.reader = Reader(ctx.p)
            cfg, config_stale = ctx.config.read(ctx.p)
            query = replace(ctx, reader=slot.reader)
            with config.display_snapshot(ctx.p, cfg):
                why = "read_error"
                candidate = panel.collect(query)
            why = "bad_shape"
            state = panel.state(candidate)
            if state in ("ok", "unknown"):
                data, why = candidate, None
            elif state == "read_error":
                data, why = candidate, "read_error"
                if last is not None and hasattr(panel, "retained"):
                    data = panel.retained(last["data"], candidate)
            elif state == "loading":
                why = "timeout"
            else:
                state = "read_error"
        except (KeyError, TypeError, ValueError, AttributeError):
            if why != "config":
                why = "bad_shape"
        except Exception:  # noqa: BLE001 — only reason codes cross the HTTP boundary
            pass
        if why:
            answer.update(failure(why, state, config_stale=config_stale))
            if data is not None:
                answer["data"] = data
        else:
            answer.update(base, ok=True, state=state, data=data, as_of=time.time(),
                          config_stale=config_stale)
        with ctx.lock:
            if not why:
                slot.last = answer
            done.set()

    if start:
        try:
            threading.Thread(target=read, daemon=True).start()
        except RuntimeError:
            answer.update(failure("read_error"))
            done.set()
    if done.wait(max(0, timeout)):
        return answer
    return failure("timeout", "loading" if last is None else "read_error")
