"""#1059, the rest: security.allowed_models for the places the first two steps left open. Fake CLIs only; every test
counts how often a model outside the list was started (it must be zero) and reads what the receipt says.

  1  paths that start a model without going through delegate.run: the quota probe, `ccx relay continue`,
     contract_semantic;
  2  paths that start several steps: `ccx way`, `ccx discuss`, `ccx batch`, a pre-authorised proposal;
  3  paths where ccx picks the model itself: it picks among the listed ones (the --b pick, `--to auto` by tier, the
     quota fallback, a reviewer), and says so when there is none."""
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_relay  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_queue_pipeline import checked_output  # noqa: E402
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_pipeline_run_917 import Base as PipelineBase  # noqa: E402

LUNA, SOL, ASTRA = "gpt-6-luna", "gpt-6.1-sol", "gpt-6-astra"     # tiers.T1.codex / T2.codex / T3.codex
QUIET = ("--new", "--context", "off", "--no-ab", "--review", "off")


# ---- 1: starting a model without delegate.run ------------------------------------------------------------------------

class TestQuotaProbe(Base):
    PROBE = {"CCX_NO_QUOTA_PROBE": "0"}

    def probe(self):
        r = self.ccx("quota", "--probe", env=self.PROBE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_the_probe_is_not_started_for_a_t1_model_outside_the_list(self):
        self.allow("claude:opus")                       # the probe would use tiers.T1.claude (haiku)
        r = self.probe()
        self.assertEqual(self.models("claude"), [])
        self.assertIn("quota probe", r.stderr)
        self.assertIn("security.allowed_models", r.stderr)
        self.assertNotIn("warning", r.stderr)           # left out on purpose, not a failed probe

    def test_the_skip_is_in_the_refresh_record_so_a_later_command_does_not_ask_again(self):
        self.allow("claude:opus")
        self.probe()
        state = json.loads((self.hub / "ccx" / "quota-refresh.json").read_text(encoding="utf-8"))
        self.assertIn("security.allowed_models", state["claude"]["skipped"])
        self.assertEqual(self.models("claude"), [])

    def test_a_listed_t1_model_is_probed_as_before(self):
        self.allow("claude:haiku")
        self.probe()
        self.assertEqual(self.models("claude"), ["haiku"])

    def test_a_list_for_another_agent_leaves_the_probe_alone(self):
        self.allow(f"codex:{SOL}")
        self.probe()
        self.assertEqual(self.models("claude"), ["haiku"])


class TestRelayContinue(Env):                    # test_relay's own set-up, borrowed below
    setUp = test_relay.TestRelay.setUp
    git = test_relay.TestRelay.git
    enable = test_relay.TestRelay.enable
    capture = test_relay.TestRelay.capture

    def cont(self, packet, *extra, to="codex"):
        return self.ccx("relay", "continue", packet, "--to", to, "--budget-seconds", "30", "--old-stopped", *extra)

    def test_a_limited_target_is_refused_before_anything_starts(self):
        self.enable()
        packet = self.capture()
        self.ccx("config", "set", "security.allowed_models", f"codex:{SOL}")
        r = self.cont(packet, "--launch")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout)
        self.assertIn(SOL, r.stdout)                                    # what it may use instead
        self.assertIn("Nothing was started", r.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())

    def test_the_preview_says_the_same_instead_of_showing_a_command_line_that_would_not_start(self):
        self.enable()
        packet = self.capture()
        self.ccx("config", "set", "security.allowed_models", f"codex:{SOL}")
        r = self.cont(packet)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout)

    def test_the_other_vendor_is_not_limited_by_a_list_for_this_one(self):
        self.enable()
        packet = self.capture(source="codex")
        self.ccx("config", "set", "security.allowed_models", f"codex:{SOL}")
        r = self.cont(packet, "--launch", to="claude")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.work / "relay-fake-call.json").exists())

    def test_without_a_list_it_starts_as_before(self):
        self.enable()
        packet = self.capture()
        r = self.cont(packet, "--launch")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.work / "relay-fake-call.json").exists())


class TestContractSemantic(Base):
    SOURCES = {"task": "Return 2.", "user_words": "Return 2."}

    def call(self, cfg, model="haiku"):
        from ccx.contract_semantic import generate_semantic
        with mock.patch("ccx.contract_semantic.subprocess.run") as run:
            out = generate_semantic(self.SOURCES, budget=.1, model=model, cli=["claude"], cfg=cfg)
        return out, run

    def test_a_model_outside_the_list_is_not_started_and_the_contract_says_why(self):
        out, run = self.call({"security": {"allowed_models": ["claude:opus"]}})
        run.assert_not_called()
        self.assertEqual((out["model_calls"], out["cost_usd"], out["exit_code"]), (0, 0.0, None))
        reasons = out["contract"]["unknown_reasons"]
        self.assertTrue(any("security.allowed_models" in x and "not started" in x for x in reasons), reasons)

    def test_a_listed_model_reaches_the_cli(self):
        _, run = self.call({"security": {"allowed_models": ["claude:haiku"]}})
        self.assertEqual(run.call_count, 1)             # the (mocked) CLI is asked, whatever it answers

    def test_no_list_is_as_before(self):
        _, run = self.call({})
        self.assertEqual(run.call_count, 1)


# ---- 2: several steps -----------------------------------------------------------------------------------------------

class TestWay(Base):
    def test_a_later_step_outside_the_list_stops_the_whole_way_before_the_first(self):
        self.allow("claude:opus", f"codex:{LUNA}")                       # T2 is sonnet / sol: neither is listed
        r = self.ccx("way", "--risk", "visible", "--with", "codex,claude", "do x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        text = json.loads(r.stdout)["error"]
        self.assert_says_why(text, "claude:sonnet", ["opus"])
        self.assertIn("plan step", text)                                 # the first step that cannot start
        self.assertIn("Nothing was started", text)
        self.assertEqual(self.started(), [])

    def test_the_planner_does_not_run_when_the_builder_would_be_refused(self):
        self.allow("claude:opus")                                        # claude builds (sonnet): refused; codex plans
        r = self.ccx("way", "--risk", "visible", "--with", "claude,codex", "do x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("build step (claude)", json.loads(r.stdout)["error"])
        self.assertEqual(self.started(), [])

    def test_two_versions_stop_before_the_first_version(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("way", "--risk", "critical", "--yes", "--with", "claude,codex", "do x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(self.started(), [])

    def test_the_dry_run_says_what_the_run_would(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("way", "--risk", "visible", "--with", "claude,codex", "--dry-run", "do x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout)

    def test_a_list_that_allows_every_step_runs_it(self):
        self.allow(f"codex:{SOL}", "claude:sonnet")
        out = self.j("way", "--risk", "visible", "--with", "claude,codex", "do x")
        self.assertEqual(out["state"], "done", out)
        self.assertEqual(set(self.models("codex")), {SOL})


class TestDiscuss(Base):
    def test_no_turn_starts_when_one_taker_is_outside_the_list(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("discuss", "--with", "claude,codex", "--rounds", "1", "x?")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_says_why(json.loads(r.stdout)["error"], "codex:" + SOL, [LUNA])
        self.assertEqual(self.started(), [])           # the proposer (claude) did not talk first

    def test_the_dry_run_says_the_same(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("discuss", "--with", "claude,codex", "--dry-run", "x?")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout)

    def test_a_listed_discussion_runs(self):
        self.allow(f"codex:{SOL}")
        out = self.j("discuss", "--with", "claude,codex", "--rounds", "1", "x?")
        self.assertEqual(out["state"], "done", out)


class TestBatch(Base):
    def plan(self, *tasks):
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": list(tasks)}), encoding="utf-8")
        return str(f)

    def tasks(self):
        return [{"id": "ok", "to": "codex", "model": LUNA, "brief": "reformat a.py"},
                {"id": "no", "to": "codex", "model": SOL, "brief": "reformat b.py"},
                {"id": "free", "to": "claude", "tier": "T2", "brief": "review c.py"}]

    def check(self, out):
        self.assertEqual([x["agent"] for x in out["results"]], ["codex", "claude"])      # the others ran, with results
        refused = out["do_yourself"]
        self.assertEqual([x["id"] for x in refused], ["no"])
        self.assertEqual(refused[0]["refused"], "security.allowed_models")
        self.assert_says_why(refused[0]["advice"], "codex:" + SOL, [LUNA])
        self.assertEqual(self.models("codex"), [LUNA])                                   # SOL: never started

    def test_a_refused_task_is_left_out_and_the_others_run(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("batch", self.plan(*self.tasks()), "--from", "user")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.check(json.loads(r.stdout))

    def test_a_task_whose_pick_has_nothing_listed_is_refused_and_the_others_run(self):
        self.allow("codex:an-unpriced-model")           # codex has nothing task-routing can rank; claude is free
        tasks = [{"id": "no", "to": "codex", "b": 4, "brief": "reformat a.py"},
                 {"id": "free", "to": "claude", "tier": "T2", "brief": "review c.py"}]
        r = self.ccx("batch", self.plan(*tasks), "--from", "user")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual([x["agent"] for x in out["results"]], ["claude"])
        self.assertEqual([(x["id"], x.get("refused")) for x in out["do_yourself"]], [("no", "security.allowed_models")])
        self.assertEqual(self.models("codex"), [])

    def test_the_same_with_lanes(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("batch", self.plan(*self.tasks()), "--from", "user", "--lanes", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.check(json.loads(r.stdout))


class TestPreauthorisedProposalIsNotUsedUp(Base):
    LEAD = ("--to", "codex", "--lead", "claude:opus:high", "--lead-ctx", "0")

    def test_a_refusal_leaves_the_proposal_for_the_retry(self):
        from ccx import proposals
        from ccx.config import paths
        self.j("config", "set", "policy.picked", "cheapest")       # what only the person does: pick a tier
        prop = self.j("propose", "--minutes", "30", "--files", "2", *self.LEAD, "add a parser")["proposal"]
        self.j("config", "set", "security.allowed_models", f"codex:{ASTRA}")
        args = ("run", "--from", "claude", "--to", "codex", "--model", SOL, "--tradeoff", "save", "--review", "off",
                "--proposal", prop,
                "--minutes", "30", "--files", "2", "--kind", "code", "add a parser")
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout)
        self.assertFalse(proposals.claimed(paths(), prop))                # still unused
        self.assertEqual([c for c in self.calls() if c.get("agent") == "codex" and c.get("argv")
                          and any(m.startswith("gpt") for m in c["argv"])], [])
        self.j("config", "set", "security.allowed_models", "")
        out = self.j(*args)                                                # the same proposal, the same command
        self.assertEqual(out["status"], "done", out)


# ---- 3: ccx picks among the listed models ----------------------------------------------------------------------------

class TestPicksAmongTheListed(Base):
    def test_the_b_pick_takes_a_listed_rung_not_one_that_is_then_refused(self):
        self.allow("claude:opus", f"codex:{LUNA}")
        dry = self.j("run", "--from", "user", "--b", "4", "--review", "off", "--dry-run", "implement parser")
        self.assertTrue(all(r.split(":")[1] in ("opus", LUNA) for r in dry["rungs"]), dry["rungs"])
        out = self.j("run", "--from", "user", "--b", "4", "--review", "off", "implement parser")
        self.assertEqual(out["status"], "done", out)
        self.assertTrue(all(m in ("opus", LUNA) for m in self.models("claude") + self.models("codex")))
        self.assertEqual(out["route"]["rung"].split(":")[1], dry["first_rung"].split(":")[1])

    def test_route_says_a_listed_rung(self):
        self.allow("claude:opus", f"codex:{LUNA}")
        rung = self.j("route", "--b", "4")["rung"]
        self.assertIn(rung.split(":")[1], ("opus", LUNA))

    def nothing_priced(self):
        self.allow("claude:an-unpriced-model", "codex:an-unpriced-model")

    def test_nothing_priced_in_the_list_is_refused_as_before_and_says_why(self):
        self.nothing_priced()
        r = self.ccx("run", "--from", "user", "--b", "4", "--review", "off", "implement parser")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout + r.stderr)
        self.assertIn("not delegated", r.stdout + r.stderr)          # the reason: nothing task-routing can rank
        self.assertEqual(self.started(), [])

    def test_the_same_under_bg_is_a_finished_refused_record(self):
        self.nothing_priced()
        r = self.ccx("run", "--from", "user", "--b", "4", "--review", "off", "--bg", "implement parser")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rid = json.loads(r.stdout)["run_id"]
        shown = self.ccx("show", rid, "--wait", "60")              # the detached half writes the record
        rec = self.rec(rid)
        self.assertEqual((rec["state"], rec["ok"], rec["kind"]), ("finished", False, "refused"), shown.stdout)
        self.assertIn("security.allowed_models", rec["error"])
        self.assertEqual(self.started(), [])
        self.assertIn(rid, self.sent_off)                          # so the clean-up waits for its last file (below)

    def test_the_clean_up_waits_for_the_last_file_of_a_refused_run(self):          # #2365
        d = self.hub / "ccx" / "runs" / "refused-1"
        d.mkdir(parents=True)
        (d / "bg.log").write_text("", encoding="utf-8")
        for kind, waited_for in (("refused", ["refused-1"]), ("not_delegated", ["refused-1"]), ("error", [])):
            with self.subTest(kind=kind):
                (d / "run.json").write_text(json.dumps({"state": "finished", "ok": False, "kind": kind}), encoding="utf-8")
                self.sent_off = frozenset()
                self.assertEqual(self._still_closing(), [])        # made by hand: nobody writes on
                self.sent_off = frozenset({"refused-1"})
                self.assertEqual(self._still_closing(), waited_for)
        self.sent_off = frozenset({"refused-1"})
        (d / "run.json").write_text(json.dumps({"state": "finished", "ok": False, "kind": "refused"}), encoding="utf-8")
        (d / "wake.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self._still_closing(), [])

    def test_route_and_the_other_advice_commands_say_it_and_do_not_crash(self):
        self.nothing_priced()
        for args in (("route", "--b", "4"), ("route", "--b", "4", "--lead", "claude:opus:high")):
            r = self.ccx(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("security.allowed_models", json.loads(r.stdout)["advice"])

    def test_a_listed_pick_in_the_queue_is_made_among_the_listed(self):
        self.allow(f"codex:{SOL}")                      # codex's default pick, luna, is out; sol is listed and priced
        (self.work / "a.txt").write_text("fix a", encoding="utf-8")
        item = self.j("q", "add", "fix a", "--brief", "a.txt", "--minutes", "5", "--to", "codex",
                      "--check", checked_output(self.env))
        out = self.j("q", "run", "--max", "1", "--from", "claude")
        self.assertEqual(out["results"][0]["status"], "done", out)
        self.assertEqual(self.models("codex"), [SOL])

    def test_an_error_that_is_not_the_lists_is_said_as_it_is(self):
        self.nothing_priced()
        r = self.ccx("run", "--from", "user", "--b", "4", "--tradeoff", "no-such-tradeoff", "--review", "off", "x")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("not delegated", r.stdout + r.stderr)
        self.assertEqual(self.started(), [])

    def test_to_auto_by_tier_takes_the_agent_whose_tier_model_is_listed(self):
        self.allow(f"codex:{LUNA}")                       # T2 codex = sol is out; claude is not limited
        out = self.j("run", "--from", "user", "--tier", "T2", "--review", "off", *QUIET[:-2], "--mode", "read", "x")
        self.assertEqual((out["agent"], out["status"]), ("claude", "done"), out)
        self.assertEqual(self.models("codex"), [])

    def test_a_person_who_names_the_agent_is_refused_not_moved(self):
        self.allow(f"codex:{LUNA}")
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--review", "off", "--mode", "read", "x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(self.models("codex"), [])


class TestFallbackAmongTheListed(Base):
    def test_the_quota_fallback_goes_to_the_listed_one_not_only_the_first_choice(self):
        # claude: sonnet and gemini's flash are both reachable; the list leaves only gemini's
        from ccx import plan
        from ccx.delegate import Request
        from ccx.config import load_config, paths
        self.allow("claude:opus", "gemini:flash")
        p = paths()
        cfg = load_config(p)
        req = Request(to="codex", brief="x", tier="T2")
        failed = {"agent": "codex", "model": SOL, "effort": "medium", "tier": "T2", "rung": f"codex:{SOL}:medium"}
        with mock.patch.object(plan, "auto_quota_agents", side_effect=lambda cfg_, agents: ["claude", "gemini"]), \
                mock.patch.object(plan, "quota_candidates",
                                  side_effect=lambda p_, c_, agents, *a, **k: {"eligible": list(agents),
                                                                              "candidates": list(agents)}):
            fb = plan._fallback_plan(req, p, cfg, failed)
        self.assertEqual((fb or {}).get("agent"), "gemini", fb)

    def _fallback(self, ready):
        """_fallback_plan for a codex quota stop, with `ready` as the other tools the readiness check lets through."""
        from ccx import plan
        from ccx.delegate import Request
        from ccx.config import load_config, paths
        p = paths()
        req = Request(to="codex", brief="x", tier="T2")
        failed = {"agent": "codex", "model": SOL, "effort": "medium", "tier": "T2", "rung": f"codex:{SOL}:medium"}
        states = {"claude": {"state": "ready"}, "gemini": {"state": "ready"}}
        states = {a: (s if a in ready else {"state": "not_logged_in"}) for a, s in states.items()}
        with mock.patch.object(plan, "auto_quota_agents", side_effect=lambda cfg_, agents: ["claude", "gemini"]), \
                mock.patch.object(plan, "quota_candidates",
                                  side_effect=lambda p_, c_, agents, *a, **k: {
                                      "eligible": [x for x in agents if x in ready], "candidates": list(agents),
                                      "readiness": {x: states[x] for x in agents}}):
            fb = plan._fallback_plan(req, p, load_config(p), failed)
            why = plan.no_switch_reason(p, load_config(p), "codex")
        return fb, why, (req.allowlist_note or {}).get("stopped")

    def test_logged_out_ones_are_left_out_first_and_that_is_the_reason_when_none_is_left(self):
        self.allow("claude:an-unpriced-model", "gemini:an-unpriced-model")      # the list would leave none either
        fb, why, stopped = self._fallback(ready=[])
        self.assertEqual((fb, stopped), (None, None))                           # nothing for the list to have stopped
        self.assertEqual(why, "claude, gemini: not logged in")   # one reason: quota_no_switch's

    def test_when_only_the_list_leaves_none_that_is_the_reason_and_the_login_one_is_not_written(self):
        self.allow("claude:an-unpriced-model", "gemini:an-unpriced-model")
        fb, why, stopped = self._fallback(ready=["claude", "gemini"])
        self.assertIsNone(fb)
        self.assertIsNotNone(stopped)                                           # model_allowlist says it
        self.assertIsNone(why)                                                  # and quota_no_switch stays silent

    def test_a_logged_out_one_is_skipped_and_the_listed_ready_one_is_taken(self):
        self.allow("claude:opus", "gemini:flash")
        fb, why, stopped = self._fallback(ready=["gemini"])
        self.assertEqual((fb or {}).get("agent"), "gemini", fb)


# ---- reviewers --------------------------------------------------------------------------------------------------------

class TestReviewers(Base):
    def cfg(self, *entries, **review):
        from ccx.config import load_config, paths
        cfg = load_config(paths())
        cfg["security"] = {"allowed_models": list(entries)}
        cfg["review"] = {**(cfg.get("review") or {}), **review}
        return cfg

    def test_an_unlisted_reviewer_is_left_out_and_the_next_one_is_tried(self):
        from ccx import review
        cfg = self.cfg("claude:opus", also=["claude:opus:high"])
        left = []
        got = review.reviewers(cfg, "codex", lambda a: True, unlisted=left)
        self.assertIn(("claude", "opus", "high"), got)
        self.assertTrue(all(m == "opus" for a, m, _ in got if a == "claude"), got)
        self.assertTrue(left, "the T1 reviewer outside the list is reported")

    def test_without_a_list_nothing_changes(self):
        from ccx import review
        cfg = self.cfg()
        cfg["security"] = {"allowed_models": []}
        left = []
        got = review.reviewers(cfg, "codex", lambda a: True, unlisted=left)
        self.assertEqual(left, [])
        self.assertTrue(any(a == "claude" for a, _, _ in got))

    def test_no_listed_reviewer_is_said_in_the_receipt_and_nothing_starts(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        self.allow(f"codex:{LUNA}", "claude:an-unpriced-model", "gemini:an-unpriced-model")   # every other vendor
        r = self.ccx("run", "--to", "codex", "--model", LUNA, "--mode", "write", "--review", "on", "change x in a.py",
                     env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        # #1315: the other vendors are all outside the list, so the allowed same vendor reviews (not independent)
        # and the receipt says why; no reviewer of another vendor was started
        self.assertIs(rec["review"]["same_vendor"], True)
        self.assertIn("security.allowed_models", rec["review"]["note"])
        self.assertEqual([m for a, m in self.started() if a != "codex"], [])     # no reviewer was started


# ---- the receipt ------------------------------------------------------------------------------------------------------

class TestReceipt(Base):
    def stopped_fallback(self):
        # codex runs out of quota; the other vendors' tier models are not in the list: the fallback does not start (with
        # names in defaults.crash_fallback a listed model of a higher tier would go on: claude:opus)
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "false").returncode, 0)
        self.allow(f"codex:{SOL}", "claude:opus", "gemini:an-unpriced-model")
        return self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "x",
                      env={"FAKE_STATUS_CODEX": "quota"}, code=2)

    def test_the_plain_receipt_says_which_step_the_list_stopped_and_why(self):
        out = self.stopped_fallback()
        note = out["model_allowlist"]                   # not only in run.json: the lead reads this
        self.assertIn("quota fallback", note["step"])
        self.assertEqual(note["action"], "stop")
        self.assertIn("security.allowed_models", note["why"])
        self.assertEqual(self.started("claude"), [])

    def test_no_list_adds_nothing_to_the_receipt(self):
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", *QUIET, "x",
                     env={"FAKE_STATUS_CODEX": "quota"})                 # no list: it falls back, nothing to say
        self.assertNotIn("model_allowlist", out)
        self.assertNotIn("model_allowlist_earlier", out)

    def test_show_does_not_wait_for_a_fix_round_the_list_refused(self):
        from ccx.commands.records import _fix_may_start
        from ccx.delegate import FIX_ROUND_STEP
        rec = {"state": "finished", "kind": "review_issues", "session_id": "s"}
        self.assertTrue(_fix_may_start(rec))
        self.assertFalse(_fix_may_start({**rec, "model_allowlist": {"step": FIX_ROUND_STEP}}))
        self.assertFalse(_fix_may_start({**rec, "model_allowlist": {"step": "the quota fallback from x"},
                                         "model_allowlist_earlier": [{"step": FIX_ROUND_STEP}]}))
        self.assertTrue(_fix_may_start({**rec, "model_allowlist": {"step": "the quota fallback from x"}}))

    def test_a_second_stop_keeps_the_first(self):
        from ccx.delegate import _stopped_by_list
        rec = {}
        _stopped_by_list(rec, {"step": "one"})
        _stopped_by_list(rec, {"step": "one"})          # the same stop twice is one
        self.assertEqual(rec, {"model_allowlist": {"step": "one"}})
        _stopped_by_list(rec, {"step": "two"})
        self.assertEqual(rec["model_allowlist"]["step"], "two")
        self.assertEqual(rec["model_allowlist_earlier"], [{"step": "one"}])

    def test_a_resume_that_names_a_model_says_so_and_one_that_keeps_it_says_that(self):
        self.allow(f"codex:{SOL}", f"codex:{LUNA}")
        first = self.j("run", "--to", "codex", "--model", SOL, "--mode", "read", "--review", "off", *QUIET[:-2], "x")
        named = self.ccx("resume", first["run_id"], "go on", "--model", ASTRA)
        self.assertEqual(named.returncode, 3, named.stdout + named.stderr)
        text = json.loads(named.stdout)["error"]
        self.assertIn("--model " + ASTRA, text)
        self.assertNotIn("keeps the last attempt's model", text)
        self.allow(f"codex:{LUNA}")                      # the list came later: the run's own model is out
        kept = self.ccx("resume", first["run_id"], "go on")
        self.assertEqual(kept.returncode, 3, kept.stdout + kept.stderr)
        self.assertIn("keeps the last attempt's model", json.loads(kept.stdout)["error"])


# ---- the pipeline preset: stopped before this PR already (the queue: tests/test_queue_refused_no_empty_run_1141.py) ----

class TestPipelinePreset(PipelineBase):
    def test_a_preset_whose_build_stage_the_list_refuses_starts_nothing_not_even_the_plan_stage(self):
        self.conf('[security]\nallowed_models = ["codex:gpt-6-luna"]\n')           # the build stage wants codex sol
        out = self.go("change x", code=1)
        self.assertIn("allowed_models", out["problems"][0])
        self.assertEqual((self.runs(), self.prompts("claude"), self.prompts("codex")), ([], [], []))


class TestHandoffByModel(Base):
    def test_a_list_with_nothing_to_pick_gives_no_model_handoff_and_no_crash(self):
        from ccx.commands import memory
        from ccx.config import load_config, paths
        self.nothing_priced = lambda: self.allow("claude:an-unpriced-model", "codex:an-unpriced-model")
        self.nothing_priced()
        f = self.work / "session.jsonl"
        f.write_text("{}\n", encoding="utf-8")
        with mock.patch.dict("os.environ", self.env):
            self.assertIsNone(memory._handoff_by_model(paths(), self.work, "claude", f))
        self.assertEqual(self.started(), [])
