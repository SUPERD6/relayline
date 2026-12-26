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

    def again(self, run=None, **env):
        n = len(self.calls())
        r = self.ccx("resume", run or self.first, "SECOND WISH", env={"FAKE_STATUS": "blocked", **env})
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

    def told(self, call):
        self.assertNotIn("--resume", call["argv"])
        self.assertIn("FIRST TASK: write a", call["prompt"])
        self.assertIn("SECOND WISH", call["prompt"])

    def test_it_has_the_task_when_todays_money_is_what_moves_it_on(self):
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8") as f:
            f.write("[providers.deepseek]\ndaily_usd = 0.0012\n")
        r, calls = self.again()
        self.assertIn("going on with claude:", r.stderr)
        self.told(next(c for c in calls if not c["base_url"]))

    def test_the_replacement_for_a_model_the_account_lacks_has_the_task(self):
        _, calls = self.again(FAKE_UNSUPPORTED_CLAUDE="sonnet")
        own = [c for c in calls if not c["base_url"]]
        self.assertGreater(len(own), 1, calls)
        self.told(own[0])
        self.told(own[1])

    def on_claude(self):
        return self.j("run", "--from", "user", "--to", "claude", "--model", "sonnet", "--mode", "write", "--review", "off",
                      "FIRST TASK: write a")["run_id"]

    def test_so_has_one_on_the_same_agent(self):
        _, calls = self.again(self.on_claude(), FAKE_UNSUPPORTED_CLAUDE="sonnet", FAKE_STATUS="done")
        self.assertEqual(len(calls), 2)
        self.told(calls[1])

    def test_no_replacement_when_the_task_is_gone(self):
        first = self.on_claude()
        (self.hub / "ccx" / "runs" / first / "brief.md").unlink()
        r, calls = self.again(first, FAKE_UNSUPPORTED_CLAUDE="sonnet", FAKE_STATUS="done")
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not be read", r.stdout)

    def test_nobody_else_gets_it_when_the_task_is_gone(self):
        (self.hub / "ccx" / "runs" / self.first / "brief.md").unlink()
        r, calls = self.again()
        self.assertTrue(calls and all(c["base_url"] for c in calls), calls)
        self.assertIn("could not be read, so only deepseek can go on with it", r.stderr)
        self.assertEqual({a["agent"] for a in json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json")
                                                         .read_text(encoding="utf-8"))["attempts"]}, {"deepseek"})

    def test_a_plan_of_one_agent_stays_as_it_is(self):
        plan = [{"agent": "claude"}, {"agent": "claude"}]
        self.assertIs(delegate._who_knows_the_task({}, plan, ""), plan)
