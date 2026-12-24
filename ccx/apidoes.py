"""The calls of the one interface that do something (docs/api.md). Each notes the caller's `request_id` with what it was for,
so that the same request sent again does nothing twice and answers how it stands now."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import closing

from .apiread import Caller, Reads, Refused
from .apistart import Plans, place
from .lang import say


class Does:
    def __init__(self, reads: Reads, checks: dict | None = None):
        self.reads, self.p = reads, reads.p
        self.plans = Plans(reads, checks)

    def _db(self):
        db = self.reads.seen._db()
        db.execute("CREATE TABLE IF NOT EXISTS asked (caller TEXT, request_id TEXT, call TEXT, digest TEXT, at REAL, job TEXT, came TEXT, "
                   "PRIMARY KEY(caller, request_id))")
        return db

    def _before(self, call: str, a: dict, caller: Caller) -> str | None:
        """What a request that was sent before was for: its job. The same id for something else is turned down."""
        digest = hashlib.sha256(json.dumps([call, {k: v for k, v in a.items() if k not in ("request_id", "lang", "seen")}],
                                           sort_keys=True).encode()).hexdigest()
        with closing(self._db()) as db:
            db.execute("INSERT OR IGNORE INTO asked VALUES (?,?,?,?,?,NULL,?)", (place(caller), a["request_id"], call, digest, time.time(), caller.kind))
            old, job = db.execute("SELECT digest, job FROM asked WHERE caller=? AND request_id=?", (place(caller), a["request_id"])).fetchone()
        if old != digest:
            raise Refused("bad_request", say("api_request_id", self.p, lang=a.get("lang")))
        return job

    def _note(self, a: dict, caller: Caller, job: str) -> None:
        with closing(self._db()) as db:
            db.execute("UPDATE asked SET job=? WHERE caller=? AND request_id=?", (job, place(caller), a["request_id"]))

    def _done(self, job: str, caller: Caller, lang, key: str, **words) -> dict:
        _, row = self.reads._one(job, caller, lang)
        return {"done": {"did": True, "say": say("api_" + key, self.p, lang=lang, **words), "job": row}}

    def job(self, a: dict, caller: Caller) -> dict:
        if ("id" in a) == ("request_id" in a):
            raise Refused("bad_request", "give id or request_id")
        if "request_id" in a:
            with closing(self._db()) as db:
                row = db.execute("SELECT job FROM asked WHERE caller=? AND request_id=?", (place(caller), a["request_id"])).fetchone()
            if not row or not row[0]:
                raise Refused("not_found", say("api_no_job", self.p, lang=a.get("lang")))
            a = {**a, "id": row[0]}
        return self.reads.job(a, caller)

    def start(self, a: dict, caller: Caller) -> dict:
        lang = a.get("lang")
        if known := self._before("start", a, caller):
            return self._done(known, caller, lang, "started_before")
        got = self.plans.start(a, caller)
        self._note(a, caller, got["job"])
        until = time.monotonic() + 5
        while True:                                        # its record comes a moment after it began
            try:
                f, _ = self.reads._one(got["job"], caller, lang)
                break
            except Refused:
                if time.monotonic() > until:
                    raise Refused("unsure", say("api_no_record_yet", self.p, lang=lang, job=got["job"])) from None
                time.sleep(0.2)
        return self._done(got["job"], caller, lang, "started_before" if got["again"] else "started", who=(f.by() or {}).get("agent", "?"))
