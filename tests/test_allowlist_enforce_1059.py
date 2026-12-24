"""#1059 step 2: security.allowed_models is enforced before a sub-agent starts (`first_plan`, shared with
`ccx run --dry-run`) and again where each attempt starts (`delegate.run`). Fake CLIs only; every test asserts that a
model outside the list was started zero times, and that the receipt says which step wanted it and why it was not
allowed. A user who set no list is not affected: tests/data/allowlist_dry_run_1059.json holds what `ccx run --dry-run`
printed before this change."""
import ast
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import agents  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402
from test_ccx import FAKES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "data" / "allowlist_dry_run_1059.json"

LUNA, SOL, ASTRA = "gpt-6-luna", "gpt-6.1-sol", "gpt-6-astra"
QUIET = ("--new", "--context", "off", "--no-ab", "--review", "off")
FIX_PY = ("--mode", "write")


class Base(AdapterEnv):
    def allow(self, *entries):
        self.j("config", "set", "security.allowed_models", ";".join(entries))

    def started(self, agent=None):
        """(agent, model) of every sub-agent process the fakes saw start (version probes carry no model)."""
        out = []
        for c in self.calls():
            name = c.get("agent")
            if name not in agents.NAMES:
                continue
            # every model argument of the command line, read the way that CLI's adapter reads one (#1081: not only
            # the first one, and `--fallback-model`, `-c model=...` count too)
            out += [(name, m) for m in agents.get(name).model_args(c.get("argv") or [])]
        return [x for x in out if agent in (None, x[0])]

    def models(self, agent):
        return [m for _, m in self.started(agent)]

    def refused_run(self, *args, env=None, code=3):
        r = self.ccx("run", *args, env=env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def assert_says_why(self, text, wanted, allowed, step=None):
        self.assertIn("security.allowed_models", text)
        self.assertIn(wanted, text)
        self.assertIn("not started", text)
        for m in allowed:
            self.assertIn(m, text)
        if step:
            self.assertIn(step, text)


# ---- 1-3: the first rung -----------------------------------------------------------------------------------------

class TestFirstRung(Base):
    def test_named_model_outside_the_list_stops_before_any_start(self):
        self.allow(f"codex:{LUNA}")
        args = ("--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode", "read", *QUIET)
        real = self.refused_run(*args, "x")
        self.assertFalse(real["ok"])
        self.assert_says_why(real["error"], f"codex:{SOL}", [LUNA], step="--model")
        dry = self.refused_run(*args, "--dry-run", "x")         # the preview says the same, in the same words
        self.assertEqual(dry["error"], real["error"])
        self.assertEqual(self.started(), [])
        runs = self.hub / "ccx" / "runs"
        self.assertFalse(runs.exists() and any((d / "run.json").exists() for d in runs.iterdir()))   # no record

    def test_tier_pick_outside_the_list_stops(self):
        self.allow(f"codex:{LUNA}")
        args = ("--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET)
        real = self.refused_run(*args, "x")
        self.assert_says_why(real["error"], f"codex:{SOL}", [LUNA], step="T2")
        self.assertEqual(self.refused_run(*args, "--dry-run", "x")["error"], real["error"])
        self.assertEqual(self.started(), [])

    def test_a_pick_by_routing_outside_the_list_is_not_started(self):
        # #1059: routing now picks among the listed models; with nothing it can rank in the list the run is refused
        # as before (a model the person names is refused too, see the tests above)
        args = ("--from", "claude", "--files", "2", "--coupling", "one", "--clarity", "goal", "--mode", "read", *QUIET)
        picked = self.j("run", *args, "--dry-run", "x")["first_rung"]          # routing picks this one
        agent, model = picked.split(":")[:2]
        self.allow(*(f"{a}:a-model-routing-did-not-pick" for a in ("codex", "claude", "gemini", "dsh")))
        r = self.ccx("run", *args, "x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout + r.stderr)
        self.assertEqual(self.started(), [])

    def test_resume_of_a_model_the_list_no_longer_has_stops(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode", "read",
                     *QUIET, "first")
        self.assertEqual(self.models("codex"), [SOL])
        self.allow(f"codex:{LUNA}")
        r = self.ccx("resume", out["run_id"], "go on")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        err = json.loads(r.stdout)["error"]
        self.assert_says_why(err, f"codex:{SOL}", [LUNA], step="resume")
        self.assertEqual(self.models("codex"), [SOL])                    # still just the first run

    def test_the_other_agent_is_not_touched_by_a_list_for_codex(self):
        self.allow(f"codex:{LUNA}")
        out = self.j("run", "--from", "user", "--to", "claude", "--model", "sonnet", "--effort", "medium",
                     "--mode", "read", *QUIET, "x")
        self.assertEqual((out["ok"], out["agent"]), (True, "claude"))
        self.assertEqual(self.models("claude"), ["sonnet"])

    def test_a_model_ccx_does_not_know_may_be_named_when_it_is_listed(self):
        self.allow("codex:gpt-9-new")
        out = self.j("run", "--from", "claude", "--to", "codex", "--model", "gpt-9-new", "--effort", "medium",
                     "--mode", "read", *QUIET, "x")
        self.assertTrue(out["ok"])
        self.assertEqual(self.models("codex"), ["gpt-9-new"])

    def test_a_provider_is_its_own_agent(self):
        self.allow("deepseek:deepseek-flash")
        env = {"DEEPSEEK_API_KEY": "sk-test"}
        err = self.refused_run("--from", "codex", "--provider", "deepseek", "--model", "deepseek-v4-pro",
                               "--mode", "read", *QUIET, "x", env=env)["error"]
        self.assert_says_why(err, "deepseek:deepseek-v4-pro", ["deepseek-flash"])
        self.assertEqual(self.started(), [])
        self.assertTrue(self.j("run", "--from", "codex", "--provider", "deepseek", "--model", "deepseek-flash",
                               "--mode", "read", *QUIET, "x", env=env)["ok"])

    def test_a_bad_list_stops_everything_before_a_start(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[security]\nallowed_models = ["codex:a:high"]\n', encoding="utf-8")
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", *QUIET, "x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("does not limit effort", json.loads(r.stdout)["error"])
        self.assertEqual(self.started(), [])


# ---- 4: the rungs ccx adds itself -------------------------------------------------------------------------------

class TestRungsCcxAdds(Base):
    ARGS = ("--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", *QUIET)

    def test_a_climb_outside_the_list_is_not_in_the_plan_and_is_not_made(self):
        base = self.j("run", *self.ARGS, "--dry-run", "x")
        self.assertGreater(len(base["rungs"]), 1)                       # without a list it can climb
        climb = [r.split(":")[1] for r in base["rungs"]]
        self.assertGreater(len(set(climb)), 1)
        self.allow(f"codex:{LUNA}")
        dry = self.j("run", *self.ARGS, "--dry-run", "x")
        self.assertEqual({r.split(":")[1] for r in dry["rungs"]}, {LUNA})
        al = dry["model_allowlist"]
        self.assertEqual(al["limited"], {"codex": [LUNA]})
        self.assertTrue(al["removed"])
        self.assertTrue(all(x["agent"] == "codex" and x["wanted"] != LUNA for x in al["removed"]))
        self.assertTrue(any("security.allowed_models" in c for c in dry["rung_why"]["changes"]))
        self.j("run", *self.ARGS, "x", env={"FAKE_STATUS": "blocked"})
        self.assertEqual(set(self.models("codex")), {LUNA})              # blocked, and it did not climb

    def test_a_listed_climb_does_not_make_an_unlisted_start_ok(self):
        self.allow(f"codex:{ASTRA}", f"codex:{SOL}")        # the tier's start (luna) is not listed, its climb is
        err = self.refused_run(*self.ARGS, "x")["error"]
        self.assert_says_why(err, f"codex:{LUNA}", [ASTRA, SOL], step="T1")
        self.assertEqual(self.started(), [])

    def test_dry_run_has_no_allowlist_item_without_a_list(self):
        base = self.j("run", *self.ARGS, "--dry-run", "x")
        self.assertNotIn("model_allowlist", base)
        self.allow("claude:sonnet")        # a list for an agent this plan does not use: nothing to say, nothing changes
        self.assertEqual(self.j("run", *self.ARGS, "--dry-run", "x"), base)
        self.allow(f"codex:{LUNA}", f"codex:{SOL}")        # every rung of the plan is listed: said, nothing removed
        dry = self.j("run", *self.ARGS, "--dry-run", "x")
        self.assertEqual(dry["model_allowlist"], {"limited": {"codex": [LUNA, SOL]}, "removed": []})
        self.assertEqual(dry["rungs"], base["rungs"])

    def test_cheap_first_rung_outside_the_list_is_dropped_and_the_plan_stays_as_it_was(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_check_baseline import repository
        repository(self.work)
        self.j("config", "set", "dispatch.cheap_first", "true")
        check = f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_none.py'
        args = ("--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "--check", check, *QUIET)
        base = self.j("run", *args, "--dry-run", "fix state.txt")
        self.assertEqual(base["first_rung"], f"codex:{LUNA}:low")       # cheap-first starts on luna
        self.allow(f"codex:{SOL}", f"codex:{ASTRA}")
        dry = self.j("run", *args, "--dry-run", "fix state.txt")
        self.assertEqual(dry["first_rung"], f"codex:{SOL}:medium")
        self.assertNotIn(LUNA, json.dumps(dry["rungs"]))
        self.assertTrue(any("cheap-first" in c and "security.allowed_models" in c for c in dry["rung_why"]["changes"]))
        self.j("run", *args, "fix state.txt", env={"FAKE_WRITE": "state.txt=edited"}, code=2)
        self.assertNotIn(LUNA, self.models("codex"))


# ---- 5: a model this account lacks ------------------------------------------------------------------------------

class TestModelUnavailable(Base):
    ARGS = ("--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "--no-fallback")

    def test_substitute_comes_from_the_list(self):
        self.allow(f"codex:{SOL}", f"codex:{ASTRA}")
        out = self.j("run", *self.ARGS, "x", env={"FAKE_UNSUPPORTED": SOL})
        self.assertEqual(self.models("codex"), [SOL, ASTRA])
        self.assertEqual(self.rec(out["run_id"])["attempts"][1]["substituted_for"], f"codex:{SOL}:medium")

    def test_substitute_skips_a_better_model_that_is_not_listed(self):
        self.allow(f"codex:{SOL}", f"codex:{LUNA}")     # astra is the usual swap; it is not listed, luna is
        out = self.j("run", *self.ARGS, "x", env={"FAKE_UNSUPPORTED": SOL})
        self.assertEqual(self.models("codex"), [SOL, LUNA])
        self.assertTrue(out["ok"])

    def test_no_listed_substitute_stops_with_the_model_error(self):
        self.allow(f"codex:{SOL}")
        out = self.j("run", *self.ARGS, "x", env={"FAKE_UNSUPPORTED": SOL}, code=2)
        self.assertEqual(self.models("codex"), [SOL])            # nothing else was tried
        self.assertEqual(out["kind"], "model")

    def test_a_known_unavailable_model_is_swapped_in_the_plan_from_the_list_too(self):
        self.j("run", *self.ARGS, "x", env={"FAKE_UNSUPPORTED": SOL})            # learns that sol is unavailable
        self.allow(f"codex:{SOL}", f"codex:{ASTRA}", f"codex:{LUNA}")
        dry = self.j("run", *self.ARGS, "--dry-run", "x")
        self.assertNotIn(SOL, dry["first_rung"])
        self.assertIn(dry["first_rung"].split(":")[1], (ASTRA, LUNA))


# ---- 6, 7: quota fallback and capacity switch ------------------------------------------------------------------

class TestOtherVendorTargets(Base):
    def test_quota_fallback_target_outside_the_list_is_not_used(self):
        # the fallback would be claude's T2 model; gemini is limited too, since the fallback now looks past an unlisted
        # first choice to any agent whose model is listed (#1059)
        self.allow(f"codex:{SOL}", "claude:opus", "gemini:an-unpriced-model")
        ask = ("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "x")
        out = self.j(*ask, env={"FAKE_STATUS_CODEX": "quota"})             # as shipped: the listed one of a higher tier
        self.assertEqual((out["agent"], self.models("claude")), ("claude", ["opus"]))
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "false").returncode, 0)
        out = self.j(*ask, env={"FAKE_STATUS_CODEX": "quota"}, code=2)
        self.assertEqual(self.models("claude"), ["opus"])                  # not started again
        self.assertEqual(out["kind"], "quota")
        self.assertNotIn("quota_fallback", self.rec(out["run_id"]))

    def test_quota_fallback_target_inside_the_list_still_works(self):
        sonnet = json.loads(self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "read",
                                     *QUIET, "--dry-run", "x").stdout)["rungs"][0].split(":")[1]
        self.allow(f"codex:{SOL}", f"claude:{sonnet}")
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET,
                     "x", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual(self.models("claude"), [sonnet])
        self.assertEqual(out["agent"], "claude")

    def test_capacity_switch_target_outside_the_list_stops(self):
        env = {"CCX_CODEX_BIN": str(FAKES / "fake_capacity.py"), "FAKE_CAPACITY_MODELS": SOL}
        self.allow(f"codex:{SOL}", "claude:opus")
        ask = ("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "x")
        out = self.j(*ask, env=env)                                         # as after a quota stop: the listed one of a higher tier
        self.assertEqual((out["agent"], self.models("claude")), ("claude", ["opus"]))
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "false").returncode, 0)
        out = self.j(*ask, env=env, code=2)
        self.assertEqual(self.models("claude"), ["opus"])                   # not started again
        self.assertEqual(out["kind"], "capacity")
        self.assertEqual(out["capacity_recovery"][-1]["action"], "stop")

    def test_capacity_switch_target_inside_the_list_still_works(self):
        env = {"CCX_CODEX_BIN": str(FAKES / "fake_capacity.py"), "FAKE_CAPACITY_MODELS": SOL}
        dry = self.j("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "read", *QUIET,
                     "--dry-run", "x")
        sonnet = dry["rungs"][0].split(":")[1]
        self.allow(f"codex:{SOL}", f"claude:{sonnet}")
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "x", env=env)
        self.assertEqual(out["agent"], "claude")
        self.assertEqual(self.models("claude"), [sonnet])


# ---- 8: the review fix round ----------------------------------------------------------------------------------

class TestFixRound(Base):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.work / "test_a.py").write_text("import a\nassert a.x < 100\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py", "test_a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def fix_round(self):
        # passes before the task and after the first run, fails after the fix round: a new failure, so ccx may climb
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n",
               "FAKE_WRITE_RESUMED": f"{self.work / 'a.py'}=x = 3000\n", "FAKE_REVIEW": "issues,pass"}
        r = self.ccx("run", "--to", "codex", "--model", SOL, "--effort", "xhigh", "--mode", "write", "--no-fallback",
                     "--review", "on", "--check", f'"{sys.executable}" -B test_a.py', "change x to 2 in a.py", env=env)
        out = json.loads(r.stdout)
        return self.rec(out["run_id"])

    def test_fix_round_climbs_to_another_model_without_a_list(self):
        rec = self.fix_round()
        self.assertEqual(rec["review_round"], 1)
        self.assertEqual([a["model"] for a in rec["attempts"]], [SOL, ASTRA])

    def test_fix_round_does_not_climb_to_a_model_outside_the_list(self):
        self.allow(f"codex:{SOL}")          # only codex is limited: the reviewer (claude) runs as before
        rec = self.fix_round()
        self.assertEqual(rec["review_round"], 1, rec)
        self.assertEqual([a["model"] for a in rec["attempts"]], [SOL])
        self.assertEqual(set(self.models("codex")), {SOL})
        self.assertTrue(any("security.allowed_models" in c for c in rec["rung_why"].get("changes", [])), rec["rung_why"])


class TestStrictEscalate(Base):
    """routing.strict_escalate lifts the first rung by itself (ccx's pick, not the caller's): outside the list it is
    refused, and the words say so; in a review fix round it ends the chain with the review's own result."""

    def setUp(self):
        super().setUp()
        self.j("config", "set", "routing.strict_escalate", "on")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.work / "test_a.py").write_text("import a\nassert a.x < 100\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py", "test_a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    # the cheap tier is a model the routing skill does not rate, so lifting it goes to the configured T2 floor, a
    # different model (with the rated luna the lift is luna:low -> luna:high, the same listed model)
    CHEAP = "gpt-6-nano"

    def cheap_tier(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[tiers.T1]\ncodex = {{ model = "{self.CHEAP}", effort = "low" }}\n', encoding="utf-8")

    def test_a_first_rung_lifted_by_strict_escalate_is_refused_with_its_own_name(self):
        self.cheap_tier()
        self.allow(f"codex:{self.CHEAP}")
        args = ("--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--no-fallback", *QUIET)
        err = self.refused_run(*args, "x")["error"]
        self.assert_says_why(err, f"codex:{SOL}", [self.CHEAP], step="strict_escalate")
        self.assertIn(f"codex:{self.CHEAP}:low", err)                          # what it was lifted from
        self.assertNotIn("(--model)", err)                                      # not the first attempt's wording
        self.assertNotIn("resumed", err)
        self.assertEqual(self.started(), [])

    def test_a_fix_round_that_wants_a_lifted_rung_outside_the_list_returns_the_outer_result(self):
        self.cheap_tier()
        self.allow(f"codex:{self.CHEAP}")
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,pass",
               "FAKE_REVIEW_MUST": "[must] a.py:1 — must return the exact output"}
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--no-fallback",
                     "--review", "on", "--check", f'"{sys.executable}" -B test_a.py', "change x to 2 in a.py", env=env)
        out = json.loads(r.stdout)
        self.assertNotIn("error", out, r.stdout + r.stderr)             # the outer result, not an exit-3 refusal
        self.assertNotEqual(r.returncode, 3)
        rec = self.rec(out["run_id"])
        self.assertEqual(rec["kind"], "review_issues")
        self.assertEqual(rec.get("review_round", 0), 0)
        gate = rec["model_allowlist"]
        self.assertEqual((gate["action"], gate["step"]), ("stop", "the fix round after the review"))
        self.assertEqual(gate["wanted"], SOL)
        self.assertIn("security.allowed_models", gate["why"])
        self.assertIn("strict_escalate", gate["why"])
        self.assertEqual(self.models("codex"), [self.CHEAP])             # only the outer run ever started


# ---- 9: --bg ---------------------------------------------------------------------------------------------------

class TestBackground(Base):
    def test_bg_refusal_is_a_finished_record_and_show_wait_returns(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode", "read",
                     *QUIET, "--bg", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rid = json.loads(r.stdout)["run_id"]
        t0 = time.time()
        shown = self.ccx("show", rid, "--wait", "60")
        self.assertLess(time.time() - t0, 50, shown.stdout + shown.stderr)
        rec = self.rec(rid)
        self.assertEqual((rec["state"], rec["ok"], rec["kind"]), ("finished", False, "refused"))
        self.assert_says_why(rec["error"], f"codex:{SOL}", [LUNA])
        self.assertEqual(self.started(), [])

    def test_bg_wait_in_one_call_reports_the_refusal(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode", "read",
                     *QUIET, "--bg", "--wait", "60", "x")
        out = json.loads(r.stdout)
        self.assertEqual((out["ok"], out["kind"]), (False, "refused"), r.stdout + r.stderr)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.started(), [])

    def test_bg_resume_refusal_is_a_finished_record_too(self):
        first = self.j("run", "--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode",
                       "read", *QUIET, "first")
        self.allow(f"codex:{LUNA}")
        r = self.ccx("resume", first["run_id"], "--bg", "--wait", "60", "go on")
        out = json.loads(r.stdout)
        self.assertEqual((out["ok"], out["kind"]), (False, "refused"), r.stdout + r.stderr)
        self.assertEqual(self.models("codex"), [SOL])


# ---- the start point itself (the check that needs no earlier step to have seen the model) ------------------------

class TestStartGuard(Base):
    """run() is driven in this process with a first_plan that lets an unlisted rung through, as a step added later
    that forgot the list would: the attempt must still not start."""

    def run_with(self, make_plan, status=None):
        import os
        from unittest import mock
        from ccx import delegate
        from ccx.config import Paths
        from ccx.plan import _rung_spec
        real = delegate.first_plan

        def leaky(req, pp, c, max_esc):
            plan, requested, cheap, env, before = real(req, pp, c, max_esc)
            return make_plan(plan, _rung_spec), requested, cheap, env, before

        req = delegate.Request(to="codex", brief="x", tier="T1", mode="read", cwd=self.work, caller="user",
                               review="off", ephemeral=True, fallback=False)
        extra = {"FAKE_LOG": str(self.log), **({"FAKE_STATUS": status} if status else {})}
        with mock.patch.object(delegate, "first_plan", leaky), mock.patch.dict(os.environ, extra):
            return delegate.run(req, Paths(self.hub))

    def test_a_later_rung_that_slipped_past_the_plan_is_not_started(self):
        self.allow(f"codex:{LUNA}")
        rec = self.run_with(lambda plan, spec: [plan[0], spec(f"codex:{SOL}:medium")], status="blocked")
        self.assertEqual(self.models("codex"), [LUNA])                  # luna ran, was blocked, sol did not start
        guard = rec["model_allowlist"]
        self.assertEqual((guard["agent"], guard["wanted"], guard["action"]), ("codex", SOL, "stop"))
        self.assertIn("security.allowed_models", guard["why"])
        self.assertIn("attempt 2", guard["step"])
        self.assertEqual(len(rec["attempts"]), 1)
        self.assertNotEqual(rec["kind"], "model")                       # "model" would ask for a replacement
        self.assertEqual(rec["kind"], rec["attempts"][-1]["kind"])      # the last attempt's kind stays

    def test_a_first_rung_that_slipped_past_the_plan_ends_as_refused(self):
        self.allow(f"codex:{LUNA}")
        rec = self.run_with(lambda plan, spec: [spec(f"codex:{SOL}:medium")])
        self.assertEqual(self.started(), [])
        self.assertEqual((rec["ok"], rec["kind"], rec["attempts"]), (False, "refused", []))
        self.assertEqual(rec["model_allowlist"]["wanted"], SOL)
        self.assertIn("security.allowed_models", rec["error"])


# ---- 10: the structure ------------------------------------------------------------------------------------------

def _files():
    return [f for f in (ROOT / "ccx").rglob("*.py")]


def _starts_models(tree: ast.AST) -> bool:
    """Does this module subscript BUILDERS, or call execute imported from runners?"""
    runner_execute = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                      and (n.module or "").split(".")[-1] == "runners" for a in n.names if a.name == "execute"}
    runner_alias = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                    for a in n.names if a.name == "runners" and (n.module or "") in ("", "ccx")}
    for n in ast.walk(tree):
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "BUILDERS":
            return True
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute) and n.value.attr == "BUILDERS":
            return True
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr == "get" and (   # BUILDERS.get("codex") / runners.BUILDERS.get(..)
                    (isinstance(f.value, ast.Name) and f.value.id == "BUILDERS")
                    or (isinstance(f.value, ast.Attribute) and f.value.attr == "BUILDERS")):
                return True
            if (isinstance(f, ast.Name) and f.id == "getattr" and len(n.args) >= 2   # getattr(runners, "execute")
                    and isinstance(n.args[0], ast.Name) and n.args[0].id in runner_alias
                    and isinstance(n.args[1], ast.Constant) and n.args[1].value in ("execute", "BUILDERS")):
                return True
            if isinstance(f, ast.Name) and f.id in runner_execute:
                return True
            if isinstance(f, ast.Attribute) and f.attr == "execute" and isinstance(f.value, ast.Name) \
                    and f.value.id in runner_alias:
                return True
    return False


def test_only_delegate_starts_a_model_through_the_builders():
    users = sorted(f.relative_to(ROOT).as_posix() for f in _files() if _starts_models(ast.parse(f.read_text(encoding="utf-8"))))
    assert users == ["ccx/delegate.py"]


def test_the_structure_check_sees_what_it_should():
    hits = {
        "from .runners import BUILDERS, execute\nx = BUILDERS['codex']()\n": True,
        "from .runners import execute\nexecute('c', 1)\n": True,
        "from .runners import execute as go\ngo('c', 1)\n": True,
        "from . import runners\nrunners.execute('c', 1)\n": True,
        "from . import runners\nx = runners.BUILDERS['claude']\n": True,
        "from .runners import BUILDERS\nb = BUILDERS.get('codex')\n": True,
        "from . import runners\nb = runners.BUILDERS.get('codex')\n": True,
        "from . import runners\nrun = getattr(runners, 'execute')\n": True,
        "d = {}\nd.get('x')\ngetattr(d, 'execute')\n": False,
        "def execute(a):\n    return a\nexecute(1)\n": False,                # review_tests / ui: an unrelated name
        "class X:\n    def execute(self):\n        return 1\nX().execute()\n": False,
        "from .agents import bin_argv\nbin_argv('codex')\n": False,
    }
    for source, hit in hits.items():
        assert _starts_models(ast.parse(source)) is hit, source


def test_runners_itself_defines_but_does_not_call_the_pair():
    src = (ROOT / "ccx" / "runners.py").read_text(encoding="utf-8")
    assert "BUILDERS" in src and "def execute" in src
    assert not _starts_models(ast.parse(src))


# ---- 11: no list, no change -------------------------------------------------------------------------------------

# Keys dropped from both sides before comparing: ids and times differ every run; the probabilities (`p`, `chain_p`),
# `stale` (days since the prices were checked) and `readiness` (which login files this machine has) follow the priors,
# the price list or the login files, so a change that has nothing to do with the list would turn the test red.
# Everything else in the output, including the order of the keys, is still compared.
VOLATILE = ("run_id", "ts", "p", "chain_p", "stale", "readiness")


def _normalise(obj, roots):
    """Drop what changes from run to run (VOLATILE keys, folders, times) and keep every other byte of the JSON."""
    if isinstance(obj, dict):
        return {k: _normalise(v, roots) for k, v in obj.items() if k not in VOLATILE}
    if isinstance(obj, list):
        return [_normalise(x, roots) for x in obj]
    if isinstance(obj, str):
        for r in roots:
            obj = obj.replace(r, "<dir>")
        return re.sub(r"\b20\d\d-\d\d-\d\d[T ]\d\d:\d\d:\d\d\S*", "<time>", obj)
    return obj


class TestNoListNoChange(Base):
    # The snapshot (tests/data/allowlist_dry_run_1059.json) is what `collect()` below printed on the commit before this
    # change (8505c502, origin/main). `collect()` and `_normalise` exist only in this file, so to regenerate it: check
    # that commit out in a clean tree, copy this test file into it, run `collect()` there (the same fake CLIs, a fresh
    # hub), and write the result with json.dumps(indent=1, ensure_ascii=False). The file now in the repo is that raw
    # output with the VOLATILE keys (see above) removed, which is also what `_normalise` does to the output now
    # compared. Regenerate it only for a change of the output that is meant to happen without a list.
    COMMON = ("--no-ab", "--review", "off", "--new", "--context", "off")

    def dry(self, *args, env=None):
        r = self.ccx("run", *args, "--dry-run", "x", env=env)
        self.assertIn(r.returncode, (0, 2, 3), r.stdout + r.stderr)
        text = r.stdout
        return {"exit": r.returncode, "stdout": _normalise(json.loads(text), [str(self.hub), str(self.work)])}

    def collect(self, resume=True):
        out = {}
        out["named_codex"] = self.dry("--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium",
                                      "--mode", "read", *self.COMMON)
        out["named_claude"] = self.dry("--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "medium",
                                       "--mode", "read", *self.COMMON)
        out["tier_t1"] = self.dry("--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", *self.COMMON)
        out["tier_t2_no_escalate"] = self.dry("--from", "claude", "--to", "codex", "--tier", "T2", "--no-escalate",
                                              "--mode", "read", *self.COMMON)
        out["auto"] = self.dry("--from", "claude", "--files", "2", "--coupling", "one", "--clarity", "goal",
                               "--mode", "read", *self.COMMON)
        out["auto_other_caller"] = self.dry("--from", "codex", "--tier", "T2", "--mode", "read", *self.COMMON)
        out["provider"] = self.dry("--from", "codex", "--provider", "deepseek", "--model", "deepseek-v4-pro",
                                   "--mode", "read", *self.COMMON, env={"DEEPSEEK_API_KEY": "sk-test"})
        check = f'"{sys.executable}" -c "pass"'
        out["write_with_check"] = self.dry("--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write",
                                           "--check", check, *self.COMMON)
        from test_check_baseline import repository
        repository(self.work)
        self.j("config", "set", "dispatch.cheap_first", "true")
        pytest_check = f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_none.py'
        out["cheap_first"] = self.dry("--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write",
                                      "--check", pytest_check, *self.COMMON)
        self.j("config", "set", "dispatch.cheap_first", "false")
        if not resume:
            return out
        # resume: a real run, then `ccx resume`; what it planned and kept
        first = self.j("run", "--from", "claude", "--to", "codex", "--model", SOL, "--effort", "medium", "--mode",
                       "read", *self.COMMON, "first")
        again = self.j("resume", first["run_id"], "go on")
        rec = self.rec(again["run_id"])
        out["resume"] = _normalise({"planned_first_rung": rec["planned_first_rung"], "rung_why": rec["rung_why"],
                                    "rungs": [a["rung"] for a in rec["attempts"]], "ok": rec["ok"],
                                    "no_new_keys": sorted(k for k in rec if "allow" in k)},
                                   [str(self.hub), str(self.work)])
        return out

    def test_dry_run_and_resume_are_what_they_were_before_this_change(self):
        now = self.collect()
        want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        assert list(now) == list(want)
        for name in want:
            self.assertEqual(now[name], want[name], name)
            self.assertEqual(json.dumps(now[name]), json.dumps(want[name]), name)      # also the order of the keys
        for name in want:
            if isinstance(now[name].get("stdout"), dict):
                self.assertNotIn("model_allowlist", now[name]["stdout"], name)

    def test_a_list_that_names_everything_used_changes_only_the_new_item(self):
        # the same commands with a list that allows all they use: the output is the snapshot plus the new item
        rungs = set()
        want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        for name, v in want.items():
            if name != "resume":
                rungs.update(tuple(r.split(":")[:2]) for r in v["stdout"].get("rungs", []))
        self.allow(*sorted(f"{a}:{m}" for a, m in rungs))
        now = self.collect(resume=False)
        for name, got in now.items():
            got["stdout"].pop("model_allowlist", None)
            self.assertEqual(got, want[name], name)
