"""#1057: one non-object JSON line must not hide the rest of the ledger."""
import io
import json
from contextlib import redirect_stderr, redirect_stdout

from ccx import ledger, ui
from ccx.config import Paths
from test_ccx import Env, FAKES


class TestLedgerLines(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.run = {"run_id": "r1", "to": "codex", "start_tier": "T1", "usage": {"input": 5}}
        self.event = {"type": "verify", "run_id": "r1", "ok": True}

    def write_rows(self, *middle):
        lines = [json.dumps(self.run), *middle, json.dumps(self.event)]
        self.p.ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def check_rows(self):
        before = self.p.ledger.read_bytes()
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
            rows = ledger.rows(self.p)
        self.assertEqual(rows, [dict(self.run, quota_units=5), self.event])
        self.assertEqual(self.p.ledger.read_bytes(), before)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")

    def test_non_object(self):
        for bad in ("[]", "3", "null", '"x"', "true", "1.5"):
            with self.subTest(line=bad):
                self.write_rows(bad)
                self.check_rows()

    def test_normal(self):
        self.write_rows()
        self.check_rows()
        self.assertEqual(ledger.repair(self.p)["unreadable_lines"], 0)

    def test_stats(self):
        self.write_rows('"private-marker"', '{"private-marker":')
        result = self.ccx("stats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("codex", result.stdout)
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_repair_count_without_fixes(self):
        self.write_rows('"private-marker"', '{"private-marker":')
        before = self.p.ledger.read_bytes()
        for args in ((), ("--apply",)):
            result = self.ccx("repair", *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertNotIn("private-marker", result.stdout)
            self.assertEqual(json.loads(result.stdout)["unreadable_lines"], 2)
            self.assertEqual(self.p.ledger.read_bytes(), before)

    def test_doctor_only_warns_for_unreadable_lines(self):
        env = {f"CCX_{agent.upper()}_BIN": str(FAKES / f"fake_{agent}.py")
               for agent in ("claude", "codex", "gemini", "dsh")}
        env["CCX_ZSTD_DECODER"] = "none"
        self.write_rows()
        healthy = self.ccx("doctor", env=env)
        self.assertIn("subscription quota", healthy.stdout)
        self.assertNotRegex(healthy.stdout, r"(?m)^ledger\s")
        self.write_rows('"private-marker"', '{"private-marker":')
        before = self.p.ledger.read_bytes()
        damaged = self.ccx("doctor", env=env)
        self.assertEqual(damaged.returncode, healthy.returncode)
        self.assertNotIn("private-marker", damaged.stdout + damaged.stderr)
        warnings = [line.split() for line in damaged.stdout.splitlines() if line.startswith("ledger ")]
        self.assertEqual(warnings, ["ledger WARN unreadable lines: 2 (left unchanged)".split()])
        self.assertEqual(self.p.ledger.read_bytes(), before)

    def test_repair_preserves_non_object(self):
        for ts in (1, 2):
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
                       "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": ts * 100}}
            record = {"run_id": folder.name, "ts": ts, "to": "codex", "attempts": [attempt]}
            (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")
        bad = '  [ "private-marker" ]  '
        self.write_rows(bad, '{"run_id":"r2"}')
        with redirect_stderr(io.StringIO()) as err:
            result = ledger.repair(self.p, apply=True)
        self.assertEqual(result["runs_fixed"], 1)
        self.assertEqual(result["unreadable_lines"], 1)
        self.assertNotIn("private-marker", json.dumps(result))
        self.assertEqual(err.getvalue(), "")
        lines = self.p.ledger.read_bytes().splitlines()
        self.assertEqual(lines[1], bad.encode())
        self.assertEqual(json.loads(lines[2])["usage"]["input"], 100)

    def test_ui_verdict_filter(self):
        self.write_rows('["verify"]', '"verify"')
        reader = ui.Reader(self.p)
        self.assertEqual(reader.lines(self.p.ledger, ui._verdict_rows, {}), {"r1": self.event})
        self.assertEqual(reader.lines(self.p.ledger, ui._fold_rows, []), [self.run, self.event])
