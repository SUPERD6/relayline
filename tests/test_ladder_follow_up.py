"""A follow-up that climbs to another agent's model: that one starts a session of its own and has to be told the job."""
import json
import os
from pathlib import Path

from test_deepseek import DeepSeekEnv

ROOT = Path(__file__).resolve().parents[1]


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

    def test_with_the_task_gone_the_replacement_goes_on_in_the_session_that_knows_it(self):
        first = self.on_claude()
        (self.hub / "ccx" / "runs" / first / "brief.md").write_bytes(b"\xe4\xbd")          # cut in the middle of a character
        r, calls = self.again(first, FAKE_UNSUPPORTED_CLAUDE="sonnet", FAKE_STATUS="done")
        self.assertEqual((len(calls), r.returncode), (2, 0), r.stderr)
        self.assertIn("--resume", calls[1]["argv"])

    def no_money_left(self):
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8") as f:
            f.write("[providers.deepseek]\ndaily_usd = 0.0001\n")

    def test_it_has_the_task_when_the_one_that_knows_it_may_not_even_start(self):
        self.no_money_left()
        r, calls = self.again(FAKE_STATUS="done")
        self.assertTrue(len(calls) == 1 and not calls[0]["base_url"], calls)
        self.told(calls[0])
        self.assertNotIn("continue in this session", calls[0]["prompt"])
        self.assertIn("Done by: deepseek", calls[0]["prompt"])
        run = self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"]
        self.assertIn("FIRST TASK", (run / "prompt.md").read_text(encoding="utf-8"))

    def test_one_cut_off_while_it_got_ready_leaves_no_session_of_another(self):
        self.no_money_left()
        site = self.hub.parent / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text("import os, ccx.archive as a\nreal = a.start_resumed\n"
                                               "a.start_resumed = lambda *x: (real(*x), os._exit(9))\n", encoding="utf-8")
        self.ccx("resume", self.first, "SECOND WISH", env={"PYTHONPATH": os.pathsep.join([str(site), str(ROOT)])})
        [cut] = [d.name for d in (self.hub / "ccx" / "runs").iterdir() if d.name != self.first]
        _, calls = self.again(cut, FAKE_STATUS="done")
        self.assertEqual(len(calls), 1)
        self.told(calls[0])

    def test_a_new_task_in_that_session_starts_one_of_its_own_too(self):
        seat = ("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low", "--seat", "s", "--mode", "write", "--review", "off")
        self.j(*seat, "FIRST TASK: write a")
        self.assertIn("--resume", self.again_seat(seat)["argv"])
        self.no_money_left()
        call = self.again_seat(seat)
        self.assertNotIn("--resume", call["argv"])
        self.assertFalse(call["base_url"])
        self.assertIn("ANOTHER TASK", call["prompt"])

    def test_so_does_one_that_climbs_while_it_works(self):
        seat = ("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low", "--seat", "s",
                "--mode", "write", "--review", "off")
        self.j(*seat, "FIRST TASK: write a")
        n = len(self.calls())
        self.ccx(*seat, "ANOTHER TASK", env={"FAKE_STATUS": "blocked"})
        calls = [c for c in self.calls()[n:] if c["prompt"]]
        self.assertIn("same session", calls[0]["prompt"])
        call = next(c for c in calls if not c["base_url"])
        self.assertIn("ANOTHER TASK", call["prompt"])
        self.assertNotIn("same session", call["prompt"])

    def test_a_short_task_is_not_looked_for_inside_other_words(self):
        first = self.j("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low", "--mode", "write",
                       "--review", "off", "test")["run_id"]
        self.no_money_left()
        n = len(self.calls())
        self.ccx("resume", first, "add tests for the latest parser")
        self.assertIn("add tests for the latest parser", next(c for c in self.calls()[n:] if c["prompt"])["prompt"])

    def again_seat(self, seat):
        n = len(self.calls())
        self.ccx(*seat, "ANOTHER TASK")
        [call] = [c for c in self.calls()[n:] if c["prompt"]]
        return call

    def test_words_that_hold_the_task_do_not_say_it_twice(self):
        self.no_money_left()
        n = len(self.calls())
        self.ccx("resume", self.first, "FIRST TASK: write a\n\nand b")
        [call] = [c for c in self.calls()[n:] if c["prompt"]]
        self.assertEqual(call["prompt"].count("FIRST TASK: write a"), 1)
        self.assertIn("(the task above)\n\nand b", call["prompt"])

    def test_it_does_not_start_when_nobody_could_be_told(self):
        self.no_money_left()
        (self.hub / "ccx" / "runs" / self.first / "brief.md").unlink()
        r, calls = self.again()
        self.assertEqual(calls, [])
        self.assertIn("could not be read, so only deepseek can go on with it", r.stdout + r.stderr)
        self.assertIn("budget is used up", r.stdout + r.stderr)

    def test_nobody_else_gets_it_when_the_task_is_gone(self):
        (self.hub / "ccx" / "runs" / self.first / "brief.md").unlink()
        r, calls = self.again()
        self.assertTrue(calls and all(c["base_url"] for c in calls), calls)
        self.assertIn("could not be read, so only deepseek can go on with it", r.stderr)
        self.assertEqual({a["agent"] for a in json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json")
                                                         .read_text(encoding="utf-8"))["attempts"]}, {"deepseek"})
