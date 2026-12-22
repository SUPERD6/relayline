"""Pieces running side by side are held out of the queue's budget before they end (#1571). Fakes only."""
import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from ccx import budget_hold, queue as wq
from ccx.commands import workqueue
from ccx.config import Paths
from test_queue_pipeline import QEnv


class Loops(unittest.TestCase):
    """The two schedulers with a stand-in for one piece's run: it takes a moment and costs what its brief says."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock, self.live, self.peak, self.started = threading.Lock(), 0, 0, []
        orig = workqueue._one
        self.addCleanup(setattr, workqueue, "_one", orig)
        workqueue._one = self.one
        self.said = ""

    def one(self, it, root, caller, p, cfg, warm=None, got=None):
        with self.lock:
            self.live += 1
            self.peak = max(self.peak, self.live)
            self.started.append(it["id"])
        wq.update(root, it["id"], status="doing")
        time.sleep(0.3)
        with self.lock:
            self.live -= 1
        wq.update(root, it["id"], status="done", cost_usd=float(it["brief"]))
        got["rec"] = {"run_id": "r-" + it["id"], "attempts": []}
        return {"id": it["id"], "status": "done"}

    def add(self, cost, n=1, **kw):
        return [wq.add(self.root, "t", str(cost), mode="read", **kw)["id"] for _ in range(n)]

    def run_queue(self, how="refill", width=4, once=False):
        args, done, err = SimpleNamespace(once=once), [], io.StringIO()
        with contextlib.redirect_stderr(err):
            stop = (workqueue._refill(args, self.root, "claude", None, {}, width, done) if how == "refill" else
                    workqueue._waves(args, self.root, "claude", None, {}, width, width, done))
        self.said = err.getvalue()
        return stop, wq.spent(wq.load(self.root))


def both(test):
    def run(self):
        for how in ("refill", "waves"):
            with self.subTest(how):
                self.setUp()
                test(self, how)
    return run


class TestSideBySide(Loops):
    @both
    def test_shares_that_do_not_fit_together_wait(self, how):
        self.add(3, 4, budget_usd=3)
        wq.set_budget(self.root, 7)
        stop, spent = self.run_queue(how)
        self.assertEqual(self.peak, 2)
        self.assertEqual((stop["stopped"], spent), ("budget reached", 9))          # one piece over, not five dollars
        self.assertIn("waits for a running piece to end: it may cost $3.00", self.said)

    @both
    def test_shares_that_fit_run_together(self, how):
        self.add(1, 4, budget_usd=2)
        wq.set_budget(self.root, 8)
        self.assertEqual(self.run_queue(how), (None, 4))
        self.assertEqual((self.peak, self.said), (4, ""))

    @both
    def test_without_a_budget_nothing_changes(self, how):
        self.add(3, 4)
        self.assertEqual(self.run_queue(how), (None, 12))
        self.assertEqual((self.peak, self.said), (4, ""))

    @both
    def test_an_unknown_cost_lets_one_go_first_then_counts_like_it(self, how):
        self.add(2, 5)
        wq.set_budget(self.root, 11)
        self.assertEqual(self.run_queue(how), (None, 10))
        self.assertEqual(self.peak, 4)
        self.assertIn("nothing tells yet what a piece costs", self.said)

    @both
    def test_a_piece_dearer_than_the_rest_still_runs_alone(self, how):
        self.add(6, 2, budget_usd=9)
        wq.set_budget(self.root, 10)
        self.assertEqual(self.run_queue(how)[1], 12)
        self.assertEqual(self.peak, 1)

    def test_a_smaller_piece_goes_beside_one_that_does_not_fit(self):
        big, big2 = self.add(3, 2, budget_usd=3)
        small, = self.add(1, budget_usd=1)
        wq.set_budget(self.root, 5)
        self.run_queue()
        self.assertEqual(self.started[:2], [big, small])
        self.assertEqual(self.started[2:], [big2])

    def test_once_leaves_what_does_not_fit(self):
        first, second = self.add(3, 2, budget_usd=3)
        wq.set_budget(self.root, 5)
        self.run_queue(once=True)
        self.assertEqual(wq.load(self.root)["items"][second]["status"], "todo")

    @both
    def test_a_piece_that_ends_at_once_gives_its_share_back(self, how):
        ids = self.add(1, 3, budget_usd=3)
        wq.set_budget(self.root, 5)
        real = self.one

        def one(it, *a, **kw):
            if it["id"] == ids[0]:
                wq.update(self.root, it["id"], status="failed")
                return {"id": it["id"], "status": "failed"}
            return real(it, *a, **kw)
        workqueue._one = one
        self.run_queue(how)
        self.assertEqual(sorted(self.started), ids[1:])


class TestExpected(unittest.TestCase):
    def test_what_a_piece_may_cost(self):
        q = {"items": {"q1": {"status": "done", "cost_usd": 1.5}, "q2": {"status": "failed", "cost_usd": 0.5},
                       "q3": {"status": "doing", "cost_usd": 9}, "q4": {"status": "todo"}}}
        holds = budget_hold.Holds(None, lambda q: 5, lambda it: "write")
        self.assertEqual(holds.expected(q, {"budget_usd": 4, "cost_usd": 1}), 3)
        self.assertEqual(holds.expected(q, {"budget_usd": 1, "cost_usd": 2}), 0)
        self.assertEqual(holds.expected(q, {}), 1.5)
        self.assertIsNone(holds.expected({"items": {}}, {}))


class TestRealRuns(QEnv):
    def pieces(self, n, **kw):
        return [wq.add(self.work, f"piece {i}", f"inspect {i}", to="codex", mode="read", minutes=5, **kw)["id"]
                for i in range(n)]

    def test_the_ledger_of_earlier_queues_tells_what_a_piece_costs(self):
        self.pieces(2)
        self.q("run")
        known = budget_hold.from_ledger(Paths(self.hub))
        self.assertEqual(list(known), ["read"])
        self.assertGreater(known["read"], 0)

    def test_a_queue_run_with_shares_that_do_not_fit(self):
        self.pieces(3, budget_usd=6)
        wq.set_budget(self.work, 10)
        r = self.ccx("q", "run", "--max", "3")
        out = json.loads(r.stdout)
        self.assertEqual([x["status"] for x in out["results"]], ["done"] * 3, out)
        self.assertIn("is held for what is running", r.stderr)


if __name__ == "__main__":
    sys.exit(unittest.main())
