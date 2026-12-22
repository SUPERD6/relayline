"""#1737: when the takeover check runs out of time (its own step limit, or the hook's limit while it reads), the
session start says so in one line with the read-only command to look, instead of saying nothing, which reads as
nothing to take over. Synthetic records, isolated homes and hub; no real CLI is started."""
import json
import subprocess
import sys
import time
from pathlib import Path

from test_takeover import Base as ClaudeCodexBase, ROOT, WORK, QUOTA_CODEX, codex_lines
import test_start_notice_610 as sn

LATE = "this start did not finish checking"


class Late(ClaudeCodexBase):
    def patched(self, code):
        support = Path(self.tmp.name) / "late-support"
        support.mkdir(exist_ok=True)
        (support / "sitecustomize.py").write_text(f"import sys, time\nsys.path.insert(0, {str(ROOT)!r})\n" + code,
                                                  encoding="utf-8")
        return {**self.env, "PYTHONPATH": str(support)}

    def no_time(self):
        """The step's own limit already past when it starts: every reader is late."""
        return self.patched("import ccx.takeover as t\nt.STEP_S = -1.0\n")


class TestStepLimit(Late):
    def test_a_late_check_is_one_line_with_the_command(self):
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        out = self.delta("claude", env=self.no_time())
        self.assertIn(LATE, out)
        self.assertIn("--to claude --print", out)
        self.assertIn("--from-transcript ", out)
        self.assertNotIn("codex's session", out)                       # not read, so not told as found
        errors = (self.hub / "ccx" / "hook-errors.jsonl").read_text(encoding="utf-8")
        self.assertIn('"step": "takeover notice"', errors)            # counted, for `ccx doctor`
        self.assertFalse(any(self.hub.rglob("takeover-seen.json")))    # nothing marked shown
        self.assertIn("codex's session", self.delta("claude"))         # in time later: told as usual

    def test_in_time_says_nothing_extra(self):
        self.assertNotIn(LATE, self.delta("claude"))

    def test_switched_off_or_outside_a_workspace_says_nothing_late(self):
        self.assertEqual(self.ccx("config", "set", "hooks.takeover", "false").returncode, 0)
        self.assertNotIn(LATE, self.delta("claude", env=self.no_time()))

    def test_a_handoff_for_me_covers_it(self):
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "claude", "parser half done").returncode, 0)
        out = self.delta("claude", env=self.no_time())
        self.assertIn("parser half done", out)
        self.assertNotIn(LATE, out)


class TestHookLimit(Late):
    def test_a_hook_cut_off_while_reading_still_says_it_did_not_finish(self):
        env = self.patched(
            "import ccx.agents.takeover_codex as m\n"
            "m.READER = m.READER.__class__(find=m.READER.find, read=lambda *a: time.sleep(60),\n"
            "                              parent_env=m.READER.parent_env)\n")
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", "claude"],
                           cwd=self.work, env={**env, "CCX_HOOK_TIMEOUT_S": "1"}, capture_output=True, text=True,
                           input="", encoding="utf-8", timeout=40)
        self.assertLess(time.monotonic() - t0, 30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(LATE, r.stdout)
        self.assertNotIn("codex's session", r.stdout)


class TestAntigravity(Late, sn.Base):
    def test_a_late_check_is_told_as_inject_steps(self):
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        hook = {"conversationId": "conv-late", "hookEventName": "SessionStart", "cwd": self.cwd,
                "workspacePaths": [self.cwd], "transcriptPath": "x"}
        r = self.ccx("mem", "delta", "--as", "antigravity", stdin=json.dumps(hook), env=self.no_time())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.told(r.stdout)
        self.assertIn(LATE, text)
        self.assertIn("--to antigravity --print", text)
