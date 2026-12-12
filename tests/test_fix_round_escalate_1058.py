"""#1058: ccx's review fix round keeps the `--no-escalate` of the run it fixes (fake CLIs only)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


class TestFixRoundEscalate(Env):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        # passes before the task and after the first run, fails after the fix round: a new failure, so ccx may climb
        (self.work / "test_a.py").write_text("import a\nassert a.x < 100\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py", "test_a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def fix_round(self, *extra):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n",
               "FAKE_WRITE_RESUMED": f"{self.work / 'a.py'}=x = 3000\n", "FAKE_REVIEW": "issues,pass"}
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--review", "on", "--check", f'"{sys.executable}" -B test_a.py', *extra,
                     "change x to 2 in a.py", env=env)
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["review_round"], rec["check"]["passed"]), (1, False), rec)
        return rec

    def test_no_escalate_is_kept_by_the_fix_round(self):
        rec = self.fix_round("--no-escalate")
        self.assertEqual([a["rung"] for a in rec["attempts"]], ["codex:gpt-6-luna:low"])

    def test_config_auto_escalate_false_is_kept_by_the_fix_round(self):
        # #1068 (review of #1063): the same, when it is [defaults] auto_escalate = false and not the flag
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\nauto_escalate = false\n", encoding="utf-8")
        rec = self.fix_round()
        self.assertEqual([a["rung"] for a in rec["attempts"]], ["codex:gpt-6-luna:low"])

    def test_fix_round_still_escalates_without_the_flag(self):
        rec = self.fix_round()
        rungs = [a["rung"] for a in rec["attempts"]]
        self.assertEqual(len(rungs), 2, rungs)
        self.assertEqual(rungs[0], "codex:gpt-6-luna:low")
        self.assertNotEqual(rungs[1], rungs[0])


if __name__ == "__main__":
    unittest.main()
