"""#1121: a run whose earlier attempt (before the last one) failed for a reason that is about the agent, then went on
and got it done, accepted by the lead with `--ok 1` and no follow-up, still counts in `first_right` (the old number
does not change), but not in `first_right_strict`; `first_right_dropped` counts it once, together with the pieces
whose opening run failed (#1101). Hand-written records only, no CLI of an agent is run."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ways  # noqa: E402
from test_first_right_strict_1101 import Base, _run, _verify  # noqa: E402


def _att(rung="codex:gpt-a:low", ok=True, kind="ok", **extra):
    return {"agent": "codex", "rung": rung, "ok": ok, "kind": kind, **extra}


OLD_KEYS = ("pieces", "judged", "first_right", "rework", "enough")


class TestAttemptFailed(Base):
    def test_first_attempt_failed_on_ability_then_done_drops_out_of_the_strict_number_only(self):
        _run(self.p, "a1", "done", ok=True, attempts=[_att("codex:gpt-a:low", ok=False, kind="error"),
                                                      _att("codex:gpt-b:high")])
        _verify(self.p, "a1")
        x = self.piece("a1")
        self.assertEqual((x["first_right"], x["rework"], x["opening_failed"], x["attempt_failed"]),
                         (True, False, False, True))                       # old keys as before
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 0.0, 1))
        self.assertEqual(c["tiers"]["gpt-b:high"]["first_right_dropped"], 1)       # the credit stays with the last model

    def test_first_attempt_stopped_by_quota_is_not_the_agents_doing(self):
        _run(self.p, "q1", "done", ok=True, attempts=[_att(ok=False, kind="quota"), _att("claude:m:low")])
        _verify(self.p, "q1")
        self.assertFalse(self.piece("q1")["attempt_failed"])
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 1.0, 0))

    def test_every_reason_in_not_the_agents_is_left_alone(self):
        for i, k in enumerate(sorted(ways.NOT_THE_AGENTS)):
            _run(self.p, f"n{i}", "done", ok=True, attempts=[_att(ok=False, kind=k), _att()])
            _verify(self.p, f"n{i}")
            self.assertFalse(self.piece(f"n{i}")["attempt_failed"], k)
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 1.0, 0))

    def test_an_attempt_whose_acceptance_check_failed_counts(self):
        _run(self.p, "c1", "done", ok=True, attempts=[_att(ok=True, kind="check_failed"), _att("codex:gpt-b:high")])
        _verify(self.p, "c1")
        self.assertTrue(self.piece("c1")["attempt_failed"])
        self.assertEqual(self.cell()["first_right_dropped"], 1)

    def test_the_same_model_retried_is_judged_by_why_the_first_try_failed(self):
        rung = "codex:gpt-a:low"
        _run(self.p, "r1", "done", ok=True, attempts=[_att(rung, ok=False, kind="error"), _att(rung)])
        _run(self.p, "r2", "done", ok=True, attempts=[_att(rung, ok=False, kind="timeout"), _att(rung)])
        for rid in ("r1", "r2"):
            _verify(self.p, rid)
        self.assertTrue(self.piece("r1")["attempt_failed"])
        self.assertFalse(self.piece("r2")["attempt_failed"])
        self.assertEqual(self.cell()["first_right_dropped"], 1)

    def test_three_attempts_one_in_the_middle_failed_on_ability(self):
        _run(self.p, "t1", "done", ok=True, attempts=[_att(ok=False, kind="quota"), _att("claude:m:low", ok=False,
                                                                                         kind="error"), _att("claude:m:high")])
        _run(self.p, "t2", "done", ok=True, attempts=[_att(ok=False, kind="quota"), _att("claude:m:low", ok=False,
                                                                                         kind="auth"), _att("claude:m:high")])
        for rid in ("t1", "t2"):
            _verify(self.p, rid)
        self.assertTrue(self.piece("t1")["attempt_failed"])
        self.assertFalse(self.piece("t2")["attempt_failed"])

    def test_the_last_attempt_is_the_opening_runs_business_not_this_flag(self):
        _run(self.p, "l1", "failed", ok=False, kind="error", attempts=[_att(), _att(ok=False, kind="error")])
        _verify(self.p, "l1")
        x = self.piece("l1")
        self.assertEqual((x["attempt_failed"], x["opening_failed"]), (False, True))

    def test_both_flags_true_is_one_piece_dropped_once(self):
        _run(self.p, "b1", "failed", ok=False, kind="error",
             attempts=[_att(ok=False, kind="error"), _att(ok=False, kind="error")])
        _verify(self.p, "b1")
        x = self.piece("b1")
        self.assertEqual((x["opening_failed"], x["attempt_failed"]), (True, True))
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 0.0, 1))

    def test_a_piece_with_a_follow_up_was_never_first_right_so_it_is_not_dropped(self):
        _run(self.p, "u1", "done", ok=True, attempts=[_att(ok=False, kind="error"), _att()])
        _run(self.p, "u2", "done", resumed_from="u1")
        _verify(self.p, "u1")
        x = self.piece("u1")
        self.assertEqual((x["first_right"], x["attempt_failed"]), (False, True))
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (0.0, 0.0, 0))

    def test_one_attempt_old_records_and_odd_attempt_entries_are_not_marked(self):
        _run(self.p, "o1", "done", ok=True, attempts=[_att(ok=False, kind="error")])       # only one attempt
        _run(self.p, "o2", "done", ok=True, attempts=[])
        _run(self.p, "o3", "done", ok=True, attempts=[{"rung": "codex:gpt-a:low"}, _att()])   # old: no ok, no kind
        _run(self.p, "o6", "done", ok=True, attempts=[_att(ok=None, kind=None), _att()])
        for rid in ("o1", "o2", "o3", "o6"):
            _verify(self.p, rid)
            self.assertFalse(self.piece(rid)["attempt_failed"], rid)
        c = self.cell()
        self.assertEqual((c["first_right"], c["first_right_strict"], c["first_right_dropped"]), (1.0, 1.0, 0))

    def test_odd_shapes_never_raise_and_are_not_marked(self):
        for r in ({}, {"attempts": None}, {"attempts": "garbage"}, {"attempts": [None, "x", 3, _att()]},
                  {"attempts": [3, _att(ok=False, kind="error")]}):        # the only dict is the last attempt
            self.assertFalse(ways.attempt_failed(r), r)

    def test_old_keys_of_a_row_and_a_cell_have_the_same_values_as_before(self):
        _run(self.p, "k1", "done", ok=True)
        _run(self.p, "k2", "done", ok=True, attempts=[_att(ok=False, kind="error"), _att()])
        _run(self.p, "k3", "failed", ok=False, kind="error")
        _run(self.p, "k4", "done", ok=True, attempts=[_att(ok=False, kind="quota"), _att()])
        for rid in ("k1", "k2", "k3"):
            _verify(self.p, rid)
        _verify(self.p, "k4", ok=False)
        row = self.piece("k2")
        self.assertEqual({k: row[k] for k in ("agent", "tier", "kind", "judged", "follow_ups", "p", "attempts",
                                              "ok", "first_right", "rework", "opening_failed")},
                         {"agent": "codex", "tier": "gpt-a:low", "kind": "code", "judged": True, "follow_ups": 0,
                          "p": 0.9, "attempts": 2, "ok": True, "first_right": True, "rework": False,
                          "opening_failed": False})
        c = self.cell()
        self.assertEqual({k: c[k] for k in OLD_KEYS},
                         {"pieces": 4, "judged": 4, "first_right": 0.75, "rework": 0.25, "enough": False})
        self.assertEqual(set(c), set(OLD_KEYS) | {"tiers", "first_right_strict", "first_right_dropped"})
        self.assertEqual((c["first_right_strict"], c["first_right_dropped"]), (0.25, 2))

    def test_a_worked_example(self):
        _run(self.p, "w1", "done", ok=True, attempts=[_att()])                                       # right
        _run(self.p, "w2", "done", ok=True, attempts=[_att(ok=False, kind="error"), _att()])         # earlier failed
        _run(self.p, "w3", "done", ok=True, attempts=[_att(ok=False, kind="quota"), _att()])         # quota: fine
        _run(self.p, "w4", "failed", ok=False, kind="error", attempts=[_att(ok=False, kind="error")])   # opening
        _run(self.p, "w5", "done", ok=True, attempts=[_att(ok=False, kind="error"), _att()])         # judged wrong
        for rid in ("w1", "w2", "w3", "w4"):
            _verify(self.p, rid)
        _verify(self.p, "w5", ok=False)
        c = self.cell()
        self.assertEqual((c["judged"], c["first_right"], c["rework"]), (5, 0.8, 0.2))
        self.assertEqual((c["first_right_strict"], c["first_right_dropped"]), (0.4, 2))             # w2 and w4


if __name__ == "__main__":
    unittest.main()
