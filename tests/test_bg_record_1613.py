"""The detached half of --bg that ends before its run started leaves a finished record, so that `ccx show ID --wait` in
another call says why at once (#1613)."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

from ccx.commands import delegation
from ccx.config import Paths
from test_adapters import AdapterEnv

NO_KEY = {"DEEPSEEK_API_KEY": ""}
RUN = ("run", "--new", "--from", "claude", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "--bg")


class TestBgRecord(AdapterEnv):
    def show(self, rid):
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "show", rid, "--wait"], cwd=self.work, env=self.env,
                           capture_output=True, encoding="utf-8", timeout=60)
        return json.loads(r.stdout)

    def refused(self, out, word, calls=0):
        self.assertEqual((out["kind"], out["ok"]), ("refused", False), out)
        self.assertIn(word, json.dumps(out))
        self.assertIn("bg.log", json.dumps(out))
        self.assertEqual(len(self.calls()), calls)                  # nobody was paid

    def test_refused_after_its_first_files(self):
        rid = json.loads(self.ccx(*RUN, "look at a.py", env=NO_KEY).stdout)["run_id"]
        self.refused(self.show(rid), "DEEPSEEK_API_KEY")

    def test_refused_before_any_file(self):
        rid = json.loads(self.ccx("run", "--from", "claude", "--to", "claude", "--model", "sonnet", "--effort", "low",
                                  "--fork", "--bg", "implement x").stdout)["run_id"]
        self.refused(self.show(rid), "--fork")

    def test_waiting_in_the_same_call_still_shows_the_log(self):
        r = self.ccx(*RUN, "--wait", "90", "look at a.py", env=NO_KEY)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["state"], out["ok"]), (2, "failed", False), out)
        self.assertIn("the background ccx process ended before the run started", out["error"])
        self.assertIn("DEEPSEEK_API_KEY", out["error"])
        self.assertIn("DEEPSEEK_API_KEY", out["log_tail"])
        self.assertNotEqual(out["exit"], 0)
        self.assertTrue(out["log"].endswith("bg.log"))

    def test_a_resume_too(self):
        first = json.loads(self.ccx(*RUN[:-1], "look at a.py", env={"DEEPSEEK_API_KEY": "test-key"}).stdout)["run_id"]
        n = len(self.calls())
        self.assertGreater(n, 0)
        rid = json.loads(self.ccx("resume", first, "--from", "claude", "--bg", "go on", env=NO_KEY).stdout)["run_id"]
        self.refused(self.show(rid), "DEEPSEEK_API_KEY", calls=n)

    def folder(self):
        p = Paths(self.hub)
        d = p.runs / "20260101-000000-bg"
        d.mkdir(parents=True)
        (d / "bg.log").write_text("", encoding="utf-8")
        return p, d, SimpleNamespace(caller="claude", to="codex", tier="T1", cwd=str(self.work), label="")

    def test_a_crash_is_named_and_passed_on(self):
        p, d, a = self.folder()
        with self.assertRaises(KeyError), delegation._background_ended(p, a, d.name):
            raise KeyError("rung")
        self.assertIn("KeyError: 'rung'", json.loads((d / "run.json").read_text(encoding="utf-8"))["error"])

    def test_a_run_with_its_record_is_left_alone(self):
        p, d, a = self.folder()
        with self.assertRaises(ValueError), delegation._background_ended(p, a, d.name):
            (d / "run.json").write_text("{}", encoding="utf-8")
            raise ValueError("later")
        self.assertEqual(os.listdir(d).count("run.json"), 1)
        self.assertEqual((d / "run.json").read_text(encoding="utf-8"), "{}")
