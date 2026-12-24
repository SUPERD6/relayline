"""Which ccx wrote a run's record (runs/<id>/run.json), and in which format.

A new run's record says `fmt`, the format number, and `ccx`, the version that ran it (with the commit where it was
installed from git: between two releases the version number stays the same). A record without them is from before they
existed and is read as ever.

The number goes up only when a ccx of the older number would misread the record or spoil it by writing to it; a new
field is no reason. A record of a higher number than this ccx knows is read as far as that goes, and never written:
`refuse` says so, and what to do. ledger.write_record asks it last; whatever does something else first (a lock, a ledger
row, a file put back, a new session) asks it before that."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import __version__, oslock
from .osproc import exe_path, run_text

FMT = 1


class NewerRecord(oslock.Unlockable, ValueError):
    """Nothing was written. A ValueError for a command, which prints it; an Unlockable for a sweep, which leaves the run
    alone as it does with one whose lock it cannot have."""


def newer(rec: object) -> bool:
    """Is it in a format this ccx does not know? A number that is none counts as one."""
    fmt = rec.get("fmt") if isinstance(rec, dict) else None
    return fmt is not None and not (type(fmt) is int and fmt <= FMT)


def _who(rec: dict) -> str:
    by = rec.get("ccx") if isinstance(rec.get("ccx"), str) else ""
    return (f"was recorded by a newer ccx ({by[:60] + ', ' if by else ''}record format {str(rec['fmt'])[:20]}; this is "
            f"{__version__}, which knows {FMT})")


UPGRADE = "Upgrade this ccx (`pip install -U relayline`, or the way it was installed)"


def note(rec: dict) -> str | None:
    """For whoever is shown the record; None for one this ccx knows."""
    return f"this run {_who(rec)}: shown as far as this ccx can read it, and not changed. {UPGRADE}" if newer(rec) else None


def refuse(rec: dict | None) -> None:
    if newer(rec):
        raise NewerRecord(f"run {str(rec.get('run_id'))[:40]} {_who(rec)}: nothing was written. {UPGRADE}, then try again")


def stamp() -> dict:
    """What the record of a new run begins with."""
    return {"fmt": FMT, "ccx": this_ccx()}


@lru_cache(maxsize=None)
def this_ccx() -> str:
    """0.8.2, or 0.8.2+g1a2b3c4d5 where this copy came from git."""
    commit = _commit(Path(__file__).resolve().parent)
    return f"{__version__}+g{commit[:9]}" if commit else __version__


def _commit(pkg: Path) -> str:
    """The commit of a checkout, or the one pip wrote down for an install from git; "" for neither."""
    try:
        if (pkg.parent / ".git").exists():  # right above it only: ccx installed inside somebody's project is not theirs
            rc, out = run_text([exe_path("git"), "-C", str(pkg.parent), "rev-parse", "HEAD"], timeout=5)
            return out if rc == 0 else ""
        from importlib import metadata
        dist = metadata.distribution("relayline")
        if Path(str(dist.locate_file("ccx"))).resolve() != pkg:
            return ""
        return str(json.loads(dist.read_text("direct_url.json") or "{}")["vcs_info"]["commit_id"])
    except Exception:  # noqa: BLE001 - from an index, no git, no package at all: the version number is what there is
        return ""
