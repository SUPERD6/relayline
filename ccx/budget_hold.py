"""What the pieces a `ccx q run` has going may still cost, held out of the queue's budget until they end (#1571).
The queue file has a piece's cost only once it ended, so without this every piece running beside others counts as
nothing. One `q run` works on a queue at a time (its runner lock), so the holds live in its memory."""
from __future__ import annotations

import math
import sys
import threading

from . import queue as wq

HISTORY = 20        # queue pieces of the ledger looked at when this queue has no finished one yet


def _amount(x) -> float | None:
    try:
        return float(x) if x is not None and math.isfinite(float(x)) and float(x) > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def from_ledger(p) -> dict[str, float]:
    """{mode: the highest cost among the last HISTORY queue pieces of any project}; {} when nothing can be read."""
    from . import ledger
    seen: dict[str, list[float]] = {}
    try:
        for r in ledger.rows(p):
            if not r.get("type") and str(r.get("label") or "").startswith("q:") and (usd := _amount(r.get("ae_usd"))):
                seen.setdefault(str(r.get("mode")), []).append(usd)
    except Exception:  # noqa: BLE001 - only an estimate: without it one piece runs first
        return {}
    return {mode: max(costs[-HISTORY:]) for mode, costs in seen.items()}


class Holds:
    """`budget(q)` is the limit now (None: no budget, then nothing is held), `mode(item)` how the item runs."""

    def __init__(self, p, budget, mode):
        self.p, self.budget, self.mode = p, budget, mode
        self.held: dict[str, float] = {}
        self._past: dict[str, float] | None = None
        self._said: set[str] = set()
        self._freed = threading.Condition()

    def expected(self, q: dict, it: dict) -> float | None:
        """What this piece may still cost: what is left of its own budget, else as much as the dearest piece this
        queue has finished, else as the dearest of the last ones elsewhere. None: nothing to go by."""
        if it.get("budget_usd") is not None:
            return max(0.0, float(it["budget_usd"]) - float(it.get("cost_usd") or 0))
        costs = [c for o in q["items"].values() if o["status"] != "doing" and (c := _amount(o.get("cost_usd")))]
        if costs:
            return max(costs)
        if self._past is None:
            self._past = from_ledger(self.p)
        return self._past.get(self.mode(it))

    def _take(self, q: dict, it: dict) -> bool:
        limit = self.budget(q)
        if limit is None:
            return True
        left = float(limit) - wq.spent(q)
        want = self.expected(q, it)
        if self.held and (want is None or sum(self.held.values()) + want > left + 1e-9):
            if it["id"] not in self._said:
                self._said.add(it["id"])
                why = "nothing tells yet what a piece costs" if want is None else f"it may cost ${want:.2f}"
                print(f"ccx q run: {it['id']} waits for a running piece to end: {why}, and ${max(0.0, left):.2f} is left "
                      f"of the budget, of which ${sum(self.held.values()):.2f} is held for what is running",
                      file=sys.stderr, flush=True)
            return False
        self.held[it["id"]] = max(0.0, left) if want is None else want
        return True

    def take(self, q: dict, it: dict) -> bool:
        """Hold what the piece may cost, or False when it does not fit beside those running. Alone it always fits:
        whether the budget is used up is the caller's question, as before."""
        with self._freed:
            return self._take(q, it)

    def wait(self, load, it: dict, stop) -> None:
        """take(), waiting until it fits (`load()`: the queue now) or `stop()` says that nothing new starts."""
        with self._freed:
            while not stop() and not self._take(load(), it):
                self._freed.wait(1.0)

    def give(self, item_id: str) -> None:
        """The piece ended (its real cost is in the queue now) or did not start."""
        with self._freed:
            self.held.pop(item_id, None)
            self._freed.notify_all()
