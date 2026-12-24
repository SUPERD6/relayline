"""The files a write run's first copy left out (ccx/snapshots.py, ccx/folders.py): which they are, by the `snapshot` line in
the run's events.jsonl, and which of them are not as they were. Asked at the end of a run and by an undo."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import events, holds
from .untracked import _undo_path

INNER_MAX = 20_000                   # files looked at in the repositories inside this one, to tell whether they changed
_WHY = {"secret_name": "may hold a key", "too_big": "over 20 MB", "not_local": "not on this disk",
        "locked": "could not be read", "behind_link": "a link to another folder", "own_repo": "a repository of its own"}


def inner_state(folder: Path, left: list[int]) -> str | None:
    """What tells whether a repository inside this one is still the same: the names, sizes and times of its files and its
    log of HEAD. No git is started in there. None when it cannot be read, or has more files than are `left` to look at."""
    h = hashlib.sha256()

    def bad(e: OSError):
        raise e
    try:
        for top, dirs, files in os.walk(_undo_path(folder), onerror=bad):
            if ".git" in dirs:
                dirs.remove(".git")
                files += [os.path.join(".git", x) for x in ("HEAD", os.path.join("logs", "HEAD"))
                          if os.path.lexists(os.path.join(top, ".git", x))]
            dirs.sort()
            left[0] -= len(files)
            if left[0] < 0:
                return None
            for x in sorted(files):
                st = os.lstat(os.path.join(top, x))
                h.update(os.fsencode(os.path.join(top, x)) + f"\0{st.st_size} {st.st_mtime_ns}\n".encode())
    except (OSError, ValueError):
        return None
    return h.hexdigest()


def copies(run_dir: Path) -> tuple[dict | None, dict | None]:
    """What events.jsonl says of the copy from before the run and of the one from after it, each None when there is none."""
    if events.refused(run_dir):                     # of a newer ccx: not guessed at
        return None, None
    got = {r["data"].get("when"): r["data"] for r in events.read(run_dir)[0]
           if r["kind"] == "snapshot" and isinstance(r.get("data"), dict)}
    return got.get("start"), got.get("end") or got.get("late")


def named(rows: list[dict]) -> str:
    return holds.listed([f"{r['path']} ({_WHY.get(r['why'], r['why'])})" for r in rows])


def touched(first: dict) -> tuple[list[dict], list[str]]:
    """Of the files the first copy left out: those that are not as they were, which cannot be put back, and those of which
    that cannot be told."""
    out, unknown, inner = [], [], [INNER_MAX]
    for row in first.get("not_saved", []):
        f = Path(first["folder"]) / row["path"]
        if row["why"] == "own_repo" and not row["path"].startswith('"'):
            now = inner_state(f, inner) if row.get("state") else None
            if now is None and (not row.get("state") or os.path.lexists(_undo_path(f))):
                unknown.append(row["path"])
            elif now != row["state"]:
                out.append(row)
            continue
        if row["path"].startswith('"') or row.get("size") is None:
            unknown.append(row["path"])
            continue
        try:
            st = os.lstat(_undo_path(f))
            if (st.st_size, st.st_mtime_ns) == (row["size"], row["mtime_ns"]):
                continue
        except (OSError, ValueError):
            pass
        out.append(row)
    return out, unknown


def not_back(run_dir: Path, restore: list[str]) -> dict[str, str]:
    """For an undo that goes back to the start of the run in `run_dir`: `cannot_undo`, the files it does not put back
    because there is no copy of how they were, and `not_checked`, those of which nobody can tell. Compared with that one
    start, so it does not matter which run of a chain changed them, nor what was said when that run ended. `restore`: put
    back all the same (a staged key file: git has it for a while)."""
    try:
        first = copies(run_dir)[0]
        if not first or not first.get("folder"):
            return {}
        rows, unknown = touched(first)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"not_checked": f"which files had no copy cannot be read ({type(e).__name__}: {e}) (没有副本的是哪些，读不出来)"}
    rows, unknown = [r for r in rows if r["path"] not in restore], [n for n in unknown if n not in restore]
    more = [f"{first['not_saved_more']} more whose names were not written down"] if first.get("not_saved_more") else []
    return {**({"cannot_undo": f"not as before the run and not put back, for no copy was kept: {named(rows)} "
                               "(和开工前不一样了，没有副本，放不回去)"} if rows else {}),
            **({"not_checked": "no copy was kept, and ccx cannot tell whether they are as before the run: "
                               f"{', '.join([holds.listed(unknown)] * bool(unknown) + more)} (没有副本，也看不出动没动)"}
               if unknown or more else {})}
