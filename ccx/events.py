"""What happened in one run: `events.jsonl` in the run's folder in the hub, one JSON object a line, only ever added to.
`append` is the only writer and `read` the only reader. In the hub, not in the project: a sub-agent can change what is
there. Nothing goes in that is kept elsewhere or private: no words of the person, no task text, no answer, no key.

The first line is a header with `fmt`; it goes up only when an older ccx would misread the file, and that ccx then
leaves the file alone. A reader skips a `kind` it does not know, and takes a field that is missing for "not known"."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, oslock
from .logfile import append_separator, loads_line

NAME = "events.jsonl"
FMT = 1
WHO = ("line", "ai", "ccx", "page", "unknown")      # who caused it; another word here is a new FMT
LINE_MAX = 64 << 10                                 # bytes of one line
LIST_MAX = 200                                      # of a list in `data`; `<name>_more` counts the rest


class Refused(Exception):
    """Nothing was written, and why."""


def _row(raw: bytes) -> dict | None:
    try:
        row = loads_line(raw.decode("utf-8", "surrogateescape"))
    except ValueError:
        return None
    ok = isinstance(row, dict) and isinstance(row.get("n"), int) and isinstance(row.get("kind"), str)
    return row if ok and not isinstance(row["n"], bool) else None


def _line(row: dict) -> bytes:
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def refused(run_dir: Path) -> str | None:
    """Why nothing may be added to this file; None when it may, or there is none yet."""
    try:
        with open(run_dir / NAME, "rb") as f:
            raw = f.readline(LINE_MAX)
    except FileNotFoundError:
        return None
    head = _row(raw) or {}
    if raw and (head.get("kind") != "header" or not isinstance(head.get("fmt"), int)):
        return f"the first line of {NAME} cannot be read"
    return f"{NAME} was written by a newer ccx; please upgrade this one" if raw and head["fmt"] > FMT else None


def _last(path: Path) -> int:
    """`n` of the last good line, read from the end."""
    with open(path, "rb") as f:
        size, back = f.seek(0, os.SEEK_END), LINE_MAX
        while True:
            at = max(0, size - back)
            f.seek(at)
            lines = f.read(size - at).split(b"\n")
            for raw in reversed(lines[1:] if at else lines):        # the first may be only the end of one
                if row := _row(raw):
                    return row["n"]
            if not at:
                return 0
            back *= 4


def capped(data: dict) -> dict:
    """`data` with its lists cut so that it fits on a line; `<name>_more` says how many are missing."""
    most = LIST_MAX
    while True:
        out = {}
        for k, v in data.items():
            out[k] = v[:most] if isinstance(v, list) else v
            if isinstance(v, list) and len(v) > most:
                out[f"{k}_more"] = len(v) - most
        if most == 0 or len(_line(out)) < LINE_MAX - 500:
            return out
        most //= 2


def append(run_dir: Path, kind: str, who: str, data: dict, wait: float = 5.0) -> int:
    """Add a line -> its `n`. Raises Refused (nothing written: too long, another ccx holds the file, no lock to be had, a
    newer format) or OSError (a full disk, say: then half a line may be there, which the next one leaves behind)."""
    if who not in WHO:
        raise ValueError(f"who: {who!r} is none of {', '.join(WHO)}")
    path = run_dir / NAME
    try:
        lock = oslock.take(run_dir / "events.lock", wait, lambda: oslock.Busy("another ccx is writing to it"))
    except (oslock.Busy, oslock.Unlockable) as e:
        raise Refused(f"{NAME}: {e}") from None
    try:
        until = time.monotonic() + wait
        while True:
            try:
                if why := refused(run_dir):
                    raise Refused(why)
                new = not path.exists() or path.stat().st_size == 0
                row = {"n": 1 if new else _last(path) + 1, "at": _now(), "kind": kind, "who": who, "ccx": __version__,
                       "data": data}
                line = _line(row)
                if len(line) > LINE_MAX:
                    raise Refused(f"{len(line)} bytes, over {LINE_MAX} for one line of {NAME}")
                if new:
                    line = _line({"fmt": FMT, "kind": "header", "run": run_dir.name, "job": _job(run_dir), "n": 0,
                                  "at": row["at"], "who": "ccx", "ccx": __version__}) + line
                line = append_separator(path).encode() + line       # a line that was cut off stays one of its own
                f = open(path, "ab")
                break
            except PermissionError:                 # Windows: a virus scanner or a reader has it for a moment
                if time.monotonic() >= until:
                    raise
                time.sleep(0.05)
        with f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        return row["n"]
    finally:
        oslock.let_go(lock)


def _job(run_dir: Path) -> str | None:
    """The job this run is a part of: its `task_id`, which a resume and a hand-over to another AI keep."""
    try:
        rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        return rec.get("task_id") or run_dir.name
    except (OSError, ValueError, AttributeError):
        return None


def read(run_dir: Path) -> tuple[list[dict], int]:
    """(the good lines by `n`, the header not among them; how many lines are damaged). ([], 0) without a file."""
    try:
        lines = (run_dir / NAME).read_bytes().split(b"\n")
    except FileNotFoundError:
        return [], 0
    rows = [_row(x) for x in lines if x.strip()]
    good = [r for r in rows if r and r["kind"] != "header"]
    return sorted(good, key=lambda r: r["n"]), rows.count(None)


def trouble(run_dir: Path) -> str | None:
    """What `ccx doctor` says about this file; None when all is well."""
    if why := refused(run_dir):
        return why
    rows, bad = read(run_dir)
    if [r["n"] for r in rows] != list(range(1, len(rows) + 1)):
        return f"{NAME}: a line number is missing or there twice"
    return f"{NAME}: {bad} damaged line(s)" if bad else None
