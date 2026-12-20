"""Experimental one-use grants for command-line dispatch.

Each update reads the shared ledger under an OS lock. Verification and execution
run outside that lock, after recording who has claimed the grant.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from . import oslock

VERIFIED = "verified"
DEFAULT_TTL_S = 120
MAX_TTL_S = 3600          # no long-lived grants
MAX_CLOCK_GAP_S = 5
LOCK_WAIT_S = 2.0

NEEDS = {"spend": "verified", "write_mode": "verified", "merge": "verified", "accept": "verified",
         "verify": "verified", "undo": "verified", "budget_up": "verified", "say": "verified",
         "memory": "verified", "cli_dispatch": "recorded"}
STRENGTH = {"recorded": 1, "verified": 2}


class Refused(Exception):
    def __init__(self, code: str, **info):
        super().__init__(code)
        self.code, self.info = code, info


@dataclass
class Clock:
    wall: Callable[[], float] = time.time
    mono: Callable[[], float] = time.monotonic


@dataclass
class Kind:
    """Trusted handlers for one action. Call `consume()` while holding the action's own lock (merge lock,
    queue lock): its `read_target` call is then the recheck under that lock. The executor receives only the
    frozen payload, so the payload must carry everything the action needs (project included).
    """
    read_target: Callable[[dict], dict]
    execute: Callable[[dict], dict] | None = None  # preview-only until a command supplies its executor
    describe: Callable[[dict, dict], str] | None = None


def _dialog(text: str, fingerprint: str) -> str:
    """Single line within the system dialog's 512 UTF-16 code units."""
    text = "".join(c if c.isprintable() else " " for c in text)
    suffix = " · #" + fingerprint[:8]
    if len((text + suffix).encode("utf-16-le")) > 1024:
        short = text.encode("utf-16-le")[:900].decode("utf-16-le", "ignore")
        text = f"{short}… ({len(text) - len(short)} characters omitted)"
    return text + suffix


class Paths(Protocol):
    @property
    def state(self) -> Path: ...


def ledger_path(p: Paths) -> Path:
    return p.state / "grants.jsonl"


@contextmanager
def ledger_lock(path: Path, wait: float = LOCK_WAIT_S):
    """Both contention and lack of filesystem locking prevent all updates."""
    try:
        f = oslock.take(path.with_suffix(".lock"), wait, lambda: Refused("lock", why="busy"))
    except oslock.Unlockable as exc:
        raise Refused("lock", why=str(exc)) from exc
    try:
        yield
    finally:
        oslock.let_go(f)


_FROZEN = {"op", "target", "hash", "strength", "summary", "until_wall", "until_mono"}
_NEXT = {
    "drafted": {"verifying", "approved", "refused"},
    "verifying": {"approved", "refused"},
    "approved": {"consuming", "refused"},
    "consuming": {"done", "unknown"},
}


def _apply_row(rows: dict[str, dict], row: dict) -> None:
    gid, state = row["id"], row["state"]
    if not isinstance(gid, str):
        raise ValueError
    if state == "drafted":
        if gid in rows or not _FROZEN <= row.keys() or row["strength"] not in STRENGTH:
            raise ValueError
        op = row["op"]
        if not all(isinstance(op[key], str) for key in ("kind", "project", "executor")):
            raise ValueError
        if not isinstance(op["payload"], dict) or not isinstance(row["target"], dict):
            raise ValueError
        if not isinstance(row["summary"], str) or not isinstance(row["hash"], str):
            raise ValueError
        for deadline in (row["until_wall"], row["until_mono"]):
            if type(deadline) not in (int, float) or not abs(deadline) < float("inf"):
                raise ValueError
        rows[gid] = row
        return

    # A later line cannot replace the preview or reopen an already used grant.
    current = rows[gid]
    if state not in _NEXT.get(current["state"], ()) or _FROZEN.intersection(row):
        raise ValueError
    if state == "approved":
        expected = "verifying" if current["strength"] == VERIFIED else "drafted"
        if current["state"] != expected or not isinstance(row["source"], str):
            raise ValueError
    current.update(row)


def read_rows(path: Path) -> dict[str, dict]:
    """Replay every complete JSON line under the caller's lock. Never skip damage."""
    rows: dict[str, dict] = {}
    try:
        ledger = path.open("rb")
    except FileNotFoundError:
        return rows
    with ledger:
        for n, line in enumerate(ledger, 1):
            try:
                if not line.endswith(b"\n"):
                    raise ValueError
                _apply_row(rows, json.loads(line.decode("utf-8")))
            except (ValueError, TypeError, KeyError, RecursionError):
                raise Refused("ledger_damaged", line=n) from None
    return rows


def append_row(path: Path, row: dict) -> None:
    """Append under the caller's lock. Return only after the write is durable."""
    line = (json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    with path.open("ab") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def content_hash(op: dict, target: dict) -> str:
    raw = json.dumps({"op": op, "target": target}, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class Guard:
    def __init__(self, ledger_path: Path, kinds: dict[str, Kind], clock: Clock | None = None,
                 lock_wait: float = LOCK_WAIT_S):
        self.ledger_path = ledger_path
        self.kinds = kinds
        self.clock = clock or Clock()
        self.lock_wait = lock_wait

    @contextmanager
    def _locked(self):
        with ledger_lock(self.ledger_path, self.lock_wait):
            yield read_rows(self.ledger_path)

    def _get(self, rows: dict, gid: str) -> dict:
        if gid not in rows:
            raise Refused("no_such_grant")
        return rows[gid]

    def _refuse(self, gid: str, code: str, *, readonly: bool = False, **info):
        if not readonly:
            append_row(self.ledger_path, {"id": gid, "state": "refused", "why": code, **info})
        raise Refused(code, **info)

    def _expiry(self, row: dict, *, readonly: bool = False) -> None:
        wall_left = row["until_wall"] - self.clock.wall()
        mono_left = row["until_mono"] - self.clock.mono()
        if wall_left <= 0 or mono_left <= 0:
            self._refuse(row["id"], "expired", readonly=readonly)
        if abs(wall_left - mono_left) > MAX_CLOCK_GAP_S:
            self._refuse(row["id"], "clock_jump", readonly=readonly)

    def draft(self, *, kind: str, project: str, executor: str, payload: dict, strength: str,
              ttl_s: int = DEFAULT_TTL_S) -> dict:
        if kind not in NEEDS or kind not in self.kinds:
            raise Refused("unknown_kind")
        if strength not in STRENGTH:
            raise Refused("unknown_strength")
        if type(ttl_s) is not int or not 0 < ttl_s <= MAX_TTL_S:
            raise Refused("bad_ttl")
        # Snapshot mutable inputs before building the preview, hash and ledger entry.
        op = {"kind": kind, "project": project, "executor": executor,
              "payload": json.loads(json.dumps(payload, allow_nan=False))}
        target = json.loads(json.dumps(self.kinds[kind].read_target(op), allow_nan=False))
        gid = "g" + secrets.token_urlsafe(16)  # A leading '-' would look like a CLI option.
        fingerprint = content_hash(op, target)
        describe = self.kinds[kind].describe
        if describe:
            summary = _dialog(describe(op, target), fingerprint)
        else:
            summary = " · ".join([kind, project, executor, json.dumps(op["payload"], ensure_ascii=False, sort_keys=True),
                                  json.dumps(target, ensure_ascii=False, sort_keys=True)])
        # until_mono is compared in other processes: time.monotonic() is system-wide since boot on Windows, Linux
        # and macOS (its zero point is not specified by Python); after a reboot the clock gap refuses the grant.
        row = {"id": gid, "state": "drafted", "op": op, "target": target, "hash": fingerprint,
               "strength": strength, "summary": summary,
               "until_wall": self.clock.wall() + ttl_s, "until_mono": self.clock.mono() + ttl_s}
        with self._locked() as rows:
            _apply_row(rows, row)  # Reject a malformed draft before it can damage the ledger.
            append_row(self.ledger_path, row)
        return {"id": gid, "summary": summary, "hash": row["hash"], "ttl_s": ttl_s}

    def approve(self, gid: str, verifier, *, expected_hash: str | None = None,
                still_current: Callable[[], bool] | None = None) -> dict:
        """Require a timely verified answer and any caller-supplied preview check before approval."""
        with self._locked() as rows:
            row = self._get(rows, gid)
            if row["state"] != "drafted":
                raise Refused("wrong_state", state=row["state"])
            if row["strength"] != VERIFIED:
                raise Refused("wrong_strength")
            if expected_hash is not None and row["hash"] != expected_hash:
                raise Refused("mismatch")
            self._expiry(row)
            append_row(self.ledger_path, {"id": gid, "state": "verifying", "at": self.clock.wall()})
        try:
            source = verifier.name
            if not isinstance(source, str) or not source:
                raise ValueError("missing verifier name")
            answer = verifier(row["summary"])
        except Exception as exc:
            answer = f"error:{type(exc).__name__}"
        # Re-read mutable inputs outside the ledger lock while the grant is still unusable.
        verified = isinstance(answer, str) and answer == VERIFIED
        changed = False
        if verified and still_current is not None:
            try:
                changed = still_current() is not True
            except Exception:
                # An unreadable preview must follow the same refusal path as a changed one.
                changed = True
        with self._locked() as rows:
            row = self._get(rows, gid)
            if row["state"] != "verifying":
                raise Refused("wrong_state", state=row["state"])
            if not verified:
                self._refuse(gid, "not_verified", answer=answer if isinstance(answer, str) else type(answer).__name__)
            self._expiry(row)
            if changed:
                self._refuse(gid, "changed")
            append_row(self.ledger_path, {"id": gid, "state": "approved", "source": source,
                                          "verified_at": self.clock.wall()})
        return {"id": gid, "state": "approved"}

    def record(self, gid: str, citation: str) -> dict:
        """Record a citation without checking the person's identity."""
        with self._locked() as rows:
            row = self._get(rows, gid)
            if row["state"] != "drafted" or row["strength"] != "recorded":
                raise Refused("wrong_state", state=row["state"])
            self._expiry(row)
            append_row(self.ledger_path, {"id": gid, "state": "approved", "source": "recorded:" + citation})
        return {"id": gid, "state": "approved"}

    def _check(self, row: dict, expect: dict | None, *, readonly: bool) -> Kind:
        """All writes require the ledger lock. A different command never spends or invalidates the grant."""
        op = row["op"]
        # Compare canonical JSON so that, for example, true and 1 are distinct.
        if expect is not None and content_hash(op, {}) != content_hash(expect, {}):
            raise Refused("mismatch")
        if row["state"] in ("consuming", "done", "unknown"):
            raise Refused("used", state=row["state"], receipt=row.get("receipt"))
        if row["state"] != "approved":
            raise Refused("not_approved", state=row["state"])
        if op["kind"] not in NEEDS or op["kind"] not in self.kinds:
            raise Refused("unknown_kind")
        if STRENGTH[row["strength"]] < STRENGTH[NEEDS[op["kind"]]]:
            self._refuse(row["id"], "too_weak", readonly=readonly)
        self._expiry(row, readonly=readonly)
        kind = self.kinds[op["kind"]]
        if not readonly and kind.execute is None:
            raise Refused("no_executor")
        live = kind.read_target(op)
        if content_hash(op, live) != row["hash"]:
            self._refuse(row["id"], "changed", live=live, readonly=readonly)
        self._expiry(row, readonly=readonly)  # A slow read can outlast the preview.
        return kind

    def peek(self, gid: str, expect: dict | None = None) -> None:
        """Preflight only. The dispatching process must still consume under its own lock."""
        with self._locked() as rows:
            row = self._get(rows, gid)
            kind = self.kinds.get(row["op"]["kind"])
            if kind and kind.execute is not None:
                self._check(row, expect, readonly=True)
                return
        # Preview-only readers can run git. A peek never writes based on this snapshot.
        self._check(row, expect, readonly=True)

    def recheck(self, gid: str, expect: dict) -> None:
        """A blocked action still invalidates a changed target, without claiming an unchanged one."""
        with self._locked() as rows:
            self._check(self._get(rows, gid), expect, readonly=False)

    def consume(self, gid: str, expect: dict | None = None) -> dict:
        """Claim a grant durably before invoking its registered executor at most once."""
        with self._locked() as rows:
            row = self._get(rows, gid)
            kind = self._check(row, expect, readonly=False)
            append_row(self.ledger_path, {"id": gid, "state": "consuming", "pid": os.getpid()})

        try:
            receipt = kind.execute(row["op"]["payload"])
        except Exception as exc:
            try:
                with self._locked():
                    append_row(self.ledger_path, {"id": gid, "state": "unknown", "why": type(exc).__name__})
            except (OSError, Refused):
                pass  # Even without a final record, consuming permanently counts as used.
            raise Refused("outcome_unknown") from exc

        try:
            with self._locked():
                append_row(self.ledger_path, {"id": gid, "state": "done", "receipt": receipt})
        except (OSError, Refused, TypeError, ValueError, RecursionError):
            return {"id": gid, "state": "done_unrecorded", "receipt": receipt}
        return {"id": gid, "state": "done", "receipt": receipt}


def refusal(p: Paths, gid: str | None, command: str, exc: Exception, *, dispatch=False) -> dict:
    """Best effort audit. A failed log write must never turn a refusal into permission."""
    from . import ledger
    code = exc.code if isinstance(exc, Refused) else "ledger_io"
    why = ("Dispatch grant" if dispatch else "--grant") + f" refused: {code}"
    if isinstance(exc, Refused):
        if "line" in exc.info:
            why += f" at line {exc.info['line']}"
        if exc.info.get("detail"):
            why += f" ({exc.info['detail']})"
    try:
        ledger.append_event(p, {"type": "grant_refused", "grant": gid, "refused": code,
                                "command": command, "ts": time.time()})
    except OSError:
        why += " (could not record the refusal in the run ledger)"
    return {"grant": {"id": gid, "refused": code}, "why": why}


def cli_guard(p: Paths) -> Guard:
    """The command is fully bound in the op. The receipt covers admission, not task completion."""
    dispatch = Kind(read_target=lambda op: {}, execute=lambda payload: {"admitted": True})
    return Guard(ledger_path(p), {"cli_dispatch": dispatch})
