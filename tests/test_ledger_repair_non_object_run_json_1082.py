"""#1082: `repair` skips a run.json that is valid JSON but not an object; the other runs are still counted."""
import json

from ccx import ledger_repair
from ccx.config import Paths
from test_ccx import Env


class TestRepairNonObjectRunJson(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        for ts in (1, 2):                 # same session twice: r2 reports a running total and gets re-counted
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
                       "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": ts * 100}}
            record = {"run_id": folder.name, "ts": ts, "to": "codex", "attempts": [attempt]}
            (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")
        rows = [{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                {"run_id": "r2", "to": "codex", "usage": {"input": 200}}]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")

    def add_bad(self, name, text):
        folder = self.p.runs / name
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(text, encoding="utf-8")
        return folder / "run.json"

    def test_non_object_run_json_is_skipped(self):
        good = ledger_repair.repair(self.p, apply=False)
        bads = {f"bad{i}": self.add_bad(f"bad{i}", text)
                for i, text in enumerate(["[]", "3", '"text"', "null", "[1, 2]", "true"])}
        before = {n: f.read_bytes() for n, f in bads.items()}
        for apply in (False, True):
            with self.subTest(apply=apply):
                out = ledger_repair.repair(self.p, apply=apply)
                self.assertEqual(out["applied"], apply)        # --apply really rewrote, not a silent preview
                self.assertEqual(out["runs_fixed"], good["runs_fixed"])
                self.assertEqual(out["runs"], good["runs"])
                self.assertEqual({n: f.read_bytes() for n, f in bads.items()}, before)
        self.assertEqual(good["runs_fixed"], 1)
