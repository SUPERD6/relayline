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

    def test_one_that_went_on_asks_for_an_mcp_server_and_that_is_still_its_one_turn(self):
        home = self.hub / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text('[mcp_servers.papers]\ncommand = "x"\n', encoding="utf-8")
        env = {**moves.OUT, "CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home), "FAKE_QUESTION": "I need papers"}
        out, rec = self.opus(env={**env, "FAKE_STATUS_CODEX": "blocked_then_done"})
        self.assertEqual(self.went(rec), [("claude", "quota"), ("codex", "mcp"), ("codex", "ok")])
        self.assertEqual((takeover_run.tried(rec), rec["mcp_retry"]["servers"]), (("claude", "codex"), ["papers"]))
        self.assertIn("reassigned claude→codex", out["recap"])
        self.assertIn("went on with them on after the sub-agent asked for: papers", out["recap"])
        self.fresh()
        out, rec = self.opus(env={**env, "FAKE_STATUS_CODEX": "blocked"})
        self.assertEqual([a["kind"] for a in rec["attempts"] if a["agent"] == "codex"].count("mcp"), 1)    # once a run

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

    def test_codex_named_with_its_model_and_another_goes_on_unless_only_codex_may(self):
        job = ("run", "--from", "user", "--to", "codex", "--model", "gpt-6.3-astra", "--effort", "medium", "--no-escalate", "--mode", "read")
        out, rec = self.go(*job, "look", env={"FAKE_STATUS_CODEX": "quota_real"})
        self.assertEqual(self.went(rec), [("codex", "quota"), ("claude", "ok")], rec.get("quota_no_switch"))
        self.assertEqual(rec["attempts"][0]["model"], "gpt-6.3-astra")
        self.assertTrue(out["ok"])
        self.fresh()
        out, rec = self.go(*job, "--no-fallback", "look", env={"FAKE_STATUS_CODEX": "quota_real"})
        self.assertEqual(self.went(rec), [("codex", "quota")])
        self.assertFalse(out["ok"])
        told = " ".join(self.ccx("run", "-h").stdout.split())                    # and the help says which is for which wish
        for rule in ("for \"X only with this model\". Another agent may still go on", "A name does not mean that, nor does a named model"):
            self.assertIn(rule, told)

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
        """`kind` is "auth" as soon as stderr has such a word. Codex may not be left after a sudden stop (crash_fallback), so only
        what a CLI says in its own error counts, not its log."""
        from ccx import agents
        from ccx.cliparts import login_refused
        cfg = {"defaults": {"crash_fallback": ["claude", "antigravity"]}}
        log = "ERROR codex_core::tools::router: error=Exit code: 1\nError: Not logged in\n401 Unauthorized"
        said = json.dumps({"type": "turn.failed", "error": {"message": "unexpected status 401 Unauthorized: Missing bearer"}})
        page = json.dumps({"type": "turn.failed", "error": {"message": "stream closed while reading src/login.py"}})
        final = {"type": "result", "is_error": True, "session_id": "s", "result": "Not logged in \u00b7 Please run /login"}
        body = "Failed to authenticate. API Error: 401 " + json.dumps({"type": "error", "error": {"type": "authentication_error"}})
        old = json.dumps({"type": "error", "message": "Your access token has expired. Please sign in again."})
        prose = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Done, all files are changed."}})
        dsh = "dsh: LLM_ERROR: 401 invalid api key\n"
        for agent, out, err, code, way in (
                ("codex", "", log, 1, None), ("codex", "", log, 137, None), ("codex", "", log, 0, None), ("codex", page, log, 1, None),
                ("codex", said, "", 1, "quota"), ("codex", old, "", 1, "quota"),
                ("codex", said, "warning: unknown model, quota 429", 1, "quota"), ("codex", said + "\n" + prose, "", 1, "quota"),
                ("codex", said + "\n" + prose, "", 0, None),          # it went on and answered after that error
                ("claude", json.dumps({**final, "result": body}), "", 1, "quota"),
                ("claude", json.dumps({**final, "result": "OAuth token has expired."}), "quota", 1, "quota"),
                ("dsh", "", dsh, 1, "quota"), ("dsh", "", "dsh: reasoning about 401\ndsh: src/login.py missing\n", 1, None),
                ("claude", "", log, 1, None), ("claude", json.dumps(final), "", 1, "quota"),
                ("claude", json.dumps({**final, "result": "I changed the login page"}), log, 1, None),
                ("antigravity", "", log.replace("Not logged in", "authentication required"), 1, "quota"),     # it began nothing
                ("antigravity", json.dumps({"event": "init", "conversation_id": "c"}), "Error: authentication required", 1, None)):
            with self.subTest(agent, out=out, code=code):
                oc = agents.get(agent).parse(out, err, code, None)
                oc.exit_code = code
                self.assertEqual((oc.kind, oc.auth_problem), ("auth", True))
                self.assertEqual(takeover_run.way_on(cfg, agent, oc), way)
        for text in ("API Error: 401 {}", "Failed to authenticate. API Error: 401", "Invalid API key \u00b7 Please run /login"):
            self.assertTrue(login_refused(text))
        for text in ("the login page has 401 lines", "4012 files", "", None):
            self.assertFalse(login_refused(text))

    def test_one_that_ccx_is_not_sure_of_stays_and_the_hint_says_so(self):
        rec = {"to": "codex", "auth_problem": True, "kind": "auth", "attempts": [{"agent": "codex", "kind": "auth"}]}
        self.assertEqual(takeover_run.logins(rec), [])
        out, rec = self.opus("--no-fallback", env={"FAKE_STATUS_CLAUDE": "auth"})
        self.assertIn("log in once with", out["hint"])
        for a in rec["attempts"]:
            self.assertTrue(a.pop("login_refused"))
        from ccx.receipt import compact, recap
        out = compact(rec)
        self.assertNotIn("needs_login", out)
        self.assertIn("claude may be logged out", out["hint"])
        self.assertIn("next: if it is logged out: log in once with `claude`", recap(rec, out))
        self.assertIn("log in once with `claude`", out["hint"])            # there is no `claude login`
        two = {**rec, "to": "codex", "attempts": [{"agent": "claude", "kind": "auth", "login_refused": True}, {"agent": "codex", "kind": "auth"}]}
        out = compact(two)
        self.assertEqual(len(out["needs_login"]), 1)
        self.assertRegex(out["hint"], "^claude looks logged out: .*; codex may be logged out")

    def test_a_question_goes_on_too_as_after_a_quota_stop(self):
        for stop in ("auth", "quota"):
            self.fresh()
            r = self.ccx("ask", "--from", "user", "--to", "claude", "is this regex right?", env={"FAKE_STATUS_CLAUDE": stop})
            file = next((self.hub / "ccx" / "runs").glob("*/run.json"))
            self.assertEqual(self.went(self.rec(file.parent.name)), [("claude", stop), ("codex", "ok")], r.stdout + r.stderr)
            self.assertEqual("needs_login" in json.loads(r.stdout), stop == "auth")

    def test_what_the_person_is_told_to_do(self):
        with mock.patch.object(takeover_run, "hands", return_value=[{"agent": "deepseek", "end": "login"}, {"agent": "codex", "end": "login"},
                                                                     {"agent": "deepseek", "end": "login"}]):
            self.assertEqual(takeover_run.logins({}), [
                "deepseek looks logged out: its key was refused, check the one that [providers.deepseek] names",
                "codex looks logged out: log in once with `codex login`"])

    def test_one_that_ran_out_of_time_is_not_left(self):
        """It was still at work: the job may just be too long (one that was silent: test_stuck_moves_on.py)."""
        for kind, way in (("timeout", None), ("env", None), ("error", "crash"), ("auth", "quota")):
            oc = Outcome(ok=False, kind=kind, exit_code=1, login_refused=True)
            self.assertEqual(takeover_run.way_on({"defaults": {"crash_fallback": True}}, "codex", oc), way, kind)
        self.assertEqual(takeover_run.way_on({"defaults": {"crash_fallback": False}}, "codex", Outcome(ok=False, kind="auth", login_refused=True)), "")

    def test_no_fallback_still_stays(self):
        out, rec = self.opus("--no-fallback")
        self.not_moved(out, rec, "--no-fallback")
        self.assertNotIn("went_through", out)


if __name__ == "__main__":
    unittest.main()
