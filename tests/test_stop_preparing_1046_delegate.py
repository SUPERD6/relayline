"""#1046: a `ccx stop` that lands while a run is still preparing (here: during the undo snapshot) is honoured by the
run itself: it starts no sub-agent and ends as user_stopped, with one ledger row. Fake CLI; the hub is a temp folder."""
import os
from unittest import mock

from test_stop import StopEnv

from ccx import delegate, ledger
from ccx.config import Paths
from ccx.stop import stop


class TestDelegateStoppedWhilePreparing(StopEnv):
    def test_a_stop_that_lands_while_preparing_ends_the_run_without_starting_the_sub_agent(self):
        real = delegate.undo_snapshot
        seen = {}

        def snapshot(cwd):                     # the preparing step: `ccx stop` lands here
            live = [d for d in (self.hub / "ccx" / "runs").iterdir() if (d / "run.json").exists()
                    and ledger.read_record(d / "run.json").get("state") == "running"]
            self.assertEqual(len(live), 1)
            seen["run_id"] = live[0].name
            seen["stop"] = stop(Paths(self.hub), live[0].name, wait=0.2)
            return real(cwd)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_LOG": str(self.log)}), \
                mock.patch.object(delegate, "undo_snapshot", snapshot):
            rec = delegate.run(delegate.Request(to="codex", caller="claude", brief="change x", cwd=self.work,
                                                tier="T1", mode="write", review="off", fallback=False,
                                                escalate=False), Paths(self.hub))
        run_id = seen["run_id"]
        self.assertTrue(seen["stop"]["requested"])                         # not closed by ccx stop itself
        self.assertEqual(self.calls(), [])                                 # the fake CLI was never started
        stored = self.record(run_id)
        self.assertEqual((rec["run_id"], stored["state"], stored["kind"]), (run_id, "stopped", "user_stopped"))
        self.assertEqual([x["kind"] for x in self.ledger_rows(run_id)], ["user_stopped"])
        self.assertEqual(stored["attempts"], [])             # stopped at the attempt loop: no attempt is recorded
