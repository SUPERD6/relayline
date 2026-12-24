"""A job goes from one vendor's agent to the next until one of them does it: each has one turn, whatever stopped the one
before (its quota, its program, its model at capacity), it stays one job with one cap, and the first line says who had it.
Whole runs with fake CLIs."""
import json
import os
import unittest
from unittest import mock

import test_quota_moves_on as moves
from ccx import leadview, mcp_jobs, takeover_run, ui
from ccx.cliparts import Outcome
from ccx.config import Paths
from ccx.delegate import Request, _nobody_went_on, run
from test_ccx import FAKES


class Three(moves.Moves):
    """Claude, Codex and Antigravity are set up; Codex goes first after Claude (the person's order)."""

    def setUp(self):
        super().setUp()
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ncrash_fallback = true\n" + "".join(
            f'[tiers.{t}]\nantigravity = {{ model = "gemini-x-high", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")),
            encoding="utf-8")

    def went(self, rec):
        return [(a["agent"], a["kind"]) for a in rec["attempts"]]

    def test_two_out_of_quota_and_the_third_does_it(self):
        out, rec = self.opus(env={**moves.OUT, "FAKE_STATUS_CODEX": "quota_real"})
        self.assertEqual(self.went(rec), [("claude", "quota"), ("codex", "quota"), ("antigravity", "ok")])
        self.assertTrue(out["ok"])
        self.assertNotIn("quota_no_switch", rec)
        self.assertEqual((rec["quota_fallback"]["from"], rec["quota_fallback"]["to"]), ("codex", "antigravity"))
        self.assertEqual(rec["quota_fallback"]["before"]["from"], "claude")
        self.assertEqual(out["went_through"], ["claude (out of quota)", "codex (out of quota)", "antigravity"])
        self.assertIn("reassigned claude (out of quota)→codex (out of quota)→antigravity", out["recap"])
        self.assertEqual(leadview.receipt_status(out), "partial")
        folder = self.hub / "ccx" / "runs" / rec["run_id"]
        self.assertEqual([rec["quota_fallback"]["before"]["prompt"], rec["quota_fallback"]["prompt"]],
                         ["prompt-takeover.md", "prompt-takeover-2.md"])
        self.assertTrue((folder / "prompt-takeover.md").exists() and (folder / "prompt-takeover-2.md").exists())
        self.assertEqual(mcp_jobs._path(rec, mcp_jobs._moved(rec)), "claude (out of quota) -> codex (out of quota) -> antigravity")
        self.assertEqual([(x["from"], x["to"], x["reason"]) for x in ui._run_notices(rec)["substitutions"]],
                         [("claude", "codex", "quota"), ("codex", "antigravity", "quota")])
        rec["attempts"][1]["kind"] = "error"
        self.assertEqual(ui._run_notices(rec)["substitutions"][1], {"from": "codex", "to": "antigravity", "reason": "error"})

    def test_whatever_stops_them_it_is_one_list(self):
        for codex, says in (("vanish", "codex (stopped midway)"), ("quota_real", "codex (out of quota)")):
            for claude, first in (("vanish", "claude (stopped midway)"), ("quota", "claude (out of quota)")):
                with self.subTest(claude=claude, codex=codex):
                    self.fresh()
                    out, rec = self.opus(env={"FAKE_STATUS_CLAUDE": claude, "FAKE_STATUS_CODEX": codex})
                    self.assertEqual(out["went_through"], [first, says, "antigravity"], rec["attempts"])
                    self.assertTrue(out["ok"])
                    self.assertEqual(leadview.receipt_status(out), "done" if claude == "vanish" and codex == "vanish" else "partial")

    def fresh(self):
        """Nobody's quota is known to be used up any more."""
        for d in ("runs", "state"):
            for f in (self.hub / "ccx" / d).rglob("*") if (self.hub / "ccx" / d).exists() else ():
                if f.is_file():
                    f.unlink()

    def test_a_model_at_capacity_counts_as_a_turn_too(self):
        self.env["CCX_CODEX_BIN"] = str(FAKES / "fake_capacity.py")
        out, rec = self.opus(env={**moves.OUT, "FAKE_CAPACITY_MODELS": "all"})
        self.assertEqual(out["went_through"], ["claude (out of quota)", "codex (its model at capacity)", "antigravity"], rec["attempts"])

    def test_a_model_at_capacity_in_a_resume_moves_on_once_the_job_has_left_its_session(self):
        rid = self.go("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "read", "--new", "FIRST TASK: read it")[1]["run_id"]
        self.env["CCX_CODEX_BIN"] = str(FAKES / "fake_capacity.py")
        env = {**moves.OUT, "FAKE_CAPACITY_MODELS": "all"}
        out, rec = self.go("resume", rid, "SECOND WISH", env=env)
        self.assertEqual(self.went(rec)[-1], ("antigravity", "ok"), rec["attempts"])
        for words in ("FIRST TASK", "SECOND WISH"):
            self.assertIn(words, self.calls()[-1]["prompt"])

    def test_a_model_at_capacity_moves_nothing_when_the_next_never_started(self):
        self.env["CCX_CODEX_BIN"] = str(FAKES / "fake_capacity.py")
        env = {**self.env, **moves.OUT, "FAKE_CAPACITY_MODELS": "all"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("ccx.delegate._capped", side_effect=lambda req, rec, before: len(rec["attempts"]) > 1):
            out = run(Request(to="claude", tier="T2", brief="look", mode="read", review="off", cwd=self.work), Paths(self.hub))
        self.assertEqual([a["agent"] for a in out["attempts"]], ["claude", "codex"])
        self.assertEqual((out["capacity_recovery"][-1]["to"], out["capacity_recovery"][-1]["action"]), (None, "stop"))
        self.assertIn("was not started", out["capacity_recovery"][-1]["why"])
        notes = " ".join(leadview.receipt_notes(out))
        self.assertIn("reassigned claude→codex (quota)", notes)
        self.assertNotIn("antigravity", notes)

    def test_when_all_of_them_are_out_it_stops_and_says_how_each_ended(self):
        out, rec = self.opus(env={"FAKE_STATUS": "quota", "FAKE_STATUS_CODEX": "quota_real"})
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude", "codex", "antigravity"])
        self.assertFalse(out["ok"])
        why = rec["quota_no_switch"]["why"]
        for agent in ("claude", "codex", "antigravity"):
            self.assertIn(f"{agent}: out of quota", why)
        self.assertIn("nobody went on: ", out["recap"])

    def test_the_cap_is_the_jobs_and_starts_no_third_one_when_it_is_spent(self):
        env = {"FAKE_STATUS_CODEX": "quota_real", "FAKE_STATUS_CLAUDE": "vanish"}
        job = ("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", "look")
        out, rec = self.go(*job, env=env)
        self.assertEqual(self.went(rec), [("codex", "quota"), ("claude", "error"), ("antigravity", "ok")])
        spent = rec["attempts"][1]["ae_usd"]
        self.assertGreater(spent, 0)
        self.fresh()
        out, rec = self.go(*job[:-1], "--max-usd", str(spent * 0.9), "look", env=env)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["codex", "claude"])
        self.assertEqual(rec["quota_fallback"]["to"], "claude")
        self.assertIsNone(rec["takeover"]["to"])
        self.assertIn("budget cap", rec["takeover"]["not_switched"])

    def test_one_that_never_started_leaves_the_move_before_it(self):
        """Claude's job went to Codex, which ran out as well; the job was stopped before Antigravity began."""
        rec = {"quota_fallback": {"from": "codex", "to": "antigravity", "before": {"from": "claude", "to": "codex"}}}
        _nobody_went_on(rec, "stopped")
        self.assertEqual(rec["quota_fallback"], {"from": "claude", "to": "codex"})
        self.assertEqual(rec["quota_no_switch"]["from"], "codex")

    def test_one_that_is_logged_out_is_passed_over_and_named(self):
        """#1910: the one asked first, or one that was to go on. Only the person can log in, so the receipt says so."""
        out, rec = self.opus(env={"FAKE_STATUS_CLAUDE": "auth"})
        self.assertEqual(self.went(rec), [("claude", "auth"), ("codex", "ok")])
        self.assertEqual((out["ok"], out["takeover"]["to"], len(out["needs_login"])), (True, "codex", 1))
        self.assertIn("claude was logged out, codex went on", out["recap"])
        self.assertIn("claude looks logged out: log in once with `claude`, then /login", out["recap"])
        self.assertFalse(leadview.clean({**out, "check": {"passed": True}}))
        self.fresh()
        out, rec = self.opus(env={**moves.OUT, "FAKE_STATUS_CODEX": "auth"})
        self.assertEqual(self.went(rec), [("claude", "quota"), ("codex", "auth"), ("antigravity", "ok")])
        self.assertEqual(out["went_through"], ["claude (out of quota)", "codex (logged out)", "antigravity"])
        self.assertIn("codex looks logged out: log in once with `codex login`", out["recap"])

    def test_logged_out_and_nobody_else(self):
        self.env.pop("CCX_ANTIGRAVITY_BIN")
        out, rec = self.opus(env={"FAKE_STATUS_CLAUDE": "auth", "FAKE_STATUS_CODEX": "auth"})
        self.assertEqual((out["ok"], self.went(rec)), (False, [("claude", "auth"), ("codex", "auth")]))
        self.assertEqual([x.split()[0] for x in out["needs_login"]], ["claude", "codex"])
        self.assertIn("codex was logged out; nobody took over: ", out["recap"])
        self.fresh()
        out, rec = self.opus("--no-fallback", env={"FAKE_STATUS_CLAUDE": "auth"})
        self.assertEqual(self.went(rec), [("claude", "auth")])
        self.assertIn("--no-fallback", rec["takeover"]["not_switched"])

    def test_a_word_about_logins_is_not_a_refused_login(self):
        """`kind` is "auth" as soon as stderr has such a word. Codex may not be left after a sudden stop (crash_fallback)."""
        cfg = {"defaults": {"crash_fallback": ["claude", "antigravity"]}}
        log = "2026-12-24T10:00:00Z ERROR codex_core::tools::router: src/login.py: 401 Unauthorized"
        for error, code, raw, way in (
                (log, 1, "", None), (log, 137, "", None), ("401 Unauthorized", 137, "", None), ("401 Unauthorized", -9, "", None),
                ("401 Unauthorized", 3221225786, "", None), ("Not logged in", 0, "done, but no JSON", None),
                ("unexpected status 401 Unauthorized: Missing bearer", 1, "I will look at the files", "quota"),
                ("API Error: 401 {}", 1, "API Error: 401 {}", "quota"), ("Not logged in · Please run /login", 0, "Not logged in · Please run /login", "quota"),
                ("warning: old config\nError: authentication required. Run `agy` once to sign in.", 1, "", "quota"),
                ("OAuth token has expired", None, "", "quota"), ("the login page has 401 lines", 1, "", None)):
            oc = Outcome(ok=False, kind="auth", auth_problem=True, error=error, exit_code=code, raw_text=raw)
            self.assertEqual(takeover_run.way_on(cfg, "codex", oc), way, (error, code))

    def test_a_question_goes_on_too_as_after_a_quota_stop(self):
        for stop in ("auth", "quota"):
            self.fresh()
            r = self.ccx("ask", "--from", "user", "--to", "claude", "is this regex right?", env={"FAKE_STATUS_CLAUDE": stop})
            file = next((self.hub / "ccx" / "runs").glob("*/run.json"))
            self.assertEqual(self.went(self.rec(file.parent.name)), [("claude", stop), ("codex", "ok")], r.stdout + r.stderr)

    def test_what_the_person_is_told_to_do(self):
        with mock.patch.object(takeover_run, "hands", return_value=[{"agent": "deepseek", "end": "auth"}, {"agent": "codex", "end": "auth"},
                                                                     {"agent": "deepseek", "end": "auth"}]):
            self.assertEqual(takeover_run.logins({}), [
                "deepseek looks logged out: its key was refused, check the one that [providers.deepseek] names",
                "codex looks logged out: log in once with `codex login`"])

    def test_one_that_ran_out_of_time_is_not_left(self):
        """It may still be writing: the job stops there, as before."""
        for kind, way in (("timeout", None), ("env", None), ("error", "crash"), ("auth", "quota")):
            oc = Outcome(ok=False, kind=kind, exit_code=1, error="401 Unauthorized")
            self.assertEqual(takeover_run.way_on({"defaults": {"crash_fallback": True}}, "codex", oc), way, kind)
        self.assertEqual(takeover_run.way_on({"defaults": {"crash_fallback": False}}, "codex", Outcome(ok=False, kind="auth", error="Not logged in")), "")

    def test_no_fallback_still_stays(self):
        out, rec = self.opus("--no-fallback")
        self.not_moved(out, rec, "--no-fallback")
        self.assertNotIn("went_through", out)


if __name__ == "__main__":
    unittest.main()
