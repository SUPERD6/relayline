"""Local, per-room suggestion receipts. No dispatcher, approval authority or client-selected paths."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from collections import Counter
from pathlib import Path

from . import now
from .config import Paths

NAME = r"^[a-z][a-z0-9_-]{0,31}$"
KEY = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
TICKET = r"^[a-f0-9]{32}$"
BODY = 1024
LIFETIME = 86400
# Per sender (across rooms), per room and per state directory. Checked under the write lock.
LIMITS = (("sender=?", 12, 24), ("room=?", 36, 72), ("1=1", 96, 192))


class Rejected(ValueError):
    """Only fixed codes are allowed across the protocol boundary."""


def validate_id(value):
    if not re.fullmatch(NAME, value):
        raise Rejected("invalid_name")
    return value


def open_db(state: Path, mode: str):
    # Never create or replace a missing room on a read, write or reconnect.
    uri = (state.resolve(strict=True) / "receipts.sqlite3").as_uri()
    db = sqlite3.connect(uri + "?mode=" + mode, uri=True, timeout=4)
    db.row_factory = sqlite3.Row
    return db


def init(state, room, project, members):
    """Operator action only. A room cannot be silently rebound to a different audience or path."""
    validate_id(room)
    names = sorted({validate_id(x) for x in members})
    project = project.resolve(strict=True)
    state = state.resolve()
    if (not project.is_dir() or state.is_relative_to(project) or len(names) != len(members)
            or not 2 <= len(names) <= 16):
        raise Rejected("invalid_setup")
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = open_db(state, "rwc")
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS rooms (room TEXT PRIMARY KEY, project TEXT UNIQUE, members TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS notes (
                seq INTEGER PRIMARY KEY, ticket TEXT UNIQUE, room TEXT, sender TEXT, recipient TEXT,
                request_id TEXT, message TEXT, created INTEGER, expires INTEGER,
                claim_id TEXT, claimed INTEGER, reply TEXT, replied INTEGER,
                UNIQUE(room, sender, request_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS by_room ON notes(room, seq)")
            db.execute("CREATE INDEX IF NOT EXISTS recent ON notes(created)")
            db.execute("CREATE INDEX IF NOT EXISTS active ON notes(expires) WHERE reply IS NULL")
            db.execute("INSERT OR IGNORE INTO rooms VALUES(?,?,?)", (room, str(project), json.dumps(names)))
            saved = db.execute("SELECT * FROM rooms WHERE room=?", (room,)).fetchone()
            if not saved or (saved["project"], json.loads(saved["members"])) != (str(project), names):
                raise Rejected("room_conflict")
    finally:
        db.close()


def checkpoints(root, state):
    """Reuse the same checkpoint classification as ccx now. Never scan other rooms, CLIs or session logs."""
    try:
        base = root / ".ccx" / "tasks"
        if root.resolve(strict=True) != root or not root.is_dir() or base.resolve() != base:
            raise Rejected("source_unavailable")
        if not base.is_dir():
            return {"status": "unavailable", "scope": "checkpoints", "counts": None}
        reader = now._Reader(Paths(state))
        counts = Counter(item["group"] for item in now._checkpoints(root, [], reader))
        # A finished plan proves we read part of the source even if there are no active tasks.
        if reader.bad and not counts and not reader.finished_checkpoints:
            return {"status": "unavailable", "scope": "checkpoints", "counts": None}
        return {"status": "partial" if reader.bad else "complete", "scope": "checkpoints",
                "counts": {g: counts[g] for g in ("running", "stuck", "queued", "delivered")}}
    except (ValueError, OSError, RuntimeError, OverflowError):
        return {"status": "unavailable", "scope": "checkpoints", "counts": None}


def view(row, stamp):
    status = ("replied" if row["reply"] is not None else "expired" if row["expires"] <= stamp
              else "claimed" if row["claim_id"] else "requested")
    fields = ("ticket", "sender", "recipient", "message", "created", "expires", "claimed", "reply", "replied")
    return {**{k: row[k] for k in fields}, "state": status, "untrusted": True, "accepted": False}


class Mailbox:
    def __init__(self, state, room, actor, write=False):
        self.state, self.room, self.actor, self.write = state, room, actor, write
        self.db = open_db(state, "rw" if write else "ro")
        row = self.db.execute("SELECT * FROM rooms WHERE room=?", (room,)).fetchone()
        if not row or actor not in json.loads(row["members"]):
            self.db.close()
            raise Rejected("not_a_member")
        self.project = Path(row["project"])
        self.peers = [x for x in json.loads(row["members"]) if x != actor]

    def call(self, tool, args):
        if tool == "ccx_peers":
            return {"room": self.room, "actor": self.actor, "peers": self.peers, "can_write": self.write}
        if tool == "ccx_progress":
            return checkpoints(self.project, self.state)
        if tool == "ccx_inbox":
            return self._inbox(**args)
        if not self.write:
            raise Rejected("read_only")
        action = {"ccx_request": self._request, "ccx_claim": self._claim, "ccx_reply": self._reply}[tool]
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            stamp = int(time.time())
            ticket = action(stamp=stamp, **args)
            receipt = view(self._one(ticket), stamp)
        return receipt  # a failed COMMIT never returns a successful receipt

    def _inbox(self, ticket=None, before=None):
        args = [self.room, self.actor, self.actor]
        sql = "SELECT * FROM notes WHERE room=? AND (sender=? OR recipient=?)"
        if ticket:
            sql += " AND ticket=?"
            args.append(ticket)
        if before:
            sql += " AND seq < (SELECT seq FROM notes WHERE room=? AND (sender=? OR recipient=?) AND ticket=?)"
            args.extend([self.room, self.actor, self.actor, before])
        rows = self.db.execute(sql + " ORDER BY seq DESC LIMIT 11", args).fetchall()
        stamp = int(time.time())
        return {"items": [view(r, stamp) for r in rows[:10]], "next_before": rows[9]["ticket"] if len(rows) > 10 else None}

    def _one(self, ticket):
        row = self.db.execute("SELECT * FROM notes WHERE room=? AND ticket=? AND (sender=? OR recipient=?)",
                              (self.room, ticket, self.actor, self.actor)).fetchone()
        if not row:
            raise Rejected("not_available")
        return row

    def _request(self, to, request_id, message, stamp):
        if to not in self.peers:
            raise Rejected("unknown_peer")
        old = self.db.execute("SELECT * FROM notes WHERE room=? AND sender=? AND request_id=?",
                              (self.room, self.actor, request_id)).fetchone()
        if old:
            if (old["recipient"], old["message"]) != (to, message):
                raise Rejected("request_conflict")
            return old["ticket"]
        for (where, rate, pending), keys in zip(LIMITS, ((self.actor,), (self.room,), ())):
            recent = self.db.execute(f"SELECT COUNT(*) FROM notes WHERE {where} AND created>?",
                                     (*keys, stamp - 60)).fetchone()[0]
            active = self.db.execute(f"SELECT COUNT(*) FROM notes WHERE {where} AND reply IS NULL AND expires>?",
                                     (*keys, stamp)).fetchone()[0]
            if recent >= rate or active >= pending:
                raise Rejected("limit_reached")
        ticket = uuid.uuid4().hex
        self.db.execute("""INSERT INTO notes
            (ticket,room,sender,recipient,request_id,message,created,expires) VALUES(?,?,?,?,?,?,?,?)""",
                        (ticket, self.room, self.actor, to, request_id, message, stamp, stamp + LIFETIME))
        return ticket

    def _target(self, ticket, stamp):
        row = self._one(ticket)
        if row["recipient"] != self.actor:
            raise Rejected("not_available")
        if row["expires"] <= stamp and row["reply"] is None:
            raise Rejected("expired")
        return row

    def _claim(self, ticket, claim_id, stamp):
        row = self._target(ticket, stamp)
        if row["claim_id"] and row["claim_id"] != claim_id:
            raise Rejected("already_claimed")
        if not row["claim_id"]:
            self.db.execute("UPDATE notes SET claim_id=?,claimed=? WHERE ticket=?", (claim_id, stamp, ticket))
        return ticket

    def _reply(self, ticket, claim_id, message, stamp):
        row = self._target(ticket, stamp)
        if row["claim_id"] != claim_id:
            raise Rejected("claim_required")
        if row["reply"] is not None and row["reply"] != message:
            raise Rejected("reply_conflict")
        if row["reply"] is None:
            self.db.execute("UPDATE notes SET reply=?,replied=? WHERE ticket=?", (message, stamp, ticket))
        return ticket
