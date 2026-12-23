"""#1119: `repair` leaves a run alone, and counts it in `skipped_runs`, when a number it takes from the run's usage is
`inf`, `NaN` or not a number. Such a run neither sets the session's running total (inf/NaN would keep every later run
of that session from being re-counted) nor makes the command raise (a string or NaN in a key the loop does not read
reached the ledger row's `int()` as a ValueError); the other runs are fixed as if it were not there."""
import json
import shutil
import tempfile
from pathlib import Path

from ccx import ledger_repair
from ccx.config import Paths
from test_ccx import Env

INF = float("inf")
NAN = float("nan")


def _attempt(n, **over):
    a = {"agent": "codex", "session_id": "s", "model": "gpt-5", "rung": "codex:gpt-5",
         "seconds": 1, "usage": {"input_tokens": n * 100}}
    a.update(over)
    return a


def _record(run_id, n, attempts=None, **over):
    rec = {"run_id": run_id, "ts": n, "to": "codex", "attempts": attempts or [_attempt(n)]}
    rec.update(over)
    return rec


def _dump(rec):
    return json.dumps(rec).encode("utf-8")     # inf / NaN come out as Infinity / NaN, which json.loads reads back


class TestRepairNonFiniteUsage(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        for ts in (1, 3):             # same session; the bad run (ts 2) sits between them, r3 reports a running total
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            (folder / "run.json").write_bytes(_dump(_record(folder.name, ts)))
        rows = [{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                {"run_id": "r3", "to": "codex", "usage": {"input": 400}}]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")

    def add_bad(self, rec):
        folder = self.p.runs / "bad"
        folder.mkdir(parents=True)
        f = folder / "run.json"
        f.write_bytes(_dump(rec))
        with self.p.ledger.open("a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"run_id": "bad", "to": "codex", "usage": {"input": 300}}) + "\n")
        return f

    def check(self, rec, skipped=1):
        """The same as with no bad run at all (the numbers, the other rows and files); the bad one is not touched."""
        good = ledger_repair.repair(self.p, apply=False)
        self.assertEqual([r["run_id"] for r in good["runs"]], ["r3"])    # r3 grew over r1: 400 - 100
        control = Path(tempfile.mkdtemp(prefix="ccx-1119-"))
        self.addCleanup(shutil.rmtree, control, True)
        control_hub = control / "hub"
        shutil.copytree(self.hub, control_hub)
        control_p = Paths(control_hub)
        ledger_repair.repair(control_p, apply=True)
        control_lines = control_p.ledger.read_text(encoding="utf-8").splitlines()
        control_r3 = (control_p.runs / "r3" / "run.json").read_bytes()
        f = self.add_bad(rec)
        bad_bytes = f.read_bytes()
        bad_row = self.p.ledger.read_text(encoding="utf-8").splitlines()[-1]
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)        # --apply really rewrote, not a silent preview
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual(out["ae_before"], good["ae_before"])
                self.assertEqual(out["ae_after"], good["ae_after"])
                self.assertEqual(out.get("skipped_runs"), skipped)
                self.assertNotIn("skipped_runs", good)
                self.assertEqual(f.read_bytes(), bad_bytes)
        lines = self.p.ledger.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], bad_row)
        self.assertEqual(lines[:-1], control_lines)
        self.assertEqual((self.p.runs / "r3" / "run.json").read_bytes(), control_r3)

    # 1. a total that is not a number the later runs can be compared with
    def test_codex_total_infinite(self):
        """Already counted (codex_total kept as the session's total): inf would keep r3 from being re-counted."""
        self.check(_record("bad", 2, [_attempt(2, codex_total={"input": INF, "cached": 0, "output": 0})]))

    def test_codex_total_nan(self):
        self.check(_record("bad", 2, [_attempt(2, codex_total={"input": NAN, "cached": 0, "output": 0})]))

    def test_usage_nan(self):
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": NAN})]))

    def test_usage_cached_nan(self):
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": 300, "cached_input_tokens": NAN})]))

    def test_usage_infinite(self):
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": INF})]))

    def test_usage_infinite_first_of_session(self):
        """inf in the session's first run (nothing before it, so no increment is taken and no OverflowError):
        its total used to become the session's running total; now it is skipped and counted."""
        self.check(_record("bad", 0, [_attempt(0, usage={"input_tokens": INF})]))

    def test_usage_negative_infinite(self):
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": 300, "output_tokens": -INF})]))

    # 2. keys outside the three the loop reads, which the ledger row sums (a ValueError, not a shape error)
    def other_attempt(self, usage):
        return _record("bad", 2, [_attempt(2), {"agent": "claude", "model": "m", "seconds": 1, "usage": usage}])

    def test_other_key_string(self):
        self.check(self.other_attempt({"cache_write_tokens": "x"}))

    def test_other_key_nan(self):
        self.check(self.other_attempt({"cache_write_tokens": NAN}))

    def test_other_key_infinite(self):
        self.check(self.other_attempt({"cache_write_tokens": INF}))

    def test_other_key_list(self):
        self.check(self.other_attempt({"cache_write_1h_tokens": [1]}))

    def test_other_key_bool(self):
        self.check(self.other_attempt({"cache_write_tokens": True}))

    def test_codex_attempt_extra_key_string(self):
        """A key the loop never reads in an attempt it does not rewrite (a first-of-session attempt keeps its usage)."""
        self.check(_record("bad", 2, [_attempt(2, usage={"input_tokens": 300, "cache_write_tokens": "x"})]))

    def test_wrong_billing_config_still_raises(self):
        """The check is on the numbers, not on ValueError: a wrong config still fails `--apply`, as in #1111."""
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text('[billing]\nmode = "bogus"\n', encoding="utf-8", newline="")
        self.add_bad(self.other_attempt({"cache_write_tokens": "x"}))
        before = self.p.ledger.read_bytes()
        out = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(out["skipped_runs"], 1)
        self.assertEqual(out["runs_fixed"], 1)
        with self.assertRaises(ValueError):
            ledger_repair.repair(self.p, apply=True)
        self.assertEqual(self.p.ledger.read_bytes(), before)

    def test_complete_usage_shape_is_not_skipped(self):
        """Real shape: all five usage keys as ints, and a codex_total. Fixed once, then nothing is left to fix."""
        def usage(n):
            return {"input_tokens": 100 * n, "cache_write_tokens": 0, "cache_write_1h_tokens": 0,
                    "cached_input_tokens": 50 * n, "output_tokens": 10 * n}
        for rid, n in (("r1", 1), ("r3", 3)):
            f = self.p.runs / rid / "run.json"
            rec = json.loads(f.read_text(encoding="utf-8"))
            rec["attempts"][0]["usage"] = usage(n)
            if n == 1:
                rec["attempts"][0]["codex_total"] = {"input": 150, "cached": 50, "output": 10}
            f.write_bytes(_dump(rec))
        first = ledger_repair.repair(self.p, apply=False)
        self.assertNotIn("skipped_runs", first)
        self.assertEqual([r["run_id"] for r in first["runs"]], ["r3"])
        applied = ledger_repair.repair(self.p, apply=True)
        self.assertNotIn("skipped_runs", applied)
        self.assertEqual([r["run_id"] for r in applied["runs"]], ["r3"])
        again = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(again["runs_fixed"], 0)
        self.assertNotIn("skipped_runs", again)

    def test_ordinary_numbers_are_not_skipped(self):
        """A float count, a None in a key the sums skip, and extra numeric keys are as readable as before."""
        self.add_bad(self.other_attempt({"cache_write_tokens": 2.0, "cache_write_1h_tokens": None, "note_tokens": 3}))
        out = ledger_repair.repair(self.p, apply=False)
        self.assertNotIn("skipped_runs", out)
        self.assertEqual(out["runs_fixed"], 2)
