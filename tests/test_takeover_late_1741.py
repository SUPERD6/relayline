"""#1741: when the takeover check runs out of time (its own step limit, or the hook's limit while it reads), the
session start says so in one line with the read-only command to look, instead of saying nothing, which reads as
nothing to take over. Synthetic records, isolated homes and hub; no real CLI is started."""
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from test_takeover import Base as ClaudeCodexBase, ROOT, WORK, QUOTA_CODEX, QUOTA_CLAUDE, TOOL, claude_lines, codex_lines
import test_start_notice_610 as sn
from test_ccx import Env

LATE = "this start did not finish checking"


class Late(ClaudeCodexBase):
    ccx_entrypoint = Env.ccx_entrypoint                 # the usual start: this file sets its own step limit (#1749
                                                        # gives test_takeover a start that fixes it at 30 s)
    def patched(self, code):
        import hashlib                                  # one folder per patch: a cached .pyc of the same size and
        support = Path(self.tmp.name) / ("late-" + hashlib.sha1(code.encode()).hexdigest()[:8])   # second is reused
        support.mkdir(exist_ok=True)
        (support / "sitecustomize.py").write_text(f"import sys, time\nsys.path.insert(0, {str(ROOT)!r})\n" + code,
                                                  encoding="utf-8")
        before = self.env.get("PYTHONPATH") or os.environ.get("PYTHONPATH") or ""
        return {**self.env, "PYTHONPATH": os.pathsep.join(x for x in (str(support), before) if x)}   # kept, not replaced

    def no_time(self):
        """The step's own limit already past when it starts: every reader is late."""
        return self.patched("import ccx.takeover as t\nt.STEP_S = -1.0\n")

    def in_time(self):
        """Time enough even on a busy test machine (#1737), for the cases that must finish."""
        return {**self.patched("import ccx.takeover as t\nt.STEP_S = 30.0\n"), "CCX_HOOK_TIMEOUT_S": "60"}


class TestStepLimit(Late):
    def test_a_late_check_is_one_line_with_the_command(self):
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        out = self.delta("claude", env=self.no_time())
        self.assertIn(LATE, out)
        self.assertIn("`ccx handoff --from-transcript codex --to claude --print`", out)   # whole, ready to run
        self.assertNotIn("<", out)                                     # no placeholder: `<` is a shell redirect
        self.assertNotIn("codex|", out)                                 # never a shell pipe
        self.assertNotIn("--from-transcript claude", out)              # no session id: that would read this one
        self.assertNotIn("codex's session", out)                       # not read, so not told as found
        errors = (self.hub / "ccx" / "hook-errors.jsonl").read_text(encoding="utf-8")
        self.assertIn('"step": "takeover notice"', errors)            # counted, for `ccx doctor`
        self.assertFalse(any(self.hub.rglob("takeover-seen.json")))    # nothing marked shown
        self.assertIn("codex's session", self.delta("claude", env=self.in_time()))   # in time later: told as usual

    def test_own_earlier_conversation_command_reads_that_one_not_this(self):
        old = claude_lines(*TOOL, QUOTA_CLAUDE)                         # asks "fix the parser and add tests"
        self.claude(old)
        now = "cur-conversation-0001"
        self.claude(claude_lines(ask="what is the weather", uuid="u-9"), age=5, sid=now)   # this one, the newest
        out = self.delta("claude", hook={"source": "startup", "session_id": now}, env=self.no_time())
        self.assertIn(LATE, out)
        cmd = re.search(r"`(ccx handoff --from-transcript claude [^`]*)`", out)
        self.assertIsNotNone(cmd, out)
        self.assertIn(f"--skip-session {now}", cmd.group(1))
        r = self.ccx(*shlex.split(cmd.group(1))[1:])                   # run as given
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("fix the parser", r.stdout)                       # the earlier conversation
        self.assertNotIn("weather", r.stdout)
        plain = self.ccx("handoff", "--from-transcript", "claude", "--to", "claude", "--print")
        self.assertIn("weather", plain.stdout)                          # without it, the newest: this one

    def test_in_time_says_nothing_extra(self):
        self.assertNotIn(LATE, self.delta("claude", env=self.in_time()))

    def test_a_continuing_conversation_says_nothing_late(self):
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        for source in ("resume", "compact"):
            self.assertNotIn(LATE, self.delta("claude", hook={"source": source, "session_id": "s"}, env=self.no_time()))

    def test_switched_off_says_nothing_late(self):
        self.assertEqual(self.ccx("config", "set", "hooks.takeover", "false").returncode, 0)
        self.assertNotIn(LATE, self.delta("claude", env=self.no_time()))

    def test_a_handoff_for_me_covers_it(self):
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        self.assertEqual(self.ccx("handoff", "--by", "codex", "--to", "claude", "parser half done").returncode, 0)
        out = self.delta("claude", env=self.no_time())
        self.assertIn("parser half done", out)
        self.assertNotIn(LATE, out)


class TestHookLimit(Late):
    def cut_off(self, stdin=""):
        env = self.patched(
            "import ccx.agents.takeover_codex as m\n"
            "m.READER = m.READER.__class__(find=m.READER.find, read=lambda *a: time.sleep(60),\n"
            "                              parent_env=m.READER.parent_env)\n")
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd))
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", "claude"],
                           cwd=self.work, env={**env, "CCX_HOOK_TIMEOUT_S": "5"}, capture_output=True, text=True,
                           input=stdin, encoding="utf-8", timeout=40)
        self.assertLess(time.monotonic() - t0, 30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("codex's session", r.stdout)
        return r.stdout

    def test_a_hook_cut_off_while_reading_still_says_it_did_not_finish(self):
        self.assertIn(LATE, self.cut_off())

    def test_a_continuing_conversation_cut_off_says_nothing_late(self):
        self.assertNotIn(LATE, self.cut_off(json.dumps({"source": "resume", "session_id": "s"})))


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
        self.assertIn("`ccx handoff --from-transcript antigravity --skip-session conv-late --to antigravity --print`",
                      text)                                             # its own earlier one, past this conversation
