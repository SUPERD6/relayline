"""A reviewer that did not finish cannot certify a write run, but the problems it named still count (#1055)."""
import json
import subprocess
import sys
import unittest

from test_ccx import Env
from ccx import review
from ccx.config import Paths


class TestReviewerStatus(Env):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8", newline="")
        subprocess.run(["git", "add", "a.py"], cwd=self.work, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit",
                        "-qm", "init"], cwd=self.work, check=True)

    def review_receipt(self, status, summary="REVIEW: pass", *extra):
        result = self.ccx("run", "--to", "claude", "--model", "haiku", "--effort", "low",
                          "--mode", "write", "--review", "on", "--no-fallback", "--no-escalate", *extra,
                          "change x to 2 in a.py", env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n",
                                                        "FAKE_STATUS_CODEX": status, "FAKE_SUMMARY": summary})
        self.assertIn(result.returncode, (0, 2), result.stderr + result.stdout)
        out = json.loads(result.stdout)
        path = Paths(self.hub).runs / out["run_id"] / "run.json"
        return out, json.loads(path.read_text(encoding="utf-8"))["review"]

    def test_partial_pass_is_not_a_pass(self):
        out, review = self.review_receipt("partial")
        self.assertTrue(out["ok"])
        self.assertEqual(review["summary"], "REVIEW: pass")
        self.assertEqual(review["verdict"], "unclear")
        self.assertEqual(review["verdict"], out["review"]["verdict"])
        self.assertEqual(out["headline"], "UNVERIFIED")
        self.assertEqual(review["status"], "partial")

    def test_partial_pass_with_a_passing_check(self):
        # The headline here is carried by the passing --check, not by the review: the review itself stays unclear.
        (self.work / "test_a.py").write_text("import a\n\n\ndef test_x():\n    assert a.x == 2\n", encoding="utf-8")
        out, review = self.review_receipt("partial", "REVIEW: pass", "--check",
                                          f'"{sys.executable}" -m pytest -q test_a.py')
        self.assertEqual(review["verdict"], "unclear")
        self.assertEqual(out["review"]["verdict"], "unclear")
        self.assertEqual(out["check"]["passed"], True, out["check"])
        self.assertEqual(out["headline"], "DONE", out["check"])

    def test_partial_issues_still_count(self):
        # the problem the unfinished reviewer already named is not thrown away: the fix round runs as before
        out, review = self.review_receipt("partial", "REVIEW: issues")
        self.assertEqual(review["verdict"], "issues")
        self.assertEqual(review["status"], "partial")
        self.assertTrue(review["issues"], review)
        self.assertEqual(out["kind"], "review_failed", out)    # one fix round ran and the review still found problems
        self.assertFalse(out["ok"])
        self.assertEqual(out["review"]["verdict"], "issues")

    def test_done_pass_is_unchanged(self):
        out, review = self.review_receipt("done")
        self.assertTrue(out["ok"])
        self.assertEqual(review["verdict"], "pass")
        self.assertEqual(review["summary"], "REVIEW: pass")
        self.assertEqual(out["headline"], "DONE")

    def test_done_status_is_recorded(self):
        _, review = self.review_receipt("done")
        self.assertEqual(review["status"], "done")


class TestLenientVerdictStatus(unittest.TestCase):
    """No `REVIEW:` line, only [note] items: the lenient parsing reads that as a pass, but not from an unfinished reviewer."""

    def result(self, status):
        return {"status": status, "summary": "looks fine to me", "open_questions": ["[note] naming could be nicer"]}

    def test_done_is_read_as_a_lenient_pass(self):
        v = review.verdict(self.result("done"))
        self.assertEqual((v["verdict"], v["format"], v["status"]), ("pass", "lenient", "done"))

    def test_partial_is_not_a_lenient_pass(self):
        v = review.verdict(self.result("partial"))
        self.assertEqual((v["verdict"], v["status"]), ("unclear", "partial"))


class TestTestsModeReviewerStatus(Env):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8", newline="")
        subprocess.run(["git", "add", "a.py"], cwd=self.work, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit",
                        "-qm", "init"], cwd=self.work, check=True)
        paths = Paths(self.hub)
        paths.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        paths.user_tiers.write_text('[review]\nmode = "tests"\nfix_rounds = 0\n', encoding="utf-8", newline="")

    def review(self, value, partial=None):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = {value}\n"}
        if partial:
            env["FAKE_TEST_PARTIAL"] = partial
        result = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                          "--mode", "write", "--review", "on", "--no-fallback", "--no-escalate",
                          "change x to 2 in a.py", env=env)
        self.assertIn(result.returncode, (0, 2), result.stderr + result.stdout)
        path = Paths(self.hub).runs / json.loads(result.stdout)["run_id"] / "run.json"
        return json.loads(path.read_text(encoding="utf-8"))["review"]

    def test_finished_reviewer_passes(self):
        review = self.review(2)
        self.assertEqual(review["verdict"], "pass", review)
        self.assertEqual([c["status"] for c in review["reviewer_calls"]], ["done"])

    def test_unfinished_writer_cannot_pass(self):
        # the tests it wrote all pass, but the reviewer did not finish writing them
        review = self.review(2, partial="write")
        self.assertEqual(review["verdict"], "unknown", review)
        self.assertTrue(any("did not finish" in r and "writing the tests" in r for r in review["unknown_reasons"]),
                        review)
        self.assertEqual(review["reviewer_calls"][0]["status"], "partial")

    def test_failure_confirmed_by_an_unfinished_reviewer_still_counts(self):
        review = self.review(4, partial="confirm")
        self.assertEqual(review["verdict"], "issues", review)
        self.assertEqual([c["status"] for c in review["reviewer_calls"]], ["done", "partial"])
