"""A small JSON file that several ccx processes read, written in one step, and the time stamp its records carry."""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import hookbudget, ownwrites
from .logfile import replace, to_disk


LEFT_S = 3600.0          # a `.tmp` older than this was left by a process that was killed: no write takes that long


def utc_now() -> str:
    """UTC ISO 8601 in a fixed form, `YYYY-MM-DDTHH:MM:SSZ`, for event times in packets and continue records."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_json(path: Path, value, until: float | None = None, *, cache: bool = False) -> None:
    """Write `value` to `path` in one step: a reader, a killed process or a power cut finds the file before or the file
    after, never half of one. `until` (a time.monotonic() deadline, hooks) bounds how long a replace that Windows
    refuses (the target is open in a reader) is retried; without it the usual wait of up to 3 s applies. `cache`: what
    ccx can work out again, or does as well without: written small and not waited for until it is on the disk, so a power
    cut (not a killed process) can leave an empty one."""
    atomic_text(path, _text(value, cache), until, cache=cache)


def _text(value, small: bool) -> str:
    how = {"separators": (",", ":")} if small else {"indent": 2}
    text = json.dumps(value, ensure_ascii=False, **how)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:              # a file name on Linux can hold bytes that are no text
        text = json.dumps(value, **how)
    return text + "\n"


def atomic_text(path: Path, text: str, until: float | None = None, *, cache: bool = False) -> None:
    """`atomic_json` for a record whose text its module makes itself. In a hook with a time limit a refused replace is
    asked again for 0.5 s at most, and never past half of the time left: several files in use must not use it up (#2018)."""
    if hookbudget.time_left() is not None:
        most = time.monotonic() + hookbudget.lock_wait(3.0)
        until = most if until is None else min(until, most)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            f.write(text)
            if not cache:
                to_disk(f)
        ownwrites.about(path, text.encode())
        if until is None:
            replace(tmp, path)      # waits up to 3 s for a reader: Windows refuses to replace a file that is open
        else:
            while True:
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if (left := until - time.monotonic()) <= 0:
                        raise
                    time.sleep(min(0.05, left))
    except BaseException:                   # a full disk too: the file there stays, half of a new one does not
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def read_json(path: Path, kind: type = dict) -> tuple:
    """(what `path` holds, "") | (None, "") when there is no such file | (None, why it cannot be read): refused, damaged,
    a link that leads nowhere, or not a `kind`. What to do then is for the caller, and it is the strict thing: a file that
    is there and cannot be read is never taken for one that is not there. Windows refuses a file for the moment another
    ccx replaces it: asked again for up to half a second."""
    for left in range(9, -1, -1):
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))         # -sig: an editor may put a BOM there
            break
        except FileNotFoundError:
            return None, "it is a link that leads nowhere" if os.path.lexists(path) else ""
        except PermissionError as e:
            if not left or os.name != "nt":
                return None, type(e).__name__
            time.sleep(0.05)
        except (OSError, ValueError, RecursionError) as e:
            return None, " ".join(f"{type(e).__name__}: {e}".split())[:120]
    return (value, "") if isinstance(value, kind) else (None, f"it holds no {kind.__name__}")
