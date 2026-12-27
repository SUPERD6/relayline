"""P0-6 routing.small_self: `ccx route` / `ccx propose` advise doing a small task yourself (on as shipped).
By files (default): the #200 rule; by cost: what doing it yourself costs vs delegating's fixed cost."""
import unittest
from pathlib import Path

from test_report import ReportEnv

ROOT = Path(__file__).resolve().parents[1]

ROUTE = ("route", "--b", "4", "--to", "codex")
SONNET = ("--lead", "claude:sonnet:medium", "--lead-ctx", "0")


class TestSmallSelf(ReportEnv):
    def on(self, by="cost"):
        self.j("config", "set", "routing.small_self", "on")
        if by:
            self.j("config", "set", "routing.small_self_by", by)

    def test_on_as_shipped_and_off_goes_back(self):
        out = self.j(*ROUTE, "--files", "1", *SONNET)
        self.assertEqual((out["small_self"]["applied"], out["small_self"]["by"]), (True, "files"))
        self.assertTrue(out["advice"].startswith("do-it-yourself: small task"))
        self.assertNotIn("small_self", self.j(*ROUTE, "--files", "2", *SONNET))
        pr = self.j("propose", "--minutes", "5", "--to", "codex", "--files", "1", *SONNET, "add a parser")
        self.assertEqual((pr["worth_offering"], pr["recommend"], pr["say"]), (False, "self", None))
        self.j("config", "set", "routing.small_self", "off")
        out = self.j(*ROUTE, "--files", "1", *SONNET)
        self.assertNotIn("small_self", out)
        self.assertNotIn("advice", out)
        self.assertTrue(out["rung"].startswith("codex:"))

    def test_a_named_agent_still_gets_a_small_task(self):
        for caller in ("claude", "user"):
            out = self.j("run", "--from", caller, "--to", "codex", "--b", "4", "--files", "1", "add a parser")
            self.assertEqual(out["status"], "done", (caller, out))
        tiny = ("run", "--from", "claude", "--to", "codex", "rename a flag")
        self.assertFalse(self.j(*tiny)["delegated"])                 # sent by the AI on its own: turned back, as before
        self.assertEqual(self.j(*tiny[:-1], "--force", tiny[-1])["status"], "done")      # what the skill says to type
        for name in ("SKILL.md", "README.zh.md"):
            text = (ROOT / "skills/agent-delegate" / name).read_text(encoding="utf-8")
            self.assertIn("--force`", text.split("routing.small_self off", 1)[1][:400], name)

    def test_it_holds_in_every_picked_tier(self):
        import json
        from ccx import proposals
        from ccx.config import paths
        small = ("--minutes", "5", "--to", "codex", "--files", "1", *SONNET)
        for tier in ("save", "cheapest"):
            self.j("config", "set", "policy.picked", tier)
            for words in ("add a parser", "fix the crash on an empty file"):      # "crash": one of the tiers' hard words
                out = self.j("propose", *small, words)
                self.assertEqual((out["worth_offering"], out["authorized"], out["recommend"]), (False, False, "self"),
                                 (tier, words))
                self.assertIn("every tier", out["tier"]["note"])
            self.assertTrue(self.j("route", "--files", "1", *SONNET, "add a parser that reads dates")
                            ["small_self"]["applied"], tier)                       # only --files, as the skill says to ask
            two = self.j("propose", "--minutes", "20", "--to", "codex", "--files", "2", *SONNET, "add a parser")
            self.assertTrue(two["authorized"], tier)
        # never offered to the person: sending it out with its id is no yes of theirs, at L1 it still asks
        self.assertIsNone(proposals.preauthorized(paths(), out["proposal"]))
        ran = self.j("run", "--from", "claude", "--to", "codex", "--autonomy", "L1", "--mode", "write", "--proposal",
                     out["proposal"], "--b", "4", "add a parser")
        self.assertIs(ran["delegated"], False)
        rows = [json.loads(x) for x in (self.hub / "ccx/ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r.get("source") for r in rows if r.get("type") == "proposal_answer"], ["lead"])
        self.assertEqual(proposals.stats(paths())["proposals"]["proposed"], 0)
        self.j("config", "set", "routing.small_self", "off")                       # the way back: the tiers as they were
        for tier, mode in (("save", "ccx2"), ("cheapest", "direct")):
            self.j("config", "set", "policy.picked", tier)
            out = self.j("propose", *small, "add a parser")
            self.assertEqual((out["recommend"], out["authorized"]), (mode, True))

    def test_an_hour_of_work_in_one_file_is_not_small(self):
        out = self.j(*ROUTE, "--files", "1", "--minutes", "60", *SONNET)
        self.assertFalse(out["small_self"]["applied"])
        self.assertIn("60 minutes", out["small_self"]["why"])
        self.assertTrue(self.j(*ROUTE, "--files", "1", "--minutes", "40", *SONNET)["small_self"]["applied"])

    def test_a_bad_band_does_not_stop_routing(self):
        f = self.hub / "ccx/settings.toml"
        f.parent.mkdir(exist_ok=True)
        for value in ('"an hour"', "inf", "0", "[45]"):
            f.write_text(f"[policy.bands]\nlarge_minutes = {value}\n", encoding="utf-8")
            self.assertTrue(self.j(*ROUTE, "--files", "1", *SONNET)["small_self"]["applied"], value)
            f.write_text(f"[policy.bands]\nlarge_minutes = {value}\nlead_ctx_large = {value}\n", encoding="utf-8")
            self.assertEqual(self.j(*ROUTE, "--files", "1", *SONNET)["small_self"]["applied"], value != "0", value)
            pr = self.j("propose", "--minutes", "30", "--to", "codex", "--files", "1", *SONNET, "add a parser")
            self.assertEqual(pr["small_self"]["applied"], value != "0", value)

    def test_a_long_brief_for_one_file_stays_in_balanced_too(self):
        self.j("config", "set", "policy.picked", "balanced")
        args = ("propose", "--minutes", "30", "--to", "codex", "--files", "1", *SONNET, "add a parser " * 90)
        self.assertEqual((self.j(*args)["authorized"], self.j(*args)["recommend"]), (False, "self"))
        self.j("config", "set", "routing.small_self", "off")
        self.assertTrue(self.j(*args)["authorized"])

    def test_an_agent_without_price_rows(self):
        # it gets a tier and no rung (#1235); the summary line is printed with either
        for tier in ("none", "save", "balanced"):
            self.j("config", "set", "policy.picked", tier)
            out = self.j("route", "--b", "4", "--to", "antigravity", "--files", "1", *SONNET, "implement a parser")
            self.assertNotIn("rung", out)
            self.assertEqual("small_self" in out, tier != "balanced")              # balanced has said self already

    def test_a_tier_that_is_only_shown_does_not_hide_the_rule(self):
        for tier in ("save", "balanced", "fast", "cheapest"):
            out = self.j("propose", "--tradeoff", tier, "--minutes", "5", "--to", "codex", "--files", "1", *SONNET,
                         "add a parser")
            self.assertTrue(out["small_self"]["applied"], tier)
            self.assertEqual((out["worth_offering"], out["tier"]["explicit"]), (False, False), tier)

    def test_asked_for_a_reader(self):
        out = self.j(*ROUTE, "--files", "1", "--mode", "read", *SONNET, "review mod.py")
        self.assertIn("--mode read", out["small_self"]["why"])
        self.assertNotIn("advice", out)

    def test_cheap_task_is_do_it_yourself(self):
        self.on()
        out = self.j(*ROUTE, "--files", "1", *SONNET)
        ss = out["small_self"]
        self.assertEqual((ss["applied"], ss["by"], ss["files"], ss["files_from"]), (True, "cost", 1, "--files"))
        est = ss["self_cost"]
        self.assertLess(est["usd"], est["overhead_usd"])
        self.assertEqual((est["requests"], est["requests_from"], est["ctx_from"]), (3.5, "files", "default"))
        self.assertTrue(out["advice"].startswith("do-it-yourself: doing it yourself costs about $"))
        self.assertTrue(out["rung"].startswith("codex:"))           # routing itself is unchanged
        from ccx.commands.delegation import _route_summary
        self.assertEqual(_route_summary(out)[-1], "Next: do it yourself")

    def test_dear_task_keeps_delegating(self):
        self.on()
        for extra in (("--files", "3"), ("--files", "1", "--requests", "12")):
            out = self.j(*ROUTE, *extra, *SONNET)
            ss = out["small_self"]
            self.assertFalse(ss["applied"], extra)
            self.assertGreaterEqual(ss["self_cost"]["usd"], ss["self_cost"]["overhead_usd"], extra)
            self.assertIn("not less than delegating", ss["why"])
            self.assertNotIn("advice", out, extra)
        self.assertNotIn("small_self", self.j(*ROUTE, *SONNET))     # nothing to size it by

    def test_requests_and_lead_context(self):
        self.on()
        out = self.j(*ROUTE, "--requests", "2", *SONNET)           # --requests alone sizes it
        self.assertEqual(out["small_self"]["self_cost"]["requests_from"], "--requests")
        self.assertTrue(out["small_self"]["applied"])
        for files, applied in (("1", True), ("3", False)):
            big = self.j(*ROUTE, "--files", files, "--lead", "claude:sonnet:medium", "--lead-ctx", "120000")
            est = big["small_self"]["self_cost"]
            self.assertEqual((est["ctx_tokens"], est["ctx_from"]), (120000, "lead"))
            # delegating's own requests re-read the long conversation too: what decides is how many more you make
            self.assertGreater(est["overhead_usd"], 0.035)
            self.assertEqual(big["small_self"]["applied"], applied, files)
        self.j(*ROUTE, "--requests", "0", *SONNET, code=3)

    def test_overhead_scales_with_the_leads_price(self):
        self.on()
        s = self.j(*ROUTE, "--files", "1", *SONNET)["small_self"]["self_cost"]
        o = self.j(*ROUTE, "--files", "1", "--lead", "claude:opus:high", "--lead-ctx", "0")["small_self"]["self_cost"]
        self.assertAlmostEqual(o["usd"] / s["usd"], o["overhead_usd"] / s["overhead_usd"], places=1)
        self.assertEqual(s["overhead_usd"], 0.035)
        self.j("config", "set", "routing.small_self_overhead_usd", "0.001")
        self.assertFalse(self.j(*ROUTE, "--files", "1", *SONNET)["small_self"]["applied"])

    def test_a_long_conversation_is_priced_by_request(self):
        """Haiku 5.5 takes five times the price for a request over 100,000 tokens; one of 70,000 is not."""
        self.on()
        self.j("config", "set", "routing.small_self_overhead_usd", "0")
        usd = {}
        for ctx in ("70000", "140000"):
            est = self.j(*ROUTE, "--requests", "4", "--lead", "claude:haiku:low", "--lead-ctx", ctx)["small_self"]["self_cost"]
            usd[ctx] = est["usd"], est["overhead_usd"]
        for short, long in zip(usd["70000"], usd["140000"]):
            self.assertGreater(long, 5 * short)
        self.assertLess(usd["140000"][0], 10 * usd["70000"][0])

    def test_a_number_of_requests_that_is_no_whole_one(self):
        """3.5 requests of 107,000 tokens are long ones, 6.5 of 96,000 are not: neither is 4 or 6 of another length."""
        self.on()
        for files, ctx, usd in (("1", "105000", 0.0216), ("3", "90000", 0.0077)):
            est = self.j(*ROUTE, "--files", files, "--lead", "claude:haiku:low", "--lead-ctx", ctx)["small_self"]["self_cost"]
            self.assertAlmostEqual(est["usd"], usd, places=3)
        from ccx import plan
        from ccx.config import Paths
        cfg = {"routing": {"small_self_overhead_requests": 0}}                  # edited by hand
        none = plan.self_cost(Paths(self.hub), cfg, "claude:sonnet:medium", 1, None, 0)
        self.assertEqual(none["overhead_usd"], 0.035)

    def test_plain_terminal_is_priced_on_the_reference(self):
        self.on()
        out = self.j(*ROUTE, "--files", "1")
        self.assertTrue(out["small_self"]["applied"])
        self.assertEqual(out["small_self"]["self_cost"]["model"], "claude:sonnet (reference)")

    def test_exceptions_keep_delegating(self):
        self.on()
        for extra, word in ((("--needs", "undo", *SONNET), "--needs"),
                            (("--lead", "claude:sonnet:medium", "--lead-ctx", "200000"), "context is large"),
                            (("--lead", "claude:sonnet:medium", "--lead-ctx", "0", "--quota", "claude=0.95"),
                             "quota is tight")):
            out = self.j(*ROUTE, "--files", "1", *extra)
            self.assertFalse(out["small_self"]["applied"], extra)
            self.assertIn(word, out["small_self"]["why"])
            self.assertNotIn("advice", out, extra)
            for tier in ("save", "cheapest"):                         # and a picked tier then sends it out, as before
                self.j("config", "set", "policy.picked", tier)
                pr = self.j("propose", "--minutes", "5", "--to", "codex", "--files", "1", *extra, "add a parser")
                self.assertTrue(pr["authorized"], (tier, extra))
            self.j("config", "set", "policy.picked", "none")

    def test_by_files_keeps_the_200_rule(self):
        self.on(None)                                               # files is the default
        out = self.j(*ROUTE, "--files", "1")                        # no price needed
        self.assertEqual((out["small_self"]["applied"], out["small_self"]["by"]), (True, "files"))
        self.assertTrue(out["advice"].startswith("do-it-yourself: small task"))
        self.assertNotIn("small_self", self.j(*ROUTE, "--files", "2"))
        self.j("config", "set", "routing.small_self_files", "2")
        self.assertTrue(self.j(*ROUTE, "--files", "2")["small_self"]["applied"])

    def test_config_checks_the_values(self):
        self.j("config", "set", "routing.small_self_by", "lines", code=3)
        self.j("config", "set", "routing.small_self_by", "files")

    def test_keyword_route(self):
        self.on()
        text = "add a helper that parses the date strings and wire it into the report command output"
        self.assertNotEqual(self.j("route", text)["tier"], "T0")
        self.assertNotIn("small_self", self.j("route", *SONNET, text))
        out = self.j("route", "--files", "1", *SONNET, text)
        self.assertTrue(out["small_self"]["applied"])
        from ccx.commands.delegation import _route_summary
        self.assertEqual(_route_summary(out)[-1], "Next: do it yourself")

    def test_brief_named_file(self):
        self.on()
        (self.work / "mod.py").write_text("x = 1\n", encoding="utf-8")
        out = self.j(*ROUTE, "--risk", "low", *SONNET, "change mod.py so x is 2")
        self.assertEqual((out["small_self"]["files"], out["small_self"]["files_from"]), (1, "brief"))
        (self.work / "plan.md").write_text("the plan\n", encoding="utf-8")         # a plan is not the size of its work
        self.assertNotIn("small_self", self.j(*ROUTE, "--risk", "low", *SONNET, "do what plan.md describes"))

    def test_propose_and_run(self):
        self.on()
        pr = self.j("propose", "--b", "4", "--to", "codex", "--files", "1", *SONNET, "add a parser")
        self.assertEqual((pr["worth_offering"], pr["recommend"]), (False, "self"))
        self.assertTrue(pr["small_self"]["applied"])
        long = self.j("propose", "--minutes", "30", "--to", "codex", "--files", "1", *SONNET,
                      "add a parser")                                 # the offer path passes 15+ minutes
        self.assertTrue(long["small_self"]["applied"])
        rt = self.j(*ROUTE, "--files", "1", *SONNET)
        self.assertEqual(rt["choice"]["recommend"], "self")
        out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "--files", "1", "add a parser")
        self.assertEqual(out["status"], "done", out)             # an explicit `ccx run` still delegates


if __name__ == "__main__":
    unittest.main()
