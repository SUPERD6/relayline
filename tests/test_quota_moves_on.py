"""A job that stops on its quota goes on with another vendor's agent, or says in the record and in the answer why nobody
took it over: a named model, a resume, an automatic review, and who is able enough. Whole runs with fake CLIs."""
import json
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from ccx import leadview, plan, takeover_run
from ccx.config import Paths, load_config
from ccx.review import _same_quota
from test_adapters import AdapterEnv
from test_ccx import FAKES
from test_delegate_v02 import CHECKPOINT

OUT = {"FAKE_STATUS_CLAUDE": "quota"}


class Moves(AdapterEnv):
    def setUp(self):
        super().setUp()
        # Only the two fakes unless a case adds another. CCX_NO_LOCATE still allows PATH.
        self.env.update(CCX_GEMINI_BIN="none", CCX_ANTIGRAVITY_BIN="none", CCX_DSH_BIN="none")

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
        return out, rec


class TestANamedModel(Moves):
    def test_it_goes_on_with_a_model_that_is_not_weaker(self):
        out, rec = self.opus()
        self.assertEqual(self.rungs(rec), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"])     # a short task, not the cheap model
        self.assertEqual((out["ok"], out["quota_fallback"]["to"]), (True, "codex"))
        self.assertNotIn("quota_no_switch", rec)

    def test_a_tool_nobody_rated_goes_on_when_a_model_is_set_for_it_at_that_tier(self):
        """Codex is out of quota too; what Antigravity may take over is what the person put in its row of tiers.toml."""
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "true").returncode, 0)
        self.go("run", "--from", "user", "--to", "codex", "--mode", "read", "--no-fallback", "look", env={"FAKE_STATUS_CODEX": "quota"})
        tiers = self.hub / "ccx" / "tiers.toml"
        for tier in (None, "T2", "T4"):
            with self.subTest(tier):
                if tier:
                    tiers.write_text(f'[tiers.{tier}]\nantigravity = {{ model = "gemini-x-high", effort = "default" }}\n', encoding="utf-8")
                out, rec = self.opus(model=("opus", "max"))
                if tier == "T4":
                    self.assertEqual(self.rungs(rec), ["claude:opus:max", "antigravity:gemini-x-high:default"])
                    self.assertEqual((out["ok"], out["quota_fallback"]["to"]), (True, "antigravity"))
                else:
                    self.not_moved(out, rec, "antigravity: no model is set up for it at T4 or above, where claude:opus:max is: add antigravity = ")
                    self.assertIn("codex: ", rec["quota_no_switch"]["why"])

    def antigravity(self, rows):
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "true").returncode, 0)
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("".join(
            f'[tiers.{t}]\nantigravity = {{ model = "gemini-x-high", effort = "default" }}\n' for t in rows), encoding="utf-8")

    def test_one_model_in_every_tier_counts_as_good_enough_for_the_highest(self):
        """Nobody rated it: neither a resume nor its name may take the job down to the lightest tier it is in."""
        out = {"FAKE_STATUS_ANTIGRAVITY": "quota"}
        self.antigravity(("T1", "T2", "T3", "T4"))
        agy = ("run", "--from", "user", "--to", "antigravity", "--mode", "read", "--new")
        first = self.go(*agy, "--tier", "T4", "look")[1]["run_id"]
        for args in ((*agy, "--tier", "T4", "look"), ("resume", first, "go on"), (*agy, "--model", "gemini-x-high", "look")):
            with self.subTest(args[0:2]):
                _, rec = self.go(*args, env=out)
                self.assertEqual(self.rungs(rec)[-1], "codex:gpt-6-astra:xhigh", rec.get("quota_no_switch"))

    def test_a_job_with_a_tier_goes_on_when_its_agent_used_the_accounts_own_model(self):
        self.antigravity(())
        for tier, rung in (("T2", "codex:gpt-6.1-sol:medium"), ("T4", "codex:gpt-6-astra:xhigh")):
            _, rec = self.go("run", "--from", "user", "--to", "antigravity", "--tier", tier, "--mode", "read", "--new", "look",
                             env={"FAKE_STATUS_ANTIGRAVITY": "quota"})
            self.assertEqual(self.rungs(rec), ["antigravity:default:default", rung], rec.get("quota_no_switch"))
        again = ("run", "--from", "user", "--to", "antigravity", "--tier", "T2", "--mode", "read", "--seat", "s", "look")
        self.go(*again)
        _, rec = self.go(*again, env={"FAKE_STATUS_ANTIGRAVITY": "quota"})        # a new task in the session it already has
        self.assertTrue(rec["continued"])
        self.assertEqual(self.rungs(rec), ["antigravity:default:default", "codex:gpt-6.1-sol:medium"], rec.get("quota_no_switch"))

    def test_a_model_the_account_is_known_to_lack_is_not_said_to_be_missing(self):
        self.antigravity(("T4",))
        with mock.patch("ccx.learn.is_unavailable", return_value=True), \
                mock.patch("ccx.learn.as_able", return_value=None):
            p = Paths(self.hub)
            got = plan._no_weaker(p, load_config(p), {"agent": "claude", "model": "opus", "effort": "max"}, "antigravity", None)
        self.assertEqual(got, ([], "this account lacks its model for the job"))

    def test_one_reason_for_several_is_said_once_and_ask_says_it_too(self):
        self.env["CCX_GEMINI_BIN"] = str(FAKES / "fake_gemini.py")
        self.antigravity(())
        r = self.ccx("ask", "--from", "user", "--to", "claude", "--model", "fable", "--effort", "high", "why?", env=OUT)
        why = json.loads(r.stdout)["quota_no_switch"]["why"]
        self.assertEqual(why.count("nothing says how able"), 1, why)
        self.assertRegex(why, r"^codex, \w+(, \w+)?: nothing says how able its models are")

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

    def test_a_model_that_was_replaced_takes_nothing_over(self):
        r = self.ccx("models", "use", "gpt-6.9-nova", "--for", "gpt-6-astra")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.rungs(self.opus()[1]), ["claude:opus:xhigh", "codex:gpt-6.9-nova:xhigh"])
        self.assertEqual(self.rungs(self.opus(env={**OUT, "FAKE_UNSUPPORTED": "gpt-6.9-nova"})[1])[-1], "codex:gpt-6-astra:xhigh")

    def test_a_model_the_account_lacks_is_not_replaced_by_a_weaker_one(self):
        out, rec = self.opus(env={**OUT, "FAKE_UNSUPPORTED": "gpt-6-astra"})
        self.assertEqual([(a["rung"], a["kind"]) for a in rec["attempts"]][:2],
                         [("claude:opus:xhigh", "quota"), ("codex:gpt-6-astra:xhigh", "model")])
        self.assertEqual(self.rungs(rec)[2:], ["codex:gpt-6.3-astra:xhigh"])       # not gpt-6.1-sol, which rates lower

    def test_and_the_job_stops_when_that_leaves_nobody(self):
        self.assertEqual(self.ccx("config", "set", "security.allowed_models",
                                  "claude:opus;codex:gpt-6-astra;codex:gpt-6.1-sol").returncode, 0)
        out, rec = self.opus(env={**OUT, "FAKE_UNSUPPORTED": "gpt-6-astra"})
        self.assertEqual(self.rungs(rec), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"])
        self.assertIn("codex went on for claude:opus:xhigh, but this account cannot use gpt-6-astra", rec["error"])
        self.assertIn("no other model of codex that may be used is known to be as able", rec["error"])
        self.assertFalse(out["ok"])

    def test_a_model_at_capacity_stays_when_named_alone_and_is_not_followed_by_a_weaker_one_else(self):
        def full(effort, *args):
            return self.go("run", "--from", "user", "--to", "codex", "--model", "gpt-6-astra", "--effort", effort, "--no-escalate",
                           "--mode", "read", *args, "fix the typo",
                           env={"CCX_CODEX_BIN": str(FAKES / "fake_capacity.py"), "FAKE_CAPACITY_MODELS": "gpt-6-astra"})
        out, rec = full("xhigh")
        self.assertEqual(self.rungs(rec), ["codex:gpt-6-astra:xhigh"])
        self.assertIn("try again later", out["capacity_recovery"][-1]["why"])
        self.assertEqual(self.rungs(full("xhigh", "--b", "2")[1]), ["codex:gpt-6-astra:xhigh", "claude:opus:max"])
        self.assertIn("claude: no model of it is known to be as able", full("max", "--b", "2")[0]["capacity_recovery"][-1]["why"])
        self.assertEqual(self.ccx("config", "set", "security.allowed_models", "codex:gpt-6-astra;claude:haiku").returncode, 0)
        self.assertEqual(full("xhigh", "--b", "2")[0]["capacity_recovery"][-1]["why"], "claude: opus is not in security.allowed_models")

    def test_a_model_known_to_be_missing_is_not_replaced_by_a_weaker_one(self):
        self.opus(env={**OUT, "FAKE_UNSUPPORTED": "gpt-6-astra"})
        rec = self.go("run", "--from", "user", "--to", "claude", "--tier", "T4", "--mode", "read", "fix the typo", env=OUT)[1]
        self.assertEqual(self.rungs(rec), ["claude:opus:max", "codex:gpt-6.3-astra:xhigh"])

    def test_a_job_that_climbed_does_not_go_back_to_where_it_began(self):
        first = self.go("run", "--from", "user", "--to", "claude", "--b", "2", "--mode", "read", "fix the typo",
                        env={"FAKE_BLOCK_MODELS": "haiku"})[1]
        self.assertGreater(len(first["attempts"]), 1, first["attempts"])
        rec = self.go("resume", first["run_id"], "go on", env=OUT)[1]
        self.assertEqual(self.rungs(rec), ["claude:sonnet:medium", "codex:gpt-6.1-sol:medium"])

    def test_nor_does_one_that_climbed_to_a_model_this_account_turned_out_to_lack(self):
        rec = self.go("run", "--from", "user", "--to", "claude", "--tier", "T1", "--mode", "read", "look", env={
            "FAKE_BLOCK_MODELS": "haiku", "FAKE_UNSUPPORTED_CLAUDE": "sonnet", "FAKE_QUOTA_MODELS": "opus"})[1]
        self.assertEqual(self.rungs(rec), ["claude:haiku:low", "claude:sonnet:medium", "claude:opus:high", "codex:gpt-6.1-sol:medium"])

    def test_the_tier_of_a_job_counts_before_its_size(self):
        for size in ([], ["--minutes", "5"]):
            rec = self.go("run", "--from", "user", "--to", "claude", "--tier", "T4", *size, "--mode", "read", "fix the typo", env=OUT)[1]
            self.assertEqual(self.rungs(rec), ["claude:opus:max", "codex:gpt-6-astra:xhigh"])

    def test_and_still_does_after_two_resumes(self):
        rec = self.go("run", "--from", "user", "--to", "claude", "--tier", "T4", "--minutes", "5", "--mode", "read", "fix the typo")[1]
        rec = self.go("resume", rec["run_id"], "go on")[1]
        rec = self.go("resume", rec["run_id"], "go on", env=OUT)[1]
        self.assertEqual(self.rungs(rec), ["claude:opus:max", "codex:gpt-6-astra:max"])

    def test_a_model_the_first_run_named_beside_a_provider_or_in_a_batch_is_remembered(self):
        self.env["DEEPSEEK_API_KEY"] = "fake-key"
        rec = self.go("run", "--from", "user", "--provider", "deepseek", "--model", "deepseek-v4-pro", "--minutes", "5",
                      "--mode", "read", "fix the typo")[1]
        self.assertTrue(rec["model_named"], rec["attempts"])
        before = set((self.hub / "ccx" / "runs").glob("*/run.json"))
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": "a", "brief": "fix the typo", "to": "claude", "model": "opus", "effort": "xhigh",
                                               "b": 2, "mode": "read"}]}), encoding="utf-8")
        r = self.ccx("batch", str(plan), env=OUT)
        new, = set((self.hub / "ccx" / "runs").glob("*/run.json")) - before
        rec = json.loads(new.read_text(encoding="utf-8"))
        self.assertEqual(self.rungs(rec), ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"], r.stderr)

    def test_one_that_began_below_its_pick_is_still_picked_by_its_difficulty(self):
        self.assertEqual(self.ccx("config", "set", "dispatch.cheap_first", "true").returncode, 0)
        for size, want in ((["--b", "7"], "codex:gpt-6.1-sol:high"), (["--tier", "T4"], "codex:gpt-6-astra:xhigh")):
            rec = self.go("run", "--from", "user", "--to", "claude", *size, "--mode", "write", "--no-worktree", "--review", "off",
                          "--check", "python -m pytest -q x.py", "fix the typo", env=OUT)[1]
            self.assertEqual(self.rungs(rec), ["claude:haiku:low", want])

    def test_no_fallback_is_kept_and_said(self):
        self.not_moved(*self.opus("--no-fallback"), "--no-fallback")

    def test_the_second_one_out_of_quota_ends_it_and_says_so(self):
        out, rec = self.opus(env={"FAKE_STATUS": "quota"})
        self.assertEqual((rec["quota_fallback"]["to"], rec["quota_no_switch"]["from"]), ("codex", "codex"))
        self.assertRegex(rec["quota_no_switch"]["why"], r"^claude: out of quota.*; codex: out of quota.*; no other tool")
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

    def test_one_that_took_over_and_is_cut_off_too_ends_it_and_says_so(self):
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "true").returncode, 0)
        out, rec = self.opus(env={**OUT, "FAKE_STATUS_CODEX": "vanish"})
        self.assertEqual((rec["quota_fallback"]["to"], rec["takeover"]["from"]), ("codex", "codex"))
        self.assertIn("nobody took over: no other tool", out["takeover"]["not_switched"])
        out, rec = self.opus(env={"FAKE_STATUS": "vanish"})
        self.assertEqual((rec["takeover"]["to"], rec["takeover"]["then"]["from"]), ("codex", "codex"))
        self.assertIn("nobody took over: no other tool", rec["takeover"]["then"]["not_switched"])
        self.assertIn("codex stopped midway", " ".join(leadview.receipt_notes(rec)))

    def test_one_that_took_over_and_is_at_capacity_too_ends_it_and_says_so(self):
        self.env["CCX_CODEX_BIN"] = str(FAKES / "fake_capacity.py")
        out, rec = self.opus(env={**OUT, "FAKE_CAPACITY_MODELS": "all"})
        self.assertEqual([(a["agent"], a["kind"]) for a in rec["attempts"]], [("claude", "quota"), ("codex", "capacity")])
        self.assertEqual(out["capacity_recovery"][-1]["action"], "stop")
        self.assertRegex(out["capacity_recovery"][-1]["why"], "^claude: out of quota.*; codex: its model at capacity; ")

    def test_every_other_agent_gets_its_own_reason(self):
        self.env["CCX_GEMINI_BIN"] = str(FAKES / "fake_gemini.py")
        for k, v in (("defaults.crash_fallback", "true"), ("security.allowed_models", "claude:opus;codex:gpt-6-luna")):
            self.assertEqual(self.ccx("config", "set", k, v).returncode, 0)
        out, rec = self.opus()
        self.not_moved(out, rec, "codex: gpt-6-astra is not in security.allowed_models; gemini: ")
        self.assertEqual(self.ccx("config", "set", "security.allowed_models",
                                  "claude:sonnet;codex:gpt-6-luna;gemini:flash-lite").returncode, 0)
        out, rec = self.opus(model=("sonnet", "medium"))
        self.assertRegex(rec["quota_no_switch"]["why"], r"gemini: \S+ is not in security\.allowed_models")
        self.assertIn("claude out of quota, nobody went on: ", " ".join(leadview.receipt_notes(rec)))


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

    def test_a_long_follow_up_is_cut_and_the_cut_is_said(self):
        rid = self.go("resume", self.first(), "A" * 5000 + " LAST WORDS")[1]["run_id"]
        self.go("resume", rid, "go on", env=OUT)
        prompt = self.calls()[-1]["prompt"]
        self.assertNotIn("LAST WORDS", prompt)
        self.assertRegex(prompt, r"\[cut here; all of it: .*follow-up\.md\]")

    def test_a_step_started_again_keeps_how_strong_its_agent_was(self):
        def cp(*a):
            return subprocess.run([sys.executable, str(CHECKPOINT), *a], cwd=self.work, env=self.env, check=True,
                                  capture_output=True, text=True).stdout.strip()
        for n, (said, want) in enumerate((({"no_fallback": False}, ["claude:opus:xhigh", "codex:gpt-6-astra:xhigh"]),
                                          ({}, ["claude:opus:xhigh"]),
                                          ({"no_fallback": False, "job_limits": {"not_these": ["codex"]}}, ["claude:opus:xhigh"]))):
            task = cp("init", "--title", f"long job {n}", "--step", "part a")
            d = self.hub / "ccx" / "runs" / f"2026122{n + 1}-000000-early"
            d.mkdir(parents=True)
            (d / "brief.md").write_text("part a", encoding="utf-8")
            (d / "run.json").write_text(json.dumps({
                "run_id": d.name, "to": "claude", "caller": "user", "tier": "rung", "mode": "read", "cwd": str(self.work),
                "session_id": None, "attempts": [], "state": "running", "ok": False, "task": task, "step": 1,
                "first_rung": "claude:opus:xhigh", "ts": time.time() + n, **said}), encoding="utf-8")
            out, rec = self.go("task", "resume", task, env=OUT)
            self.assertEqual((out["restarted"], self.rungs(rec)), (d.name, want))
            self.assertEqual((rec.get("job_limits") or {}).get("not_these"), (said.get("job_limits") or {}).get("not_these"))

    def test_a_step_handed_to_a_weaker_agent_says_so(self):
        for model, weaker in (("gpt-6-astra", True), ("gpt-6-luna", False)):
            task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", f"job {model}", "--step", "part a"], cwd=self.work,
                                  env=self.env, check=True, capture_output=True, text=True).stdout.strip()
            self.go("run", "--from", "user", "--to", "codex", "--model", model, "--effort", "medium", "--mode", "read", "--new", "--task", task,
                    "--step", "1", "part a", env={"FAKE_STATUS_CODEX": "quota_real", "FAKE_STATUS_CLAUDE": "quota"})
            out, rec = self.go("task", "resume", task)
            self.assertIn("(quota)", out["handoff"])
            self.assertEqual("weaker" in out, weaker, (out, rec["attempts"]))
        self.assertNotIn("weaker", rec)

    def test_a_step_is_not_handed_to_one_who_is_to_take_no_part(self):
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        _, rec = self.go("run", "--from", "user", "--to", "codex", "--mode", "read", "--new", "--task", task, "--step", "1", "part a",
                         env={"FAKE_STATUS_CODEX": "quota_real", "FAKE_STATUS_CLAUDE": "quota"})
        f = self.hub / "ccx" / "runs" / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**rec, "job_limits": {"not_these": ["claude", "codex", "gemini", "antigravity"]}}), encoding="utf-8")
        r = self.ccx("task", "resume", task)
        self.assertNotIn('"handoff"', r.stdout)
        self.assertRegex(r.stdout + r.stderr, "only codex.* installed, which was to take no part in this job.*--to codex")
        told = re.search(r"ccx (run --after \S+ --to codex) ", r.stdout)
        _, rec = self.go(*told[1].split(), "go on")                        # with the task, and what else was said of the job
        self.assertEqual((rec["to"], rec["job_limits"]["not_these"]), ("codex", ["claude", "gemini", "antigravity"]))
        self.assertIn("part a", self.calls()[-1]["prompt"])

    def test_no_fallback_of_the_first_run_holds_for_every_later_one(self):
        rid = self.go("resume", self.first("--no-fallback"), "go on")[1]["run_id"]
        self.not_moved(*self.go("resume", rid, "and on", env=OUT), "started to stay with this agent (--no-fallback")
        self.not_moved(*self.go("resume", self.first(), "--no-fallback", "go on", env=OUT), "--no-fallback")

    def test_a_record_that_does_not_say_whether_it_may_move_stays(self):
        rid = self.first()
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        self.assertIs(rec.pop("no_fallback"), False)
        f.write_text(json.dumps(rec), encoding="utf-8")
        _, rec = self.not_moved(*self.go("resume", rid, "go on", env=OUT), "does not say whether another vendor may take over")
        self.not_moved(*self.go("resume", rec["run_id"], "go on", env=OUT), "does not say whether another vendor may take over")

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
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)

    def test_the_round_that_fixes_what_it_found_gives_the_reason_the_resume_had(self):
        rid = self.go("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--no-worktree", "--review", "off",
                      "write half.py", env={"FAKE_WRITE": "half.py=x = 1"})[1]["run_id"]
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        del rec["no_fallback"]
        f.write_text(json.dumps(rec), encoding="utf-8")
        self.go("resume", rid, "--review", "on", "go on", env={"FAKE_WRITE": "half.py=x = 2", "FAKE_REVIEW": "issues,pass"})
        recs = [json.loads(x.read_text(encoding="utf-8")) for x in (self.hub / "ccx" / "runs").glob("*/run.json")]
        fix, = [r for r in recs if r.get("review_round")]
        self.assertIn("does not say whether another vendor may take over", fix["stays"])

    def test_a_providers_job_that_moved_is_followed_up_where_it_is_now(self):
        """By the round that fixes what its review found, and by a resume: the model it has is not the provider's."""
        self.env["DEEPSEEK_API_KEY"] = "fake-key"
        out, rec = self.go("run", "--from", "user", "--provider", "deepseek", "--tier", "T2", "--mode", "write", "--no-worktree",
                           "--review", "on", "write half.py",
                           env={"FAKE_QUOTA_MODELS": "deepseek-flash", "FAKE_WRITE": "half.py=x = 1", "FAKE_REVIEW": "issues,pass"})
        self.assertEqual([x.split(":")[0] for x in self.rungs(rec)], ["codex"], out)          # the round that fixed it
        self.assertEqual((rec["review_round"], rec["review"]["verdict"]), (1, "pass"))
        first = self.rec(rec["resumed_from"])
        self.assertEqual([x.split(":")[0] for x in self.rungs(first)], ["deepseek", "codex"])
        _, again = self.go("resume", first["run_id"], "--review", "off", "go on")
        self.assertEqual(self.rungs(again), [first["attempts"][-1]["rung"]])

    def test_a_model_of_the_provider_named_later_is_not_handed_to_the_one_who_took_over(self):
        prev = {"provider": "deepseek", "to": "codex", "attempts": [{"agent": "deepseek", "model": "deepseek-flash"}]}
        p = Paths(self.hub)
        cfg = load_config(p)
        for model, want in ((None, None), ("gpt-6-astra", None), ("gpt-6.3-astra", None), ("sonnet", None),
                            ("deepseek-flash", "deepseek"), ("deepseek-v4-pro", "deepseek")):
            self.assertEqual(takeover_run.provider(prev, p, cfg, model), want, model)
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[tiers.T4.claude]\nmodel = "fable"\n', encoding="utf-8", newline="")
        out = self.ccx("models", "use", "claude-fable-6", "--for", "fable")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIsNone(takeover_run.provider(prev, p, load_config(p), "fable"))        # replaced, and still Claude's
        shared = {**prev, "attempts": [*prev["attempts"], {"agent": "codex", "model": "both-have-it"}]}
        self.assertIsNone(takeover_run.provider(shared, p, cfg, "both-have-it"))
        self.assertIsNone(takeover_run.provider(prev, p, {}, "deepseek-flash"))              # no longer set up
        own = {"providers": {"gw": {"models": ["gpt-oss-120b"], "prices": {"claude-gw": {}}}}}      # named like a subscription's
        moved = {"provider": "gw", "to": "codex", "attempts": [{"agent": "gw", "model": "gpt-gw"}, {"agent": "codex", "model": "x"}]}
        for model, want in (("gpt-oss-120b", "gw"), ("claude-gw", "gw"), ("gpt-gw", "gw"), ("gpt-6-astra", None)):
            self.assertEqual(takeover_run.provider(moved, p, own, model), want, model)
        self.assertEqual(takeover_run.provider({**prev, "to": "deepseek"}), "deepseek")   # it never moved

    def test_the_same_quota_is_not_tried_twice_and_nobody_else_is_said(self):
        out, review, asked = self.reviewed()
        self.assertEqual(len(asked), 1)
        self.assertEqual(review["verdict"], "not-run")
        self.assertIn("not reviewed: claude out of quota and no reviewer on another quota may be asked", review["error"])
        self.assertEqual(out["review"]["error"], review["error"])

    def test_another_vendor_is_asked_next(self):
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
