"""#1111: `repair` skips one run whose ledger row cannot be re-made (or whose run.json is nested too deeply to read);
the other runs are fixed as if it were not there, and the skipped run's file and ledger row stay as they were."""
import json
import shutil
import tempfile
from pathlib import Path

from ccx import ledger_repair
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

    def check(self, data, skipped=1):
        """The same as with no bad run at all (the numbers, and the other rows); the bad one is not touched."""
        good = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(good["runs_fixed"], 1)
        control = Path(tempfile.mkdtemp(prefix="ccx-1111-"))
        self.addCleanup(shutil.rmtree, control, True)
        control_hub = control / "hub"
        shutil.copytree(self.hub, control_hub)
        control_p = Paths(control_hub)
        ledger_repair.repair(control_p, apply=True)
        control_lines = control_p.ledger.read_text(encoding="utf-8").splitlines()
        control_r2 = (control_p.runs / "r2" / "run.json").read_bytes()
        f = self.add_bad(data)
        bad_bytes = f.read_bytes()
        bad_row = self.p.ledger.read_text(encoding="utf-8").splitlines()[-1]
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)        # --apply really rewrote, not a silent preview
                self.assertEqual(out["runs_fixed"], good["runs_fixed"])
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual(out["ae_before"], good["ae_before"])
                self.assertEqual(out["ae_after"], good["ae_after"])
                self.assertEqual(out.get("skipped_runs"), skipped)   # said, not silent (a file that cannot be read is not counted)
                self.assertNotIn("skipped_runs", good)          # and absent when nothing was skipped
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
        self.check(b"[" * 200000 + b"]" * 200000, skipped=None)

    def test_apply_without_a_ledger(self):
        """No ledger: the good run's run.json is written, the bad one (no row can be made for it) is not."""
        f = self.add_bad(_record("bad", 3, route="x"))
        bad_bytes = f.read_bytes()
        self.p.ledger.unlink()
        out = ledger_repair.repair(self.p, apply=True)
        self.assertTrue(out["applied"])
        self.assertEqual([r["run_id"] for r in out["runs"]], ["r2"])
        self.assertEqual(out["skipped_runs"], 1)
        self.assertEqual(f.read_bytes(), bad_bytes)
        self.assertIn("codex_total", json.loads((self.p.runs / "r2" / "run.json").read_text(encoding="utf-8"))["attempts"][0])

    def test_wrong_billing_config_is_not_a_bad_run(self):
        """A config the rows cannot be made with is not the run's fault: the preview goes on, `--apply` fails as before."""
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text('[billing]\nmode = "bogus"\n', encoding="utf-8", newline="")
        before = self.p.ledger.read_bytes()
        out = ledger_repair.repair(self.p, apply=False)
        self.assertEqual(out["runs_fixed"], 1)
        self.assertNotIn("skipped_runs", out)
        with self.assertRaises(ValueError):
            ledger_repair.repair(self.p, apply=True)
        self.assertEqual(self.p.ledger.read_bytes(), before)


class TestRepairSessionTotalPastABadRow(Env):
    """The session's running total: kept past a run only its row failed for, not past one whose usage could not be read."""

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.p.ledger.write_text("", encoding="utf-8")
        self.add("r1", 1, 100)
        self.add("r3", 3, 400)

    def add(self, run_id, n, total, **over):
        rec = _with_attempt(run_id, n, usage={"input_tokens": total})
        rec.update({k: v for k, v in over.items() if k != "model"})
        if "model" in over:
            rec["attempts"][0]["model"] = over["model"]
        folder = self.p.runs / run_id
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return folder / "run.json"

    def grown(self, run_id):
        rec = json.loads((self.p.runs / run_id / "run.json").read_text(encoding="utf-8"))
        return sum(rec["attempts"][0]["usage"].values())

    def test_row_failed_but_usage_fine(self):
        f = self.add("r2", 2, 300, route="x")             # the loop is fine, only its row cannot be made
        bad_bytes = f.read_bytes()
        out = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(out["skipped_runs"], 1)
        self.assertEqual(f.read_bytes(), bad_bytes)
        self.assertEqual(self.grown("r3"), 100)           # 400 - 300, not 400 - 100

    def test_usage_unreadable(self):
        f = self.add("r2", 2, 300, model=["gpt-5"])       # the loop itself raises: its totals are not trusted
        bad_bytes = f.read_bytes()
        out = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(out["skipped_runs"], 1)
        self.assertEqual(f.read_bytes(), bad_bytes)
        self.assertEqual(self.grown("r3"), 300)           # 400 - 100, as if r2 were not there
