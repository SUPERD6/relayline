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


def positions(records: dict[RunID, dict], resumed: Callable[[dict], object],
              unread: list[str] | None = None) -> dict[RunID, Position]:
    """Walk each record once, even for a long chain presented newest first.

    Callers decide which edges matter (e.g. a continuation is a separate piece in statistics).
    A missing parent can just be outside the time window. Only malformed links are unreadable.
    """
    known: dict[RunID, Position] = {}
    for rid in records:
        if rid in known:
            continue
        at = rid
        path: list[RunID] = []
        visiting: dict[RunID, int] = {}
        while at not in known:
            if at in visiting:
                # Keep the queue's tie break: stop before revisiting a record (a self-link counts once).
                cycle = path[visiting[at]:]
                for member in cycle:
                    known[member] = Position(None, max(1, len(cycle) - 1))
                del path[visiting[at]:]
                break
            record = records[at]
            review = record.get("review_of")
            up = review or resumed(record)
            if up is None or up == "":
                known[at] = Position(at, 0)
                break
            if not is_run_id(up) and not (review and type(up) is int):
                if unread is not None:
                    unread.append(str(at))
                known[at] = Position(None, 0)
                break
            if up not in records:
                known[at] = Position(None, 0)
                break
            visiting[at] = len(path)
            path.append(at)
            at = up
        head, depth = known[at]
        for member in reversed(path):
            depth += 1
            known[member] = Position(head, depth)
    return known
