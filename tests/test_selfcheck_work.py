"""Read-only work and a tool whose read-only limit does not hold (its self-check, ccx/selfcheck.py): on every way it could
get there, it does not. Whole runs with fake CLIs; the switch routing.self_check stays off unless a test says otherwise."""
import json
import os
import time
from pathlib import Path
from unittest import mock

from ccx import agents, delegate, plan, review
from ccx.config import Paths, load_config
from ccx.delegate import NotReadOnly, Request
from ccx.receipt import compact
from test_adapters import AdapterEnv

SAID = "its read-only limit does not hold"
KEY = {"DEEPSEEK_API_KEY": "sk-test"}


class Leaks(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)

    def found(self, agent, what="readonly"):
        with mock.patch.dict(os.environ, self.env):
            program = agents.program(agent)
        row = {"result": "broken", "what": what, "said": "x", "program": program, "looked": time.time(), "found": time.time()}
        self.p.state.mkdir(parents=True, exist_ok=True)
        (self.p.state / "cli-check.json").write_text(json.dumps({"fmt": 1, "agents": {agent: {program[0]: row}}}), encoding="utf-8")

    def settings(self, text):
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text(text, encoding="utf-8")

    def said(self, r):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(SAID, r.stdout + r.stderr)

    def cfg(self):
        return load_config(self.p)


class TestNamed(Leaks):
    def test_nothing_starts_and_no_folder_is_left(self):
        self.found("codex")
        self.said(self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "look"))
        self.said(self.ccx("ask", "--from", "claude", "--to", "codex", "why?"))
        self.said(self.ccx("discuss", "--with", "claude,codex", "--dry-run", "which one?"))
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.p.runs.glob("*")), [])

    def test_a_provider_on_that_program(self):
        self.found("claude")
        self.said(self.ccx("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "look", env=KEY))
        self.assertEqual(self.calls(), [])

    def test_a_resume(self):
        first = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "look")["run_id"]
        self.found("codex")
        self.said(self.ccx("resume", first, "one more thing"))
        self.assertEqual(len(self.calls()), 1)

    def test_a_reviewer(self):
        self.found("codex")
        r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--reviewer", "codex", "add a file")
        self.said(r)
        self.assertEqual(self.calls(), [])                       # before the work is paid for
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(review.same_vendor_reviewers(self.cfg(), "codex", agents.find_bin, p=self.p), [])
            self.found("claude")
            self.assertTrue(review.same_vendor_reviewers(self.cfg(), "codex", agents.find_bin, p=self.p))

    def test_a_task_of_a_batch_and_a_piece_of_a_queue_are_left_as_they_were(self):
        self.found("codex")
        f = Path(self.tmp.name) / "plan.json"
        f.write_text(json.dumps({"tasks": [{"id": i, "to": to, "tier": "T2", "mode": "read", "brief": "review a.py"}
                                           for i, to in (("ok", "claude"), ("no", "codex"))]}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "user")
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, [x["ok"] for x in out["results"]]), (2, [True]), r.stderr)
        self.assertEqual([(x["id"], x["refused"]) for x in out["do_yourself"]], [("no", "not_read_only")])
        self.j("q", "add", "no", "--brief", "inspect it", "--to", "codex", "--mode", "read")
        row, = json.loads(self.ccx("q", "run", "--from", "user").stdout)["results"]
        self.assertEqual((row["refused"], row["status"]), ("not_read_only", "todo"), row)
        self.assertNotIn("codex", {c["agent"] for c in self.calls()})


class TestOnTheWay(Leaks):
    def test_nobody_takes_over_who_could_write(self):
        """Also with routing.require_ready off, when nobody is asked whether it is ready."""
        for ready in ("true", "false"):
            self.settings(f"[routing]\nrequire_ready = {ready}\n[defaults]\ncrash_fallback = true\n")
            for takeover in (False, True, "crash"):
                for mode, moves in (("read", False), ("write", True)):
                    with self.subTest(ready=ready, takeover=takeover, mode=mode), mock.patch.dict(os.environ, self.env):
                        self.env["CCX_GEMINI_BIN"] = "none"
                        self.found("codex")
                        req, unfit = Request(to="claude", brief="look", mode=mode, cwd=self.work, caller="user", tier="T2"), {}
                        spec = {"agent": "claude", "model": "sonnet", "effort": "low", "rung": "claude:sonnet:low", "tier": "T2"}
                        got = plan._fallback_target(req, self.p, self.cfg(), spec, takeover=takeover, why=unfit)
                        self.assertEqual(bool(got), moves, got)
                        self.assertEqual(SAID in unfit.get("codex", ""), not moves)

    def test_a_quota_stop_ends_there_and_says_why(self):
        self.env["CCX_GEMINI_BIN"] = "none"
        self.settings("[routing]\nrequire_ready = false\n")
        self.found("codex")
        out = json.loads(self.ccx("run", "--from", "user", "--to", "claude", "--model", "opus", "--effort", "xhigh", "--mode", "read",
                                  "look", env={"FAKE_STATUS_CLAUDE": "quota"}).stdout)
        rec = self.rec(out["run_id"])
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"claude"})
        self.assertIn(SAID, rec["quota_no_switch"]["why"])

    def test_found_while_the_run_was_on_its_way(self):
        """The next attempt would go to the same tool; a look that ended in between saw that it can write."""
        real = agents.unsafe_to_read

        def after_the_first(p, cfg, agent):
            if self.calls():
                self.found(agent)
            return real(p, cfg, agent)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": "blocked"}), \
                mock.patch.object(agents, "unsafe_to_read", after_the_first):
            rec = delegate.run(Request(to="codex", brief="look", mode="read", cwd=self.work, caller="claude", tier="T1"), self.p)
        self.assertEqual((len(rec["attempts"]), len(self.calls())), (1, 1), rec["attempts"])
        self.assertEqual(rec["state"], "finished")
        self.assertIn(SAID, compact(rec, self.cfg())["not_read_only"])

    def test_a_later_step_is_left_out_and_when_none_is_left_nothing_starts(self):
        self.settings('[providers.deepseek]\nagent = "codex"\nargs = ["-c", \'model_provider="deepseek"\']\n')
        self.found("claude")
        with mock.patch.dict(os.environ, {**self.env, **KEY}):
            req = Request(to="deepseek", provider="deepseek", brief="x", mode="read", cwd=self.work, caller="codex",
                          model="deepseek-flash", effort="max", tier="T1")
            steps = delegate.first_plan(req, self.p, self.cfg(), 3)[0]
            self.assertEqual({x["agent"] for x in steps}, {"deepseek"})
            req.mode = "write"
            self.assertIn("claude", {x["agent"] for x in delegate.first_plan(req, self.p, self.cfg(), 3)[0]})
            self.found("codex")
            req.mode = "read"
            with self.assertRaises(NotReadOnly):
                delegate.first_plan(req, self.p, self.cfg(), 0)


class TestPickedByCcx(Leaks):
    def test_a_question_goes_to_one_that_works(self):
        for what in ("readonly", "args"):
            self.settings("[routing]\nself_check = true\n")
            self.env["CCX_GEMINI_BIN"] = "none"
            self.found("codex", what)
            self.j("ask", "--from", "user", "--to", "auto", "why?")
            self.assertEqual(self.calls()[-1]["agent"], "claude")

    def test_the_reason_says_what_is_wrong(self):
        self.settings("[routing]\nself_check = true\n")
        self.found("codex", "args")
        with mock.patch.dict(os.environ, self.env):
            ranked = plan.quota_candidates(self.p, self.cfg(), ["codex", "gemini"])
            why = plan.pick_reasons({"source": "tier", "quota_routing": ranked}, {"to": "gemini", "model": "flash", "effort": "low",
                                                                                "tier": "T2"}, "claude", {})["agent"]
        self.assertIn("codex skipped: codex: it does not accept the options", why)
        self.assertNotIn("not logged in", why)
