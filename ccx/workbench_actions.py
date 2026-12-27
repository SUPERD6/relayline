"""Workbench writes (experimental): reply to a board question, accept or return a run. Nothing is started.

Two steps, like the overview's buttons. `prepare` reads the records again, checks the item still offers this action
and answers exactly what would be written, with a one-time confirmation that lasts uiactions.ACT_TTL_S. `confirm` takes a
hub lock (one workbench write at a time on this hub, across tabs and servers) and reads everything again: one
revision covers the latest attempt, the step's checkpoint, the queue binding and the thread, so a changed one
refuses the write and the page keeps the draft. Accepting a write run also compares the working tree with the
preview's. Writes go through what the command line uses (board.post, verdicts.verify, the queue journal, as
`ccx reply`, `ccx verify` and `ccx q done`) and are read back; when that fails the answer says the result is
unknown and nothing is retried.
"""
from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path

from . import ability, archive, board, lead, ledger, queue, queuecopy, queuerules, uiactions, verdicts, viewdata, viewreader
from . import workbench, workspace

ACTIONS = ("reply", "accept", "reject")
PENDING_MAX = 20
TREE_TIMEOUT_S = 60          # comparing the working tree: past this, git is ended and the tree counts as unknown
_KEY = re.compile(r"[0-9a-f]{32}")


class Refused(LookupError):
    """Nothing was written: `code` says why (changed, workspace_changed, queue_busy, expired, busy, ...)."""

    def __init__(self, code: str, **info):
        super().__init__(code)
        self.code, self.info = code, info


class Invalid(ValueError):
    """A request the page should not have sent, or a field the person still has to fill (note_required)."""

    def __init__(self, code: str, **info):
        super().__init__(code)
        self.code, self.info = code, info


class Unconfirmed(RuntimeError):
    """A write may have happened but could not be read back. Never retried: look at the records first.
    `code` is receipt_unknown, or queue_not_updated when the run's verdict is written and its queue item is not."""

    def __init__(self, detail: str = "", code: str = "receipt_unknown", **info):
        super().__init__(detail or code)
        self.detail, self.code, self.info = detail, code, info


def _request(body: dict) -> tuple[str, str, str, str, str]:
    if not set(body) <= {"key", "revision", "action", "text", "reason"}:
        raise Invalid("bad_request")
    key, revision, action = body.get("key"), body.get("revision"), body.get("action")
    text, reason = body.get("text", ""), body.get("reason", "")
    if (not all(isinstance(v, str) for v in (key, revision, action, text, reason))
            or not _KEY.fullmatch(key) or not _KEY.fullmatch(revision) or action not in ACTIONS
            or "\0" in text or (reason and (action != "reject" or reason not in verdicts.REASONS))):
        raise Invalid("bad_request")
    if len(text) > uiactions.SAY_MAX:
        raise Invalid("too_long", limit=uiactions.SAY_MAX)
    try:
        text.encode("utf-8")                # a lone surrogate: refused now, never half-way through a journal
    except UnicodeEncodeError:
        raise Invalid("bad_request") from None
    text = text.strip()
    if action in ("reply", "reject") and not text:
        raise Invalid("text_required")
    return key, revision, action, text, reason


def _tree(record: dict, end: str | None) -> tuple[str | None, str]:
    """For accepting a write run: the working tree now, and how it compares with the delivered one (the tree ccx's
    own check saw, else the one the run ended with, end.json): same | changed | unknown."""
    if record.get("mode") != "write":
        return None, "n/a"
    delivered = record.get("checked_tree") or end
    cwd = Path(str(record.get("cwd") or ""))
    now = workspace.full_tree(cwd, timeout=TREE_TIMEOUT_S) if cwd.is_absolute() and cwd.is_dir() else None
    if not now or not isinstance(delivered, str) or not delivered:
        return now, "unknown"
    return now, "same" if now == delivered else "changed"


def _note_why(row: dict, action: str, version: str) -> str | None:
    """Why accepting needs the person's own note: no check that counts passed, or a delivery that is not the
    working tree now (changed) or cannot be compared (unknown)."""
    if action != "accept":
        return None
    if row["status"] == "unverified":
        return "unverified"
    return {"changed": "version_changed", "unknown": "version_unknown"}.get(version)


def _command(entry: workbench.Entry, action: str, reason: str) -> str:
    """The command that writes the same kind of record, shown in the preview (not run); the note goes in --note."""
    row = entry.row
    if action == "reply":
        return f"ccx reply {row['message_id']} --cwd {viewdata._at(str(entry.root))}"
    ok = "1" if action == "accept" else "0"
    if entry.item:
        return f"ccx q done {viewdata._q(str(row['queue_id']))} --ok {ok} --cwd {viewdata._at(str(entry.root))}"
    return f"ccx verify {row['run_id']} --ok {ok}" + (f" --reason {reason}" if reason else "")


def _writes(p, entry: workbench.Entry, action: str) -> list[str]:
    if action == "reply":
        return ["board"]
    rec = entry.record or {}
    return ["run", "ledger", *(["checkpoint"] if rec.get("task") and rec.get("step") else []),
            *(["queue"] if entry.item else []), *(["archive"] if _archives(p, rec) else [])]


def _archives(p, rec: dict) -> bool:
    """Whether a verdict will archive the run's session (sessions.archive = after_run, archive.after_run): read only.
    A verdict makes a run final, so only the setting and the record's own exclusions are left to check."""
    try:
        return (archive.mode(p) == "after_run" and os.environ.get("CCX_NO_AUTO_ARCHIVE") != "1"
                and bool(rec.get("session_id")) and not rec.get("ephemeral")
                and not str(rec.get("label") or "").startswith(archive.KEEP_LABELS)
                and rec.get("run_id") not in archive.archived_ids(p))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _moved(now: dict, item: dict) -> list[str]:
    """What differs between a queue item now and as the page read it, of what a verdict depends on."""
    return [k for k in ("run", "live", "status", "verdict", "worktree") if now.get(k) != item.get(k)]


def _queue_busy(root: Path) -> bool:
    from .queueruns import runner
    return runner(root) is not None


class Clerk:
    """The workbench's two-step writes. One per server; several servers on one hub meet at the hub lock."""

    def __init__(self, p, project, days):
        self.p, self.project, self.days = p, project, days
        self.lock = threading.Lock()
        self.pending: dict[str, dict] = {}

    def _find(self, key: str, revision: str, action: str):
        """The item as the records say now: a fresh read, never a cached last-good copy. A file another program holds
        for a moment is asked for again, as `queue.load` does (#1580)."""
        rd = viewreader.Reader(self.p, keep_last=False, wait=3)
        index, entries = workbench.collect(rd, self.project, self.days)
        entry = entries.get(key)
        # Without its queue a piece is not listed, or its run stands alone: "changed" would be the wrong reason.
        held = [f for f in rd.shut if queuecopy.is_journal(self.p, f)]
        piece = entry and (entry.item or str((entry.record or {}).get("label") or "").startswith("q:"))
        if action != "reply" and (piece and queue.journal(entry.root, self.p) in held if entry else held):
            raise Refused("queue_unreadable")
        if entry is None:
            raise Refused("changed", now=None)
        if action != "reply" and entry.item:
            # The page also shows a queue with lines no queue command accepts: refuse here, before the first write.
            try:
                now = queue.load(entry.root)["items"].get(entry.item["id"]) or {}
                queue.writable(entry.root)
            except (ValueError, KeyError, TypeError, AttributeError):
                raise Refused("queue_unreadable") from None
            if _moved(now, entry.item):
                raise Refused("changed", now=entry.row)
        if entry.row["revision"] != revision or action not in entry.row["actions"]:
            raise Refused("changed", now=entry.row)
        if not entry.root.is_dir():
            raise Refused("changed", now=entry.row)
        name = next((p["name"] for p in index["projects"] if p["key"] == entry.row["project"]), entry.root.name)
        return entry, name

    def prepare(self, body: dict) -> dict:
        key, revision, action, text, reason = _request(body)
        entry, name = self._find(key, revision, action)
        row, rec = entry.row, entry.record or {}
        if reason and entry.item:
            raise Invalid("bad_request")       # `ccx q done` has no reason: a queue piece is returned without one
        tree, version = _tree(rec, entry.end) if action == "accept" else (None, "n/a")
        why = _note_why(row, action, version)
        if why and not text:
            raise Invalid("note_required", why=why)
        if action != "reply" and entry.item and _queue_busy(entry.root):
            raise Refused("queue_busy")
        nonce = secrets.token_urlsafe(24)
        now = time.time()
        with self.lock:
            self.pending = {k: v for k, v in self.pending.items() if v["until"] > now or v["state"] == "running"}
            if sum(v["state"] == "ready" for v in self.pending.values()) >= PENDING_MAX:
                raise Refused("too_many")
            self.pending[nonce] = {"state": "ready", "until": now + uiactions.ACT_TTL_S, "key": key, "revision": revision,
                                   "action": action, "text": text, "reason": reason, "tree": tree,
                                   "version": version, "where": {k: rec.get(k) for k in ("mode", "cwd", "checked_tree")},
                                   "end": entry.end}
        return {"nonce": nonce, "ttl_s": uiactions.ACT_TTL_S, "action": action, "key": key, "project": name,
                "path": str(entry.root), "title": row["title"], "status": row["status"], "run_id": row.get("run_id"),
                "queue_id": row.get("queue_id"), "thread": row.get("thread"), "message_id": row.get("message_id"),
                "to": row.get("to"), "text": text, "reason": reason, "version": version, "note_why": why,
                "writes": _writes(self.p, entry, action), "starts_agent": False,
                "cmd": _command(entry, action, reason)}

    def confirm(self, body: dict) -> dict:
        nonce = body.get("nonce") if set(body) == {"nonce"} else None
        if not isinstance(nonce, str) or not 0 < len(nonce) <= 64:
            raise Invalid("bad_request")
        with self.lock:
            job = self.pending.get(nonce)
            if job is None:
                # Never seen, or cleared after its time: it may have been written before, so never say it was not.
                raise Refused("stale")
            if job["state"] == "done":
                return {**job["receipt"], "repeat": True}    # the same click again: the first answer, no new write
            if job["state"] == "running":
                raise Refused("in_progress")
            if job["state"] == "unknown":
                raise Unconfirmed("an earlier confirmation of this preview could not be read back")
            if job["until"] < time.time():
                del self.pending[nonce]
                raise Refused("expired")
            job["state"] = "running"
        try:
            receipt = self._write(job)
        except (Refused, Invalid):
            with self.lock:
                self.pending.pop(nonce, None)                # spent: the page previews again
            raise
        except Unconfirmed:
            with self.lock:
                job["state"] = "unknown"
            raise
        except Exception as e:  # noqa: BLE001 — a write may have landed before it failed
            with self.lock:
                job["state"] = "unknown"
            raise Unconfirmed(type(e).__name__) from e
        with self.lock:
            job.update(state="done", receipt=receipt, until=time.time() + uiactions.ACT_TTL_S)
        return receipt

    def _write(self, job: dict) -> dict:
        hold = ability._lock(self.p, name="workbench.lock")    # one workbench write at a time on this hub
        try:
            hold.__enter__()
        except TimeoutError:
            raise Refused("busy") from None
        try:
            return self._checked_write(job)
        finally:
            hold.__exit__(None, None, None)

    def _checked_write(self, job: dict) -> dict:
        action = job["action"]
        tree = None
        if action == "accept" and job["version"] != "n/a":
            # Git takes a moment: the tree first, then the records (an unchanged revision means the same run record,
            # so the same folder), so nothing moves between the last check and the write.
            tree, _ = _tree(job["where"], job["end"])
        entry, _ = self._find(job["key"], job["revision"], action)
        if job["until"] < time.time():
            raise Refused("expired")
        if action == "reply":
            return self._reply(entry, job)
        if entry.item and _queue_busy(entry.root):
            raise Refused("queue_busy")
        if action == "accept" and job["version"] != "n/a" and tree != job["tree"]:
            # one of the two could not be compared (git too slow or gone): that is neither "same" nor "changed"
            if job["tree"] is None or tree is None:
                raise Refused("workspace_unknown", at="preview" if job["tree"] is None else "confirm")
            raise Refused("workspace_changed")
        return self._verdict(entry, job)

    def _log(self, what: dict) -> bool:
        """One line in ui-actions.jsonl, after the records themselves are written and read back. Best effort: a log
        that cannot be written never turns a confirmed write into an unknown one (False, and the receipt says so)."""
        try:
            uiactions.note(self.p, {"ts": time.time(), "workbench": what, "via": "ui"})
            return True
        except OSError:
            return False

    def _reply(self, entry: workbench.Entry, job: dict) -> dict:
        row = entry.row
        seen = [m["id"] for m in entry.messages]

        def guard(es):     # inside board.post's lock: a message `ccx reply` or another window added meanwhile
            shown = workbench.thread_messages(es)       # the same lines the list was built from
            now = [e["id"] for e in shown if e["thread"] == row["thread"]]
            if now != seen or sum(e["id"] == row["message_id"] for e in shown) != 1:
                raise Refused("changed", now=None)

        try:
            sent = board.post(entry.root, "user", row["to"], job["text"], thread=row["thread"],
                              reply_to=row["message_id"], via="ui", max_machine=viewdata._max_machine(viewreader.Reader(self.p).cfg()),
                              guard=guard)
        except board.Busy:      # #1526: the lock was never taken, so nothing was written: the page previews again
            raise Refused("busy") from None
        try:
            back = [e for e in board.entries(entry.root) if e.get("id") == sent["id"]]
        except (OSError, ValueError) as e:
            raise Unconfirmed("board unreadable") from e
        want = {"from": "user", "to": row["to"], "text": job["text"], "reply_to": row["message_id"],
                "thread": row["thread"]}
        if len(back) != 1 or any(back[0].get(k) != v for k, v in want.items()):
            raise Unconfirmed("board read back")
        logged = self._log({"action": "reply", "id": sent["id"], "reply_to": row["message_id"], "to": row["to"],
                            "chars": len(job["text"])})
        return {"ok": True, "action": "reply", "key": row["key"], "delivery": "recorded",
                "posted": {k: sent.get(k) for k in ("id", "thread", "to", "reply_to", "ts")},
                **({} if logged else {"logged": False})}

    def _verdict(self, entry: workbench.Entry, job: dict) -> dict:
        """What `ccx verify` writes, and for a queue piece what `ccx q done` adds, in the same order."""
        row, item = entry.row, entry.item
        rid, ok, root = row["run_id"], job["action"] == "accept", entry.root
        if item:
            queuerules.refuse_at_work(root, queue.load(root)["items"].get(item["id"]) or item)
        with lead.acting_for(who="page"):
            verdicts.verify(self.p, rid, ok, job["text"], job["reason"])
        out = {"ok": True, "action": job["action"], "key": row["key"], "run_id": rid, "verdict": ok,
               "queue_id": row.get("queue_id")}
        if item:
            with queue._lock(root):
                now = queue.load(root)["items"].get(item["id"]) or {}
                changed = _moved(now, item)
                if changed:
                    # No command to finish it: `ccx q done` verifies the run the item is bound to now, which may be
                    # another one, and would write this verdict again without its note. `changed` names what moved
                    # (a `ccx q done` typed meanwhile on a piece already "done" changes only its verdict); an empty
                    # `now` is a piece no longer in the queue.
                    self._log({"action": job["action"], "run_id": rid, "queue_id": item["id"], "ok": ok,
                               "partial": True})
                    raise Unconfirmed("the run's verdict is written; the queue item changed meanwhile and was not",
                                      code="queue_not_updated", queue_id=item["id"], run_id=rid, changed=changed,
                                      gone=not now, status=now.get("status"),
                                      bound=workbench._bound_run(now) or None)
                fields = queue.verdict_fields(now, ok)
                queue._append(root, {"ev": "update", "id": item["id"], **fields,
                                     **queuerules.yes_to_run(root, now, fields)})
            out.update(queue.settle(root))
        ability.after_verdict(self.p)
        saved = ledger.load_run(self.p, rid).get("verdict") or {}
        event = ledger.read_verdicts(self.p).get(rid) or {}
        try:
            settled = (queue.load(root)["items"].get(item["id"]) or {}) if item else None
        except (OSError, queue.QueueUnreadable):
            if "not_updated" not in out:
                raise
            item = None              # the same program still holds the queue file: `out` says so, the piece is written
        if (saved.get("ok") is not ok or saved.get("soft") or saved.get("note") != job["text"]
                or saved.get("reason") != job["reason"] or event.get("ok") is not ok or event.get("soft")
                or (item and (settled.get("verdict") is not ok or settled.get("status") != ("done" if ok else "failed")))):
            raise Unconfirmed("verdict read back")
        logged = self._log({"action": job["action"], "run_id": rid, "queue_id": row.get("queue_id"), "ok": ok})
        return {**out, "ts": saved.get("ts"), **({} if logged else {"logged": False})}
