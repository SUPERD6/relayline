"""`--reviewer`: who reviews one run's diff. Fake CLIs only."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, merge, queue
from ccx.commands.delegation import dispatch_op
from ccx.config import paths
from ccx.delegate import Request, run
from ccx.review import named_reviewer
from test_adapters import AdapterEnv
from test_delegate_v02 import CHECKPOINT

CFG = {"review": {"by": {"codex": "claude:sonnet:medium"}, "also": ["codex:gpt-b:high"]},
       "tiers": {"T1": {"codex": {"model": "gpt-a", "effort": "low"}, "claude": {"model": "haiku", "effort": "low"}},
                 "T3": {"claude": {"model": "opus", "effort": "high"}}}}


@pytest.mark.parametrize("spec,expected", [
    ("claude", ("claude", "sonnet", "medium")), ("codex", ("codex", "gpt-a", "low")),       # the cheap one before `also`
    ("codex:gpt-a", ("codex", "gpt-a", "low")), ("codex:x:free:low", ("codex", "x:free", "low")),
    ("codex:x:high:medium", ("codex", "x:high", "medium")), ("codex:gpt-a:free:low", ("codex", "gpt-a:free", "low")),
    ("codex:gpt-b", ("codex", "gpt-b", "high")), ("codex:gpt-a:max", ("codex", "gpt-a", "max")),
    ("claude:opus", ("claude", "opus", "medium")), ("antigravity:some-model", ("antigravity", "some-model", "default"))])
def test_what_the_text_leaves_out_is_filled_in(spec, expected):
    assert named_reviewer(CFG, spec, lambda _: True) == expected


@pytest.mark.parametrize("spec,installed,words", [
    ("nobody", True, "no such tool"), ("claude", False, "not installed"),
    ("antigravity", True, "name one: antigravity:MODEL"),
    ("codex:gpt-a:hihg", True, "the effort one of"), ("claude:opus:", True, "AGENT:MODEL:EFFORT"),
    ("claude:opus:hihg", True, "the effort one of"), ("claude:high", True, "AGENT:MODEL:EFFORT"),
    ("codex:gpt-b:high:x", True, "the effort one of"),
    ("", True, "no such tool")])
def test_one_that_cannot_be_used_is_refused_in_words(spec, installed, words):
    with pytest.raises(ValueError, match=words):
        named_reviewer(CFG, spec, lambda _: installed)


def test_the_model_list_applies_and_a_listed_model_is_found():
    cfg = {**CFG, "security": {"allowed_models": ["claude:haiku", "codex:other"]}}
    assert named_reviewer(cfg, "claude", lambda _: True) == ("claude", "haiku", "low")
    for spec in ("claude:opus", "codex"):
        with pytest.raises(ValueError, match="allowed_models"):
            named_reviewer(cfg, spec, lambda _: True)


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
        r = self.write("--reviewer", "codex", to="claude", FAKE_STATUS_CODEX="quota")     # claude could review its own work
        review = self.rec(json.loads(r.stdout)["run_id"])["review"]
        self.assertEqual(review["verdict"], "not-run", review)
        self.assertEqual(self.reviews(), ["codex"])

    def test_the_named_model_is_not_swapped_for_another_of_the_same_tool(self):
        for args in (("--reviewer", "codex:gpt-6.1-sol:high"),):
            r = self.write(*args, to="claude", FAKE_UNSUPPORTED="gpt-6.1-sol")
            review = self.rec(json.loads(r.stdout)["run_id"])["review"]
            self.assertEqual((review["verdict"], review["by"]), ("not-run", "codex:gpt-6.1-sol:high"), review)
            self.assertIn("not available on this account", review["error"])

    def test_a_resume_keeps_it_and_off_drops_it(self):
        first = json.loads(self.write("--reviewer", "claude:opus:high").stdout)["run_id"]
        for extra, expected in (((), "claude:opus:high"), (("--review", "off"), None)):
            r = self.ccx("resume", first, *extra, "more", env={**self.env, "FAKE_WRITE": "half.py=x = 2"})
            self.assertEqual(self.rec(json.loads(r.stdout)["run_id"]).get("reviewer"), expected, r.stdout + r.stderr)

    def test_naming_one_on_a_resume_wins_over_an_earlier_review_off(self):
        first = json.loads(self.write("--review", "off").stdout)["run_id"]
        r = self.ccx("resume", first, "more", "--reviewer", "claude:opus:high", env={**self.env, "FAKE_WRITE": "half.py=x = 2"})
        self.assertEqual(self.rec(json.loads(r.stdout)["run_id"])["review"]["by"], "claude:opus:high", r.stdout + r.stderr)

    def test_a_board_answer_in_its_session_does_not_inherit_it(self):
        first = json.loads(self.write("--reviewer", "claude:opus:high").stdout)["run_id"]
        with mock.patch.dict(os.environ, {**self.env, "FAKE_WRITE": "half.py=x = 3"}):
            rec = run(Request(to="codex", brief="answer", resume_run=first, side_message=True, review="auto"), paths())
        self.assertNotIn("reviewer", rec)

    def test_a_task_step_that_goes_on_with_another_vendor_keeps_it(self):
        self.work = self.repo                     # `task resume` looks for the task where it is run
        tid = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"],
                             cwd=self.repo, capture_output=True, text=True, env=self.env).stdout.strip()
        for args, key, expected in ((("--reviewer", "claude:opus:high"), "reviewer", "claude:opus:high"),
                                    (("--review", "off"), "review_mode", "off")):
            self.write("--no-fallback", "--task", tid, "--step", "1", *args, FAKE_STATUS_CODEX="quota")
            r = self.ccx("task", "resume", tid, env={**self.env, "FAKE_WRITE": "half.py=x = 4"})
            self.assertTrue(r.stdout, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["handoff"], "codex -> claude (quota)")
            self.assertEqual(self.rec(out["run_id"])[key], expected)

    def test_one_named_earlier_that_cannot_be_asked_now_does_not_stop_the_work(self):
        self.work = self.repo
        self.assertEqual(self.ccx("config", "set", "review.mode", "tests").returncode, 0)
        tid = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"],
                             cwd=self.work, capture_output=True, text=True, env=self.env).stdout.strip()
        self.write("--no-fallback", "--task", tid, "--step", "1", "--reviewer", "claude", "--risk", "critical",
                   FAKE_STATUS_CODEX="quota")
        r = self.ccx("task", "resume", tid, env={**self.env, "FAKE_WRITE": "half.py=x = 4"})      # claude writes now
        self.assertTrue(r.stdout, r.stderr)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual((rec["to"], rec["review"]["verdict"], rec["review"]["independent"]), ("claude", "unknown", False))
        self.assertEqual(rec["risk"], "critical")                          # what may run it depends on this
        again = self.ccx("resume", rec["run_id"], "more", env={**self.env, "FAKE_WRITE": "half.py=x = 5"})
        self.assertEqual(self.rec(json.loads(again.stdout)["run_id"])["reviewer"], "claude")

    def test_naming_one_wins_over_a_role_that_is_not_reviewed(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8", newline="") as f:     # a project's cannot turn it off
            f.write('\n[roles]\nbuilder = "codex:gpt-6-luna:low"\n[roles.defaults.builder]\nreview = "off"\n')
        unnamed = json.loads(self.write("--role", "builder").stdout)
        self.assertEqual(self.rec(unnamed["run_id"])["review_mode"], "off")
        r = self.write("--role", "builder", "--reviewer", "claude:opus:high", FAKE_WRITE="other.py=x = 2")
        self.assertEqual(self.rec(json.loads(r.stdout)["run_id"])["review"]["by"], "claude:opus:high", r.stdout + r.stderr)
        r = self.write("--role", "builder", "--reviewer", "claude", "--review", "off")
        self.assertIn("contradict", r.stdout + r.stderr)

    def test_refused_before_anything_starts(self):
        for args, words in ((("--reviewer", "nobody"), "no such tool"), (("--reviewer", "claude", "--review", "off"), "contradict"),
                            (("--reviewer", "antigravity"), "not installed")):
            r = self.write(*args)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(words, r.stdout + r.stderr)
            bg = self.write("--bg", *args)              # said at once, not by a detached run that leaves no record
            self.assertNotEqual(bg.returncode, 0)
            self.assertIn(words, bg.stdout + bg.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list((self.hub / "ccx" / "runs").glob("*/run.json")), [])

    def test_a_resume_in_the_background_refuses_at_once_too(self):
        first = json.loads(self.write().stdout)["run_id"]
        r = self.ccx("resume", first, "more", "--bg", "--reviewer", "nobody")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no such tool", r.stdout + r.stderr)

    def test_reviews_that_write_tests_refuse_one_of_the_writers_own_vendor(self):
        self.assertEqual(self.ccx("config", "set", "review.mode", "tests").returncode, 0)
        r = self.write("--reviewer", "codex")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("need another vendor", r.stdout + r.stderr)
        self.assertEqual(self.calls(), [])

    def test_the_writer_of_a_resume_is_who_goes_on_not_the_provider_the_run_left(self):
        first = json.loads(self.write("--review", "off").stdout)["run_id"]
        f = self.hub / "ccx" / "runs" / first / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "provider": "deepseek"}), encoding="utf-8")
        self.assertEqual(self.ccx("config", "set", "review.mode", "tests").returncode, 0)
        r = self.ccx("resume", first, "more", "--bg", "--reviewer", "codex")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("need another vendor", r.stdout + r.stderr)

    def test_one_that_is_gone_by_the_fix_round_leaves_the_work_and_says_so(self):
        first = json.loads(self.write("--review", "off").stdout)["run_id"]
        with mock.patch.dict(os.environ, {**self.env, "FAKE_WRITE": "half.py=x = 5"}):
            rec = run(Request(to="codex", brief="fix", resume_run=first, review="on", review_round=1, mode="write",
                              reviewer="nobody"), paths())
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(rec["review"]["verdict"], "not-run")
        self.assertIn("no such tool", rec["review"]["error"])

    def test_a_resume_goes_on_without_one_that_is_no_longer_allowed_and_says_so(self):
        first = json.loads(self.write("--reviewer", "claude:opus:high").stdout)["run_id"]
        self.assertEqual(self.rec(first)["review"]["by"], "claude:opus:high")
        self.assertEqual(self.ccx("config", "set", "security.allowed_models",
                                  f"codex:{self.rec(first)['attempts'][-1]['model']};claude:haiku").returncode, 0)
        for more in ((), ("--review", "auto")):
            self.env["FAKE_WRITE"] = f"half.py=x = {len(more) + 7}"
            r = self.ccx("resume", first, *more, "and the other half")
            rec = self.rec(json.loads(r.stdout)["run_id"])
            self.assertTrue(rec["ok"], rec)
            self.assertEqual((rec["review_mode"], rec["review"]["verdict"]), ("on", "not-run"))
            self.assertIn("allowed_models", rec["review"]["error"])

    def test_pieces_with_different_reviewers_do_not_share_a_run(self):
        a, b = (Request(to="codex", brief="x", cwd=self.repo, mode="write", reviewer=who) for who in ("claude", "codex"))
        self.assertNotEqual(merge.key(a, {}), merge.key(b, {}))
        self.assertEqual(merge.key(a, {}), merge.key(a, {}))

    def test_the_queue_says_that_it_does_not_keep_it(self):
        out = queue.add_plan(self.repo, {"tasks": [{"id": "a", "brief": "do a", "reviewer": "claude"}]})
        self.assertIn("a: reviewer", json.dumps(out))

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
