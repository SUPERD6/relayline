"""#1145: `repair` leaves a run alone, and counts it in `skipped_runs`, when its `ts` or one attempt's `ae_usd` is `inf`,
`-inf` or `NaN` (#1119 did the same for the usage numbers). A NaN `ts` makes the sort by `ts` unreliable, so the runs
around it could be counted in the wrong order; a non-finite `ae_usd` came out as `Infinity` / `NaN` in `ae_before` /
`ae_after` (not valid JSON). `ae_usd: None` (cost unknown) is an ordinary value and a missing `ts` is as before."""
import json
import shutil
import tempfile
from pathlib import Path

from ccx import ledger_repair
from ccx.config import Paths
from test_ccx import Env
from test_ledger_repair_nonfinite_1119 import INF, NAN, _attempt, _dump, _record


class TestRepairNonFiniteTsAe(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        for ts in (1, 3):             # same session; the bad run sits between them, r3 reports a running total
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
            fh.write(json.dumps({"run_id": "bad", "to": "codex", "usage": {"input": 200}}) + "\n")
        return f

    def check(self, rec):
        """Preview and --apply give what they give with no bad run at all; the bad run's file and row are untouched."""
        good = ledger_repair.repair(self.p, apply=False)
        self.assertEqual([r["run_id"] for r in good["runs"]], ["r3"])    # r3 grew over r1: 400 - 100
        control = Path(tempfile.mkdtemp(prefix="ccx-1145-"))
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
                self.assertEqual(out.get("skipped_runs"), 1)
                self.assertNotIn("skipped_runs", good)
                self.assertEqual(f.read_bytes(), bad_bytes)
        lines = self.p.ledger.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], bad_row)
        self.assertEqual(lines[:-1], control_lines)
        self.assertEqual((self.p.runs / "r3" / "run.json").read_bytes(), control_r3)

    # 1. ts
    def test_ts_nan(self):
        self.check(_record("bad", NAN, [_attempt(2)]))

    def test_ts_infinite(self):
        self.check(_record("bad", INF, [_attempt(2)]))

    def test_ts_negative_infinite(self):
        self.check(_record("bad", -INF, [_attempt(2)]))

    def test_ts_nan_does_not_disorder_the_others(self):
        """Folder order a, b, c with ts 3, NaN, 1: a NaN key left a before c, so a (400) was taken as first of its
        session and not re-counted over c (100). Without the NaN run a is fixed; with it, still."""
        for rid, ts, n in (("a", 3, 4), ("b", NAN, 2), ("c", 1, 1)):
            d = self.p.runs / rid
            d.mkdir(parents=True)
            (d / "run.json").write_bytes(_dump(_record(rid, ts, [_attempt(n, session_id="t")])))
        out = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(sorted(r["run_id"] for r in out["runs"]), ["a", "r3"])    # c is the session's first
        self.assertEqual(out["skipped_runs"], 1)

    # 2. ae_usd of an attempt
    def test_ae_infinite(self):
        """The middle codex attempt: it would be rewritten and set the session's running total for r3."""
        self.check(_record("bad", 2, [_attempt(2, ae_usd=INF)]))

    def test_ae_nan(self):
        self.check(_record("bad", 2, [_attempt(2, ae_usd=NAN)]))

    def test_ae_negative_infinite(self):
        self.check(_record("bad", 2, [_attempt(2, ae_usd=-INF)]))

    def test_ae_nan_in_another_attempt(self):
        """An attempt the loop never rewrites: it would still reach ae_before / ae_after as NaN."""
        self.check(_record("bad", 2, [_attempt(2), {"agent": "claude", "model": "m", "seconds": 1, "ae_usd": NAN}]))

    # 3. what stays as it was
    def test_ae_none_is_not_skipped(self):
        """None is "cost unknown", a legal value: the run is fixed like any other."""
        self.add_bad(_record("bad", 2, [_attempt(2, ae_usd=None)]))
        for apply in (False, True):
            out = ledger_repair.repair(self.p, apply=apply)
            self.assertNotIn("skipped_runs", out)
            self.assertEqual([r["run_id"] for r in out["runs"]], ["bad", "r3"])

    def test_ae_finite_number_is_not_skipped(self):
        self.add_bad(_record("bad", 2, [_attempt(2, ae_usd=0.25, model="gpt-6-luna")]))
        out = ledger_repair.repair(self.p, apply=False)
        self.assertNotIn("skipped_runs", out)
        self.assertEqual(out["runs_fixed"], 2)

    def test_ts_missing_or_none_is_not_skipped(self):
        """A run without a usable ts is read as before (sorted first, as ts 0): ts missing, None and 0, one session
        (u) of three runs with running totals 100, 200, 300. m0 is the session's first; m1 and m2 are re-counted only
        if the run before them was read in, so a run wrongly taken as unreadable would make them drop out."""
        rows = []
        for rid, ts, n in (("m0", "missing", 1), ("m1", None, 2), ("m2", 0, 3)):
            rec = _record(rid, ts, [_attempt(n, session_id="u")])
            if ts == "missing":
                del rec["ts"]
            f = self.p.runs / rid / "run.json"
            f.parent.mkdir(parents=True)
            f.write_bytes(_dump(rec))
            rows.append({"run_id": rid, "to": "codex", "usage": {"input": 100 * n}})
        with self.p.ledger.open("a", encoding="utf-8", newline="") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in rows))
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)
                self.assertNotIn("skipped_runs", out)
                self.assertEqual([r["run_id"] for r in out["runs"]], ["m1", "m2", "r3"])

    def test_wrong_billing_config_still_raises(self):
        """The check is on the numbers: a wrong config still fails `--apply`, as in #1111."""
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text('[billing]\nmode = "bogus"\n', encoding="utf-8", newline="")
        self.add_bad(_record("bad", NAN, [_attempt(2)]))
        before = self.p.ledger.read_bytes()
        out = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(out["skipped_runs"], 1)
        self.assertEqual(out["runs_fixed"], 1)
        with self.assertRaises(ValueError):
            ledger_repair.repair(self.p, apply=True)
        self.assertEqual(self.p.ledger.read_bytes(), before)
