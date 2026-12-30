"""How a page that stays open reads: every file is parsed again only when it changed, a journal only from where the last
read stopped. The web page and its panels, the workbench, `ccx now`, the desk events and the notifier read through a
`Reader`. Reads only."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import board, config, ledger
from .config import Paths, current_snapshot, load_config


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
class RecordInfo:
    """The file and owning folder the returned records came from, even on a cache hit."""
    owner: Path | None = None
    owner_stat: os.stat_result | None = None
    stat: os.stat_result | None = None
    skipped: int = 0
    refresh: object | None = None  # change to force a new read even if the file looks append-only


def _stamp(st):
    # Windows, from Python 3.12: st_ctime is when it was made for a path, but when it last changed for an open file
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, getattr(st, "st_birthtime_ns", st.st_ctime_ns)


def _folder(owner: Path | None) -> os.stat_result | None:
    """None too for one that is not there (renamed, or on a disk that is not connected): ccx's own copy is still read."""
    try:
        return owner.stat() if owner is not None else None
    except (FileNotFoundError, NotADirectoryError):
        return None


def _same_folder(before: os.stat_result | None, now: os.stat_result | None) -> bool:
    return before is now if before is None or now is None else os.path.samestat(before, now)


class Reader:
    """Keeps what it read between polls: a file is parsed again only when its mtime or size changed, and the
    ledger and live session files are read from where the last read stopped."""

    def __init__(self, p: Paths, *, keep_last: bool = True, wait: float = 0):
        self.p = p
        self.config = DisplayConfig()
        self.codex_source = {}
        self.keep_last = keep_last                  # False: a half-written file reads as None, not the last copy
        self.patience = round(wait / 0.05)          # how often `records` may ask again for files that are held, in all
        self._json: dict[Path, tuple] = {}
        self._locked: dict[Path, tuple] = {}        # run.json -> its stamp when it stayed locked: waited for once
        self._tail: dict[tuple, dict] = {}
        self.skipped: dict[Path, int] = {}          # journal -> its lines `records` could not read
        self.shut: set[Path] = set()                # journals `records` could not open the last time
        self._busy: set[str] = set()
        self._found: dict[str, Path | None] = {}
        self._timed: dict[str, tuple[float, object]] = {}
        self._notes: dict[Path, tuple] = {}         # prompt.md -> the shared notes its brief carried (P2-10)
        self._run_rows: dict[Path, tuple] = {}      # list rows: unchanged records/briefs are not re-read
        self._briefs: dict[Path, tuple] = {}        # the sidebar/overview shares the five-second refresh
        self._line_generation = 0
        self._waiting = None
        self._draft_key = secrets.token_bytes(32)

    def draft_version(self, entry: dict) -> str:
        """Compare draft targets without sending a hidden message body or file IDs to the page."""
        data = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode("ascii")
        return hmac.digest(self._draft_key, data, "sha256").hex()

    def json_file(self, f: Path, *, stat=None):
        try:
            st = stat if stat is not None else f.stat()
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        hit = self._json.get(f)
        if hit and hit[0] == key:
            return hit[1]
        last = hit[1] if hit and self.keep_last else None      # half-written: the last good copy, if kept
        if f.name == "run.json":                               # #1566: the one reader of run records
            wait = 0 if last is not None or self._locked.get(f) == key else ledger.SHOW_WAIT
            val, why = ledger.look_record(f, wait)
            if why == ledger.REFUSED:
                self._locked[f] = key
            if why:
                return last
        else:
            try:
                val = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return last
        self._json[f] = (key, val)
        return val

    def current(self, f: Path) -> bool:
        """What `json_file` last gave of this file is what it holds now, not the last good copy of one that was locked or half-written."""
        try:
            st = f.stat()
        except OSError:
            return False
        return self._json.get(f, (None,))[0] == (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)

    def settled(self, f: Path) -> bool:
        """Not to be read again until it changes: what `json_file` gave is what it holds, or it is damaged, not locked, and there is no old copy."""
        return self.current(f) or f not in self._json and f not in self._locked

    def lines(self, f: Path, fold, start, *, strict=False, info: RecordInfo | None = None):
        """Fold each new complete line into a running state (fold(state, line) -> state); returns the state."""
        try:
            st = f.stat()
        except OSError:
            if strict:
                raise
            return start
        key = (f, fold.__name__)                     # one file can be read for different things
        t = self._tail.get(key)
        stamp = _stamp(st)
        if t is not None and t["stamp"] == stamp:
            return t["state"]
        try:
            with open(f, "rb") as fh:
                # A replacement between the quick cache check and open belongs to a different cursor.
                if info is not None:
                    st = os.fstat(fh.fileno())
                    stamp = _stamp(st)
                size = st.st_size
                # A growing file is an append only if the bytes at both ends of the previous read still match.
                reset = t is None or size <= t["pos"] or stamp[:2] != t["stamp"][:2]
                if not reset:
                    head = fh.read(min(t["pos"], 4096))
                    fh.seek(max(0, t["pos"] - 4096))
                    tail = fh.read(min(t["pos"], 4096))
                    reset = (hashlib.sha256(head).digest(), hashlib.sha256(tail).digest()) != t["edges"]
                if reset:
                    owner = info.owner if info else None
                    owner_stat = _folder(owner)
                    if owner is not None and not os.path.samestat(st, f.stat()):
                        raise OSError("journal moved while opening it")
                    self._line_generation += 1
                    identity = json.dumps([str(f), stamp, self._line_generation]).encode()
                    t = self._tail[key] = {"pos": 0, "state": start, "rest": b"", "owner_stat": owner_stat,
                                           "source": hashlib.sha256(identity).hexdigest()[:20]}
                fh.seek(t["pos"])
                chunk = fh.read(size - t["pos"])
                fh.seek(0)
                head = fh.read(min(size, 4096))
                fh.seek(max(0, size - 4096))
                tail = fh.read(min(size, 4096))
                t["edges"] = (hashlib.sha256(head).digest(), hashlib.sha256(tail).digest())
                t["stamp"] = stamp
                t["stat"] = st if info else None
        except OSError:
            if strict:
                self._tail.pop(key, None)
                raise
            return t["state"] if t else start
        if chunk:
            t["pos"] = size
            data = t["rest"] + chunk
            *full, t["rest"] = data.split(b"\n")
            for raw in full:
                line = raw.decode("utf-8", errors="surrogateescape" if strict else "replace").strip()
                if line:
                    t["state"] = fold(t["state"], line)
        return t["state"]

    def records(self, f: Path, read_line, *, partial: bool = False, info: RecordInfo | None = None) -> list[dict]:
        """Every record of a ledger, board or queue file, reading only what was added since the last call. The file's
        owner says what a line is: `read_line(line)` -> a record, or None when it cannot be read. Those lines are
        counted in `skipped`, and so is a file that cannot be opened (named in `shut`; meanwhile it gives what was read
        before). A last line without its newline is a record once it is whole, as in the owner's own
        reading; half of one is still being written: no record, not counted. `partial`: the caller could not get rows that
        belong with these, so a file that is there counts as not opened. Supply a fresh `info` for the source and count."""
        key = (f, _fold_record.__name__)                # one state per file: it has one owner
        last = self._tail.get(key)
        if info and last and (last.get("refresh") is not info.refresh or last["stat"] is None
                              or not _same_folder(last["owner_stat"], _folder(info.owner))):
            self._tail.pop(key)                        # don't use stale or unidentified rows even as a fallback
            last = None
        self.shut.discard(f)
        while True:
            try:
                self.lines(f, _fold_record, {"read": read_line, "rows": [], "bad": 0}, strict=True, info=info)
                break
            except (FileNotFoundError, NotADirectoryError):
                self.skipped[f] = 0
                return []
            except OSError as exc:
                if last:
                    self._tail[key] = last              # `lines` dropped it: the next failed read needs it too
                if isinstance(exc, PermissionError) and self.patience > 0:
                    self.patience -= 1
                    time.sleep(0.05)
                    continue
                self.shut.add(f)
                if not last:
                    self.skipped[f] = 1
                    if info is not None:
                        info.skipped = 1
                    return []
                break
        t = self._tail[key]
        if partial:
            self.shut.add(f)
        self.skipped[f] = t["state"]["bad"] + (f in self.shut)
        if info is not None:
            t["refresh"] = info.refresh
            info.stat, info.owner_stat, info.skipped = t["stat"], t["owner_stat"], self.skipped[f]
        rest = t["rest"].decode("utf-8", errors="surrogateescape")
        if rest.strip() and (row := read_line(rest)) is not None:
            return [*t["state"]["rows"], row]
        return t["state"]["rows"]

    def ledger_rows(self) -> list[dict]:
        """Every ledger row: `records` over the ledger; while (#1679) rows kept in side files are not merged yet (rare,
        and only until the next ledger write), the whole ledger is read again with those rows where they were written:
        a reader that takes the last verdict as the answer must not see an older one last."""
        if ledger.side_stamp(self.p):
            try:
                f, rows, self.skipped[f] = ledger.rows_with_side(self.p)
                self.shut.discard(f)
                return rows
            except OSError:             # it cannot be opened: said, with what was read before
                return self.records(self.p.ledger, ledger.read_row, partial=True)
        return self.records(self.p.ledger, ledger.read_row)

    def cfg(self) -> dict:
        snapshot = current_snapshot(self.p)
        return snapshot if snapshot is not None else self.every("cfg", 30, lambda: load_config(self.p))

    def every(self, key: str, seconds: float, make):
        hit = self._timed.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
        val = make()
        self._timed[key] = (time.time(), val)
        return val

    def find(self, key: str, search):
        if key not in self._found or self._found[key] is None:
            self._found[key] = search()
        return self._found[key]


def _fold_record(state: dict, line: str) -> dict:
    row = state["read"](line)
    if row is None:
        state["bad"] += 1
    else:
        state["rows"].append(row)
    return state


def board_entries(rd: Reader, root: Path) -> list[dict]:
    """The project's board, read from where the last read stopped (it is append-only). Never written here."""
    return rd.records(board.journal(root), board.read_entry)


def _later(rd: Reader, key: str, seconds: float, make, wait: bool, empty, on_error=None):
    """rd.every(key, seconds, make), except that with wait=False a slow first read runs in the background and the
    page gets `empty` (then the last value) until it is done. A failure gives on_error(error), or `empty`."""
    def safe():
        try:
            return make()
        except Exception as error:  # noqa: BLE001 — odd files never break the page
            return on_error(error) if on_error else empty
    hit = rd._timed.get(key)
    if wait or (hit and time.time() - hit[0] < seconds):
        return rd.every(key, seconds, safe)
    if key not in rd._busy:
        rd._busy.add(key)

        def bg():
            try:
                rd._timed[key] = (time.time(), safe())
            finally:
                rd._busy.discard(key)
        threading.Thread(target=bg, daemon=True).start()
    return hit[1] if hit else empty
