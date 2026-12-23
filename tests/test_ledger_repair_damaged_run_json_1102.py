"""#1102: `repair` skips a run.json it cannot read or whose fields have the wrong shape; the other runs are still counted."""
import json

from ccx import ledger_repair
from ccx.config import Paths
from test_ccx import Env


def _record(run_id, n, **over):
    attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
               "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": n * 100}}
    rec = {"run_id": run_id, "ts": n, "to": "codex", "attempts": [attempt]}
    rec.update(over)
    return rec


class TestRepairDamagedRunJson(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        for ts in (1, 2):                 # same session twice: r2 reports a running total and gets re-counted
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps(_record(folder.name, ts)), encoding="utf-8")
        rows = [{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                {"run_id": "r2", "to": "codex", "usage": {"input": 200}}]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")

    def add_bad(self, name, data):
        folder = self.p.runs / name
        folder.mkdir(parents=True)
        f = folder / "run.json"
        f.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
        return f

    def check(self, name, data):
        """Counted and rewritten as if the damaged file were not there; its bytes stay as they were."""
        good = ledger_repair.repair(self.p, apply=False)
        f = self.add_bad(name, data)
        before = f.read_bytes()
        for apply in (False, True):
            with self.subTest(case=name, apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)        # --apply really rewrote, not a silent preview
                self.assertEqual(out["runs_fixed"], good["runs_fixed"])
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual(f.read_bytes(), before)
        self.assertEqual(good["runs_fixed"], 1)

    def test_huge_integer(self):
        self.check("huge", b'{"run_id": "x", "ts": ' + b"9" * 5000 + b', "attempts": []}')

    def test_not_utf8(self):
        self.check("latin", b'{"run_id": "\xe9\xff", "attempts": []}')

    def test_attempts_null(self):
        self.check("att-null", _record("a1", 3, attempts=None))

    def test_attempts_number(self):
        self.check("att-num", _record("a2", 3, attempts=5))

    def test_attempt_not_object(self):
        self.check("att-elem", _record("a3", 3, attempts=[1, "x", None]))

    def test_ts_string(self):
        self.check("ts-str", _record("t1", 3, ts="2026-01-01"))

    def _with_attempt(self, run_id, n, **attempt_over):
        rec = _record(run_id, n)
        rec["attempts"][0].update(attempt_over)
        return rec

    def test_ae_usd_string(self):
        self.check("ae", self._with_attempt("e1", 3, ae_usd="x"))

    def test_session_id_list(self):
        self.check("sid", self._with_attempt("e2", 3, session_id=["s"]))

    def test_usage_not_a_dict(self):
        self.check("usage-str", self._with_attempt("e3", 3, usage="abc"))

    def test_usage_none_value(self):
        self.check("usage-none", self._with_attempt("e4", 3, usage={"input_tokens": None}))

    def test_codex_total_not_a_dict(self):
        rec = _record("e5", 1, ts=0.5)                 # earlier than r1, so r1 compares against it
        rec["attempts"][0]["codex_total"] = [1]
        self.check("total-list", rec)

    def test_codex_total_string_value(self):          # earlier than r1, so r1 compares against it
        rec = _record("e6", 1, ts=0.5)
        rec["attempts"][0]["codex_total"] = {"input": "x", "cached": 0, "output": 0}
        self.check("total-str", rec)

    def test_falsy_ts_is_kept_as_before(self):
        folder = self.p.runs / "z"
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps(_record("z", 0, ts=None)), encoding="utf-8")
        out = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(out["runs_fixed"], 2)         # z (ts null, sorted first) is read like any run: r1 and r2 grow over it

    def test_missing_run_id_still_counts_for_later_runs(self):
        """A run without run_id that needs no fix still sets the session's running total for later runs."""
        rec = _record("e7", 1, ts=0.5)
        rec["attempts"][0]["codex_total"] = {"input": 50, "cached": 0, "output": 0}
        f = self.add_bad("e7", rec)
        with_id = ledger_repair.repair(self.p, apply=False)
        del rec["run_id"]
        f.write_bytes(json.dumps(rec).encode("utf-8"))
        before = f.read_bytes()
        self.assertEqual(with_id["runs_fixed"], 2)     # r1 is now a growth over the 50 as well as r2
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)
                self.assertEqual(out["runs"], with_id["runs"])
                self.assertEqual(f.read_bytes(), before)

    def test_missing_run_id_in_a_run_that_needs_fixing(self):
        rec = _record("m1", 3)
        del rec["run_id"]
        self.check("no-id", rec)
