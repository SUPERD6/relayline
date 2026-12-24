"""Desktop agent mode: the server drafts and verifies, only a child command can consume."""
from __future__ import annotations

import argparse
import threading
import time

from . import grant_actions, grant_dispatch, grants, ledger, personcheck

START_WAIT_S = 3.0


class _SilentParser(argparse.ArgumentParser):
    """Subparsers inherit this class. Help, version and errors stay local to this request."""
    def _print_message(self, message, file=None):
        raise ValueError("invalid ccx command")

    def exit(self, status=0, message=None):
        raise ValueError("invalid ccx command")


def op_for(p, argv, parse) -> dict:
    """Parse a dashboard command just as the acting process will: `parse` is the command line's own (cli.parse), handed
    over by who starts the page. Never print argparse help/errors here."""
    if parse is None:
        raise ValueError("this page was started without the command line's parser, so it cannot check a command")
    if not argv or argv[0] != "ccx" or not all(isinstance(word, str) for word in argv):
        raise ValueError("expected a ccx command")
    a = parse(argv[1:], parser_class=_SilentParser)
    if grant_actions._command(a) in grant_dispatch.COMMANDS:
        return grant_dispatch.operation(p, a)
    return grant_actions._operation(p, a)


def _row(p, gid, wait=grants.LOCK_WAIT_S):
    path = grants.ledger_path(p)
    with grants.ledger_lock(path, wait):
        return grants.read_rows(path)[gid]


def draft(p, argv, ttl, *, parse, undo_hash=None):
    op = op_for(p, argv, parse)
    preview = {}
    guard = grant_actions.guard(p, preview=preview, undo_hash=undo_hash)
    grant = guard.draft(**op, strength=grants.VERIFIED, ttl_s=ttl)
    try:
        row = _row(p, grant["id"])
        target = row["target"]
    except Exception as exc:
        raise grants.Refused("preview_unavailable") from exc
    if "changed_during_preview" in target:
        raise grants.Refused("changed")
    return grant, {**preview, "summary": row["summary"], "fingerprint": row["hash"][:8],
                   "expires": row["until_wall"], "project": op["project"], "target": target,
                   "effective_defaults": op["payload"].get("effective_defaults")}


class Prompts:
    """Serialize only the system prompt, never the dashboard or the execution."""
    def __init__(self):
        self.lock = threading.Lock()
        self.retry_at = 0.0

    def approve(self, p, gid, **checks):
        if not self.lock.acquire(blocking=False):
            raise grants.Refused("verification_busy")
        try:
            if time.monotonic() < self.retry_at:
                raise grants.Refused("verification_cooldown")
            try:
                verifier = personcheck.verifier()
                name = getattr(verifier, "name", None)
            except Exception as exc:  # Provider setup only. Prompt and ledger failures keep their own paths.
                raise grants.Refused("person_check_unavailable") from exc
            if not callable(verifier) or not isinstance(name, str) or not name:
                raise grants.Refused("person_check_unavailable")

            def prompt(summary):
                answer = None
                try:
                    answer = verifier(summary)
                    return answer
                finally:
                    # A busy ledger or expired grant is not a failed system prompt.
                    if not isinstance(answer, str) or answer != grants.VERIFIED:
                        self.retry_at = time.monotonic() + 10

            prompt.name = name
            grant_actions.guard(p).approve(gid, prompt, **checks)
        finally:
            self.lock.release()


def preview_current(p, gid, argv, expected_hash, parse):
    """Recheck a draft for manual copying. Never approve, consume or create a grant here."""
    op = op_for(p, argv, parse)
    if op["executor"] in grant_dispatch.COMMANDS:
        # Use the live reader: drafting a resume can sweep interrupted runs.
        target = grant_dispatch.target(p, op, live=True)
    else:
        target = grant_actions.guard(p).kinds[op["kind"]].read_target(op)
    # Git and queue reads must stay outside the ledger lock.
    row = _row(p, gid)
    if row["state"] != "drafted" or row["until_mono"] <= time.monotonic():
        raise grants.Refused("preview_unavailable")
    return row["hash"] == expected_hash == grants.content_hash(op, target)


def with_grant(argv, gid):
    # The queue resume button spells it "q --cwd ROOT resume".
    pos = 5 if argv[1:3] == ["q", "--cwd"] else 3 if argv[1] == "q" else 2
    return [*argv[:pos], "--grant", gid, *argv[pos:]]


def _refusal(p, gid):
    # An argument mismatch refuses the command but leaves the grant approved.
    try:
        for event in reversed(ledger.rows(p)):
            if event.get("type") == "grant_refused" and event.get("grant") == gid:
                reason = event.get("refused")
                return "changed" if reason == "mismatch" else reason or "not_executed"
    except OSError:
        pass
    return None


def result(p, gid, out):
    """Process creation and exit 0 are not receipts. Do not wait for a background task to finish."""
    started = bool(out.get("started"))
    deadline = time.monotonic() + START_WAIT_S
    while True:
        try:
            row = _row(p, gid, wait=.2 if started else grants.LOCK_WAIT_S)
        except (OSError, KeyError, grants.Refused):
            if not started:
                return {**out, "ok": False, "reason": "outcome_unknown"}
            row = {}
        state = row.get("state")
        if state == "done":
            result = {**out, "grant_state": state, "ok": True}
            code = out.get("exit", 0)
            if code == 0:
                code = row.get("receipt", {}).get("exit", 0)
            if code != 0:
                result["command_exit"] = code
            return result
        if state == "refused":          # the process came up, the action did not: a page must not say "started"
            return {**out, "ok": False, "started": False, "grant_state": state, "reason": row.get("why") or "refused"}
        if state == "unknown" or (not started and state == "consuming"):
            return {**out, "ok": False, "grant_state": state, "reason": "outcome_unknown"}
        if not started or time.monotonic() >= deadline:
            reason = _refusal(p, gid) if state == "approved" else None
            if reason or not started:
                return {**out, "ok": False, "started": False, "grant_state": state, "reason": reason or "not_executed"}
            return {**out, "grant_state": state, "confirmed": False, "pending": True}
        time.sleep(.1)
