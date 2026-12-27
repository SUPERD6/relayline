"""Pieces running side by side are held out of the queue's budget before they end (#1571). Fakes only."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ccx import budget_hold, queue as wq, resources
from ccx.commands import workqueue
from ccx.config import Paths
from test_queue_pipeline import QEnv


class Loops(unittest.TestCase):
    """The two schedulers with a stand-in for one piece's run: it takes a moment and costs what its brief says.
    `together`: the pieces, counted in the order they start, that are to run side by side; each stays until all of them
    are there. `until`: what ccx has to have said before that one ends. The moment after both is for one too many to
    show itself."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock, self.live, self.peak, self.started = threading.Lock(), 0, 0, []
        self.live_at_start: list[int] = []
        orig = workqueue._one
        self.addCleanup(setattr, workqueue, "_one", orig)
        workqueue._one = self.one
        self.said, self.stop_after, self.unpriced = "", None, False
        self.trees: dict[str, bool] = {}
        self.takes, self.takes_of = 0.3, {}
        self.together, self.until, self.err = range(0), {}, io.StringIO()
        self.moved = threading.Condition(self.lock)

    def one(self, it, root, caller, p, cfg, warm=None, got=None, worktree=False):
        with self.lock:
            self.trees[it["id"]] = worktree
            self.live += 1
            self.peak = max(self.peak, self.live)
            self.started.append(it["id"])
            self.live_at_start.append(self.live)
            nth = len(self.started)
            self.moved.notify_all()
        wq.update(root, it["id"], status="doing")
        end = time.monotonic() + 60         # however slow this machine is
        if nth in self.together:
            with self.moved:
                self.moved.wait_for(lambda: len(self.started) >= self.together[-1], timeout=60)
        while self.until.get(nth, "") not in self.err.getvalue() and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(self.takes_of.get(it["id"], self.takes))
        with self.lock:
            self.live -= 1
        wq.update(root, it["id"], status="done", cost_usd=float(it["brief"]))
        got["rec"] = {"run_id": "r-" + it["id"], "attempts": []}
        return {"id": it["id"], "status": "done", **({"cost_unknown": True} if self.unpriced else {})}

    def add(self, cost, n=1, **kw):
        return [wq.add(self.root, "t", str(cost), mode="read", **kw)["id"] for _ in range(n)]

    def run_queue(self, how="refill", width=4, once=False):
        asked = SimpleNamespace(exists=lambda: self.stop_after is not None and len(self.started) >= self.stop_after)
        args, done, self.err = SimpleNamespace(once=once, stop_request=asked, queue_run="x"), [], io.StringIO()
        with contextlib.redirect_stderr(self.err):
            stop = (workqueue._refill(args, self.root, "claude", None, {}, width, done) if how == "refill" else
                    workqueue._waves(args, self.root, "claude", None, {}, width, width, done))
        self.said = self.err.getvalue()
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
        self.together, self.until = range(1, 3), {2: "waits for a running piece to end"}
        stop, spent = self.run_queue(how)
        self.assertEqual(self.peak, 2)
        self.assertEqual((stop["stopped"], spent), ("budget reached", 6))          # $1 is left, a third costs $3
        self.assertIn("waits for a running piece to end: it may cost $3.00", self.said)

    @both
    def test_shares_that_fit_run_together(self, how):
        self.add(1, 4, budget_usd=2)
        wq.set_budget(self.root, 8)
        self.together = range(1, 5)
        self.assertEqual(self.run_queue(how), (None, 4))
        self.assertEqual((self.peak, self.said), (4, ""))

    @both
    def test_without_a_budget_nothing_changes(self, how):
        self.add(3, 4)
        self.together = range(1, 5)
        self.assertEqual(self.run_queue(how), (None, 12))
        self.assertEqual((self.peak, self.said), (4, ""))

    @both
    def test_an_unknown_cost_lets_one_go_first_then_counts_like_it(self, how):
        self.add(2, 4)
        wq.set_budget(self.root, 11)
        self.together, self.until = range(2, 5), {1: "nothing tells yet what a piece costs"}
        self.assertEqual(self.run_queue(how), (None, 8))
        self.assertEqual((self.live_at_start[:2], self.peak), ([1, 1], 3))
        self.assertIn("nothing tells yet what a piece costs", self.said)

    @both
    def test_a_piece_dearer_than_the_rest_still_runs_alone(self, how):
        self.add(6, 2, budget_usd=9)
        wq.set_budget(self.root, 13)                        # may cost $9 each: not side by side, but one by one
        self.assertEqual(self.run_queue(how), (None, 12))
        self.assertEqual(self.peak, 1)

    def test_a_smaller_piece_goes_beside_one_that_does_not_fit(self):
        big, big2 = self.add(2, 2, budget_usd=3)
        small, = self.add(1, budget_usd=1)
        wq.set_budget(self.root, 5)
        self.together = range(1, 3)
        self.run_queue()
        self.assertEqual(set(self.started[:2]), {big, small})
        self.assertEqual(self.started[2:], [big2])

    def test_once_runs_its_pieces_one_after_another_and_no_other(self):
        ids = self.add(0.1, 3, budget_usd=3)
        self.add(0.1, deps=[ids[0]], budget_usd=0.5)         # ready and with room once the first one ended
        wq.set_budget(self.root, 5)
        self.run_queue(width=2, once=True)
        self.assertEqual((self.started, self.peak), (ids[:2], 1))

    @both
    def test_a_budget_that_is_no_number_stops_only_its_piece(self, how):
        bad, = self.add(1, budget_usd="$3")
        good = self.add(1, 2, budget_usd=1)
        wq.set_budget(self.root, 10)
        self.run_queue(how)
        self.assertEqual(sorted(self.started), sorted([bad, *good]))         # the real _one reports `bad` as failed

    def test_a_plan_whose_budget_is_no_amount_is_not_taken(self):
        for raw in ("NaN", "Infinity", "-1", "true", '"$3"'):
            with self.subTest(raw), self.assertRaisesRegex(ValueError, "plan task b: budget_usd = .* is no amount"):
                wq.add_plan(self.root, json.loads('[{"id": "a", "title": "t"}, {"id": "b", "title": "t", "budget_usd": %s}]' % raw))
        self.assertEqual(wq.load(self.root)["order"], [], "none of it")
        wq.add_plan(self.root, [{"title": "t", "budget_usd": 0}, {"title": "u", "budget": 2.5}])
        self.assertEqual([it["budget_usd"] for it in wq.load(self.root)["items"].values()], [0, 2.5])

    @both
    def test_costs_that_are_never_known_do_not_put_the_queue_in_line(self, how):
        self.add(0, 4)
        self.unpriced = True
        wq.set_budget(self.root, 10)
        self.together = range(2, 5)
        self.assertEqual(self.run_queue(how), (None, 0))
        self.assertEqual((self.live_at_start[:2], self.peak), ([1, 1], 3))

    @both
    def test_a_first_piece_that_cost_nothing_tells_nothing(self, how):
        self.add(0, 1)
        self.add(3, 3)
        wq.set_budget(self.root, 5)
        stop, spent = self.run_queue(how, width=1 if how == "waves" else 4)
        self.assertEqual((stop["stopped"], spent, self.peak), ("budget reached", 3, 1))   # $3 more is not there

    @both
    def test_a_piece_that_what_is_left_does_not_cover_is_not_started(self, how):
        self.add(3.4, 3)
        wq.set_budget(self.root, 8.6)
        stop, spent = self.run_queue(how)
        self.assertEqual((stop["stopped"], round(spent, 6), len(self.started)), ("budget reached", 6.8, 2))
        self.assertEqual((stop["left_usd"], stop["next_usd"], stop["budget_usd"]), (1.8, 3.4, 8.6))
        self.assertRegex(stop["ask"], r"^q[23] was not started: a piece like it costs about \$3\.40 here and \$1\.80 is "
                                      r"left: raise the budget with `ccx q budget <usd>`")
        wq.set_budget(self.root, 10.3)
        self.assertEqual(self.run_queue(how)[0], None)
        self.assertEqual(len(self.started), 3)

    @both
    def test_what_is_usual_is_not_the_dearest_and_not_another_mode(self, how):
        for cost in (1, 1, 5):
            self.add(cost)
        wq.set_budget(self.root, 9)
        self.assertEqual(self.run_queue(how, width=1), (None, 7))
        self.add(1)                                         # $2 is left: the dearest was 5, the usual one is 1
        writer = wq.add(self.root, "t", "3", mode="write")["id"]      # nothing here tells what a writer costs
        stop, spent = self.run_queue(how, width=1)
        self.assertEqual((spent, self.started[-1], "next_usd" in stop), (11, writer, False))      # nothing was left out

    @both
    def test_its_own_budget_is_the_most_it_is_taken_for(self, how):
        self.add(3)
        self.add(1, budget_usd=1)
        self.add(3)
        wq.set_budget(self.root, 4.5)
        stop, spent = self.run_queue(how, width=1)
        self.assertEqual((stop["stopped"], spent, self.started), ("budget reached", 4, ["q1", "q2"]))

    @both
    def test_a_failed_piece_tells_what_one_costs_too(self, how):
        orig = workqueue._one

        def one(it, root, *a, **kw):
            row = orig(it, root, *a, **kw)
            wq.update(root, it["id"], status="failed", failures=9)
            return {**row, "status": "failed"}
        workqueue._one = one
        self.add(3, 3)
        wq.set_budget(self.root, 4)
        stop, spent = self.run_queue(how, width=1)
        self.assertEqual((stop["stopped"], stop["next_usd"], spent), ("budget reached", 3, 3))

    def test_with_lanes_a_raised_budget_lets_the_refused_one_start(self):
        self.add(3)
        self.add(3)
        self.add(0.5, budget_usd=0.5)
        wq.set_budget(self.root, 5)
        orig = workqueue._one

        def one(it, *a, **kw):
            if it["id"] == "q3":
                wq.set_budget(self.root, 50)
            return orig(it, *a, **kw)
        workqueue._one = one
        self.assertEqual(self.run_queue("waves", width=1), (None, 6.5))
        self.assertEqual(self.started, ["q1", "q3", "q2"])

    def test_a_piece_too_dear_does_not_hold_back_a_cheaper_one(self):
        self.add(3)
        self.add(3)
        self.add(1, budget_usd=1)
        wq.set_budget(self.root, 5)
        stop, spent = self.run_queue(width=1)
        self.assertEqual((stop["stopped"], spent, self.started), ("budget reached", 4, ["q1", "q3"]))

    @both
    def test_a_budget_of_0_starts_nothing(self, how):
        self.add(0.1, 2)
        self.add(0.1, budget_usd=5)                        # its own cap does not open the queue's
        wq.set_budget(self.root, 0)
        stop, spent = self.run_queue(how)
        self.assertEqual((stop["stopped"], self.started, spent), ("budget reached", [], 0))

    @both
    def test_a_budget_set_to_0_while_a_piece_runs_starts_no_other(self, how):
        self.add(3, 3)
        wq.set_budget(self.root, 4)

        def one(*a, **kw):
            wq.set_budget(self.root, 0)
            return self.one(*a, **kw)
        workqueue._one = one
        stop, _ = self.run_queue(how)
        self.assertEqual((stop["stopped"], len(self.started)), ("budget reached", 1))

    @both
    def test_a_stop_ends_the_wait(self, how):
        self.add(3, 3, budget_usd=3)
        wq.set_budget(self.root, 4)
        self.stop_after = 1
        stop, _ = self.run_queue(how)
        self.assertEqual((stop["stopped"], len(self.started)), ("ccx stop", 1))

    def writers(self, n, clean=True):
        run = lambda *a: subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)   # noqa: E731
        run("init", "-q")
        (self.root / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
        run("add", ".gitignore")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
        if not clean:
            (self.root / "mine.txt").write_text("x", encoding="utf-8")
        return [wq.add(self.root, "t", "3", mode="write")["id"] for _ in range(n)]

    def test_writers_the_budget_holds_back_still_get_their_own_worktree(self):
        # the first goes alone, as its cost is not known; left in the project folder, its changes would keep the
        # two after it, which start together, from having worktrees, and from being accepted
        ids = self.writers(3)
        wq.set_budget(self.root, 20)
        self.together = range(2, 4)
        self.run_queue()
        self.assertEqual(self.live_at_start, [1, 1, 2])
        self.assertEqual([self.trees[i] for i in ids], [True, True, True])

    def test_the_last_of_them_too_although_nobody_waits_any_more(self):
        ids = self.writers(2)
        wq.set_budget(self.root, 6)
        self.run_queue()
        self.assertEqual((self.peak, [self.trees[i] for i in ids]), (1, [True, True]))

    def test_one_held_back_when_nothing_new_starts_too(self):
        ids = self.writers(3)                               # the third finds no slot, then no room, then nobody
        for i in ids:
            wq.update(self.root, i, budget_usd=4)
        wq.set_budget(self.root, 10)
        self.together = range(1, 3)
        self.takes_of = {ids[0]: 0.3, ids[1]: 1.5}
        self.run_queue(width=2)
        self.assertEqual(self.live_at_start, [1, 2, 1])
        self.assertEqual([self.trees[i] for i in ids], [True, True, True])

    def test_a_writer_that_waited_only_for_a_reader_works_in_the_project_folder(self):
        ids = self.writers(0) + self.add(3) + [wq.add(self.root, "t", "3", mode="write")["id"]]
        wq.set_budget(self.root, 5)
        self.run_queue()
        self.assertEqual((self.peak, [self.trees[i] for i in ids]), (1, [False, False]))

    def test_a_writer_with_nobody_after_it_works_in_the_project_folder(self):
        ids = self.writers(1)
        wq.set_budget(self.root, 20)
        self.run_queue()
        self.assertEqual(self.trees, {ids[0]: False})

    @both
    def test_writers_in_a_folder_with_changes_work_one_after_another(self, how):
        self.together = range(1, 2)
        ids = self.writers(2, clean=False)
        wq.set_budget(self.root, 20)
        shared: list = []
        name = "_" + how
        with mock.patch.object(workqueue, name, lambda *a, orig=getattr(workqueue, name): orig(*a, shared=shared)):
            self.run_queue(how)
        self.assertEqual((self.peak, sorted(set(shared))), (1, sorted(ids)))

    def test_a_raised_budget_is_seen_with_once_too(self):
        self.raised("refill", once=True)

    @both
    def test_a_raised_budget_is_seen_while_a_piece_still_runs(self, how):
        self.raised(how)

    def raised(self, how, once=False):
        self.add(3, 2, budget_usd=3)
        wq.set_budget(self.root, 4)
        orig = workqueue._one

        def one(it, *a, **kw):
            if not self.started:                        # raised only after the second was held back
                threading.Timer(0.1, wq.set_budget, (self.root, 20)).start()
                self.together = range(1, 3)
            return orig(it, *a, **kw)
        workqueue._one = one
        with mock.patch.object(resources, "POLL", 0.1):
            self.run_queue(how, once=once)
        self.assertEqual(self.peak, 2)

    def test_a_budget_set_while_a_piece_runs_counts_that_piece(self):
        holds = workqueue._holds(None, None)
        q = {"items": {}, "budget_usd": None}
        self.assertTrue(holds.take(q, {"id": "q1", "budget_usd": 3, "brief": "x"}))
        self.assertFalse(holds.take({**q, "budget_usd": 5}, {"id": "q2", "budget_usd": 3, "brief": "x"}))

    def test_an_approved_batch_counts_against_its_own_limit(self):
        holds = workqueue._holds(None, SimpleNamespace(budget=lambda q: 5))
        q = {"items": {}, "budget_usd": 100}
        self.assertTrue(holds.take(q, {"id": "q1", "budget_usd": 3, "brief": "x"}))
        self.assertFalse(holds.take(q, {"id": "q2", "budget_usd": 3, "brief": "x"}))
        holds.give({"id": "q1"})
        self.assertTrue(holds.take(q, {"id": "q2", "budget_usd": 3, "brief": "x"}))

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
        q = {"items": {"q1": {"status": "done", "cost_usd": 1.5, "mode": "write"},
                       "q2": {"status": "failed", "cost_usd": 0.5, "mode": "write"},
                       "q3": {"status": "doing", "cost_usd": 9, "mode": "write"},
                       "q4": {"status": "done", "cost_usd": 0.05, "mode": "read"}, "q5": {"status": "todo"}}}
        holds = budget_hold.Holds(None, lambda q: 5, lambda it: it.get("mode"))
        for it, want in (({"budget_usd": 4, "cost_usd": 1}, 3), ({"budget_usd": 1, "cost_usd": 2}, 0),
                         ({"budget_usd": "$3"}, 0), ({"mode": "write"}, 1.5), ({"mode": "read"}, 0.05)):
            self.assertEqual(holds.expected(q, it), want)
        self.assertIsNone(holds.expected({"items": {}}, {"mode": "read"}))

    def test_a_cheap_read_does_not_stand_for_a_write(self):
        q = {"items": {"q1": {"status": "done", "cost_usd": 0.05, "mode": "read"}}}
        holds = budget_hold.Holds(None, lambda q: 5, lambda it: it.get("mode"))
        self.assertEqual(holds.expected(q, {"mode": "write"}), 0.05)         # nothing better is known
        holds._past = {"write": 3.0}
        self.assertEqual(holds.expected(q, {"mode": "write"}), 3.0)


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
