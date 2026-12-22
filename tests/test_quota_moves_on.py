"""A job that stops on its quota goes on with another vendor's agent, or says in the record and in the answer why nobody
took it over: a named model, a resume, an automatic review, and who is able enough. Whole runs with fake CLIs."""
import json
import unittest

from ccx import takeover_run
from ccx.review import _same_quota
from test_adapters import AdapterEnv

OUT = {"FAKE_STATUS_CLAUDE": "quota"}


class Moves(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("CCX_GEMINI_BIN")             # only the tools a test names

    def go(self, *args, env=None):
        """(the answer the lead gets, the record) of one `ccx` call that runs a job."""
        r = self.ccx(*args, env=env)
        self.assertTrue(r.stdout.strip().startswith("{"), r.stdout + r.stderr)
        out = json.loads(r.stdout)
        return out, self.rec(out["run_id"])

    def opus(self, *args, env=OUT, model=("opus", "xhigh")):
        return self.go("run", "--from", "user", "--to", "claude", "--model", model[0], "--effort", model[1], "--mode", "read",
                       *args, "fix the typo", env=env)

    def rungs(self, rec):
        return [a["rung"] for a in rec["attempts"]]

    def not_moved(self, out, rec, words):
        self.assertNotIn("quota_fallback", rec)
        self.assertIn(words, rec["quota_no_switch"]["why"])
        self.assertEqual(out["quota_no_switch"], rec["quota_no_switch"])
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {rec["quota_no_switch"]["from"]})


class TestANamedModel(Moves):
    def test_it_goes_on_with_a_model_that_is_not_weaker(self):
        out, rec = self.opus()
        self.assertEqual(self.rungs(rec), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"])     # a short task, not the cheap model
        self.assertEqual((out["ok"], out["quota_fallback"]["to"]), (True, "codex"))
        self.assertNotIn("quota_no_switch", rec)

    def test_nobody_able_enough_is_said(self):
        out, rec = self.go("run", "--from", "user", "--to", "codex", "--model", "gpt-6-astra", "--effort", "max", "--mode", "read",
                           "fix the typo", env={"FAKE_STATUS_CODEX": "quota_real"})
        self.not_moved(out, rec, "claude: no model of it is known to be as able as codex:gpt-6-astra:max")

    def test_the_model_list_holds_and_is_the_reason(self):
        for allowed, rung in (("claude:opus;codex:gpt-6.3-astra", "codex:gpt-6.3-astra:xhigh"), ("claude:opus;codex:gpt-6-luna", None)):
            with self.subTest(allowed):
                self.assertEqual(self.ccx("config", "set", "security.allowed_models", allowed).returncode, 0)
                out, rec = self.opus()
                if rung:
                    self.assertEqual(self.rungs(rec), ["claude:opus:xhigh", rung])
                else:
                    self.not_moved(out, rec, "not in security.allowed_models")
                    self.assertEqual(out["model_allowlist"]["wanted"], "gpt-6-astra")

    def test_no_fallback_is_kept_and_said(self):
        self.not_moved(*self.opus("--no-fallback"), "--no-fallback")

    def test_the_second_one_out_of_quota_ends_it_and_says_so(self):
        out, rec = self.opus(env={"FAKE_STATUS": "quota"})
        self.assertEqual((rec["quota_fallback"]["to"], rec["quota_no_switch"]["from"]), ("codex", "codex"))
        self.assertEqual(rec["quota_no_switch"]["why"], takeover_run.MOVED)
        self.assertFalse(out["ok"])

    def test_a_program_that_is_cut_off_is_held_to_the_same(self):
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "true").returncode, 0)
        cut = {"FAKE_STATUS_CLAUDE": "vanish"}
        self.assertEqual(self.rungs(self.opus(env=cut)[1]), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"])
        out, rec = self.opus(env=cut, model=("fable", "high"))
        self.assertIsNone(rec["takeover"]["to"])
        self.assertIn("nothing says how able its models are next to claude:fable:high", out["takeover"]["not_switched"])
        out, rec = self.opus("--no-fallback", env=cut)
        self.assertIn("--no-fallback", out["takeover"]["not_switched"])


class TestAResume(Moves):
    def first(self, *args):
        return self.go("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--no-worktree", "--review", "off",
                       "--new", *args, "FIRST TASK: write the parser")[1]["run_id"]

    def test_it_goes_on_elsewhere_with_the_whole_task(self):
        rid = self.first()
        rid = self.go("resume", rid, "SECOND WISH: name it parse")[1]["run_id"]
        out, rec = self.go("resume", rid, "THIRD WISH: add a test", env=OUT)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude", "codex"])
        self.assertEqual(out["quota_fallback"]["to"], "codex")
        prompt = self.calls()[-1]["prompt"]
        at = [prompt.index(x) for x in ("FIRST TASK", "SECOND WISH", "fake claude done", "THIRD WISH")]
        self.assertEqual(at, sorted(at), prompt)
        self.assertNotIn("resume", self.calls()[-1]["argv"])                       # a session of its own

    def test_no_fallback_of_the_first_run_holds_for_every_later_one(self):
        rid = self.go("resume", self.first("--no-fallback"), "go on")[1]["run_id"]
        self.not_moved(*self.go("resume", rid, "and on", env=OUT), "started to stay with this agent (--no-fallback)")
        self.not_moved(*self.go("resume", self.first(), "--no-fallback", "go on", env=OUT), "--no-fallback")

    def test_a_record_that_does_not_say_whether_it_may_move_stays(self):
        rid = self.first()
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        self.assertIs(rec.pop("no_fallback"), False)
        f.write_text(json.dumps(rec), encoding="utf-8")
        self.not_moved(*self.go("resume", rid, "go on", env=OUT), "does not say whether another vendor may take over")

    def test_a_model_named_for_the_resume_sets_how_strong_the_next_one_has_to_be(self):
        rid = self.first()
        _, rec = self.go("resume", rid, "--model", "opus", "--effort", "xhigh", "go on")
        for args in (["resume", rid, "--model", "opus", "--effort", "xhigh", "go on"], ["resume", rec["run_id"], "go on"]):
            _, got = self.go(*args, env=OUT)
            self.assertEqual(self.rungs(got), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"])


class TestTheReviewer(Moves):
    def reviewed(self, **env):
        out, rec = self.go("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--no-worktree", "--review", "on",
                           "write half.py", env={**OUT, "FAKE_WRITE": "half.py=x = 1", **env})
        return out, rec["review"], [c for c in self.calls() if "[ccx review" in c["prompt"]]

    def setUp(self):
        super().setUp()
        import subprocess
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)

    def test_the_same_quota_is_not_tried_twice_and_nobody_else_is_said(self):
        out, review, asked = self.reviewed()
        self.assertEqual(len(asked), 1)
        self.assertEqual(review["verdict"], "not-run")
        self.assertIn("not reviewed: claude out of quota and no reviewer on another quota is set up", review["error"])
        self.assertEqual(out["review"]["error"], review["error"])

    def test_another_vendor_is_asked_next(self):
        from test_ccx import FAKES
        self.env["CCX_GEMINI_BIN"] = str(FAKES / "fake_gemini.py")
        _, review, asked = self.reviewed()
        self.assertEqual((len(asked), review["by"].split(":")[0]), (2, "gemini"), review)
        self.assertNotIn("out of quota", review.get("error") or "")


class TestOneQuota(unittest.TestCase):
    def test_a_vendor_is_one_quota_unless_its_tool_has_several(self):
        self.assertTrue(_same_quota({}, "claude", "opus", "claude", "haiku"))
        self.assertFalse(_same_quota({}, "claude", "opus", "codex", "gpt-6-luna"))
        self.assertTrue(_same_quota({}, "antigravity", "gemini-3-pro", "antigravity", "gemini-3-flash"))
        self.assertFalse(_same_quota({}, "antigravity", "gemini-3-pro", "antigravity", "claude-sonnet"))


if __name__ == "__main__":
    unittest.main()
