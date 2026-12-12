"""An unfinished review cannot certify a write run (#1055)."""
import json
import subprocess

from test_ccx import Env
from ccx.config import Paths


class TestReviewerStatus(Env):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8", newline="")
        subprocess.run(["git", "add", "a.py"], cwd=self.work, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit",
                        "-qm", "init"], cwd=self.work, check=True)

    def review_receipt(self, status):
        result = self.ccx("run", "--to", "claude", "--model", "haiku", "--effort", "low",
                          "--mode", "write", "--review", "on", "--no-fallback", "--no-escalate",
                          "change x to 2 in a.py", env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n",
                                              "FAKE_STATUS_CODEX": status, "FAKE_SUMMARY": "REVIEW: pass"})
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        out = json.loads(result.stdout)
        self.assertTrue(out["ok"])
        path = Paths(self.hub).runs / out["run_id"] / "run.json"
        review = json.loads(path.read_text(encoding="utf-8"))["review"]
        self.assertEqual(review["summary"], "REVIEW: pass")
        self.assertEqual(review["verdict"], out["review"]["verdict"])
        return out, review

    def test_partial(self):
        out, review = self.review_receipt("partial")
        self.assertEqual(review["verdict"], "unclear")
        self.assertNotEqual(out["headline"], "DONE")
        self.assertEqual(review["status"], "partial")

    def test_done(self):
        out, review = self.review_receipt("done")
        self.assertEqual(review["verdict"], "pass")
        self.assertEqual(out["headline"], "DONE")
        self.assertEqual(review["status"], "done")

    def test_unfinished_test_review(self):
        paths = Paths(self.hub)
        paths.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        paths.user_tiers.write_text('[review]\nmode = "tests"\nfix_rounds = 0\n', encoding="utf-8", newline="")
        for step, value in (("write", 2), ("confirm", 4)):
            with self.subTest(step=step):
                result = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                                  "--mode", "write", "--review", "on", "--no-fallback", "--no-escalate",
                                  "change x to 2 in a.py", env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = {value}\n",
                                                                "FAKE_TEST_PARTIAL": step})
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                path = paths.runs / json.loads(result.stdout)["run_id"] / "run.json"
                review = json.loads(path.read_text(encoding="utf-8"))["review"]
                self.assertEqual(review["verdict"], "unknown", review)
                self.assertEqual(review["status"], "partial")
                self.assertEqual(review["summary"], "independent test file prepared")
