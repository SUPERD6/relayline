"""Experimental local watcher. Only fixed categories and counts cross the desktop boundary."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from collections import Counter
from pathlib import Path

from . import agents, desk_seen, ledger, notify_desktop, oslock, quota, runners, viewreader, workbench, workspace
from .config import Paths, load_config, notify_settings
from .relay_state import atomic_json

LABELS = {"done": "Work finished", "ask": "Decision needed", "failed": "Check failed",
          "quota": "Quota low", "error": "Agent stopped with an error"}
WINDOW_DAYS = 7          # the same recent window as the work scan; older event hashes are dropped once gone
POLL, MAX_BACKOFF = 5, 300


class SendRefused(RuntimeError):
    """The desktop definitely refused a notification; the batch stays pending."""


def _stamp(at):
    return type(at) is int or type(at) is float and math.isfinite(at)


def _key(*fields):
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _has_hooks(who):
    """A row is some tool's hook speaking: only a tool whose adapter says it has one (`start_hook`) is believed."""
    return who in agents.NAMES and bool(agents.get(who).start_hook)


def _hook(state, line):
    """Fold complete hook summaries only. Discard the session, project, action and any body."""
    events, pairs = state
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return state
    if not isinstance(row, dict):
        return state
    who, session, at = row.get("who"), row.get("session", row.get("session_id")), row.get("t")
    if not _has_hooks(who) or not isinstance(session, str) or not session or not _stamp(at):
        return state
    event = row.get("event", row.get("hook_event_name"))
    subtype = row.get("kind", row.get("notification_type"))
    if event == "PermissionRequest" or (event == "Notification" and subtype in (
            "permission_prompt", "elicitation_dialog", "agent_needs_input")):
        kind = "ask"
    elif event == "Stop":
        kind = "ask" if row.get("question") is True else "done"
    elif event == "StopFailure":
        kind = "quota" if row.get("error") == "rate_limit" else "error"
    else:
        return state
    sid = _key(who, session)
    request = row.get("tool_use_id")
    key = _key("hook", sid, event, request if isinstance(request, str) and request else at, kind)
    if key in events:
        return state
    # Claude can report one prompt twice via different hooks. Consume the pair only once.
    if who == "claude" and (event == "PermissionRequest" or
                            (event == "Notification" and subtype == "permission_prompt")):
        other, stamp = pairs.pop(sid, (event, at))
        if event != other and abs(at - stamp) <= 10:
            events[key] = None
            return state
        pairs[sid] = (event, at)
    events[key] = kind
    return state


def _work(rd):
    index, _ = workbench.collect(rd, None, WINDOW_DAYS)
    for row in index["tasks"]:
        status, facts = row["status"], row.get("facts", {})
        if status in ("asks", "stuck"):
            yield _key("decision", row["key"]), "ask"
            continue
        if status in ("history", "conflict", "running", "stale", "undone"):
            continue
        if facts.get("check") in ("failed", "broken"):
            kind = "failed"
        elif status == "quota":
            kind = "quota"
        elif status in ("review", "unverified", "partial") or (
                facts.get("execution") == "finished" and facts.get("delivery") == "done"):
            kind = "done"
        else:
            continue
        # A queue item may be retried as a different run. A verdict or title edit is not another run.
        yield _key("work", row.get("run_id") or row["key"], kind), kind


def _low_quota(p):
    """Existing local readings only. No CLI probe, refresh or cache write."""
    try:
        pace = quota.pressure(p, write_cache=False)["pace"]
        return {_key("quota", agent, window, w.get("resets_at")): "quota"
                for agent, windows in pace.items() for window, w in windows.items()
                if (w.get("used") or 0) >= .9}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        return {}  # A damaged reading should not silence the board or a failed check.


def _folder(p):
    return workspace.canonical(p.state) / "notify" / desk_seen.host()


class Watcher:
    def __init__(self, p: Paths, settings: dict, send):
        self.p, self.settings, self.send = p, settings, send
        self.reader = viewreader.Reader(p, keep_last=False, wait=3)     # what the first scan misses would be sent as new later
        hook = settings["hook_file"]
        self.hooks = workspace.canonical(Path(hook).expanduser() if hook else p.state / "notify-hooks.jsonl")
        self.state_file = _folder(p) / "state.json"
        self.first = False
        try:
            state = self._load()
        except FileNotFoundError:
            self.first = True
            state = {"seen": {}, "pending": {}, "since": None}
        self.seen = state["seen"]  # event hash -> when it was last in a scan (refreshed daily)
        self.pending = state["pending"]
        self.since = state.get("since")

    def _load(self):
        raw = self.state_file.read_bytes()
        try:
            state = json.loads(raw.decode("utf-8"))
            seen = state.get("seen") if isinstance(state, dict) else None
            if (not isinstance(seen, dict) or not all(isinstance(k, str) and _stamp(t) for k, t in seen.items())
                    or not isinstance(state.get("pending"), dict)
                    or not all(isinstance(k, str) and k in LABELS for k in state["pending"].values())
                    or state.get("since") is not None and not _stamp(state["since"])):
                raise ValueError("unexpected layout")
            return state
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            # Keep the damaged file for a look and start over from a baseline: nothing old is replayed.
            kept = self.state_file.with_name(f"{self.state_file.name}.broken-{time.time_ns()}")
            try:
                ledger.replace(self.state_file, kept)   # waits up to 3 s for a program holding it open
            except PermissionError:
                print(f"ccx notify: state file {self.state_file} is unreadable and another program holds it open; "
                      "close that program and start ccx notify again", file=sys.stderr, flush=True)
                raise SystemExit(3) from None
            print(f"ccx notify: state file was unreadable ({type(exc).__name__}), kept as {kept}; "
                  "starting again from the current events without replaying them", file=sys.stderr, flush=True)
            raise FileNotFoundError from None

    def save(self):
        atomic_json(self.state_file, {"seen": dict(sorted(self.seen.items())), "pending": self.pending,
                                      "since": self.since})

    def _remember(self, keys, now):
        self.seen.update(dict.fromkeys(keys, now))

    def _tidy(self, current, now):
        """Refresh hashes still in a scan once a day; drop those gone for longer than the scan window. A hash that
        is still in a scan is never dropped, so an event still listed (an old hook line) cannot fire again."""
        day, window = 86400, WINDOW_DAYS * 86400
        changed = False
        for key, seen_at in list(self.seen.items()):
            if key in current:
                if now - seen_at >= day:
                    self.seen[key], changed = now, True
            elif now - seen_at > window:
                del self.seen[key]
                changed = True
        return changed

    def poll(self, full=None, now=None):
        current = dict(_work(self.reader))
        current.update(self.reader.every("notify-quota", 30, lambda: _low_quota(self.p)))
        hooks, _ = self.reader.lines(self.hooks, _hook, ({}, {}))
        current.update(hooks)
        if now is None:
            now = time.time()
        if self.first:  # don't replay a week's history the first time someone turns this on
            self.first = False
            self._remember(current, now)
            self.save()
            return
        if self._tidy(current, now):
            self.save()
        new = {k: v for k, v in current.items() if k not in self.seen and k not in self.pending}
        # Remember the other half of a paired approval even if the hook log rotates.
        paired = [k for k, v in new.items() if v is None]
        if paired:
            self._remember(paired, now)
            for k in paired:
                del new[k]
            self.save()
        if not new and not self.pending:
            return
        if full is None:
            full = notify_desktop.full_screen(self.settings["hold_programs"])
        self.pending.update(new)
        if full and self.since is None:
            self.since = now
            self.save()
            return
        if full and now - self.since < self.settings["hold_seconds"]:
            if new:
                self.save()
            return
        if self.since is not None or len(self.pending) > 2:  # after a hold, or a burst: one line of counts
            counts = Counter(self.pending.values())
            line = ", ".join(f"{label} ({counts[k]})" for k, label in LABELS.items() if counts[k])
            self._deliver(dict(self.pending), line, now)
        else:
            for key, kind in list(self.pending.items()):
                self._deliver({key: kind}, LABELS[kind], now)

    def _deliver(self, batch, line, now):
        # Reserve before calling the desktop. A crash after handoff must not replay a toast.
        since = self.since
        self._remember(batch, now)
        for key in batch:
            del self.pending[key]
        self.since = None
        self.save()
        if self.send(line) is False:  # definite refusal, retry on a later scan
            for key in batch:
                del self.seen[key]
            self.pending.update(batch)
            self.since = since
            self.save()
            raise SendRefused("ccx notify: desktop notification failed, kept for retry")


def run(p: Paths, *, once=False) -> int:
    settings = notify_settings(load_config(p))
    if not settings["enabled"]:
        raise ValueError("ccx notify is experimental and off. Set enabled = true under [notify] in <hub>/ccx/tiers.toml")
    folder = _folder(p)
    try:
        lock = oslock.take(folder / "watch.lock", 0, lambda: RuntimeError("ccx notify is already running"))
    except oslock.Unlockable:
        raise RuntimeError("ccx notify: cannot lock its state") from None
    owner = folder / "owner.json"
    try:
        pid = os.getpid()
        atomic_json(owner, {"ccx_pid": pid, "ccx_start": runners.proc_start(pid)})
        watcher = Watcher(p, settings, notify_desktop.send)
        failures, explained = 0, False
        while True:
            try:
                watcher.poll()
                failures = 0
            except (RuntimeError, OSError) as exc:
                if once:
                    raise
                failures += 1
                wait = min(POLL * 2 ** failures, MAX_BACKOFF)
                note = f" ({failures} in a row, next try in {wait} s)" if failures > 1 else ""
                print(f"{exc}{note}", file=sys.stderr, flush=True)
                if isinstance(exc, SendRefused) and not explained:
                    explained = True
                    print(notify_desktop.failure_hint(), file=sys.stderr, flush=True)
            if once:
                return 0
            time.sleep(min(POLL * 2 ** failures, MAX_BACKOFF))
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            owner.unlink(missing_ok=True)
        finally:
            oslock.let_go(lock)
