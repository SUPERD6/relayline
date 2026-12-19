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
        self.stale = False

    def read(self, p):
        documents = {}
        try:
            cfg = config.load_config(p, documents=documents)
        except (OSError, ValueError, RecursionError):
            self.stale = True
            if self.last is not None:
                return self.last
            if config.DEFAULT_TIERS not in documents:
                raise
            return documents[config.DEFAULT_TIERS]
        self.last, self.stale = cfg, False
        return cfg


@dataclass
class _Slot:
    reader: object = None
    done: threading.Event | None = None
    last: dict | None = None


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
    """Wait only for the read we start. An overlapping poll immediately gets the last snapshot."""
    panel = REGISTRY[name]
    key = name, ctx.project, ctx.days
    base = {"panel": name, "schema": panel.schema, "as_of": None, "stale": False, "data": None}

    def failure(why, state="read_error"):
        result = {**base, "ok": False, "state": state, "why_code": why,
                  "config_stale": ctx.config.stale}
        if last is not None:
            result.update(stale=True, as_of=last["as_of"], data=last["data"])
        return result

    with ctx.lock:
        slot = ctx.slots.setdefault(key, _Slot())
        last = slot.last
        if slot.done is not None and not slot.done.is_set():
            if last is None:
                return {**base, "state": "loading", "ok": True, "config_stale": ctx.config.stale}
            return failure("timeout")
        done = slot.done = threading.Event()

    # Keep this request's answer even if another poll starts before the waiter wakes.
    answer = {}

    def read():
        why, state, data = "config", "read_error", None
        try:
            from ..ui import Reader
            if slot.reader is None:
                slot.reader = Reader(ctx.p)
            cfg = ctx.config.read(ctx.p)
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
            answer.update(failure(why, state))
            if data is not None:
                answer["data"] = data
        else:
            answer.update(base, ok=True, state=state, data=data, as_of=time.time(),
                          config_stale=ctx.config.stale)
        with ctx.lock:
            if not why:
                slot.last = answer
            done.set()

    try:
        threading.Thread(target=read, daemon=True).start()
    except RuntimeError:
        with ctx.lock:
            done.set()
            return failure("read_error")
    if done.wait(timeout):
        return answer
    return failure("timeout", "loading" if last is None else "read_error")
