"""The official way to wait for a long job: the Tasks extension of MCP (docs/mcp-jobs.md, "Let the client wait").

Off unless the entry of the client says --tasks. Then a `ccx_show` with a long `wait` on a job that still runs answers with
a task: the client program asks again by itself, and its AI reads one answer, at the end. Nothing is kept for it: the task's
id says what is waited for and since when, so a new connection can answer it too. The job never depends on it."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone

from . import ledger
from .handoff_store import Rejected
from .mcp_jobs import SHORT_WAIT

NAME = "io.modelcontextprotocol/tasks"
NEWS = 3600                 # seconds a task that waits for news lasts when there is none: nothing else would ever end it
PASSES = 300                # seconds in which what cannot be read may come back; then the AI is told, as by an ordinary look
FIRST = 60                  # seconds in which the client is told to ask about a job every 2 seconds, later (and for news) every 10
ID = re.compile(r"(job|review|diff|check|answer):(\d{8}-\d{6}-[0-9a-z]{4,40}):(\d{10})|(news):(\d{1,15}\.\d{1,15}):(\d{10})")


class Fault(Exception):
    def __init__(self, code: int, message: str, **data):
        super().__init__(message)
        self.code, self.data = code, data


class Tasks:
    offer = {"extensions": {NAME: {}}}                     # what each side has to say that it can
    methods = ("tasks/get", "tasks/update", "tasks/cancel")
    Fault = Fault

    def __init__(self, jobs):
        self.jobs, self.unread = jobs, {}                  # tasks that cannot be looked at just now: since when
        # a wait as long as this one runs to the end of the job; a shorter one is a look, answered as before
        self.least = max(1, min(SHORT_WAIT, jobs.wait_limit))
        jobs.specs["ccx_show"]["inputSchema"]["properties"]["wait"]["description"] += (
            f" {self.least} or more: your program may take over and tell you at the end.")

    def instead(self, name: str, args, client: dict) -> dict | None:
        """The task that answers this call, or None: then it is answered as ever, also with what is wrong with it."""
        if name != "ccx_show" or not can(client) or not isinstance(args, dict) or type(args.get("wait")) is not int or not (
                self.least <= args["wait"] <= 3600) or not (args.get("id") or args.get("request_id") or args.get("since")):
            return None
        began = time.monotonic()
        try:
            now = self.jobs.call(name, {k: v for k, v in args.items() if k != "wait"})
        except Exception:  # noqa: BLE001 — the ordinary answer says it
            return None
        if args.get("since"):
            if len(now) > 1:                               # there is news already
                return None
            task = f"news:{args['since']}:{int(time.time())}"
        elif now.get("state") == "running" and not _lost(now):
            task = f"{args.get('part') or 'job'}:{now['id']}:{int(time.time())}"
        else:
            return None
        if not ID.fullmatch(task):
            return None
        out = {"resultType": "task", **self._shape(task, "working", now)}
        self.jobs.count(name, args, now, len(json.dumps(out)), time.monotonic() - began)
        return out

    def answer(self, method: str, params: dict, client: dict, told) -> dict:
        """The result of one of `methods`. `told` makes the answer of a tool out of its data. Raises Fault."""
        if not can(client):
            raise Fault(-32021, "Missing required client capability", requiredCapabilities=self.offer)
        task = params.get("taskId")
        got = ID.fullmatch(task) if isinstance(task, str) else None
        if not got:
            raise Fault(-32602, "Unknown task")
        kind, about, since = (x for x in got.groups() if x)
        args = {"since": about} if kind == "news" else {"id": about} | ({} if kind == "job" else {"part": kind})
        now, error, sure = self._look(about, args)
        if method != "tasks/get":                          # ccx asks nothing, and to wait no longer does not stop the job:
            return {}                                      # ccx_decide does
        waited = max(0.0, time.time() - int(since))
        if sure:
            self.unread.pop(task, None)
            going = len(now) == 1 and waited < NEWS if kind == "news" else now.get("state") == "running"
        else:                                              # it may be back at the next look
            going = time.monotonic() - self.unread.setdefault(task, time.monotonic()) < PASSES
        if going:
            return self._shape(task, "working", now)
        result = told(now, error)
        self.jobs.count("ccx_show", args, now, len(result["content"][0]["text"]), waited)
        return self._shape(task, "completed", now) | {"result": result}

    def _look(self, about: str, args: dict) -> tuple[dict, bool, bool]:
        """(what ccx_show says, is that an error, is it sure). Not sure: it may be another thing in a moment. Raises Fault
        when there is no such job, after a second look: a record may have been in the middle of being replaced."""
        for _ in range(2):
            if not os.path.isdir(self.jobs.p.hub):         # a drive that is away: a look now would note its jobs as failed
                return {"error": "the folder with ccx's records is not there now"}, True, False
            try:
                now = self.jobs.call("ccx_show", args)
                return now, False, not _lost(now)
            except Exception as exc:  # noqa: BLE001 — one odd record must not end the connection
                said = str(exc) if isinstance(exc, Rejected) else f"ccx could not do this ({type(exc).__name__})"
                if type(exc) is not Rejected:
                    return {"error": said}, True, False
            if self._damaged(about):
                return {"error": f"the record of {about} cannot be read"}, True, False
        raise Fault(-32602, said)

    def _damaged(self, rid: str) -> bool:
        """Is there a record of this id that cannot be read? One that can is of another project."""
        try:
            ledger.read_record(self.jobs.p.runs / rid / "run.json")
        except FileNotFoundError:
            return False
        except (OSError, ValueError, RecursionError):
            return True
        return False

    @staticmethod
    def _shape(task: str, status: str, now: dict) -> dict:
        since, at, news = int(task.rsplit(":", 1)[1]), time.time(), task.startswith("news:")
        says = now.get("error") or ("waiting for news of the jobs" if news else
                                    f"{now.get('id')} {now.get('state') or 'ended'}" + (f": {now['step']}" if now.get("step") else ""))
        return {"taskId": task, "status": status, "statusMessage": says, "createdAt": _iso(since), "lastUpdatedAt": _iso(max(at, since)),
                "ttlMs": None, "pollIntervalMs": 2000 if at - since < FIRST and not news else 10000}


def _lost(now: dict) -> bool:
    """`running` with a `why` is how it was when last seen: its record is gone or cannot be read, so nothing would end the wait."""
    return now.get("state") == "running" and "why" in now


def can(client: dict) -> bool:
    """Did this request say that its sender can follow a task?"""
    return isinstance(more := client.get("extensions"), dict) and isinstance(more.get(NAME), dict)


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
