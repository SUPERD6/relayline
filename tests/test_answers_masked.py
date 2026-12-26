"""What a job hands back to the AI that asked for it is shown with secrets masked, as over MCP; the record keeps it as it was."""
import copy
import json
import sys
from pathlib import Path

from ccx import receipt, wake
from ccx.config import paths
from test_ccx import Env

KEY = "sk-" + "a1B2c3D4" * 5
SAID = f"It works; the server takes {KEY} here."
COMMIT = "0123456789abcdef" * 2 + "01234567"


class TestAnswers(Env):
    def record(self, rid):
        return json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8"))

    def go(self, *args, code=0, **env):
        r = self.ccx(*args, env={"FAKE_SUMMARY": SAID, **env})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertIn("It works; the server takes", r.stdout)
        return r.stdout

    def test_run_show_and_go_on(self):
        rid = json.loads(self.go("run", "--to", "codex", "--mode", "read", "--review", "off", "How does it work?"))["run_id"]
        self.assertEqual(self.record(rid)["result"]["summary"], SAID)
        self.go("show", rid)
        self.go("show", rid, "--wait", "1")
        self.go("show", rid, "--any")
        self.go("resume", rid, "Say it again")
        self.assertIn(KEY, self.ccx("show", rid, "--full").stdout)              # the record, as it is
        self.assertNotIn(KEY, wake.final_line(paths(), rid))

    def test_ask_and_batch(self):
        self.go("ask", "--to", "codex", "How does it work?")
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"brief": "How does it work?", "to": "codex", "tier": "T1", "mode": "read", "label": x, "review": "off"} for x in "ab"]}), encoding="utf-8")
        self.go("batch", str(plan))

    def test_way(self):
        self.go("way", "build-review", "make a.py", FAKE_WRITE="a.py=x = 1")
        self.assertNotIn(KEY[8:], self.ccx("verify", "--list").stdout)

    def test_the_list_keeps_what_was_said(self):
        """The piece of the list has the words as they were; what the list prints does not."""
        self.ccx("q", "add", "look", "--brief", "How does it work?", "--mode", "read", "--to", "codex")
        r = self.ccx("q", "run", env={"FAKE_SUMMARY": SAID})
        self.assertEqual(json.loads(r.stdout)["results"][0]["status"], "done")
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertIn(KEY, self.ccx("q", "ls", "--long").stdout)

    def test_a_check_that_failed_shows_the_end_of_what_it_printed(self):
        (self.work / "t.py").write_text(f"print('{KEY}')\nraise SystemExit(3)\n", encoding="utf-8")
        cmd = f'"{Path(sys.executable).as_posix()}" t.py'
        r = self.ccx("run", "--to", "codex", "--mode", "write", "--review", "off", "--no-escalate", "--check", cmd, "Change it",
                     env={"FAKE_WRITE": "a.py=x = 1"})
        out = json.loads(r.stdout)
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertNotIn("--full", r.stdout)
        shown = json.loads(self.ccx("show", out["run_id"]).stdout)
        self.assertIn("[redacted]", shown["check"]["tail"])
        self.assertNotIn(KEY[8:], json.dumps(shown))


def test_every_text_of_a_receipt():
    """Whatever field it is in, and where a text is cut; a commit's number and the record stay."""
    rec = {"run_id": "r", "to": "codex", "tier": "T1", "ok": False, "state": "finished", "kind": "review_failed", "cwd": "", "attempts": [],
           "result": {"status": "done", "summary": f"at {COMMIT}", "verification": SAID, "open_questions": [SAID], "next_step": SAID},
           "review": {"verdict": "issues", "by": "claude", "issues": ["x" * 265 + " " + KEY]},
           "check": {"cmd": f"x --password {KEY}", "passed": True, "exit": 0}, "quota_no_switch": {"from": "codex", "why": SAID}}
    was = copy.deepcopy(rec)
    out = receipt.compact(rec)
    said = json.dumps(out) + receipt.recap(rec, out) + "\n".join(receipt.human_summary(rec, out))
    assert KEY[:20] not in said and COMMIT in said
    assert rec == was


def test_a_command_that_lost_a_word_says_so():
    rec = {"run_id": "r", "to": "codex", "tier": "T1", "ok": False, "state": "finished", "kind": "error", "cwd": "", "attempts": [],
           "stopped_midway": {"agent": "codex", "exit": 1, "to": "claude", "command": f"ccx run --to claude --check 'x --password {KEY}'"}}
    out = receipt.compact(rec)
    assert KEY not in out["next"] and "put back what `next` has as [redacted]" in out["hint"]
    rec["stopped_midway"]["command"] = "ccx run --to claude"
    assert "put back" not in receipt.compact(rec)["hint"]
