"""#917: a pinned run (Request.pinned) keeps its agent, model and effort: ccx stops where it would have switched, and
records the model the CLI says it used. No command sets `pinned` yet, so the runs are started in-process; the fake CLIs
do the work. Each switch is shown next to the same run without `pinned`, which still switches."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import actual_model  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.delegate import ModelNotAllowed, Request, run  # noqa: E402
from test_allowlist_enforce_1059 import ASTRA, SOL, Base as AllowBase  # noqa: E402
from test_ccx import FAKES  # noqa: E402
from test_delegate_v02 import CHECKPOINT  # noqa: E402

CHEAP = "gpt-6-nano"      # unrated by the routing skill: strict_escalate lifts it to the T2 model


class Base(AllowBase):
    def setUp(self):
        super().setUp()
        os.environ.clear()                  # in-process runs: the machine's own lead and tool variables stay out
        os.environ.update(self.env)
        os.environ["CODEX_SQLITE_HOME"] = str(self.home_codex)

    def pin(self, env=None, **kw):
        req = {"to": "codex", "brief": "look at a.py", "mode": "read", "cwd": self.work, "caller": "claude",
               "review": "off", "pinned": True, **kw}
        with mock.patch.dict(os.environ, env or {}):
            return run(Request(**req), Paths(self.hub))

    def git_work(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def cheap_strict(self):
        self.j("config", "set", "routing.strict_escalate", "on")
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[tiers.T1]\ncodex = {{ model = "{CHEAP}", effort = "low" }}\n', encoding="utf-8")

    def cli_run(self, *args, env=None, code=0):
        return self.j("run", "--from", "claude", "--to", "codex", "--review", "off", "--new", "--no-ab", *args,
                      env=env, code=code)


# ---- the ways ccx switches --------------------------------------------------------------------------------------

class TestNoSwitch(Base):
    def test_quota_does_not_go_to_another_agent(self):
        rec = self.pin(env={"FAKE_STATUS_CODEX": "quota"}, tier="T2")
        self.assertEqual((rec["kind"], len(rec["attempts"]), self.models("claude")), ("quota", 1, []))
        self.assertNotIn("quota_fallback", rec)
        self.assertEqual(rec["pinned"], True)
        other = self.pin(env={"FAKE_STATUS_CODEX": "quota"}, tier="T2", pinned=False)
        self.assertEqual(other["quota_fallback"]["to"], "claude")

    def test_capacity_does_not_switch(self):
        env = {"CCX_CODEX_BIN": str(FAKES / "fake_capacity.py"), "FAKE_CAPACITY_MODELS": "all"}
        rec = self.pin(env=env, tier="T2")
        self.assertEqual((rec["kind"], len(rec["attempts"]), self.models("claude")), ("capacity", 1, []))
        self.assertEqual(rec["capacity_recovery"][-1]["action"], "stop")
        other = self.pin(env=env, tier="T2", pinned=False)
        self.assertGreater(len(other["attempts"]), 1)

    def test_a_blocked_run_does_not_climb(self):
        env = {"FAKE_STATUS": "blocked_then_done"}
        rec = self.pin(env=env, tier="T1")
        self.assertEqual((rec["result"]["status"], len(rec["attempts"])), ("blocked", 1))
        other = self.pin(env=env, tier="T1", pinned=False)
        self.assertEqual(len(other["attempts"]), 2)

    def test_a_failed_check_does_not_climb(self):
        check = f'"{sys.executable}" -c "raise SystemExit(1)"'
        rec = self.pin(mode="write", check=check, tier="T1")
        self.assertEqual((rec["kind"], len(rec["attempts"])), ("check_failed", 1))
        other = self.pin(mode="write", check=check, tier="T1", pinned=False)
        self.assertEqual(len(other["attempts"]), 2)

    def test_a_model_the_account_lacks_is_not_replaced(self):
        kw = {"model": SOL, "effort": "medium"}
        rec = self.pin(env={"FAKE_UNSUPPORTED": SOL}, **kw)
        self.assertEqual((rec["kind"], self.models("codex")), ("model", [SOL]))
        # now known to be unavailable: the plan of a later run still is not swapped before it starts
        rec = self.pin(env={"FAKE_UNSUPPORTED": SOL}, **kw)
        self.assertEqual((rec["first_rung"], self.models("codex")), (f"codex:{SOL}:medium", [SOL, SOL]))
        other = self.pin(env={"FAKE_UNSUPPORTED": SOL}, pinned=False, **kw)
        self.assertNotEqual(other["model"], SOL)

    def test_the_stop_says_it_was_pinned_and_offers_no_model_switch(self):
        # #1205 review item 2: the words said "not rated, so no swap; pick one with --model", which is not why
        for model in (SOL, CHEAP):                  # rated, and unrated by the routing skill
            rec = self.pin(env={"FAKE_UNSUPPORTED": model}, model=model, effort="medium")
            self.assertEqual(rec["kind"], "model")
            self.assertIn("pinned", rec["model_refusal"])
            self.assertNotIn("--model", rec["model_refusal"])

    def test_an_unchecked_write_is_not_lifted_by_strict_escalate(self):
        self.cheap_strict()
        rec = self.pin(mode="write", model=CHEAP, effort="low")
        self.assertEqual((rec["first_rung"], self.models("codex")), (f"codex:{CHEAP}:low", [CHEAP]))
        self.assertNotIn("strict_escalate", rec["route"] or {})
        other = self.pin(mode="write", model=CHEAP, effort="low", pinned=False)
        self.assertEqual(other["model"], SOL)

    def test_its_own_sub_agents_are_not_moved_to_another_model(self):
        with mock.patch("ccx.learn.known_quota", return_value={"codex": 1.5}):
            self.pin(model=SOL, effort="medium")
            pinned_argv = self.calls()[-1]["argv"]
            self.pin(model=SOL, effort="medium", pinned=False)
        # #1205 review item 1: given the pinned model out loud, not left to Codex's own choice
        self.assertIn(f'agents.default_subagent_model="{SOL}"', pinned_argv)
        self.assertTrue(any("default_subagent_model" in a for a in self.calls()[-1]["argv"]))

    def test_the_fix_round_after_a_review_stays_pinned(self):
        self.git_work()
        rec = self.pin(env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,pass"},
                       mode="write", review="on", model=SOL, effort="medium")
        self.assertEqual((rec["review_round"], rec["pinned"]), (1, True))
        self.assertEqual(self.models("codex"), [SOL, SOL])


# ---- security.allowed_models (#1059) ----------------------------------------------------------------------------

class TestAllowList(Base):
    def test_a_pinned_model_outside_the_list_stops_instead_of_being_lifted_into_it(self):
        self.cheap_strict()
        self.allow(f"codex:{SOL}")
        with self.assertRaises(ModelNotAllowed):
            self.pin(mode="write", model=CHEAP, effort="low")
        self.assertEqual(self.started(), [])
        self.assertTrue(self.pin(mode="write", model=CHEAP, effort="low", pinned=False)["ok"])
        self.assertEqual(self.models("codex"), [SOL])

    def test_no_substitute_is_looked_for_so_no_note_claims_one(self):
        self.allow(f"codex:{SOL}")
        env = {"FAKE_UNSUPPORTED": SOL}
        rec = self.pin(env=env, model=SOL, effort="medium")
        self.assertEqual((rec["kind"], self.models("codex")), ("model", [SOL]))
        self.assertNotIn("model_allowlist", rec)


# ---- resume ------------------------------------------------------------------------------------------------------

class TestResume(Base):
    def test_resume_inherits_it(self):
        env = {"FAKE_STATUS": "blocked"}
        first = self.pin(env=env, model=SOL, effort="medium")
        out = self.j("resume", first["run_id"], "go on", env=env)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["pinned"], len(rec["attempts"])), (True, 1))
        still = self.j("resume", rec["run_id"], "--auto-escalate", "go on", env=env)
        pinned = self.rec(still["run_id"])
        self.assertEqual((pinned["pinned"], len(pinned["attempts"])), (True, 1))
        plain = self.cli_run("--model", SOL, "--effort", "medium", "--mode", "read", "--no-escalate", "x", env=env)
        out = self.j("resume", plain["run_id"], "go on", env=env)
        self.assertEqual(len(self.rec(out["run_id"])["attempts"]), 1)  # inherits --no-escalate (#1938)
        # Unlike a pinned run, an ordinary run may escalate when explicitly asked.
        out = self.j("resume", out["run_id"], "--auto-escalate", "go on", env=env)
        self.assertGreater(len(self.rec(out["run_id"])["attempts"]), 1)

    def test_resume_with_another_model_keeps_the_effort_and_stays_pinned(self):
        first = self.pin(model=SOL, effort="high")
        out = self.j("resume", first["run_id"], "--model", ASTRA, "go on")
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["first_rung"], rec["pinned"]), (f"codex:{ASTRA}:high", True))

    def test_resume_with_another_model_before_any_attempt_keeps_the_effort(self):
        # #1205 review item 3: cut off before its first attempt was recorded, the effort is in first_rung only
        d = self.hub / "ccx" / "runs" / "20261216-000002-early"
        d.mkdir(parents=True)
        (d / "brief.md").write_text("look at a.py", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261216-000002-early", "to": "codex", "caller": "claude", "tier": "rung", "mode": "read",
            "cwd": str(self.work), "attempts": [], "state": "running", "ok": False, "session_id": "th-killed",
            "first_rung": f"codex:{SOL}:high", "review_mode": "off", "pinned": True, "ts": 1}), encoding="utf-8")
        out = self.j("resume", "20261216-000002-early", "--model", ASTRA, "go on")
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["first_rung"], rec["pinned"]), (f"codex:{ASTRA}:high", True))

    def test_a_new_task_in_a_pinned_runs_session_is_not_pinned(self):
        # continuing the session for a NEW task (auto-continue, `continued`) keeps the new task's own settings
        first = self.pin(model=SOL, effort="medium")
        rec = self.pin(pinned=False, resume_run=first["run_id"], continued=True, brief="now look at b.py")
        self.assertTrue(rec["ok"])
        self.assertNotIn("pinned", rec)

    def checkpoint(self, *args):
        return subprocess.run([sys.executable, str(CHECKPOINT), *args], cwd=self.work, capture_output=True,
                              text=True, env=self.env).stdout.strip()

    def test_task_resume_after_quota_does_not_hand_off(self):
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        self.pin(env={"FAKE_STATUS": "quota"}, model=SOL, effort="medium", task=tid, step=1)
        out = self.j("task", "resume", tid)
        self.assertNotIn("handoff", out)
        self.assertEqual((self.models("claude"), self.models("codex")), ([], [SOL, SOL]))
        self.assertEqual(self.rec(out["run_id"])["pinned"], True)

    def test_task_resume_restart_keeps_it(self):
        self.cheap_strict()
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        d = self.hub / "ccx" / "runs" / "20261216-000000-early"     # killed before its session began
        d.mkdir(parents=True)
        (d / "brief.md").write_text("change a.py", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261216-000000-early", "to": "codex", "caller": "claude", "tier": "rung", "mode": "write",
            "cwd": str(self.work), "session_id": None, "attempts": [], "state": "running", "ok": False,
            "task": tid, "step": 1, "first_rung": f"codex:{CHEAP}:low", "review_mode": "off", "pinned": True,
            "risk": "critical", "ts": 1}), encoding="utf-8")
        out = self.j("task", "resume", tid)
        rec = self.rec(out["run_id"])
        self.assertEqual((self.models("codex"), rec["pinned"], rec["risk"]), ([CHEAP], True, "critical"))

    def test_a_model_name_with_a_colon_survives_a_restart_and_a_resume(self):
        name = "vendor/x:free"
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        for run_id, extra in (("20261216-000000-early", {"session_id": None, "task": tid, "step": 1}),
                              ("20261216-000001-early", {"session_id": "th-killed"})):
            d = self.hub / "ccx" / "runs" / run_id          # cut off before its first attempt was recorded
            d.mkdir(parents=True)
            (d / "brief.md").write_text("look at a.py", encoding="utf-8")
            (d / "run.json").write_text(json.dumps({
                "run_id": run_id, "to": "codex", "caller": "claude", "tier": "rung", "mode": "read",
                "cwd": str(self.work), "attempts": [], "state": "running", "ok": False,
                "first_rung": f"codex:{name}:low", "review_mode": "off", "pinned": True, "ts": 1, **extra}),
                encoding="utf-8")
        self.j("task", "resume", tid)
        self.j("resume", "20261216-000001-early", "go on")
        self.assertEqual(self.models("codex"), [name, name])


# ---- actual_model ------------------------------------------------------------------------------------------------

USAGE = json.dumps({"claude-haiku-x": {"inputTokens": 50, "outputTokens": 5},
                    "claude-sonnet-x": {"inputTokens": 10, "cacheReadInputTokens": 5000}})


class TestActualModel(Base):
    def row(self, run_id):
        lines = Paths(self.hub).ledger.read_text(encoding="utf-8").splitlines()
        return next(r for r in map(json.loads, lines) if r.get("run_id") == run_id and not r.get("type"))

    def test_claude_the_model_with_the_most_tokens(self):
        rec = self.pin(env={"FAKE_MODEL_USAGE": USAGE}, to="claude", model="sonnet", effort="medium")
        self.assertEqual((rec["actual_model"], rec["attempts"][0]["actual_model"]), ("claude-sonnet-x",) * 2)
        self.assertEqual(self.row(rec["run_id"])["actual_model"], "claude-sonnet-x")
        # a resumed session's modelUsage is the whole session's total: not evidence about this call
        out = self.j("resume", rec["run_id"], "go on", env={"FAKE_MODEL_USAGE": USAGE})
        self.assertIsNone(self.rec(out["run_id"])["actual_model"])

    def test_claude_resumed_reads_this_calls_own_requests(self):
        def request(mid, model, tokens, parent=None):
            return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {
                "id": mid, "model": model, "usage": {"input_tokens": tokens}}})

        stream = "\n".join([request("m1", "claude-opus-x", 100), request("m1", "claude-opus-x", 100),
                            request("m2", "claude-haiku-x", 150), request("m3", "claude-opus-x", 9000, "toolu_1"),
                            json.dumps({"type": "result", "modelUsage": {"claude-sonnet-x": {"inputTokens": 10**6}}})])
        self.assertEqual(actual_model.read("claude", stream, "s", 0, True, {}), "claude-haiku-x")

    def test_codex_this_attempts_turn_context(self):
        rec = self.pin(env={"FAKE_TURN_MODEL": ASTRA}, model=SOL, effort="medium")
        self.assertEqual(rec["actual_model"], ASTRA)
        out = self.j("resume", rec["run_id"], "go on")      # no new turn_context: the earlier one is not read again
        self.assertIsNone(self.rec(out["run_id"])["actual_model"])

    def test_no_source_is_recorded_empty(self):
        rec = self.pin(to="gemini", model="flash", effort="medium")
        self.assertIn("actual_model", rec)
        self.assertIsNone(rec["actual_model"])

    def test_an_ordinary_run_reads_nothing_and_records_nothing_new(self):
        with mock.patch("ccx.actual_model.read") as read:
            rec = self.pin(env={"FAKE_TURN_MODEL": ASTRA}, model=SOL, effort="medium", pinned=False)
        read.assert_not_called()
        for got in (rec, rec["attempts"][0], self.row(rec["run_id"])):
            self.assertNotIn("pinned", got)
            self.assertNotIn("actual_model", got)


del AllowBase                               # imported for its helpers, not to be collected again here

if __name__ == "__main__":
    unittest.main()
