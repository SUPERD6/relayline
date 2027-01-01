"""Which writes to its own settings, yeses and old records ccx made itself, for who compares those files before and after a
job (outside.py): a person who changes a setting or says yes while an AI works does it with a ccx command, and that is not to be
laid at the AI's door. One line for each write in `<hub>/ccx/own-writes.jsonl`, with digests and no content. A note for an honest
look, no proof."""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import suppress
from pathlib import Path

LOG, OLD = "own-writes.jsonl", "own-writes.old.jsonl"
LOG_MAX = 1 << 20
FILES = ("settings.toml", "tiers.toml", "layout.toml", "autonomy.json", "walk.json", "modules.json", "dispatch-stopped.json")
FOLDERS = ("held", "held.more", "looked", "typed-checks", "project-tests", "may-change")
GONE = "-"                      # the digest of no file


def digest(data: bytes | None) -> str:
    return GONE if data is None else hashlib.sha256(data).hexdigest()


def read(path: Path) -> bytes | None:
    """None: there is none, or it cannot be read."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _state(path: Path) -> Path | None:
    """ccx's folder in the hub, when `path` is one of the files that are compared. A run's record: once the run has ended."""
    if path.name in FILES:
        return path.parent
    if path.name == "run.json":
        return path.parents[2] if path.parents[1].name == "runs" and (path.parent / "final.lock").exists() else None
    return next((x.parent for x in path.parents if x.name in FOLDERS), None)


def _in_job() -> bool:
    return os.environ.get("CCX_DEPTH", "0") not in ("", "0") or os.environ.get("CCX_ROLE") == "subagent"


def key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _add(state: Path, row: dict) -> None:
    f = state / LOG
    with suppress(OSError):
        if f.stat().st_size > LOG_MAX:
            os.replace(f, state / OLD)
    with f.open("ab") as out:
        out.write((json.dumps({"at": time.time(), **row, **({"in": True} if _in_job() else {})}) + "\n").encode())


def about(path: Path, new: bytes | None, state: Path | None = None) -> None:
    """ccx is about to write `new` there (None: to remove it). Said before, so that who finds the new content finds this too.
    state: ccx's folder in the hub, for a file that is not in it."""
    with suppress(OSError, ValueError, IndexError):
        if (state := state or _state(path)) and state.name == "ccx" and state.is_dir():
            _add(state, {"f": key(path), "was": digest(read(path)), "is": digest(new)})


def added(path: Path, line: bytes) -> None:
    """ccx is about to add this line to a list of yeses."""
    with suppress(OSError, ValueError):
        _add(path.parent, {"f": key(path), "line": digest(line.strip())})


def put_in_order(path: Path, state: Path) -> None:
    """ccx is about to write the whole ledger anew, or the person begins a queue anew."""
    with suppress(OSError, ValueError):
        _add(state, {"f": key(path), "anew": True})


def anew(log: list[dict], path: Path, in_job: bool = True) -> bool:
    return any(r.get("anew") and r["f"] == key(path) and (in_job or not r.get("in")) for r in log)


def rows(state: Path, since: float) -> list[dict]:
    out = []
    for name in (OLD, LOG):
        for line in (read(state / name) or b"").splitlines():
            with suppress(ValueError, TypeError, AttributeError, RecursionError):
                row = json.loads(line)
                if row["at"] >= since and isinstance(row["f"], str):
                    out.append(row)
    return out


def explains(log: list[dict], path: Path, was: str | None, in_job: bool = False, begun: float = 0.0) -> bool:
    """Did ccx write all that became of `path` since it was `was` at `begun` (None: not known)? Not when somebody else wrote it in
    between, even if ccx did last. `in_job`: what an AI's own ccx commands wrote counts too."""
    own = [r for r in log if r["f"] == key(path) and "is" in r and (in_job or not r.get("in"))]
    own = own[max((i + 1 for i, r in enumerate(own) if r["is"] == was and r["at"] < begun), default=0):]      # what it began with
    made = {r["is"] for r in own}
    strange = {r.get("was") for r in own} - made - {was}
    return digest(read(path)) in made and len(strange) <= (was is None)
