"""Resolve parent links in one snapshot of the run history. No files or cross-request cache."""
from __future__ import annotations

from typing import NamedTuple

from .printed import is_run_id


class Position(NamedTuple):
    # Missing history and cycles have no known head. Depth counts the links we can follow.
    head: str | None
    depth: int


def positions(parents: dict[str, object], unread: list[str] | None = None) -> dict[str, Position]:
    """Walk each record once, even for a long chain presented newest first.

    Callers decide which edges matter (e.g. a continuation is a separate piece in statistics).
    A missing parent can just be outside the time window. Only malformed links are unreadable.
    """
    known: dict[str, Position] = {}
    for rid in parents:
        if rid in known:
            continue
        at = rid
        path: list[str] = []
        visiting: dict[str, int] = {}
        while at not in known:
            if at in visiting:
                # Keep the queue's tie break: stop before revisiting a record (a self-link counts once).
                cycle = path[visiting[at]:]
                for member in cycle:
                    known[member] = Position(None, max(1, len(cycle) - 1))
                del path[visiting[at]:]
                break
            up = parents[at]
            if up is None or up == "":
                known[at] = Position(at, 0)
                break
            if not is_run_id(up):
                if unread is not None:
                    unread.append(at)
                known[at] = Position(None, 0)
                break
            if up not in parents:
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
