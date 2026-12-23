"""#1057: one non-object JSON line must not hide the rest of the ledger."""
import io
import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout

from ccx import ledger, ledger_repair, ui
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
        self.assertEqual(ledger_repair.repair(self.p)["unreadable_lines"], 0)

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

    def run_doctor(self):
        env = {f"CCX_{agent.upper()}_BIN": str(FAKES / f"fake_{agent}.py")
               for agent in ("claude", "codex", "gemini", "dsh")}
        env["CCX_ZSTD_DECODER"] = "none"
        env["PYTHONINTMAXSTRDIGITS"] = "4300"
        result = self.ccx("doctor", env=env)
        self.assertIn("subscription quota", result.stdout)
        failures = re.findall(r"^(.+?)  +FAIL\s", result.stdout, re.MULTILINE)
        self.assertEqual(result.returncode, int(bool(failures)), result.stderr)
        return result, failures

    def test_doctor_only_warns_for_unreadable_lines(self):
        self.write_rows()
        healthy, healthy_failures = self.run_doctor()
        self.assertIn("subscription quota", healthy.stdout)
        self.assertNotRegex(healthy.stdout, r"(?m)^ledger\s")
        self.write_rows('"private-marker"', '{"private-marker":')
        before = self.p.ledger.read_bytes()
        damaged, damaged_failures = self.run_doctor()
        self.assertEqual(damaged_failures, healthy_failures)
        self.assertEqual(damaged.returncode, healthy.returncode)
        self.assertNotIn("private-marker", damaged.stdout + damaged.stderr)
        warnings = [line.split() for line in damaged.stdout.splitlines() if line.startswith("ledger ")]
        self.assertEqual(warnings, ["ledger WARN unreadable lines: 2 (left unchanged)".split()])
        self.assertEqual(self.p.ledger.read_bytes(), before)

    def test_long_integer(self):
        self.addCleanup(sys.set_int_max_str_digits, sys.get_int_max_str_digits())
        sys.set_int_max_str_digits(4300)
        digits = "9" * 5000
        self.write_rows('{"a": ' + digits + '}')
        self.check_rows()
        self.assertEqual(ledger.unreadable_lines(self.p), 1)
        repair = self.ccx("repair", env={"PYTHONINTMAXSTRDIGITS": "4300"})
        self.assertEqual(repair.returncode, 0, repair.stderr)
        self.assertEqual(json.loads(repair.stdout)["unreadable_lines"], 1)
        doctor, failures = self.run_doctor()
        self.assertRegex(doctor.stdout, r"(?m)^ledger\s+WARN\s+unreadable lines: 1 ")
        self.assertNotIn(digits, doctor.stdout + doctor.stderr + repair.stdout + repair.stderr)
        self.write_rows("{")
        _, other_failures = self.run_doctor()
        self.assertEqual(failures, other_failures)

    def test_blank_lines(self):
        for middle in ((), ("", " \t ")):
            with self.subTest(middle=middle):
                self.write_rows(*middle)
                if not middle:
                    with self.p.ledger.open("a", encoding="utf-8") as f:
                        f.write("\n")
                self.check_rows()
                self.assertEqual(ledger.unreadable_lines(self.p), 0)
                self.assertEqual(ledger_repair.repair(self.p)["unreadable_lines"], 0)
                doctor, _ = self.run_doctor()
                self.assertNotRegex(doctor.stdout, r"(?m)^ledger\s")

    def test_unreadable_file_does_not_fail_count_only_paths(self):
        self.p.ledger.mkdir()
        for args in ((), ("--apply",)):         # a dry run, and --apply with nothing to fix: neither read the ledger before
            with self.subTest(args=args):
                result = self.ccx("repair", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["unreadable_lines"], 0)

    def test_unreadable_file_still_fails_real_rewrite(self):
        self.write_runs_to_repair()
        self.write_rows('{"run_id":"r2"}')
        self.p.ledger.unlink()
        self.p.ledger.mkdir()
        with self.assertRaises(OSError):         # the rewrite path is unchanged: it needs the ledger
            ledger_repair.repair(self.p, apply=True)

    def write_runs_to_repair(self):
        for ts in (1, 2):
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
                       "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": ts * 100}}
            record = {"run_id": folder.name, "ts": ts, "to": "codex", "attempts": [attempt]}
            (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")

    def test_repair_preserves_blank_lines(self):
        self.write_runs_to_repair()
        self.write_rows("", " \t ", '{"run_id":"r2"}')
        result = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(result["runs_fixed"], 1)
        self.assertEqual(result["unreadable_lines"], 0)
        self.assertEqual(self.p.ledger.read_bytes().splitlines()[1:3], [b"", b" \t "])

    def test_repair_preserves_non_object(self):
        self.write_runs_to_repair()
        bad = '  [ "private-marker" ]  '
        self.write_rows(bad, '{"run_id":"r2"}')
        with redirect_stderr(io.StringIO()) as err:
            result = ledger_repair.repair(self.p, apply=True)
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
        rows = reader.records(self.p.ledger, ledger.read_row)
        self.assertEqual(ledger.last_verdicts(rows), {"r1": self.event})
        self.assertEqual(rows, [self.run, self.event])
        self.assertEqual(reader.skipped, {self.p.ledger: 2})
