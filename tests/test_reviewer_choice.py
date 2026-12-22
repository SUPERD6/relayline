"""`--reviewer`: who reviews one run's diff. Fake CLIs only."""
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from ccx import cli
from ccx.commands.delegation import dispatch_op
from ccx.review import named_reviewer
from test_adapters import AdapterEnv

CFG = {"review": {"by": {"codex": "claude:sonnet:medium"}, "also": ["codex:gpt-b:high"]},
       "tiers": {"T1": {"codex": {"model": "gpt-a", "effort": "low"}, "claude": {"model": "haiku", "effort": "low"}}}}


@pytest.mark.parametrize("spec,expected", [
    ("claude", ("claude", "sonnet", "medium")), ("codex:gpt-a", ("codex", "gpt-a", "low")),
    ("codex:gpt-b", ("codex", "gpt-b", "high")), ("codex:gpt-a:max", ("codex", "gpt-a", "max")),
    ("claude:opus", ("claude", "opus", "medium")), ("antigravity:some-model", ("antigravity", "some-model", "default"))])
def test_what_the_text_leaves_out_is_filled_in(spec, expected):
    assert named_reviewer(CFG, spec, lambda _: True) == expected


@pytest.mark.parametrize("spec,installed,words", [
    ("nobody", True, "no such tool"), ("claude", False, "not installed"),
    ("antigravity", True, "name one, --reviewer antigravity:MODEL"),
    ("", True, "no such tool")])
def test_one_that_cannot_be_used_is_refused_in_words(spec, installed, words):
    with pytest.raises(ValueError, match=words):
        named_reviewer(CFG, spec, lambda _: installed)


def test_the_model_list_applies():
    with pytest.raises(ValueError, match="allowed_models"):
        named_reviewer({**CFG, "security": {"allowed_models": {"claude": ["haiku"]}}}, "claude:opus", lambda _: True)


class TestReviewerRun(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("CCX_GEMINI_BIN")
        self.repo = Path(tempfile.mkdtemp())
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def write(self, *args, to="codex", **env):
        return self.ccx("run", "--from", "user", "--to", to, "--tier", "T2", "--mode", "write", "--no-worktree", "--cwd",
                        str(self.repo), *args, "write half.py", env={**self.env, "FAKE_WRITE": "half.py=x = 1", **env})

    def reviews(self):
        return [c["agent"] for c in self.calls() if "[ccx review" in (c.get("prompt") or "")]

    def test_the_named_one_reviews_and_its_fix_round_keeps_it(self):
        r = self.write("--reviewer", "claude:opus:high", FAKE_REVIEW="issues,pass")
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual((rec["review"]["by"], rec["review"]["verdict"], rec["reviewer"]),
                         ("claude:opus:high", "pass", "claude:opus:high"), r.stdout + r.stderr)
        self.assertEqual(rec["review_round"], 1)
        self.assertEqual(self.reviews(), ["claude", "claude"])
        self.assertNotIn("same_vendor", rec["review"])

    def test_one_of_the_writers_own_vendor_is_asked_and_said_not_to_be_independent(self):
        r = self.write("--reviewer", "codex")
        review = self.rec(json.loads(r.stdout)["run_id"])["review"]
        self.assertTrue(review["by"].startswith("codex:"), review)
        self.assertIs(review["independent"], False)
        self.assertEqual(self.reviews(), ["codex"])

    def test_nobody_else_is_asked_when_the_named_one_fails(self):
        r = self.write("--reviewer", "claude", FAKE_STATUS_CLAUDE="quota")
        review = self.rec(json.loads(r.stdout)["run_id"])["review"]
        self.assertEqual(review["verdict"], "not-run", review)
        self.assertEqual(set(self.reviews()), {"claude"})

    def test_a_resume_keeps_it_and_off_drops_it(self):
        first = json.loads(self.write("--reviewer", "claude:opus:high").stdout)["run_id"]
        for extra, expected in (((), "claude:opus:high"), (("--review", "off"), None)):
            r = self.ccx("resume", first, *extra, "more", env={**self.env, "FAKE_WRITE": "half.py=x = 2"})
            self.assertEqual(self.rec(json.loads(r.stdout)["run_id"]).get("reviewer"), expected, r.stdout + r.stderr)

    def test_refused_before_anything_starts(self):
        for args, words in ((("--reviewer", "nobody"), "no such tool"), (("--reviewer", "claude", "--review", "off"), "contradict"),
                            (("--reviewer", "antigravity"), "not installed")):
            r = self.write(*args)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(words, r.stdout + r.stderr)
        self.assertEqual(self.calls(), [])

    def test_each_task_of_a_batch_can_name_its_own_and_a_wrong_one_leaves_only_that_task_out(self):
        self.env["FAKE_WRITE"] = "half.py=x = 1"
        plan = Path(tempfile.mkdtemp()) / "plan.json"
        plan.write_text(json.dumps({"tasks": [
            {"id": i, "brief": f"write {i}", "to": "codex", "tier": "T1", "mode": "write", "worktree": False,
             "cwd": str(self.repo), "reviewer": who} for i, who in (("a", "claude:opus:high"), ("b", "nobody"))]}))
        r = self.ccx("batch", str(plan), "--from", "user")
        self.assertTrue(r.stdout, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual([r["review"]["by"] for r in out["results"]], ["claude:opus:high"], out)
        self.assertEqual([(s["id"], s["refused"]) for s in out["do_yourself"]], [("b", "reviewer")])

    def test_the_named_one_also_writes_the_review_tests(self):
        for key, value in (("mode", "tests"), ("tests_model", "claude:haiku:low")):
            self.assertEqual(self.ccx("config", "set", f"review.{key}", value).returncode, 0)
        r = self.write("--reviewer", "claude:opus:high", "--check", "python half.py")
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual((rec["review_test_mode"], rec["review"]["by"]), ("tests", "claude:opus:high"))

    def test_a_yes_for_a_dispatch_covers_the_named_reviewer_and_older_ones_stay_valid(self):
        def payload(*args):
            return dispatch_op(cli.parse(["run", "--to", "codex", *args, "x"]), self.repo, executor="codex",
                               mode="write", brief="x")["payload"]
        self.assertNotIn("reviewer", payload())
        self.assertEqual(payload("--reviewer", "claude"), {**payload(), "reviewer": "claude"})

    def test_dry_run_shows_it(self):
        r = self.write("--reviewer", "claude:opus:high", "--dry-run")
        self.assertEqual(json.loads(r.stdout)["reviewer"], "claude:opus:high")
