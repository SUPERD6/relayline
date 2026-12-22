"""`mcp_handoff.py practice`: the MCP job tools with the pretend AIs that ship with ccx, over real stdio."""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from ccx import practice_ai
from test_mcp_jobs import SERVER, Client

ROOT = Path(__file__).resolve().parents[1]


class TestPractice(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp())
        self.folder = self.top / "practice 练习"
        # nothing of this machine may be used: a real program or key here would show in the answers
        self.env = {**os.environ, "CCX_HUB": str(self.top / "own-hub"), "CCX_CODEX_BIN": str(self.top / "real-codex"),
                    "ANTHROPIC_API_KEY": "real"}
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.assertFalse((self.top / "own-hub").exists())
        for _ in range(40):                                # Windows: a job that has just ended still holds its folder
            shutil.rmtree(self.top, ignore_errors=True)
            if not self.top.exists():
                break
            time.sleep(0.25)

    def argv(self, *flags):
        return [*SERVER, "practice", "--folder", str(self.folder), "--actor", "home-brain", *flags]

    def client(self, *flags):
        c = Client(self.argv(*flags), self.env)
        self.clients.append(c)
        return c

    def end(self, c, task, **more):
        out = c.call("run", task=task, **{"to": "codex", "mode": "write", **more})
        until = time.time() + 90
        while out["state"] == "running" and time.time() < until:
            out = c.call("show", id=out["id"], wait=40)
        return out

    def test_every_word_does_what_the_guide_says(self):
        c = self.client()
        for task, state, more in (
                ("add a file", "done", {}), ("practice: partial", "partial", {}), ("practice: blocked", "blocked", {}),
                ("practice: failed", "failed", {}), ("practice: issues", "done", {}),
                ("practice: issues-stay", "review found problems", {}), ("add a file", "check failed", {"check": "fails"}),
                ("add a file, now for claude", "done", {"to": "claude", "check": "passes"}), ("look at it", "done", {"mode": "read"})):
            with self.subTest(task, **more):
                out = self.end(c, task, **more)
                self.assertEqual(out["state"], state, out)
        out = self.end(c, "practice: no-quota", mode="read")
        self.assertEqual((out["state"], out.get("moved")), ("done", "codex -> claude"), out)

    def test_a_slow_one_can_be_followed_and_stopped(self):
        c = self.client()
        upto = c.call("show")["upto"]
        rid = c.call("run", task="practice: slow 60", to="codex")["id"]
        until = time.time() + 30
        while "last seen: ran pretend" not in (out := c.call("show", id=rid)).get("step", "") and time.time() < until:
            time.sleep(0.3)
        self.assertIn("codex is doing the task; last seen: ran pretend", out["step"])
        self.assertEqual(c.call("show", since=upto)["jobs"][0]["state"], "running")
        self.assertEqual(c.call("decide", id=rid, decision="stop")["state"], "stopped")

    def test_the_person_is_asked_and_agrees(self):
        c = self.client("--ask")
        ask = dict(task="add a file", to="codex", mode="write", request_id="r1")
        out = c.call("run", **ask)
        self.assertEqual(out["state"], "needs the person", out)
        self.assertIn("--agree", out["only_the_person"])
        waiting = c.begin("show", id=out["id"], wait=40)
        r = subprocess.run(self.argv("--agree"), env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(c.end(waiting)["state"], "not started")
        self.assertEqual(self.end(c, "add a file", request_id="r1")["id"], out["id"])
        again = self.client("--ask")                                       # a restart: the folder keeps what was done
        self.assertEqual(again.call("show", request_id="r1")["state"], "done")

    def test_a_folder_with_other_files_is_left_alone(self):
        self.folder.mkdir()
        (self.folder / "mine.txt").write_text("x", encoding="utf-8")
        r = subprocess.run(self.argv(), env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                           stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("new or empty folder", r.stderr)
        self.assertEqual([f.name for f in self.folder.iterdir()], ["mine.txt"])

    def test_no_other_ai_program_can_be_reached(self):
        out = self.client().call("run", task="look at it", to="gemini", mode="read")
        self.assertNotEqual(self.end_of(out)["state"], "done", out)

    def end_of(self, out):
        c = self.clients[-1]
        return c.call("show", id=out["id"], wait=40) if out["state"] == "running" else out

    def test_the_guide_names_every_word(self):
        for doc in ("mcp-jobs.md", "mcp-jobs.zh.md"):
            said = set(re.findall(r"`practice: ([a-z-]+)", (ROOT / "docs" / doc).read_text(encoding="utf-8")))
            self.assertEqual(said, set(practice_ai.WORDS), doc)


if __name__ == "__main__":
    unittest.main()
