"""#1102: `repair` skips a run.json it cannot read or whose fields have the wrong shape; the other runs are still counted."""
import json

from ccx import ledger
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
        good = ledger.repair(self.p, apply=False)
        f = self.add_bad(name, data)
        before = f.read_bytes()
        for apply in (False, True):
            with self.subTest(case=name, apply=apply):
                out = ledger.repair(self.p, apply=apply)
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

    def test_missing_run_id_in_a_run_that_needs_fixing(self):
        rec = _record("m1", 3)
        del rec["run_id"]
        self.check("no-id", rec)
