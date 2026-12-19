"""Experimental local watcher. Only fixed categories and counts cross the desktop boundary."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from . import desk_seen, notify_desktop, oslock, quota, runners, ui, workbench, workspace
from .config import Paths, load_config, notify_settings
from .relay_state import atomic_json

LABELS = {"done": "Work finished", "ask": "Decision needed", "failed": "Check failed",
          "quota": "Quota low", "error": "Agent stopped with an error"}


def _key(*fields):
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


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
    if who not in ("claude", "codex") or not isinstance(session, str) or not session or type(at) is not int:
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
    index, _ = workbench.collect(rd, None, 7)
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
        self.reader = ui.Reader(p, keep_last=False)
        hook = settings["hook_file"]
        self.hooks = workspace.canonical(Path(hook).expanduser() if hook else p.state / "notify-hooks.jsonl")
        self.state_file = _folder(p) / "state.json"
        self.first = False
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.first = True
            state = {"seen": [], "pending": {}, "since": None}
        if (not isinstance(state, dict) or not isinstance(state.get("seen"), list)
                or not all(isinstance(k, str) for k in state["seen"])
                or not isinstance(state.get("pending"), dict)
                or not all(isinstance(k, str) and k in LABELS for k in state["pending"].values())
                or state.get("since") is not None and type(state["since"]) not in (int, float)):
            raise ValueError("invalid notify state")
        self.seen = set(state["seen"])
        self.pending = state["pending"]
        self.since = state.get("since")

    def save(self):
        atomic_json(self.state_file, {"seen": sorted(self.seen), "pending": self.pending, "since": self.since})

    def poll(self, full=None, now=None):
        current = dict(_work(self.reader))
        current.update(self.reader.every("notify-quota", 30, lambda: _low_quota(self.p)))
        hooks, _ = self.reader.lines(self.hooks, _hook, ({}, {}))
        current.update(hooks)
        if self.first:  # don't replay a week's history the first time someone turns this on
            self.first = False
            self.seen.update(current)
            self.save()
            return
        new = {k: v for k, v in current.items() if k not in self.seen and k not in self.pending}
        # Remember the other half of a paired approval even if the hook log rotates.
        paired = [k for k, v in new.items() if v is None]
        if paired:
            self.seen.update(paired)
            for k in paired:
                del new[k]
            self.save()
        if not new and not self.pending:
            return
        if full is None:
            full = notify_desktop.full_screen(self.settings["hold_programs"])
        if now is None:
            now = time.time()
        self.pending.update(new)
        if full and self.since is None:
            self.since = now
            self.save()
            return
        if full and now - self.since < self.settings["hold_seconds"]:
            if new:
                self.save()
            return
        if self.since is not None:
            counts = Counter(self.pending.values())
            line = ", ".join(f"{label} ({counts[k]})" for k, label in LABELS.items() if counts[k])
            self._deliver(dict(self.pending), line)
        else:
            for key, kind in list(self.pending.items()):
                self._deliver({key: kind}, LABELS[kind])

    def _deliver(self, batch, line):
        # Reserve before calling the desktop. A crash after handoff must not replay a toast.
        since = self.since
        self.seen.update(batch)
        for key in batch:
            del self.pending[key]
        self.since = None
        self.save()
        if self.send(line) is False:  # definite refusal, retry on a later scan
            self.seen.difference_update(batch)
            self.pending.update(batch)
            self.since = since
            self.save()
            raise RuntimeError("ccx notify: desktop notification failed, kept for retry")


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
        while True:
            try:
                watcher.poll()
            except RuntimeError as exc:
                if once:
                    raise
                print(str(exc), file=sys.stderr, flush=True)
            if once:
                return 0
            time.sleep(5)
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            owner.unlink(missing_ok=True)
        finally:
            oslock.let_go(lock)
