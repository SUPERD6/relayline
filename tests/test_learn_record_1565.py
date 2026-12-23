"""#1565, the write side: an outcome is recorded once, through learn only; a bug in the installed skill copy is said and
does not lose the verdict; what an older copy could not take is named."""
import contextlib
import io
import json
from unittest import mock

from test_learn_signature_1565 import SHIPPED, SkillCopy
from ccx import cli, learn, ledger, verdicts

RECORD = SHIPPED + """
_g["CALLS"] = CALLS
_rec = _types.FunctionType(_g["record"].__code__, _g, "record", _g["record"].__defaults__)
"""
OLD = RECORD + """
def record(rung, b, ok, pri, state, cost_usd=None):
    return _rec(rung, b, ok, pri, state, cost_usd)
"""
# fails after it has changed the state it was given, on the attempt that took 60 s
BROKEN = RECORD + """
def record(rung, b, ok, pri, state, cost_usd=None, seconds=None):
    CALLS.append(rung)
    out = _rec(rung, b, ok, pri, state, cost_usd, seconds)
    if seconds == 60:
        raise TypeError("boom in record")
    return out
"""
A, B = "codex:gpt-6-luna:low", "codex:gpt-6.1-sol:medium"


class Record(SkillCopy):
    def run_record(self):
        def attempt(rung, seconds):
            agent, model, effort = rung.split(":")
            return {"agent": agent, "model": model, "effort": effort, "cost_usd": 0.01, "seconds": seconds}
        rec = {"run_id": "r1", "route": {"b": 4, "kind": "code"}, "mode": "write", "caller": "claude", "ok": True,
               "cwd": str(self.work), "result": {"status": "done"}, "attempts": [attempt(A, 30), attempt(B, 60)]}
        (self.p.runs / "r1").mkdir(parents=True)
        (self.p.runs / "r1" / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return rec

    def counts(self):
        return learn.module(self.p, "routing").load_state()["counts"]

    def test_a_failure_teaches_nothing_and_is_not_called_twice(self):
        self.install(BROKEN)
        rec = self.run_record()
        with self.assertRaisesRegex(learn.SkillError, "boom in record"):
            learn.record_outcomes(self.p, rec, final_ok=True)
        self.assertEqual(learn.module(self.p, "routing").CALLS, [A, B])
        self.assertEqual(self.counts(), {})              # the first attempt is not left behind to be counted again
        self.assertNotIn("kind_noted", rec)

    def test_the_verdict_is_written_and_learned_later(self):
        self.install(BROKEN)
        self.run_record()
        out = verdicts.verify(self.p, "r1", True, strict=True)
        self.assertIn("boom in record", out["learn_skipped"])
        rec = ledger.load_run(self.p, "r1")
        self.assertTrue(rec["verdict"]["ok"])
        self.assertTrue(rec["learn_pending"]["ok"])
        self.assertEqual(verdicts.learn_pending_sweep(self.p), [])      # still broken: still pending
        tr = learn.module(self.p, "routing")
        tr.record = tr._rec                                              # the skill was repaired
        self.assertEqual(verdicts.learn_pending_sweep(self.p), ["r1"])
        self.assertEqual(self.counts(), {A: 1, B: 1})

    def test_a_probable_verdict_waits_for_the_skill(self):
        """Written at once it would never be learned: no later sweep looks at a run that has a verdict."""
        self.install(BROKEN)
        rec = self.run_record()
        rec.update(state="finished", kind="ok", ts=1, check={"cmd": "pytest -q", "passed": True, "exit": 0})
        ledger.write_record(self.p.runs / "r1", rec)
        ledger.append(self.p, rec)
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"CCX_HUB": str(self.p.hub)}), contextlib.redirect_stdout(out):
            cli.main(["verify", "--sweep"])
        self.assertIn("1 run(s) without a verdict wait for the installed skill", json.loads(out.getvalue())["note"])
        self.assertNotIn("verdict", ledger.load_run(self.p, "r1"))
        tr = learn.module(self.p, "routing")
        tr.record = tr._rec
        self.assertEqual([d["run_id"] for d in verdicts.soft_verdicts(self.p)], ["r1"])
        self.assertEqual((self.counts(), ledger.load_run(self.p, "r1")["learned"]), ({A: 1, B: 1}, "soft"))

    def test_a_price_table_without_prices_does_not_lose_the_verdict(self):
        """#1777: it ended `ccx verify` with a KeyError before the run record was written."""
        self.install("""
_priors = load_priors
def load_priors(path=None):
    return {k: v for k, v in _priors().items() if k != "prices"}
""")
        self.run_record()
        out = verdicts.verify(self.p, "r1", True, strict=True)
        self.assertIn("KeyError: 'prices'", out["learn_skipped"])
        rec = ledger.load_run(self.p, "r1")
        self.assertEqual((rec["verdict"]["ok"], rec["learn_pending"]["ok"], rec.get("learned")), (True, True, None))

    def test_an_older_copy_learns_and_names_the_time(self):
        self.install(OLD)
        out = learn.record_outcomes(self.p, self.run_record(), final_ok=True)
        self.assertEqual(self.counts(), {A: 1, B: 1})
        self.assertIn("seconds", out[0]["not_considered"])

    def test_the_built_in_verdict_goes_through_learn(self):
        self.install(BROKEN)
        out = verdicts.verify_builtin(self.p, "claude-builtin:haiku:low", 2, True)
        self.assertEqual(out["learned"]["rung"], "claude-builtin:haiku:low")
        self.assertEqual(self.counts(), {"claude-builtin:haiku:low": 1})
        import inspect
        self.assertNotIn("save_state", inspect.getsource(verdicts))
