"""A receipt whose check failed is not `ok`: a reader who looks at nothing else must not take it as done. The record and
the exit code keep what they had. Fake CLIs only."""
import json
import unittest

from ccx import assessment, leadview, ui
from ccx.receipt import compact, human_summary
from test_ccx import Env

FAIL = 'python -c "raise SystemExit(1)"'


def rec(**kw):
    return {"run_id": "r", "to": "codex", "tier": "T1", "cwd": ".", "attempts": [], "ok": True, "state": "finished",
            "kind": "ok", "result": {"status": "done", "summary": "x"}, **kw}


class TestReceiptOk(unittest.TestCase):
    def test_what_is_not_ok(self):
        failed = {"cmd": "c", "passed": False, "exit": 1}
        for name, record, want in (
                ("passed", rec(check={**failed, "passed": True, "exit": 0}), True),
                ("no check", rec(), True),
                ("part done", rec(result={"status": "partial"}), True),                    # said by `status`
                ("check failed", rec(kind="check_failed", check=failed), False),
                ("old failures only", rec(kind="check_baseline_failed", check=failed), False),
                ("check failed, another kind", rec(check=failed), False),
                ("said failed", rec(result={"status": "failed"}), False),
                ("its environment", rec(kind="env"), False),
                ("not ok", rec(ok=False), False)):
            with self.subTest(name):
                self.assertIs(assessment.receipt_ok(record), want)
                self.assertIs(compact(record)["ok"], want)
                self.assertIs(leadview.with_headline(record)["ok"], want)
                self.assertIs(ui._ok(record), want)
        self.assertIsNone(ui._ok({"state": "running", "kind": None}))                      # not known yet

    def test_the_next_step_is_told_about_the_check(self):
        record = rec(kind="check_failed", check={"cmd": "c", "passed": False, "exit": 1})
        why = assessment.why_stop(assessment.assess(record), ok=assessment.receipt_ok(record))
        self.assertIn("check", why)
        self.assertEqual(why, assessment.why_stop(assessment.assess(record), ok=True))     # its words are as before


class TestCommand(Env):
    def test_run_and_show(self):
        r = self.ccx("run", "--from", "user", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read",
                     "--no-ab", "--no-escalate", "--no-fallback", "--review", "off", "--check", FAIL, "Read the parser")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)                             # as before
        out = json.loads(r.stdout)
        self.assertEqual((out["headline"], out["ok"], out["kind"]), ("CHECK_FAILED", False, "check_failed"))
        self.assertNotIn("ok=true", out["recap"])
        for args in ((), ("--full",)):
            shown = json.JSONDecoder().raw_decode(self.ccx("show", out["run_id"], *args).stdout)[0]   # text follows it
            self.assertIs(shown["ok"], False)
        stored = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertIs(stored["ok"], True)                                                  # the sub-agent ended well
        self.assertIn("done (outcome=check_failed)", " ".join(human_summary(stored, compact(stored))))
