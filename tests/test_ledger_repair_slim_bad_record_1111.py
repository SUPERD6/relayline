"""#1111: `repair` skips one run whose ledger row cannot be re-made (or whose run.json is nested too deeply to read);
the other runs are fixed as if it were not there, and the skipped run's file and ledger row stay as they were."""
import json
import shutil
import tempfile
from pathlib import Path

from ccx import ledger
from ccx.config import Paths
from test_ccx import Env


def _record(run_id, n, **over):
    attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
               "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": n * 100}}
    rec = {"run_id": run_id, "ts": n, "to": "codex", "attempts": [attempt]}
    rec.update(over)
    return rec


def _with_attempt(run_id, n, **attempt_over):
    rec = _record(run_id, n)
    rec["attempts"][0].update(attempt_over)
    return rec


class TestRepairSlimBadRecord(Env):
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

    def add_bad(self, data):
        folder = self.p.runs / "bad"
        folder.mkdir(parents=True)
        f = folder / "run.json"
        f.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
        with self.p.ledger.open("a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"run_id": "bad", "to": "codex", "usage": {"input": 300}}) + "\n")
        return f

    def check(self, data):
        """The same as with no bad run at all (the numbers, and the other rows); the bad one is not touched."""
        good = ledger.repair(self.p, apply=False)
        self.assertEqual(good["runs_fixed"], 1)
        control = Path(tempfile.mkdtemp(prefix="ccx-1111-"))
        self.addCleanup(shutil.rmtree, control, True)
        control_hub = control / "hub"
        shutil.copytree(self.hub, control_hub)
        control_p = Paths(control_hub)
        ledger.repair(control_p, apply=True)
        control_lines = control_p.ledger.read_text(encoding="utf-8").splitlines()
        control_r2 = (control_p.runs / "r2" / "run.json").read_bytes()
        f = self.add_bad(data)
        bad_bytes = f.read_bytes()
        bad_row = self.p.ledger.read_text(encoding="utf-8").splitlines()[-1]
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)        # --apply really rewrote, not a silent preview
                self.assertEqual(out["runs_fixed"], good["runs_fixed"])
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual(out["ae_before"], good["ae_before"])
                self.assertEqual(out["ae_after"], good["ae_after"])
                self.assertEqual(f.read_bytes(), bad_bytes)
        lines = self.p.ledger.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], bad_row)                    # its row is as it was
        self.assertEqual(lines[:-1], control_lines)             # the rest is what a repair without it writes
        self.assertEqual((self.p.runs / "r2" / "run.json").read_bytes(), control_r2)

    # a run that needs fixing (same session, later than r1) and whose row cannot be re-made
    def test_route_not_object(self):
        self.check(_record("bad", 3, route="x"))

    def test_route_list(self):
        self.check(_record("bad", 3, route=[1]))

    def test_result_not_object(self):
        self.check(_record("bad", 3, result="x"))

    def test_subagent_switches_not_object(self):
        self.check(_record("bad", 3, subagent_switches="x"))

    def test_attempt_without_seconds(self):
        rec = _record("bad", 3)
        del rec["attempts"][0]["seconds"]
        self.check(rec)

    def test_cost_but_no_agent(self):
        rec = _record("bad", 3)
        rec["attempts"].append({"ae_usd": 0.5, "seconds": 1})
        self.check(rec)

    def test_model_int(self):
        self.check(_with_attempt("bad", 3, model=5))

    def test_model_list(self):
        self.check(_with_attempt("bad", 3, model=["gpt-5"]))

    def test_model_object(self):
        self.check(_with_attempt("bad", 3, model={"a": 1}))

    def test_token_count_infinite(self):
        text = json.dumps(_record("bad", 3)).replace('"input_tokens": 300', '"input_tokens": 1e400')
        self.assertIn("1e400", text)
        self.check(text.encode("utf-8"))

    def test_deeply_nested_json(self):
        self.check(b"[" * 200000 + b"]" * 200000)
