"""Resolve parent links in one snapshot of the run history. No files or cross-request cache."""
from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from .printed import is_run_id

RunID = str | int  # old review records sometimes use a numeric id


class Position(NamedTuple):
    # Missing history and cycles have no known head. Depth counts the links we can follow.
    head: RunID | None
    depth: int


def positions(records: list[dict], resumed: Callable[[dict], object],
              unread: list[str] | None = None) -> dict[int, Position]:
    """Walk each record once, even for a long chain presented newest first.

    Results are keyed by id(record), not run id. If a backup shares an id, each record still has its
    own starting edge; references to that id use the last record as before.
    Callers decide which edges matter (e.g. a continuation is a separate piece in statistics).
    A missing parent can just be outside the time window. Only malformed links are unreadable.
    """
    by_id = {r.get("run_id"): r for r in records}
    known: dict[int, Position] = {}
    for record in records:
        if id(record) in known:
            continue
        path: list[int] = []
        visiting: dict[int, int] = {}
        while (at := id(record)) not in known:
            if at in visiting:
                # Keep the queue's tie break: stop before revisiting a record (a self-link counts once).
                cycle = path[visiting[at]:]
                for member in cycle:
                    known[member] = Position(None, max(1, len(cycle) - 1))
                del path[visiting[at]:]
                break
            review = record.get("review_of")
            up = review or resumed(record)
            if up is None or up == "":
                known[at] = Position(record.get("run_id"), 0)
                break
            if not is_run_id(up) and not (review and type(up) is int):
                if unread is not None:
                    unread.append(str(record.get("run_id")))
                known[at] = Position(None, 0)
                break
            if up not in by_id:
                known[at] = Position(None, 0)
                break
            visiting[at] = len(path)
            path.append(at)
            record = by_id[up]
        head, depth = known[at]
        for member in reversed(path):
            depth += 1
            known[member] = Position(head, depth)
    return known
