"""A follow-up that climbs to another agent's model: that one starts a session of its own and has to be told the job."""
import json

from ccx import delegate
from test_deepseek import DeepSeekEnv


class TestFollowUpOnAnotherAgent(DeepSeekEnv):
    def setUp(self):
        super().setUp()
        self.env["DEEPSEEK_API_KEY"] = "fake-key"
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("[defaults]\nmax_escalations = 4\n", encoding="utf-8")
        self.first = self.j("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low", "--mode", "write",
                            "--review", "off", "FIRST TASK: write a")["run_id"]

    def again(self, run=None):
        n = len(self.calls())
        r = self.ccx("resume", run or self.first, "SECOND WISH", env={"FAKE_STATUS": "blocked"})
        return r, [c for c in self.calls()[n:] if c["prompt"]]

    def test_it_has_the_task_and_every_later_word(self):
        _, calls = self.again(self.j("resume", self.first, "WORD BETWEEN")["run_id"])
        own = [c for c in calls if not c["base_url"]]
        self.assertTrue(own and len(own) < len(calls), calls)
        self.assertNotIn("--resume", own[0]["argv"])
        for words in ("FIRST TASK: write a", "WORD BETWEEN", "SECOND WISH"):
            self.assertIn(words, own[0]["prompt"])
        self.assertNotIn("continue in this session", own[0]["prompt"])
        self.assertNotIn("FIRST TASK", calls[0]["prompt"])                    # the one that knows it is not told again

    def test_nobody_else_gets_it_when_the_task_is_gone(self):
        (self.hub / "ccx" / "runs" / self.first / "brief.md").unlink()
        r, calls = self.again()
        self.assertTrue(calls and all(c["base_url"] for c in calls), calls)
        self.assertIn("could not be read, so only deepseek can go on with it", r.stderr)
        self.assertEqual({a["agent"] for a in json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json")
                                                         .read_text(encoding="utf-8"))["attempts"]}, {"deepseek"})

    def test_a_plan_of_one_agent_stays_as_it_is(self):
        plan = [{"agent": "claude"}, {"agent": "claude"}]
        self.assertIs(delegate._who_knows_the_task(None, {}, plan), plan)
