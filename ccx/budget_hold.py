"""What the pieces a `ccx q run` has going may still cost, held out of the queue's budget until they end (#1571).
The queue file has a piece's cost only once it ended, so without this every piece running beside others counts as
nothing. One `q run` works on a queue at a time (its runner lock), so the holds live in its memory."""
from __future__ import annotations

import math
import statistics
import sys
import threading

from . import queue as wq

HISTORY = 20        # runs of queue pieces in the ledger, per mode, looked at when this queue has no finished one yet


def _amount(x) -> float | None:
    try:
        return float(x) if x is not None and math.isfinite(float(x)) and float(x) > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def from_ledger(p) -> dict[str, float]:
    """{mode: the highest cost among the last HISTORY runs of queue pieces, any project}; {} when none can be read."""
    from . import ledger
    seen: dict[str, list[float]] = {}
    try:
        for r in ledger.rows(p):
            if not r.get("type") and str(r.get("label") or "").startswith("q:") and (usd := _amount(r.get("ae_usd"))):
                seen.setdefault(str(r.get("mode")), []).append(usd)
    except Exception:  # noqa: BLE001 - only an estimate: without it one piece runs first
        return {}
    return {mode: max(costs[-HISTORY:]) for mode, costs in seen.items()}


def left_of(it: dict) -> float | None:
    """What is left of the piece's own budget; None: it has none. One that is no number: 0, the piece's own start
    reports it as failed."""
    if it.get("budget_usd") is None:
        return None
    try:
        return max(0.0, float(it["budget_usd"]) - float(it.get("cost_usd") or 0))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _money(usd: float) -> str:
    return f"{usd:.2f}" if usd >= 1 else f"{usd:.2g}"


class Holds:
    """`budget(q)` is the limit now (None: no budget, then nothing is held), `mode(item)` how the item runs."""

    def __init__(self, p, budget, mode):
        self.p, self.budget, self.mode = p, budget, mode
        self.held: dict[str, float] = {}
        self._past: dict[str, float] | None = None
        self._no_price: set[str] = set()        # modes of which a piece ended whose cost cannot be told
        self._said: set[str] = set()
        self._freed = threading.Condition()
        self.too_dear: dict[str, dict] = {}     # pieces not started because of _over -> their stop row

    def expected(self, q: dict, it: dict, ledger: bool = True) -> float | None:
        """What this piece may still cost: what is left of its own budget, else as much as the dearest piece of the
        same mode this queue has finished, else as the dearest such run in the ledger, else as this queue's dearest
        of the other mode. None: nothing to go by."""
        if (own := left_of(it)) is not None:
            return own
        ended = [(o, c) for o in q["items"].values() if o["status"] != "doing" and (c := _amount(o.get("cost_usd")))]
        mode = self.mode(it) if ended or ledger else None
        if alike := [c for o, c in ended if self.mode(o) == mode]:
            return max(alike)
        if ledger and self._past is None:
            self._past = from_ledger(self.p)
        return (self._past or {}).get(mode) or max((c for _, c in ended), default=None)

    def _over(self, q: dict, it: dict, left: float) -> float | None:
        """What a piece that would run alone costs, when that is known to be more than what is left: the usual (median)
        cost of the pieces of its mode this queue has run, also of one that failed (0 tells nothing, one that somebody
        stopped was cut short), and no more than its own budget leaves it. None: it fits, or this queue has none to go
        by yet (then it starts: another project's costs would be a guess)."""
        mode = self.mode(it)
        ran = [c for o in q["items"].values() if o["status"] != "doing" and not wq.is_stopped(o) and self.mode(o) == mode
               and (c := _amount(o.get("cost_usd")))]
        if not ran:
            return None
        usual = statistics.median(ran)
        if (own := left_of(it)) is not None:
            usual = min(usual, own)
        return usual if usual > left + 1e-9 else None

    def none_fits(self, q: dict, pieces: list[dict]) -> bool:
        """Is each of these known to cost more than what is left? A yes to start them would be used up for nothing."""
        limit = self.budget(q)
        if limit is None or not pieces:
            return False
        left = float(limit) - wq.spent(q)
        return all(self._over(q, it, left) is not None for it in pieces)

    def _take(self, q: dict, it: dict) -> bool:
        limit = self.budget(q)
        if limit is None:                       # noted all the same: a budget may be set while it runs
            self.held[it["id"]] = self.expected(q, it, ledger=False) or 0.0
            return True
        left = float(limit) - wq.spent(q)
        want = self.expected(q, it)
        if want is None and self.mode(it) in self._no_price:
            want = 0.0                          # waiting for more of them would tell nothing
        if self.held and (want is None or sum(self.held.values()) + want > left + 1e-9):
            if it["id"] not in self._said:
                self._said.add(it["id"])
                why = "nothing tells yet what a piece costs" if want is None else f"it may cost ${want:.2f}"
                print(f"ccx q run: {it['id']} waits for a running piece to end: {why}, and ${max(0.0, left):.2f} is left "
                      f"of the budget, of which ${sum(self.held.values()):.2f} is held for what is running",
                      file=sys.stderr, flush=True)
            return False
        if not self.held and left > 0 and (usual := self._over(q, it, left)) is not None:
            self.too_dear[it["id"]] = {"stopped": "budget reached", "spent_usd": wq.spent(q), **wq.spent_unknown(q),
                                       "budget_usd": limit, "left_usd": round(left, 6), "next_usd": round(usual, 6),
                                       "ask": f"{it['id']} was not started: a piece like it costs about "
                                              f"${_money(usual)} here and ${_money(left)} is left"}
            return False
        self.too_dear.pop(it["id"], None)
        self.held[it["id"]] = max(0.0, left) if want is None else want
        return True

    def take(self, q: dict, it: dict) -> bool:
        """Hold what the piece may cost, or False when it does not fit beside those running, or, alone, when a piece like
        it is known to cost more than what is left (`too_dear`). Whether the budget is used up is the caller's question."""
        with self._freed:
            return self._take(q, it)

    def wait(self, load, it: dict, stop) -> bool:
        """take(), waiting until it fits (`load()`: the queue now) or `stop()` says that nothing new starts. False: it
        does not fit alone either."""
        with self._freed:
            while not stop() and not self._take(load(), it):
                if not self.held:
                    return False
                self._freed.wait(1.0)
            return True

    def give(self, it: dict, result: dict | None = None) -> None:
        """The piece ended (its real cost is in the queue now; `result`: its row) or did not start."""
        with self._freed:
            if result and result.get("cost_unknown"):       # no price or no usage; a piece that failed at once cost 0
                self._no_price.add(self.mode(it))
            self.held.pop(it["id"], None)
            self._freed.notify_all()
