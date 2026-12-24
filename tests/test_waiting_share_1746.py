"""#1746: at session start the waiting count counted on the spot gets its own share of the hook's time; past it the
start shows the last count with its time, and the start summary's process writes the next one."""
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ccx import hookbudget, needsyou, waitcount  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def slow_count(clock, steps=50, n=9):
    """A count that checks the deadline the way needsyou.waiting does, 0.1 s of hook time per run record."""
    def waiting(p, *a, **k):
        for _ in range(steps):
            hookbudget.check()
            clock.t += 0.1
        return dict.fromkeys(range(n))
    return waiting


class TestWaitingShare(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.p.ledger.write_text(json.dumps({"kind": "run"}) + "\n", encoding="utf-8")

    def _old_count(self, n=4, age=3600):
        at = time.time() - age
        (self.p.state / waitcount.FILE).write_text(json.dumps({"n": n, "at": at, "ledger": None}), encoding="utf-8")
        return at

    def test_a_slow_count_stops_at_its_share_and_the_last_count_is_shown_with_its_time(self):
        at = self._old_count()
        clock = Clock()
        with hookbudget.using(hookbudget.Budget(2.0, clock)), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock)):
            n, when = waitcount.waiting_count(self.p, share=0.6)
            self.assertEqual((n, when), (4, at))
            self.assertLess(clock.t - 1000.0, 0.8)          # it stopped near its share, not at the hook's 2 s
            hookbudget.check()                              # the share ends with the count: the hook goes on
        self.assertEqual(json.loads((self.p.state / waitcount.FILE).read_text(encoding="utf-8"))["n"], 4)

    def test_a_fast_count_is_still_taken_on_the_spot(self):
        self._old_count()
        clock = Clock()
        with hookbudget.using(hookbudget.Budget(2.0, clock)), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock, steps=3, n=7)):
            n, when = waitcount.waiting_count(self.p, share=0.6)
        self.assertEqual(n, 7)
        self.assertGreater(when, time.time() - 60)

    def test_with_no_count_yet_it_counts_in_full(self):
        clock = Clock()
        with hookbudget.using(hookbudget.Budget(30.0, clock)), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock, steps=20, n=5)):
            self.assertEqual(waitcount.waiting_count(self.p, share=0.6)[0], 5)

    def test_without_a_share_or_outside_a_hook_nothing_is_cut(self):
        self._old_count()
        clock = Clock()
        with hookbudget.using(hookbudget.Budget(30.0, clock)), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock, steps=20, n=6)):
            self.assertEqual(waitcount.waiting_count(self.p)[0], 6)
        with mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock, steps=20, n=8)):
            self.assertEqual(waitcount.waiting_count(self.p, ttl=0, share=0.0)[0], 8)    # no hook budget: no limit

    def test_the_hook_deadline_still_wins_inside_a_share(self):
        self._old_count()
        clock = Clock()
        with hookbudget.using(hookbudget.Budget(0.3, clock)), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=slow_count(clock)):
            with self.assertRaises(hookbudget.Exhausted):
                waitcount.waiting_count(self.p, share=0.6)

    def test_a_count_dated_ahead_of_the_clock_is_not_shown_as_the_last_one(self):
        (self.p.state / waitcount.FILE).write_text(json.dumps({"n": 3, "at": time.time() + 3600}), encoding="utf-8")
        self.assertIsNone(waitcount.cached(self.p, None))

    def test_a_count_without_a_real_time_is_not_shown_as_the_last_one(self):
        for bad in ({"n": 3}, {"n": 3, "at": 0}, {"n": 3, "at": "soon"}, [3]):
            (self.p.state / waitcount.FILE).write_text(json.dumps(bad), encoding="utf-8")
            self.assertIsNone(waitcount.cached(self.p, None))

    def test_ui_waiting_checks_the_share(self):
        runs = self.p.runs
        for i in range(5):
            d = runs / f"20261222-00000{i}-abcd"
            d.mkdir(parents=True, exist_ok=True)
            (d / "run.json").write_text(json.dumps({"run_id": d.name, "state": "done"}), encoding="utf-8")
        clock = Clock()
        calls = []

        def tick():
            calls.append(1)
            clock.t += 0.5
        with hookbudget.using(hookbudget.Budget(30.0, clock)), \
             mock.patch.object(hookbudget.Budget, "check", side_effect=lambda *a: tick(), autospec=True):
            with self.assertRaises(hookbudget.Late):
                with hookbudget.within(0.6):
                    needsyou.waiting(self.p)
        self.assertLessEqual(len(calls), 3)

    def test_session_start_gives_the_count_a_share_only_when_a_process_counts_after_it(self):
        from ccx import start_summary
        from ccx.commands.memory import cmd_mem
        seen = []

        def count(p, ttl=waitcount.WAITING_TTL_S, share=None):
            seen.append(share)
            return 2, time.time()
        for started in (True, False):
            with mock.patch.object(waitcount, "waiting_count", side_effect=count), \
                 mock.patch.object(start_summary, "schedule", return_value=started), \
                 mock.patch.object(start_summary, "busy", return_value=False):
                self.assertEqual(cmd_mem(SimpleNamespace(mem_cmd="delta", as_="claude", peek=False, full=False)), 0)
        self.assertEqual(seen, [waitcount.START_SHARE_S, None])


from test_start_summary_1689 import Base  # noqa: E402
from ccx import hooktimeout, start_summary as ss  # noqa: E402


class TestTheStartGivesTheShare(Base):
    def shares(self, **patches):
        seen = []

        def count(p, ttl=waitcount.WAITING_TTL_S, share=None):
            seen.append(share)
            return 2, time.time()
        with mock.patch.object(waitcount, "waiting_count", side_effect=count), \
             mock.patch.object(ss, "schedule", return_value=patches.get("started", True)), \
             mock.patch.object(ss, "busy", return_value=patches.get("busy", False)), \
             mock.patch.object(ss, "late", return_value=patches.get("late")):
            self.start(peek=patches.get("peek", False))
        return seen

    def test_only_when_a_process_counts_after_this_start(self):
        self.assertEqual(self.shares(), [waitcount.START_SHARE_S])
        self.assertEqual(self.shares(busy=True), [waitcount.START_SHARE_S])         # the running one counts
        self.assertEqual(self.shares(started=False), [None])                         # none could be started
        self.assertEqual(self.shares(late=time.time() - 300), [None])                # the last one left unwritten
        self.assertEqual(self.shares(peek=True), [None])
        self.summary(at=time.time() - 5)                                             # seconds old: none started
        self.assertEqual(self.shares(), [None])
        os.environ["CCX_NO_START_SUMMARY"] = "1"
        try:
            self.assertEqual(self.shares(started=ss.schedule(self.p)), [None])
        finally:
            os.environ.pop("CCX_NO_START_SUMMARY", None)

    def test_with_the_real_schedule_a_summary_seconds_old_starts_nothing_and_gives_no_share(self):
        self.summary(at=time.time() - 5)
        seen = []

        def count(p, ttl=waitcount.WAITING_TTL_S, share=None):
            seen.append(share)
            return 2, time.time()
        with mock.patch.object(waitcount, "waiting_count", side_effect=count), \
             mock.patch.object(ss, "command", side_effect=AssertionError("started")) as started:
            self.start()
        started.assert_not_called()                  # schedule() builds the process's command line only to start it
        self.assertEqual(seen, [None])

    def test_a_slow_count_in_the_real_hook_shows_the_last_one_and_the_start_goes_on(self):
        import io
        from contextlib import redirect_stdout
        from ccx.commands.memory import cmd_mem
        old = time.time() - 3 * 3600
        self.cache(5, old)
        with open(self.p.ledger, "a", encoding="utf-8") as f:                       # a run ended since: count again
            f.write(json.dumps({"kind": "verdict"}) + "\n")

        def slow(p, *a, **k):
            for _ in range(200):                                                     # 10 s unless it is stopped
                hookbudget.check()
                time.sleep(0.05)
            return dict.fromkeys(range(9))
        buf = io.StringIO()
        t0 = time.monotonic()
        real_out, real_err = sys.stdout, sys.stderr
        # a 10 s limit, so a slow machine is not cut: the share alone has to stop the count well before 10 s; a cut
        # would leave the whole test process (os._exit), so it fails the test instead
        try:
            with mock.patch.object(ss, "schedule", return_value=True), \
                 mock.patch.object(hooktimeout.os, "_exit", side_effect=AssertionError("hook cut")), \
                 mock.patch.object(needsyou, "waiting_runs", side_effect=slow), redirect_stdout(buf):
                rc = hooktimeout.run("mem delta", lambda: cmd_mem(SimpleNamespace(
                    mem_cmd="delta", as_="codex", peek=False, full=False)), self.p, timeout=10.0)
        finally:
            sys.stdout, sys.stderr = real_out, real_err
        self.assertEqual(rc, 0)
        self.assertLess(time.monotonic() - t0, 5.0)
        out = buf.getvalue()
        self.assertIn("5 item(s) wait for you", out)
        self.assertIn("counted " + ss.clock(old), out)
        self.assertFalse(hooktimeout.log_file(self.p).exists())                    # not cut
