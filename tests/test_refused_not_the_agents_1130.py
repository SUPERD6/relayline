"""#1130: a run the model allow-list stopped before any attempt started (record kind "refused", no attempts) is the
configuration's doing, not the agent's. It must not be read as "the opening run did not get it done itself"
(`ways.opening_failed` / `first_right_strict` / `first_right_dropped`), and it must not teach routing that a model
failed (`learn.record_outcomes`: no attempt, nothing to count). The record is made by the real `delegate.run` with a fake
CLI; the verdict is hand-written."""
import os
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import delegate, learn, ledger, ways  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.plan import _rung_spec  # noqa: E402
from test_allowlist_enforce_1059 import LUNA, SOL, Base  # noqa: E402


class TestRefusedIsNotTheAgents(Base):
    def refused(self):
        """A finished record of a run whose first rung slipped past the plan and was stopped by the list."""
        self.allow(f"codex:{LUNA}")
        real = delegate.first_plan

        def leaky(req, pp, c, max_esc):
            plan, requested, cheap, env, before = real(req, pp, c, max_esc)
            return [_rung_spec(f"codex:{SOL}:medium")], requested, cheap, env, before

        req = delegate.Request(to="codex", brief="x", tier="T1", mode="write", cwd=self.work, caller="user",
                               review="off", ephemeral=False, fallback=False, label="refused-1130")
        with mock.patch.object(delegate, "first_plan", leaky), \
                mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}):
            rec = delegate.run(req, Paths(self.hub))
        self.assertEqual((rec["ok"], rec["kind"], rec["attempts"]), (False, "refused", []))
        self.assertEqual(self.started(), [])
        return rec

    def test_a_refused_run_the_lead_accepted_is_not_dropped_from_the_strict_number(self):
        rec = self.refused()
        p = Paths(self.hub)
        ledger.append_event(p, {"type": "verify", "run_id": rec["run_id"], "ok": True, "ts": time.time()})
        x = next(r for r in ways.pieces(p) if r["run_id"] == rec["run_id"])
        self.assertEqual((x["first_right"], x["rework"]), (True, False))      # the old keys do not change
        self.assertFalse(x["opening_failed"])
        cell = next(c for kinds in ways.track(p).values() for c in kinds.values())
        self.assertEqual((cell["first_right"], cell["first_right_strict"], cell["first_right_dropped"]), (1.0, 1.0, 0))

    def test_refused_is_in_the_list_and_the_other_kinds_are_as_before(self):
        self.assertIn("refused", ways.NOT_THE_AGENTS)
        self.assertFalse(ways.opening_failed({"ok": False, "kind": "refused", "result": {"status": "refused"}}))
        self.assertFalse(ways.attempt_failed({"attempts": [{"ok": False, "kind": "refused"}, {"ok": True}]}))
        self.assertTrue(ways.opening_failed({"ok": False, "kind": "error"}))

    def test_a_refused_run_teaches_routing_nothing(self):
        """The refused run has no attempt, so record_outcomes has no rung to count a failure for (even with a
        difficulty on the route, which is what makes it learn at all)."""
        rec = self.refused()
        rec["route"] = {**(rec.get("route") or {}), "b": 5.0}
        self.assertEqual(rec["attempts"], [])
        self.assertEqual(learn.record_outcomes(Paths(self.hub), rec, final_ok=False), [])
        self.assertFalse(rec.get("kind_noted"))

    def test_a_later_rung_stopped_by_the_list_keeps_the_last_attempts_kind_and_counts_only_that_attempt(self):
        """The list stops a second rung: the run's kind is the first attempt's, never "refused", and
        record_outcomes feeds back only the one attempt that really ran."""
        self.allow(f"codex:{LUNA}")
        real = delegate.first_plan

        def leaky(req, pp, c, max_esc):
            plan, requested, cheap, env, before = real(req, pp, c, max_esc)
            return [plan[0], _rung_spec(f"codex:{SOL}:medium")], requested, cheap, env, before

        req = delegate.Request(to="codex", brief="x", tier="T1", mode="read", cwd=self.work, caller="user",
                               review="off", ephemeral=True, fallback=False)
        with mock.patch.object(delegate, "first_plan", leaky), \
                mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log), "FAKE_STATUS": "blocked"}):
            rec = delegate.run(req, Paths(self.hub))
        self.assertEqual(len(rec["attempts"]), 1)
        self.assertNotEqual(rec["kind"], "refused")
        self.assertNotIn("refused", [a["kind"] for a in rec["attempts"]])
        # the learning side: one result, for the rung that really ran, none for the one the list stopped
        rec["route"] = {**(rec.get("route") or {}), "b": 5.0}
        home = self.hub / "routing-home-1130"                  # its own state: nothing is written anywhere else
        with mock.patch.dict(os.environ, {"TASK_ROUTING_HOME": str(home)}):
            learned = learn.record_outcomes(Paths(self.hub), rec, final_ok=False)
        self.assertEqual(len(learned), 1, learned)
        self.assertIn(f"{LUNA}", rec["attempts"][0]["rung"])
        self.assertNotIn(SOL, str(learned))
