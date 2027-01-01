"""`mcp_handoff.py practice`: the MCP job tools with the pretend AIs that ship with ccx, over real stdio."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ccx import practice_ai
from test_mcp_jobs import SERVER, Client

ROOT = Path(__file__).resolve().parents[1]


class TestPractice(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp())
        self.folder = self.top / "practice 练习"
        # what a person's machine may hold: programs on PATH, git hooks that call one, a signer, a repository in GIT_DIR
        home, self.reached = self.top / "home", self.top / "reached"
        (home / "hooks").mkdir(parents=True)
        (home / "bin").mkdir()
        names = ["claude", "codex", "gemini", "dsh", "agy"]
        for f in [home / "bin" / n for n in names] + [home / "hooks" / n for n in ("pre-commit", "post-commit", "post-checkout")]:
            f.write_text(f'#!/bin/sh\necho "$0" >> "{self.reached.as_posix()}"\n', encoding="utf-8", newline="\n")
            f.chmod(0o755)
        (home / ".gitconfig").write_text(f"[core]\n\thooksPath = {(home / 'hooks').as_posix()}\n[commit]\n\tgpgsign = true\n"
                                         "[gpg]\n\tprogram = no-such-signer\n", encoding="utf-8")
        self.own = self.top / "own"
        subprocess.run(["git", "init", "-q", str(self.own)], check=True)
        self.env = {**os.environ, "CCX_HUB": str(self.top / "own-hub"), "CCX_CODEX_BIN": str(self.top / "real-codex"),
                    "ANTHROPIC_API_KEY": "real", "HOME": str(home), "USERPROFILE": str(home), "GIT_DIR": str(self.own / ".git"),
                    "PATH": str(home / "bin") + os.pathsep + os.environ["PATH"]}
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.assertFalse((self.top / "own-hub").exists())
        self.assertFalse(self.reached.exists(), self.reached.read_text() if self.reached.exists() else "")
        self.assertFalse(list((self.own / ".git" / "refs" / "heads").iterdir()), "a commit in the person's own repository")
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
                ("add a file", "done", {}), ("add a file. practice: partial", "partial", {}),
                ("add a file. practice: blocked", "blocked", {}), ("add a file. practice: failed", "failed", {}),
                ("add a file. practice: issues", "done", {}), ("add a file. practice: issues-stay", "review found problems", {}),
                ("add a file", "check failed", {"check": "fails"}),
                ("add a file, now for claude", "done", {"to": "claude", "check": "passes"}), ("look at it", "done", {"mode": "read"})):
            with self.subTest(task, **more):
                out = self.end(c, task, **more)
                self.assertEqual(out["state"], state, out)
                self.assertEqual(bool(out.get("files")), more.get("mode") != "read" and state not in ("blocked", "failed"), out)
        out = self.end(c, "add a file. practice: no-quota")
        self.assertEqual((out["state"], out.get("moved"), out["review"]),        # nobody else was left to review it (#1796)
                         ("done", "codex -> claude", "pass (not independent: counts as not reviewed)"), out)
        self.assertNotIn("files", self.end(c, "look at it", to="claude", mode="read"))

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
        self.assertEqual(c.call("show", id=out["id"], wait=40)["state"], "needs the person")        # at once
        r = subprocess.run(self.argv("--agree"), env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(c.call("show", id=out["id"], wait=40)["state"], "not started")
        self.assertEqual(self.end(c, "add a file", request_id="r1")["id"], out["id"])
        again = self.client("--ask")                                       # a restart: the folder keeps what was done
        self.assertEqual(again.call("show", request_id="r1")["state"], "done")

    def test_a_job_that_was_agreed_to_and_cancelled_at_its_start_waits_no_longer(self):
        c = self.client("--ask")
        ask = dict(task="add a file. practice: slow 20", to="codex", mode="write", request_id="r1")
        rid = c.call("run", **ask)["id"]
        subprocess.run(self.argv("--agree"), env=self.env, capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
        upto, record = c.call("show")["upto"], self.folder / "hub" / "ccx" / "runs" / rid / "bg.log"
        sent = c.begin("run", **ask)
        until = time.time() + 30
        while not record.exists() and time.time() < until:
            time.sleep(0.05)
        c.send(method="notifications/cancelled", params={"requestId": sent})
        while (out := c.call("show", id=rid))["state"] == "running" and time.time() < until:
            time.sleep(0.3)
        if not record.with_name("run.json").exists():                      # it was cancelled before anything ran
            self.assertEqual(out["state"], "not started", out)
            return
        self.assertEqual(out["state"], "stopped", out)
        self.assertEqual([j["state"] for j in c.call("show", since=upto)["jobs"]], ["stopped"])
        self.assertEqual(sum(rid in line for line in c.call("show")["jobs"]), 1)
        self.assertNotEqual(c.call("run", **ask)["id"], rid)

    def test_the_example_of_the_guide_starts_also_where_the_person_was_asked(self):
        example = json.loads(re.search(r'for example `(\{"task".*?\})`', (ROOT / "docs" / "mcp-jobs.md").read_text(encoding="utf-8"))[1])
        self.assertIn(json.dumps(example), (ROOT / "docs" / "mcp-jobs.zh.md").read_text(encoding="utf-8"))
        subprocess.run(self.argv("--ask", "--agree"), env=self.env, capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
        out = self.client("--ask").call("run", **example)
        self.assertEqual(out["state"], "running", out)
        other = self.client("--actor", "claude")
        self.assertIn(other.call("show", id=out["id"], wait=50)["state"], "done")
        self.assertEqual(other.call("run", **example)["state"], "running")

    def test_a_folder_with_other_files_is_left_alone(self):
        self.folder.mkdir()
        (self.folder / "mine.txt").write_text("x", encoding="utf-8")
        r = subprocess.run(self.argv(), env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                           stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("new or empty folder", r.stderr)
        self.assertEqual([f.name for f in self.folder.iterdir()], ["mine.txt"])

    def test_a_refusal_names_the_folder_in_utf8_on_a_legacy_pipe(self):
        self.folder.mkdir()
        mine = self.folder / "mine.txt"
        mine.write_bytes(b"keep this")
        # Simulate a non-UTF-8 stderr even on hosts where UTF-8 is the default.
        legacy = ("import runpy, sys; sys.stderr.reconfigure(encoding='ascii'); "
                  "sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name='__main__')")
        argv = [*SERVER[:-1], "-c", legacy, *self.argv()[len(SERVER) - 1:]]
        r = subprocess.run(argv, env=self.env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"")
        self.assertIn(str(self.folder.resolve()), r.stderr.decode("utf-8"))
        self.assertIn(b"new or empty folder", r.stderr)
        self.assertEqual(list(self.folder.iterdir()), [mine])
        self.assertEqual(mine.read_bytes(), b"keep this")

    def test_no_other_ai_program_can_be_reached(self):
        c = self.client()
        self.assertEqual([x.split(":")[0] for x in c.call("show", part="agents")["agents"]], ["codex", "claude"])
        for agent in ("gemini", "dsh", "antigravity"):
            self.assertIn(f"{agent} is not installed", c.call("run", True, task="look at it", to=agent, mode="read")["error"])

    def test_a_first_start_that_was_cut_short_is_made_good(self):
        (self.folder / "project").mkdir(parents=True)
        (self.folder / "ccx-practice.txt").write_text("Made for --actor home-brain\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.folder / "project")], check=True)
        c = self.client()
        first, second = (c.call("run", task=f"add part {i}. practice: slow 8", to="codex", mode="write") for i in range(2))
        ends = [c.call("show", id=out["id"], wait=50) for out in (first, second)]
        self.assertEqual([x["state"] for x in ends], ["done", "done"], ends)
        self.assertTrue(ends[1].get("own_copy"), ends)                     # which needs a commit to start from

    def test_a_first_start_that_ended_at_its_first_folder_is_made_good(self):
        """The mark is there before anything else: what a first start left is never taken for somebody else's folder."""
        cut = ("import pathlib, sys\nfrom ccx import practice\nmake = pathlib.Path.mkdir\n"
               "def mkdir(self, *a, **k):\n    make(self, *a, **k)\n    if self.name == 'project':\n        sys.exit(9)\n"
               "pathlib.Path.mkdir = mkdir\npractice.enter(pathlib.Path(sys.argv[1]), 'home-brain')\n")
        r = subprocess.run([sys.executable, "-c", cut, str(self.folder)], cwd=ROOT, env=self.env, timeout=60)
        self.assertEqual((r.returncode, (self.folder / "project").is_dir()), (9, True))
        self.assertEqual(len(self.client().tools), 4)

    def test_two_first_starts_at_once_both_work(self):
        with ThreadPoolExecutor() as pool:
            self.assertEqual([len(c.tools) for c in pool.map(lambda _: self.client(), range(3))], [4, 4, 4])

    def test_what_cannot_work_is_said_plainly(self):
        self.client()
        for flags, said in ((("--actor", "other"), "was made for --actor home-brain"), (("--actor", "user"), "uses itself"),
                            (("--wait-limit", "99999"), "0 to 3600"), (("--folder", __file__), "new or empty folder")):
            r = subprocess.run(self.argv(*flags), env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                               stdin=subprocess.DEVNULL)
            self.assertIn(said, r.stderr)

    def test_the_guide_names_every_word(self):
        for doc in ("mcp-jobs.md", "mcp-jobs.zh.md"):
            said = set(re.findall(r"`practice: ([a-z-]+)", (ROOT / "docs" / doc).read_text(encoding="utf-8")))
            self.assertEqual(said, set(practice_ai.WORDS), doc)


if __name__ == "__main__":
    unittest.main()
