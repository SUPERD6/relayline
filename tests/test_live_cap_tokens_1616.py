"""`--max-tokens` (#1616): the cap of `--max-usd` counted in tokens, for a model without a price too. Fake CLIs only."""
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from test_live_cap_1616 import CapEnv

from ccx import delegate, livecap, ui
from ccx.config import Paths
from ccx.runners import Outcome

FREE = ("--to", "antigravity", "--model", "gemini-4-hydrogen-medium")            # no price: --max-usd cannot stop it


class TestTokens(CapEnv):
    def repo(self):
        """Something to review needs a repository."""
        for argv in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "init", "--allow-empty"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *argv], cwd=self.work, check=True)

    def test_a_working_one_is_stopped_and_can_go_on(self):
        for who, env in (("claude", {"FAKE_TRANSCRIPT_OUT": "900"}), ("codex", {}), ("dsh", {}),
                         ("antigravity", {"FAKE_STATUS_ANTIGRAVITY": "timeout"})):
            with self.subTest(who):
                out = self.go(who, None, "--max-tokens", "100", "--review", "on", mode="write", env=env)
                self.assertLess(self.took, 40)
                self.assertEqual((out["ok"], out["kind"]), (False, "max_usd"))
                cap = out["max_usd"]
                self.assertEqual((cap["cap"], cap["unit"], cap["stopped_before"]), (100, "tokens", "rest of the attempt"))
                self.assertEqual(cap["spent"], out["cap_used"]["tokens"])
                self.assertIn("--max-tokens <a higher cap in tokens: it counts the whole job, what is spent included>", out["hint"])
                self.assertIn("100 tokens", out["hint"])
                rec = self.record(out)
                self.assertTrue(rec["session_id"])
                self.assertEqual(len(rec["attempts"]), 1)
                self.assertNotIn("verdict", rec.get("review") or {})

    def test_a_model_without_a_price(self):
        r = self.ccx("run", "--from", "user", *FREE, "--mode", "read", "--force", "--max-tokens", "5000", "look at a.py",
                     env={"FAKE_STATUS_ANTIGRAVITY": "timeout"})
        out = json.loads(r.stdout)
        self.assertEqual((out["max_usd"]["unit"], out["cap_used"]), ("tokens", {"usd": 0.0, "tokens": 9300, "cache_reads": 6000}))
        self.assertNotIn("no price", r.stderr)

    def test_what_has_no_price_is_unknown_not_free(self):
        """Its usage is read back from its files when it was stopped: the dollars stay unknown, also for the cap in dollars."""
        out = json.loads(self.ccx("run", "--from", "user", "--to", "codex", "--model", "mystery-model-x", "--effort", "low",
                                  "--mode", "read", "--force", "--max-tokens", "100", "--max-usd", "5", "look at a.py",
                                  env={"FAKE_STATUS": "hang", "FAKE_HANG_S": "60"}).stdout)
        self.assertEqual(out["max_usd"]["unit"], "tokens")
        self.assertIsNone(self.record(out)["attempts"][0]["ae_usd"])
        self.assertEqual(out["max_usd_unpriced"]["unknown_attempts"], 1)

    def test_both_caps_and_no_price_names_the_one_that_holds(self):
        r = self.ccx("run", "--dry-run", "--from", "user", *FREE, "--mode", "read", "--force", "--max-usd", "1", "--max-tokens",
                     "77", "look at a.py")
        note = json.loads(r.stdout)["max_usd_unpriced"]["note"]
        self.assertIn("--max-tokens 77", note)
        self.assertNotIn("time limit", note)

    def test_under_the_cap_it_says_what_was_used(self):
        self.repo()
        for flag, much in (("--max-tokens", "9000000"), ("--max-usd", "50")):
            out = self.go("codex", None, flag, much, "--review", "on", mode="write", env={"FAKE_STATUS": "done", "FAKE_TOUCH": "1"})
            self.assertTrue(out["ok"], out)
            rec = self.record(out)
            used = rec["review"]["used"]
            self.assertGreater(used["tokens"], 0)                       # the review counts, as its dollars do
            own = livecap.tokens([a["usage"] for a in rec["attempts"]])
            self.assertEqual(out["cap_used"]["tokens"], own["tokens"] + used["tokens"])
            self.assertGreater(out["cap_used"]["usd"], 0)
        from ccx.delegate import compact                    # a stage of `ccx way` knows the dollars before it only
        self.assertEqual(list(compact({**rec, "pipeline": {"id": "w-1", "stage": "build"}})["cap_used"]), ["usd"])

    def test_the_review_does_not_start_over_the_cap(self):
        self.repo()
        out = self.go("codex", None, "--max-tokens", "1", "--review", "on", mode="write",
                      env={"FAKE_STATUS": "done", "FAKE_TOUCH": "1"})
        self.assertEqual((out["max_usd"]["unit"], out["max_usd"]["stopped_before"]), ("tokens", "review"))
        self.assertEqual(self.record(out)["review"]["error"], "budget cap reached (--max-tokens)")

    def test_a_fix_round_counts_what_came_before_it(self):
        self.repo()
        out = self.go("codex", None, "--max-tokens", "9000000", "--review", "on", mode="write",
                      env={"FAKE_STATUS": "done", "FAKE_TOUCH": "1", "FAKE_REVIEW": "issues,pass"})
        self.assertIn("fixed_after_review_of", out)
        rows = [json.loads(x) for x in Paths(self.hub).ledger.read_text(encoding="utf-8").splitlines()]
        used = [r["usage"] for r in rows if r.get("run_id") and r.get("usage")]
        self.assertGreater(len(used), 3)                    # the run, its review, the fix, its review
        self.assertEqual(out["cap_used"]["tokens"], sum(u["input"] + u["cached"] + u["output"] for u in used))
        self.assertEqual(out["cap_used"]["cache_reads"], sum(u["cached"] for u in used))

    def test_what_was_used_before_the_quota_ran_out_counts(self):
        """The job moves to another agent on its quota: that one gets what is left of the cap, not the whole cap again."""
        for flag, cap, used in (("--max-tokens", "1000", "990"), ("--max-tokens", "1000", "1000"), ("--max-usd", "0.001", "9000000")):
            with self.subTest(flag=flag, used=used):
                out = self.go("codex", None, flag, cap, env={"FAKE_STATUS": "done", "FAKE_STATUS_CODEX": "quota_after_work",
                                                             "FAKE_USED": used})
                rec = self.record(out)
                first = rec["attempts"][0]
                self.assertEqual((first["kind"], first["usage"]["input_tokens"], first["codex_total"]["input"]),
                                 ("quota", int(used), int(used)))
                if used == "990":                            # the other agent did start, and its own use comes on top
                    self.assertEqual([a["agent"] for a in rec["attempts"]], ["codex", "claude"])
                    self.assertEqual(out["quota_fallback"]["to"], "claude")
                    self.assertGreater(out["cap_used"]["tokens"], 990)
                    continue
                self.assertEqual((out["kind"], len(rec["attempts"]), out["max_usd"]["stopped_before"]), ("max_usd", 1, "attempt"))
                self.assertNotIn("quota_fallback", rec)      # nobody else worked on it, so no text may say so
                self.assertIn("budget cap", out["quota_no_switch"]["why"])
                self.assertEqual(out["quota_no_switch"]["from"], "codex")

    def test_a_stop_before_the_next_agent_starts_is_no_move(self):
        started = []

        def execute(agent, inv, timeout, env, stop_file=None, **_):
            started.append(agent)
            stop_file.touch()                       # `ccx stop`, just after the quota ran out
            return Outcome(ok=False, kind="quota", error="usage limit reached"), "", ""
        with mock.patch.dict(os.environ, self.env), mock.patch.object(delegate, "execute", execute):
            rec = delegate.run(delegate.Request(to="codex", brief="look at a.py", mode="read", cwd=self.work, caller="user",
                                                tier="T2", review="off", share_context="off"), Paths(self.hub))
        self.assertEqual((started, rec["kind"]), (["codex"], "user_stopped"))
        self.assertNotIn("quota_fallback", rec)
        self.assertEqual((rec["quota_no_switch"]["from"], rec["quota_no_switch"]["why"]), ("codex", "stopped by `ccx stop`"))

    def test_its_own_sub_agents_count_too(self):
        out = self.go("codex", None, "--max-tokens", "1000000", env={"FAKE_STATUS": "done", "FAKE_STATUS_CODEX": "quota_after_work",
                                                                     "FAKE_USED": "1", "FAKE_BIG_CHILD": "1"})
        self.assertEqual((out["kind"], out["cap_used"]["tokens"]), ("max_usd", 51_000_001))
        self.assertEqual(len(self.record(out)["attempts"]), 1)

    def test_a_refusal_in_a_resumed_session_keeps_its_total(self):
        """A run, a resume refused at once (its quota, its login or its model: #1755), a resume of that one: the last has its
        own part only, and the cap counts it and the first."""
        for refusal in ("quota", "auth", "model"):
            with self.subTest(refusal):
                first = self.go("codex", None, env={"FAKE_STATUS": "done"})
                own = self.record(first)["attempts"][0]
                rid = first["run_id"]
                for status in (refusal, "done"):
                    env = ({"FAKE_UNSUPPORTED": "gpt-old", "FAKE_STATUS": "done"} if status == "model" else {"FAKE_STATUS": status})
                    r = self.ccx("resume", rid, "go on", "--no-fallback", "--max-tokens", "900000",
                                 "--model", "gpt-old" if status == "model" else own["model"], env=env)
                    out = json.loads(r.stdout)
                    rid = out["run_id"]
                    last = self.record(out)["attempts"][-1]
                    if status == refusal:
                        self.assertEqual((last["kind"], last["codex_total"]), (refusal, own["codex_total"]))
                self.assertEqual(last["usage"], own["usage"])
                self.assertEqual(out["cap_used"]["tokens"], livecap.tokens([own["usage"]] * 2)["tokens"])

    def test_a_quota_refusal_at_once_used_nothing(self):
        out = self.go("codex", None, "--max-tokens", "1", "--no-fallback", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual((out["kind"], out["cap_used"]["tokens"]), ("quota", 0))
        self.assertNotIn("recovered", self.record(out)["attempts"][0])

    def test_usage_that_cannot_be_read_is_unknown_not_nothing(self):
        """#1564: a Codex that calls a usage field something else. While it works that is said, by the name of the cap that is set."""
        out = self.go("codex", None, "--max-tokens", "1", env={"FAKE_HANG_S": "7", "FAKE_USAGE_RENAMED": "1"})
        self.assertIsNone(out.get("max_usd"))
        self.assertEqual((self.err.count("--max-tokens cannot stop it"), self.err.count("--max-usd")), (1, 0))
        out = self.go("codex", None, "--no-fallback", env={"FAKE_STATUS_CODEX": "quota_after_work", "FAKE_USED": "990",
                                                           "FAKE_USAGE_RENAMED": "1"})
        a = self.record(out)["attempts"][0]
        self.assertEqual((a["kind"], a.get("usage_partial")), ("quota", True))
        out = self.go("codex", None, "--no-fallback", env={"FAKE_STATUS_CODEX": "quota_after_work", "FAKE_USED": "990",
                                                           "FAKE_BIG_CHILD": "1", "FAKE_CHILD_RENAMED": "1"})
        a = self.record(out)["attempts"][0]
        self.assertEqual((a["usage"]["input_tokens"], a["usage_partial"], a["subagents_unread"]["n"]), (990, True, 1))

    def test_the_default_and_what_is_refused(self):
        self.assertEqual(self.ccx("config", "set", "run.max_tokens", "100").returncode, 0)
        out = self.go("codex", None)
        self.assertEqual(out["max_usd"]["cap"], 100)
        self.assertNotEqual(self.ccx("config", "set", "run.max_tokens", "-1").returncode, 0)
        r = self.ccx("run", "--from", "user", "--to", "codex", "--max-tokens", "-5", "look")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--max-tokens", r.stderr + r.stdout)

    def test_a_cli_that_reports_only_at_its_end(self):
        r = self.ccx("run", "--dry-run", "--from", "user", "--to", "gemini", "--model", "flash", "--mode", "read", "--force",
                     "--max-tokens", "7", "look at a.py")
        late = json.loads(r.stdout)["max_usd_late"]
        self.assertEqual((late["agents"], late["max_tokens"]), (["gemini"], 7))
        self.assertTrue(late["note"].startswith("--max-tokens cannot stop gemini"))

    def test_a_yes_given_before_the_option_existed_stays_valid(self):
        from ccx import cli
        from ccx.commands.delegation import dispatch_op
        from ccx.grant_dispatch import operation

        def both(*args):
            a = cli.parse(["run", "--to", "codex", *args, "x"])
            return (dispatch_op(a, self.work, executor="codex", mode="read", brief="x")["payload"],
                    operation(Paths(self.hub), a)["payload"])
        for without, given in zip(both(), both("--max-tokens", "7")):
            self.assertNotIn("max_tokens", without)
            self.assertEqual(given["max_tokens"], 7)

    def test_the_page_offers_as_many_again(self):
        out = self.go("codex", None, "--max-tokens", "100")
        act = ui._act(self.record(out), None, time.time(), None)
        more = str(out["max_usd"]["spent"] + 100)                    # the cap counts what is spent already
        self.assertIn(["ccx", "resume", out["run_id"], "--max-tokens", more], [b.get("argv") for b in act["buttons"]], act)


class TestCount(unittest.TestCase):
    def test_each_token_once_and_what_was_spent_before(self):
        u = {"input_tokens": 10, "cache_write_tokens": 5, "cached_input_tokens": 100, "output_tokens": 3}
        self.assertEqual(livecap.tokens([u, None, u]), {"tokens": 236, "cache_reads": 200})
        cap = livecap.Cap(None, 0.0, None, lambda text: [(None, u, None)] * text.count("x"), tokens=(300, 100))
        cap.add("x")
        self.assertIsNone(cap.watch())
        cap.add("x")
        self.assertEqual(cap.watch()[0], "max_usd")
        self.assertEqual(cap.hit, {"cap": 300, "spent": 336, "unit": "tokens"})

    def test_whichever_is_reached_first(self):
        u = {"input_tokens": 10}
        for usd, most, unit in ((1.0, 1000, None), (50.0, 10, "tokens")):
            cap = livecap.Cap(usd, 0.0, lambda part: 2.0, lambda text: [(None, u, None)], tokens=(most, 0))
            cap.watch()
            self.assertEqual(cap.hit.get("unit"), unit)

    def test_an_mcp_caller_reads_the_unit_that_was_capped(self):
        from ccx.mcp_jobs import _cap
        hit = {"cap": 5000, "spent": 6200, "unit": "tokens", "stopped_before": livecap.REST}
        self.assertEqual(_cap({"max_usd": hit}), "reached: about 6,200 tokens of 5,000 tokens, the rest of the attempt did not run")


if __name__ == "__main__":
    unittest.main()
