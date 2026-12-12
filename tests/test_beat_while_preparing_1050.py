"""#1050: a run that is still preparing (undo snapshot, check baseline: before the sub-agent starts, so no `ccx_pid`) keeps
writing its heartbeat, so a slow step is not mistaken for a dead run by the sweep / `ccx stop`; the heartbeat thread
ends on every way out of `run`; a run closed by the sweep while it prepared starts no sub-agent. Fake CLI, temp hub, the
clock moved by os.utime / the sweep's `now`: nothing waits ten minutes."""
import os
import threading
import time
from unittest import mock

from test_stop import StopEnv

from ccx import delegate, ledger, recover
from ccx.config import Paths


def aged(path, seconds):
    t = time.time() - seconds
    for i in range(50):               # Windows: the heartbeat thread may have the file open for its write at this moment
        try:
            os.utime(path, (t, t))
            return
        except PermissionError:
            if i == 49:
                raise
            time.sleep(0.02)


def wait_for(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class Beat1050(StopEnv):
    def request(self):
        return delegate.Request(to="codex", caller="claude", brief="change x", cwd=self.work, tier="T1", mode="write",
                                review="off", fallback=False, escalate=False)

    def run_ids(self):
        runs = self.hub / "ccx" / "runs"
        return sorted(d.name for d in runs.iterdir()) if runs.exists() else []

    def beat_threads(self, run_id):
        return [t for t in threading.enumerate() if t.name == f"ccx-beat-{run_id}" and t.is_alive()]

    def patched(self, **extra):
        return mock.patch.dict(os.environ, {**self.env, "FAKE_LOG": str(self.log), "CCX_BEAT_SEC": "0.05", **extra})

    def rows(self, run_id):
        return self.ledger_rows(run_id)

    def assert_heartbeat_ended(self, run_id):
        """No thread of that name, and nothing writes the beat file any more (CCX_BEAT_SEC is 0.05 here)."""
        self.assertTrue(wait_for(lambda: not self.beat_threads(run_id)), "heartbeat thread still running")
        f = self.run_dir(run_id) / "beat"
        self.assertTrue(f.exists())
        before = f.stat().st_mtime_ns
        time.sleep(0.4)
        self.assertEqual(f.stat().st_mtime_ns, before, "the beat file is still being written")


class TestHeartbeatWhilePreparing(Beat1050):
    def test_a_slow_snapshot_is_not_swept_and_the_run_finishes_normally(self):
        real = delegate.undo_snapshot
        seen = {}

        def snapshot(cwd):                     # the slow step: 700 seconds pass here (the files are aged, nothing waits)
            run_id = self.run_ids()[0]
            d = self.run_dir(run_id)
            seen["run_id"] = run_id
            seen["beat_at_snapshot"] = wait_for(lambda: (d / "beat").exists(), 3)
            for f in (d / "run.json", d / "beat"):
                if f.exists():
                    aged(f, 700)
            # a live heartbeat writes again (CCX_BEAT_SEC is 0.05); a missing one leaves both files 700 s old
            seen["beat_fresh_again"] = wait_for(lambda: (d / "beat").exists()
                                                and time.time() - (d / "beat").stat().st_mtime < 30, 3)
            seen["swept"] = recover.sweep(Paths(self.hub))
            return real(cwd)
        with self.patched(), mock.patch.object(delegate, "undo_snapshot", snapshot):
            rec = delegate.run(self.request(), Paths(self.hub))
        run_id = seen["run_id"]
        self.assertTrue(seen["beat_at_snapshot"], "no heartbeat while the undo snapshot ran")
        self.assertTrue(seen["beat_fresh_again"])
        self.assertEqual(seen["swept"], [])
        self.assertEqual(len(self.calls()), 1)                                  # the sub-agent ran
        self.assertEqual((rec["run_id"], self.record(run_id)["state"]), (run_id, "finished"))
        self.assertEqual(len(self.rows(run_id)), 1)                              # one ledger row, from the run itself
        self.assertTrue(wait_for(lambda: not self.beat_threads(run_id)))         # and the thread is gone

    def test_an_exception_before_the_sub_agent_starts_ends_the_heartbeat_and_the_record_can_be_swept(self):
        def boom(**kw):
            raise RuntimeError("command could not be built")
        with self.patched(), mock.patch.dict(delegate.BUILDERS, {"codex": boom}):
            with self.assertRaises(RuntimeError):
                delegate.run(self.request(), Paths(self.hub))
            (run_id,) = self.run_ids()
            self.assert_heartbeat_ended(run_id)       # still inside patched(): a leaked thread would still beat at 0.05 s
        d = self.run_dir(run_id)
        self.assertEqual(self.record(run_id)["state"], "running")               # nothing closed it: the sweep's job
        for f in (d / "run.json", d / "beat"):
            if f.exists():
                aged(f, recover.STALE_SEC + 60)
        self.assertEqual(recover.sweep(Paths(self.hub)), [run_id])
        self.assertEqual(self.record(run_id)["state"], "interrupted")
        self.assertEqual(len(self.rows(run_id)), 1)
        self.assertEqual(self.calls(), [])

    def test_ctrl_c_in_the_snapshot_ends_the_heartbeat_and_the_record_can_be_swept(self):
        def snapshot(cwd):
            raise KeyboardInterrupt
        with self.patched(), mock.patch.object(delegate, "undo_snapshot", snapshot):
            with self.assertRaises(KeyboardInterrupt):
                delegate.run(self.request(), Paths(self.hub))
            (run_id,) = self.run_ids()
            self.assert_heartbeat_ended(run_id)
        d = self.run_dir(run_id)
        for f in (d / "run.json", d / "beat"):
            if f.exists():
                aged(f, recover.STALE_SEC + 60)
        self.assertEqual(recover.sweep(Paths(self.hub)), [run_id])
        self.assertEqual(len(self.rows(run_id)), 1)

    def test_a_dead_preparing_record_with_no_heartbeat_at_all_is_still_swept(self):
        run_id = time.strftime("%Y%m%d-%H%M%S-") + "d1050"      # today's: the sweep skips ids older than SWEEP_DAYS
        d = self.run_dir(run_id)
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": run_id, "to": "codex", "state": "running", "attempts": [], "ts": time.time(),
                                "session_id": None})
        self.assertEqual(recover.sweep(Paths(self.hub)), [])                     # young: not yet
        aged(d / "run.json", recover.STALE_SEC + 60)
        self.assertEqual(recover.sweep(Paths(self.hub)), [run_id])
        self.assertEqual(self.record(run_id)["state"], "interrupted")

    def test_a_nested_run_has_its_own_heartbeat_and_does_not_stop_the_outer_one(self):
        real = delegate.undo_snapshot
        seen = {}

        def snapshot(cwd):
            if "inner" not in seen:                  # the first call is the outer run's
                seen["inner"] = None
                outer = self.run_ids()[0]
                seen["outer"] = outer
                seen["inner_rec"] = delegate.run(self.request(), Paths(self.hub))    # e.g. a fix round, `ccx q run`
                seen["outer_alive_after_inner"] = bool(self.beat_threads(outer))
            return real(cwd)
        with self.patched(), mock.patch.object(delegate, "undo_snapshot", snapshot):
            rec = delegate.run(self.request(), Paths(self.hub))
        self.assertNotEqual(seen["inner_rec"]["run_id"], rec["run_id"])
        self.assertEqual(rec["run_id"], seen["outer"])
        self.assertTrue(seen["outer_alive_after_inner"])
        self.assertTrue(wait_for(lambda: not self.beat_threads(seen["outer"])
                                 and not self.beat_threads(seen["inner_rec"]["run_id"])))
        self.assertEqual(len(self.calls()), 2)


class TestClosedWhilePreparing(Beat1050):
    def test_a_run_closed_by_the_sweep_while_it_prepared_starts_no_sub_agent(self):
        real = delegate.undo_snapshot
        seen = {}

        def snapshot(cwd):                     # the sweep decides this run is gone (700 s later by its clock)
            seen["swept"] = recover.sweep(Paths(self.hub), now=time.time() + 700)
            return real(cwd)
        with self.patched(), mock.patch.object(delegate, "undo_snapshot", snapshot):
            rec = delegate.run(self.request(), Paths(self.hub))
        (run_id,) = self.run_ids()
        self.assertEqual(seen["swept"], [run_id])
        self.assertEqual(self.calls(), [])                                        # the fake CLI was never started
        self.assertEqual((rec["run_id"], rec["state"]), (run_id, "interrupted"))  # what the sweep wrote is returned
        stored = self.record(run_id)
        self.assertEqual(stored["state"], "interrupted")                          # and still stands on disk
        self.assertEqual(stored["attempts"], [])                                  # no attempt: none was started
        rows = self.rows(run_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "interrupted")
        self.assertTrue(wait_for(lambda: not self.beat_threads(run_id)))
