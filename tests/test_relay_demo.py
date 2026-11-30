"""#622: the manual-trigger relay demo script builds a repo and prints commands that still work. Fake CLIs only."""
import json
import subprocess
import sys
from pathlib import Path

from test_ccx import Env, FAKES

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "demo" / "relay_manual_demo.py"
CCX = Path(__file__).resolve().parents[1] / "ccx.py"


class TestRelayDemo(Env):
    def setUp(self):
        super().setUp()
        self.env.update(CCX_CODEX_BIN=str(FAKES / "fake_relay.py"), CCX_CLAUDE_BIN=str(FAKES / "fake_relay.py"))
        self.demo = self.work / "demo"

    def run_py(self, argv, cwd=None, env=None):
        return subprocess.run([sys.executable, *argv], cwd=cwd or self.work, env=env or self.env,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)

    def setup_demo(self, source="claude"):
        r = self.run_py([str(SCRIPT), "setup", "--json", "--source", source, str(self.demo)])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return json.loads(r.stdout)

    def ccx_cmd(self, plan, argv, packet=None):
        """Run a printed command (argv after 'python ccx.py'), with the demo's own hub and config."""
        argv = [packet if a == "PACKET_ID" else a for a in argv]
        return self.run_py([str(CCX), *argv], env={**self.env, **plan["env"]})

    def test_setup_builds_failing_repo_with_isolated_env(self):
        plan = self.setup_demo()
        repo = Path(plan["repo"])
        self.assertTrue((repo / ".git").is_dir())
        self.assertEqual(Path(plan["env"]["CCX_HUB"]).parent.resolve(), self.demo.resolve())      # not the real hub
        self.assertEqual(Path(plan["env"]["CCX_CONFIG"]).parent.resolve(), self.demo.resolve())
        self.assertNotEqual(plan["env"]["CCX_HUB"], self.env["CCX_HUB"])
        self.assertNotIn("CLAUDE_CONFIG_DIR", plan["env"])                    # the CLIs' own login is left alone
        self.assertNotIn("CODEX_HOME", plan["env"])
        bad = self.run_py(["check_calc.py"], cwd=repo)
        self.assertNotEqual(bad.returncode, 0)                                # the check fails first, on purpose
        self.assertIn("expected 5", bad.stderr)
        self.assertEqual(self.run_py([str(SCRIPT), "setup", "--json", str(self.demo)]).returncode, 2)  # never reuse

    def test_text_output_says_manual_and_prints_every_step(self):
        r = self.run_py([str(SCRIPT), "setup", str(self.demo)])
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("MANUAL TRIGGER", out)
        for needle in ("relay capture", "relay continue PACKET_ID", "--launch", "ledger", "CCX_HUB", "$env:CCX_HUB"):
            self.assertIn(needle, out)

    def _walk(self, source):
        plan = self.setup_demo(source)
        repo = Path(plan["repo"])
        cap = self.ccx_cmd(plan, plan["capture"])
        self.assertEqual(cap.returncode, 0, cap.stderr + cap.stdout)
        packet = json.loads(cap.stdout)["packet"]
        prev = self.ccx_cmd(plan, plan["preview"], packet)                    # preview: no model started
        self.assertEqual(prev.returncode, 0, prev.stderr + prev.stdout)
        prepared = json.loads(prev.stdout)
        self.assertEqual((prepared["state"], prepared["to"]), ("prepared", plan["target"]))
        self.assertFalse((repo / "relay-fake-call.json").exists())
        self.assertIn("OLD_LEAD_NOTES.md", prev.stdout)                        # real workspace evidence in the packet
        launch = self.ccx_cmd(plan, plan["launch"], packet)
        # ccx exits 2 when the user's own check fails (the fake lead leaves the bug in place)
        self.assertEqual(launch.returncode, 2, launch.stderr + launch.stdout)
        rec = json.loads(launch.stdout)
        self.assertEqual(rec["state"], "exited")
        # needs `python` on PATH (the demo check is the literal `python check_calc.py`)
        # the fake lead does not fix calc.py, so ccx's own check run must say fail: it judges the workspace
        self.assertEqual(rec["verification"], "fail")
        self.assertNotEqual(rec["check_result"]["exit"], 0)
        self.assertTrue((repo / "relay-fake-call.json").exists())
        led = self.run_py([str(SCRIPT), "ledger", str(self.demo)])
        self.assertEqual(led.returncode, 0, led.stderr)
        rows = [json.loads(x) for x in led.stdout.splitlines()]
        self.assertEqual(sorted(r["side"] for r in rows), ["new", "old"])
        self.assertEqual({r["agent"] for r in rows if r["side"] == "old"}, {plan["source"]})
        self.assertEqual({r["agent"] for r in rows if r["side"] == "new"}, {plan["target"]})

    def test_claude_to_codex_commands_run(self):
        self._walk("claude")

    def test_codex_to_claude_commands_run(self):
        self._walk("codex")

    def test_ledger_without_rows_exits_nonzero(self):
        self.setup_demo()
        self.assertEqual(self.run_py([str(SCRIPT), "ledger", str(self.demo)]).returncode, 1)
