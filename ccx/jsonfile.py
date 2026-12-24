"""A small JSON file that several ccx processes read, written in one step, and the time stamp its records carry."""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .logfile import replace


def utc_now() -> str:
    """UTC ISO 8601 in a fixed form, `YYYY-MM-DDTHH:MM:SSZ`, for event times in packets and continue records."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_json(path: Path, value: dict, until: float | None = None, *, ascii: bool = False) -> None:
    """Write `value` to `path` in one step. `until` (a time.monotonic() deadline, hooks) bounds how long a replace that
    Windows refuses (the target is open in a reader) is retried; without it the usual wait of up to 3 s applies.
    `ascii`: other characters as \\uXXXX, for file names that are not UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        json.dump(value, f, ensure_ascii=ascii, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    try:
        if until is None:
            replace(tmp, path)      # waits up to 3 s for a reader: Windows refuses to replace a file that is open
        else:
            while True:
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if time.monotonic() >= until:
                        raise
                    time.sleep(0.05)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
