"""#1288: the upkeep at the end of a session start (probable verdicts, ability table) re-reads the whole history, so it
is not redone at every start. Asserted by what is called and read, never by wall time. Synthetic hubs only."""
import io
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ability, needsyou, startup_maintenance  # noqa: E402
from ccx.commands.memory import cmd_mem  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


class Calls:
    """The five upkeep steps, replaced by recorders (in the order maintain() makes them)."""

    def __init__(self, test):
        self.names: list[str] = []
        self.patches = []
        for target, name in (("ccx.delegate.soft_verdicts", "soft_verdicts"), ("ccx.ability.after_verdict", "after_verdict"),
                             ("ccx.archive_worker.schedule", "schedule"), ("ccx.projects.refresh_later", "refresh_later"),
                             ("ccx.learn.refresh_benchmarks_later", "refresh_benchmarks_later")):
            m = mock.patch(target, side_effect=lambda *a, name=name: self.names.append(name))
            m.start()
            test.addCleanup(m.stop)

    def take(self) -> list[str]:
        out, self.names = self.names, []
        return out


HEAVY = ["soft_verdicts", "after_verdict"]
LIGHT = ["schedule", "refresh_later", "refresh_benchmarks_later"]


class TestGate(Env):
    def setUp(self):
        super().setUp()
        os.environ.pop("CCX_NO_BENCH_REFRESH", None)
        os.environ.pop("CCX_NO_START_ARCHIVE", None)
        self.p = Paths(self.hub)
        self.calls = Calls(self)

    def stamp(self) -> Path:
        return startup_maintenance.stamp_file(self.p)

    def test_the_first_start_does_everything_in_the_old_order(self):
        startup_maintenance.maintain(self.p)
        self.assertEqual(self.calls.take(), HEAVY + LIGHT)

    def test_a_second_start_inside_the_window_skips_only_the_heavy_part(self):
        startup_maintenance.maintain(self.p)
        self.calls.take()
        startup_maintenance.maintain(self.p)
        self.assertEqual(self.calls.take(), LIGHT)

    def test_after_the_window_the_heavy_part_runs_again(self):
        startup_maintenance.maintain(self.p)
        self.calls.take()
        old = time.time() - startup_maintenance.UPKEEP_EVERY_S - 5
        os.utime(self.stamp(), (old, old))
        startup_maintenance.maintain(self.p)
        self.assertEqual(self.calls.take(), HEAVY + LIGHT)

    def test_a_stamp_dated_in_the_future_does_not_hold_the_work_back(self):
        startup_maintenance.maintain(self.p)
        self.calls.take()
        future = time.time() + 3600                  # a restored or synced file, or a clock set back
        os.utime(self.stamp(), (future, future))
        startup_maintenance.maintain(self.p)
        self.assertEqual(self.calls.take(), HEAVY + LIGHT)

    def test_the_claim_is_written_before_the_work(self):
        """A start cut off at its time limit must not make the next start begin the same work again at once."""
        seen = []
        with mock.patch("ccx.delegate.soft_verdicts", side_effect=lambda *a: seen.append(self.stamp().exists())), \
             mock.patch("ccx.ability.after_verdict"), mock.patch("ccx.archive_worker.schedule"), \
             mock.patch("ccx.projects.refresh_later"), mock.patch("ccx.learn.refresh_benchmarks_later"):
            startup_maintenance.maintain(self.p)
        self.assertEqual(seen, [True])

    def test_a_stamp_that_cannot_be_written_means_the_work_is_done_as_before(self):
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.stamp().mkdir()                         # a folder where the file should be: writing it fails
        startup_maintenance.maintain(self.p)
        startup_maintenance.maintain(self.p)
        self.assertEqual(self.calls.take(), (HEAVY + LIGHT) * 2)

    def test_a_failing_heavy_step_is_still_isolated(self):
        order = []
        with mock.patch("ccx.delegate.soft_verdicts", side_effect=RuntimeError("fixture")), \
             mock.patch("ccx.ability.after_verdict", side_effect=lambda *a: order.append("after_verdict")), \
             mock.patch("ccx.archive_worker.schedule", side_effect=lambda *a: order.append("schedule")), \
             mock.patch("ccx.projects.refresh_later"), mock.patch("ccx.learn.refresh_benchmarks_later"):
            startup_maintenance.maintain(self.p)
        self.assertEqual(order, ["schedule"])          # as before: the failure skips the rest of that block only

    def test_each_hub_has_its_own_stamp(self):
        startup_maintenance.maintain(self.p)
        self.calls.take()
        other = Paths(self.hub.parent / "other-hub")
        startup_maintenance.maintain(other)
        self.assertEqual(self.calls.take(), HEAVY + LIGHT)


class TestWholeStart(Env):
    """`ccx mem delta` over a ledger with runs in it, the upkeep in the hook (CCX_NO_START_SUMMARY=1, or no process
    could be started, #1689): the second start in the window does not read them again."""

    def setUp(self):
        super().setUp()
        os.environ["CCX_NO_BENCH_REFRESH"] = "1"
        os.environ["CCX_NO_START_ARCHIVE"] = "1"
        os.environ["CCX_NO_START_SUMMARY"] = "1"
        self.p = Paths(self.hub)
        rows = []
        for i in range(12):
            rid = f"r{i:03d}"
            d = self.p.runs / rid
            d.mkdir(parents=True)
            rec = {"run_id": rid, "to": "codex", "mode": "read", "cwd": str(self.work), "state": "finished", "ok": True,
                   "ts": time.time() - 90000 - i, "attempts": [{"agent": "codex", "rung": "codex:gpt-6-luna:low",
                                                                "model": "gpt-6-luna", "effort": "low"}]}
            (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            rows.append({"run_id": rid, "to": "codex", "ts": rec["ts"], "ok": True, "status": "done", "tier": "T1",
                         "rungs": ["codex:gpt-6-luna:low"]})
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.old_cwd = os.getcwd()
        os.chdir(self.work)

    def tearDown(self):
        os.chdir(self.old_cwd)
        super().tearDown()

    def start(self) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cmd_mem(SimpleNamespace(mem_cmd="delta", as_="codex", peek=False, full=False)), 0)
        return buf.getvalue()

    def test_the_second_start_does_not_walk_the_history_again_and_prints_the_same(self):
        with mock.patch.object(ability, "_stat", wraps=ability._stat) as stat:
            first = self.start()
            walked_first = stat.call_count
            stat.reset_mock()
            second = self.start()
        self.assertGreaterEqual(walked_first, 12 * 2)         # the first start stat()s run.json and brief.md of each run
        self.assertEqual(stat.call_count, 0)                  # the second one, inside the window, does not
        self.assertEqual(first, second)

    def test_the_run_records_are_not_read_again_either(self):
        from ccx import ledger
        with mock.patch.object(ledger, "load_run", wraps=ledger.load_run) as load:
            self.start()
            first = load.call_count
            load.reset_mock()
            self.start()
        self.assertGreater(first, 0)
        self.assertEqual(load.call_count, 0)


class TestWholeStartWithTheProcess(TestWholeStart):
    """The default since #1689: the hook schedules the start summary's process and walks no history itself; the
    process does the upkeep, under the same 10-minute gate."""

    def setUp(self):
        super().setUp()
        os.environ.pop("CCX_NO_START_SUMMARY", None)
        from ccx import start_summary
        self.ss = start_summary
        m = mock.patch.object(start_summary, "schedule", return_value=True)   # started: the process does it
        m.start()
        self.addCleanup(m.stop)

    def test_the_second_start_does_not_walk_the_history_again_and_prints_the_same(self):
        with mock.patch.object(ability, "_stat", wraps=ability._stat) as stat:
            first = self.start()
            self.assertEqual(stat.call_count, 0)              # the hook itself walks nothing, not even the first time
            self.ss.run(self.p)                               # the process the first start scheduled
            walked = stat.call_count
            stat.reset_mock()
            self.ss.summary_file(self.p).unlink()
            self.ss.run(self.p)                               # the next start's process, inside the window
            second = self.start()
        self.assertGreaterEqual(walked, 12 * 2)
        self.assertEqual(stat.call_count, 0)
        self.assertEqual(first, second)

    def test_the_run_records_are_not_read_again_either(self):
        from ccx import ledger
        with mock.patch.object(ledger, "load_run", wraps=ledger.load_run) as load:
            self.start()
            self.assertEqual(load.call_count, 0)
            self.ss.run(self.p)
            first = load.call_count
            load.reset_mock()
            self.ss.run(self.p)
        self.assertGreater(first, 0)
        self.assertEqual(load.call_count, 0)


class TestWhatTheDelayCosts(Env):
    """The one visible difference (#1288): a run that has just passed the 12-hour line is counted as waiting for you
    until the next upkeep, which is at most UPKEEP_EVERY_S later; it used to be the next start."""

    def setUp(self):
        super().setUp()
        os.environ["CCX_NO_START_ARCHIVE"] = "1"
        self.p = Paths(self.hub)
        self.env["FAKE_TOUCH"] = "1"
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        r = self.ccx("run", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--check", "exit 0",
                     "change x")
        self.assertIn(r.returncode, (0, 2), r.stderr + r.stdout)
        self.rid = json.loads(r.stdout)["run_id"]

    def age_the_run(self, hours: float) -> None:
        then = time.time() - hours * 3600
        run = self.p.runs / self.rid / "run.json"
        rec = json.loads(run.read_text(encoding="utf-8"))
        rec["ts"] = then
        run.write_text(json.dumps(rec), encoding="utf-8")
        rows = [json.loads(x) for x in self.p.ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
        for r in rows:
            if r.get("run_id") == self.rid and not r.get("type"):
                r["ts"] = then
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def judged(self) -> bool:
        rec = json.loads((self.p.runs / self.rid / "run.json").read_text(encoding="utf-8"))
        return bool((rec.get("verdict") or {}).get("ok"))

    def test_the_run_is_judged_at_the_first_upkeep_after_the_line_and_the_count_follows(self):
        startup_maintenance.maintain(self.p)                  # a start while the run is young: nothing to judge
        self.assertFalse(self.judged())
        self.age_the_run(13)                                  # now it has passed the line ...
        startup_maintenance.maintain(self.p)                  # ... but the next start is inside the window
        self.assertFalse(self.judged())
        self.assertEqual(needsyou.waiting(self.p), 1)               # the start line still counts it, as the review found
        old = time.time() - startup_maintenance.UPKEEP_EVERY_S - 5
        os.utime(startup_maintenance.stamp_file(self.p), (old, old))
        startup_maintenance.maintain(self.p)                  # the first start after the window judges it
        self.assertTrue(self.judged())
        self.assertEqual(needsyou.waiting(self.p), 0)
