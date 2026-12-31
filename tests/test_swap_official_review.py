"""The review handed to the official tool and taken back, with no change to ccx (docs/swap-official-review.md). The module's
files are the ones the page gives; `codex` is a stand-in that prints and writes down what Codex 0.180.0 did."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_ccx import Env

from ccx import modules, review

PAGE = Path(__file__).parent.parent / "docs" / "swap-official-review"
NAME = "officialreview"
CODEX = '''import json, os, sys
from pathlib import Path
with open(os.environ["FAKE_OFFICIAL_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
how = os.environ.get("FAKE_OFFICIAL", "correct")
say = lambda **e: print(json.dumps(e), flush=True)
say(type="thread.started", thread_id="t-1")
if how == "refused":
    say(type="turn.failed", error={"message": "You've hit your usage limit."})
    sys.exit(1)
here = {"absolute_file_path": str(Path.cwd() / "a.txt"), "line_range": {"start": 1, "end": 1}}
found = {"only P2": [{"title": "[P2] name", "body": "vague", "priority": 2, "code_location": here}],
         "wrong": [{"title": "[P2] name", "body": "vague", "priority": 2, "code_location": here},
                   {"title": "[P1] wrong word", "body": "says new", "priority": 1, "code_location": here}]}
right = how in ("correct", "recorded, then failed")
if how != "no record":
    at = Path(os.environ["CODEX_HOME"], "sessions", "2026", "12", "31")
    at.mkdir(parents=True, exist_ok=True)
    review = {"findings": found.get(how, []), "overall_correctness": "unsure" if how == "no word" else f"patch is {'correct' if right else 'incorrect'}",
              "overall_explanation": "Looked at a.txt.", "overall_confidence_score": 0.9}
    if how == "empty record":
        review = None
    (at / "rollout-2026-12-31T00-00-00-t-1.jsonl").write_text(json.dumps({"type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "ExitedReviewMode", "review_output": review}}}) + "\\n", encoding="utf-8")
if how == "recorded, then failed":
    sys.exit(1)
say(type="item.completed", item={"type": "agent_message", "text": "Looked at a.txt."})
say(type="turn.completed", usage={"input_tokens": 900, "cached_input_tokens": 400, "output_tokens": 30})
'''


class TestSwap(Env):
    def setUp(self):
        super().setUp()
        t = Path(self.tmp.name)
        put = self.hub / "modules" / NAME
        put.mkdir(parents=True)
        shutil.copy(PAGE / "plugin.json", put)
        (t / "codex_stand_in.py").write_text(CODEX, encoding="utf-8")
        self.asked = t / "official.jsonl"
        self.env.update({f"CCX_{NAME.upper()}_BIN": str(PAGE / "official_review.py"), "OFFICIAL_CODEX": str(t / "codex_stand_in.py"),
                         "FAKE_OFFICIAL_LOG": str(self.asked), "FAKE_WRITE": "a.txt=new",
                         "FAKE_SUMMARY": "REVIEW: pass"})      # what the stand-in for Codex as an ordinary sub-agent answers
        for a in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", *a], cwd=self.work, check=True)
        (self.work / "a.txt").write_text("old\n", encoding="utf-8")
        self.git("add", "a.txt")
        self.git("commit", "-qm", "first")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.work, check=True)

    def job(self, reviewer, to="claude", **env):
        self.git("checkout", "-q", "--", ".")
        self.env.update(env)
        r = self.ccx("run", "--from", "user", "--to", to, "--force", "--mode", "write", "--review", "on", "--reviewer", reviewer,
                     "--check", f"{Path(sys.executable).as_posix()} -c \"print('1 test passed'); assert open('a.txt').read() == 'new'\"", "write new into a.txt")
        self.assertTrue(r.stdout.strip().startswith("{"), r.stdout + r.stderr)
        return json.loads(r.stdout)

    def official_calls(self):
        return [json.loads(x) for x in self.asked.read_text(encoding="utf-8").splitlines()] if self.asked.exists() else []

    def switch(self, value):
        r = self.ccx("config", "set", "modules.on", value)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_there_and_back(self):
        self.switch("")
        settings = {f: f.read_bytes() for f in sorted((self.hub / "ccx").glob("*.toml"))}
        seen = []
        for on, reviewer in (("", "codex"), (NAME, NAME + ":gpt-6.3-astra:high"), ("", "codex")):
            self.switch(on)
            out = self.job(reviewer)
            self.assertEqual((out["status"], out["check"]["passed"], out["review"]["verdict"]), ("done", True, "pass"), out)
            seen.append((out["review"]["by"].split(":")[0], len(self.official_calls())))
        self.assertEqual(seen, [("codex", 0), (NAME, 1), ("codex", 1)])
        self.assertEqual({f: f.read_bytes() for f in settings}, settings)
        self.assertTrue(settings)
        call = self.official_calls()[0]
        self.assertEqual(call["argv"], ["exec", "--sandbox", "read-only", "review", "--uncommitted", "--json", "--effort", "high",
                                        "--model", "gpt-6.3-astra"])
        r = self.ccx("run", "--from", "user", "--to", "claude", "--mode", "write", "--reviewer", NAME, "write new into a.txt")
        self.assertNotEqual(r.returncode, 0)                 # off again: only naming it is refused
        self.assertIn("no such tool", r.stdout + r.stderr)

    def test_what_it_finds_holds_the_change_up(self):
        self.switch(NAME)
        out = self.job(NAME + ":gpt-6.3-astra", FAKE_OFFICIAL="wrong")
        self.assertEqual(out["review"]["verdict"], "issues", out)
        self.assertIn("a.txt:1", out["review"]["issues"][0])
        self.assertIn("wrong word", out["review"]["issues"][0])
        self.assertNotIn("vague", json.dumps(out["review"]["issues"]))

    def test_what_is_no_verdict_is_no_pass(self):
        self.switch(NAME)
        old = Path(self.env["CODEX_HOME"], "sessions", "2026", "12", "30", "rollout-2026-12-30T00-00-00-t-0.jsonl")
        old.parent.mkdir(parents=True)                       # another review of his, which found nothing wrong
        old.write_text(json.dumps({"payload": {"item": {"type": "ExitedReviewMode", "review_output": {
            "findings": [], "overall_correctness": "patch is correct", "overall_explanation": ""}}}}) + "\n", encoding="utf-8")
        for n, how in enumerate(("no record", "empty record", "no word", "refused", "recorded, then failed"), 1):
            with self.subTest(how):
                out = self.job(NAME + ":gpt-6.3-astra", FAKE_OFFICIAL=how)
                self.assertEqual((out["review"]["verdict"], len(self.official_calls())), ("not-run", n), out)

    def test_incorrect_with_notes_only_holds_the_change_up(self):
        self.switch(NAME)
        out = self.job(NAME + ":gpt-6.3-astra", FAKE_OFFICIAL="only P2")
        self.assertEqual(out["review"]["verdict"], "issues", out)

    def test_what_the_writer_committed_is_not_passed_unseen(self):
        self.switch(NAME)
        out = self.job(NAME + ":gpt-6.3-astra", to="codex", FAKE_WRITE="a.txt=new;b.txt=more", FAKE_COMMIT="mine")
        self.assertEqual((out["review"]["verdict"], self.official_calls()), ("not-run", []), out)
        self.assertIn("committed already", json.dumps(out["review"]))

    def test_a_new_file_and_one_in_a_folder_are_seen(self):
        self.switch(NAME)
        (self.work / "sub").mkdir()
        out = self.job(NAME + ":gpt-6.3-astra", FAKE_WRITE="a.txt=new;sub/\u00fc b.txt=more")
        self.assertEqual((out["review"]["verdict"], len(self.official_calls())), ("pass", 1), out)

    def test_it_only_reviews(self):
        self.switch(NAME)
        r = self.ccx("run", "--from", "user", "--to", NAME, "--model", "gpt-6.3-astra", "--force", "--mode", "read", "what is in a.txt?")
        self.assertEqual((json.loads(r.stdout)["status"], self.official_calls()), ("blocked", []), r.stdout)


def the_program():
    spec = importlib.util.spec_from_file_location("official_review", PAGE / "official_review.py")
    official = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(official)
    return official


class TestTheFiles(unittest.TestCase):
    def test_one_half_committed_is_not_the_change(self):
        official = the_program()
        with tempfile.TemporaryDirectory() as d:
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(d)
            git = lambda *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], check=True, capture_output=True, text=True).stdout
            git("init", "-q")
            for n, text in enumerate(("one\n", "two\n", "three\n")):
                Path("a.txt").write_text(text, encoding="utf-8")
                if n < 2:
                    git("add", "a.txt")
                    git("commit", "-qm", text)
            official.all_uncommitted(review.brief("r", "t", "s", git("diff", "HEAD"), 12000))
            with self.assertRaises(official.NoVerdict):
                official.all_uncommitted(review.brief("r", "t", "s", git("diff", "HEAD~1"), 12000))
            os.chdir(PAGE)

    def test_no_name_turns_a_problem_into_a_note(self):
        official = the_program()
        at = {"absolute_file_path": str(Path.cwd() / "hardening" / "x.py"), "line_range": {"start": 3}}
        for found in ({"findings": [{"title": "t", "body": "b", "priority": 1, "code_location": at}], "overall_explanation": ""},
                      {"findings": [], "overall_explanation": "Robustness of the parser is gone."}):
            self.assertEqual(review.verdict(official.answer({**found, "overall_correctness": "patch is incorrect"}))["verdict"], "issues")

    def test_ccx_takes_the_page_s_plugin(self):
        agent = modules.check(json.loads((PAGE / "plugin.json").read_text(encoding="utf-8")), NAME, set(), "0.8.2")
        self.assertEqual(agent["vendor"], "openai")          # so that work Codex wrote is not called reviewed by another vendor


if __name__ == "__main__":
    unittest.main()
