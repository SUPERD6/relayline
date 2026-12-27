"""#1565: which arguments an installed task-routing copy takes is read from its signature, never guessed from a
TypeError: an error inside the skill is shown and the call is made once, and what an older copy could not take is
named in the answer."""
import functools
import io
import json
import shutil
import sys
import unittest
from contextlib import redirect_stderr
from unittest import mock

from test_ccx import Env
from ccx import delegate, learn, plan, queue, review
from ccx.config import data_dir, load_config, paths

# Appended to a copy of the shipped script. `_new` holds the functions as shipped, with the globals they had, so a
# changed route() is not what the shipped three_way() calls.
SHIPPED = """
import types as _types
_g = dict(globals())
_new = {n: _types.FunctionType(_g[n].__code__, _g, n, _g[n].__defaults__)
        for n in ("route", "three_way", "self_vs_delegate", "unavailable")}
CALLS = []
"""
# A current copy (it takes every argument) that has a bug on the way of the newer ones.
BROKEN = SHIPPED + """
def route(b, pri, state, agents, tradeoff="balanced", verifiable=True, ctx_tokens=0, max_escalations=2, mode=None,
          kind="code", quota=None, risk="low"):
    CALLS.append("route")
    if quota:
        raise TypeError("boom in route")
    return _new["route"](b, pri, state, agents, tradeoff, verifiable, ctx_tokens, max_escalations, mode, kind)

def three_way(b, pri, state, lead, delegate_agents, ctx_tokens, remaining_turns, tradeoff="balanced", needs=(),
              quota=None, kind="code", risk="low", lead_ctx=0):
    CALLS.append("three_way")
    if risk != "low":
        raise TypeError("boom in three_way")
    return _new["three_way"](b, pri, state, lead, delegate_agents, ctx_tokens, remaining_turns)

def self_vs_delegate(b, pri, state, lead, best, ctx_tokens, remaining_turns, lead_ctx=0):
    CALLS.append("self_vs_delegate")
    if lead_ctx:
        raise TypeError("boom in self_vs_delegate")
    return _new["self_vs_delegate"](b, pri, state, lead, best, ctx_tokens, remaining_turns)

def unavailable(state, agent, model, cli=None):
    CALLS.append("unavailable")
    if cli:
        raise TypeError("boom in unavailable")
    return False
"""
# The same with a second bug: a model cannot be marked as unavailable either.
BROKEN_MARK = BROKEN + """
def mark_unavailable(state, agent, model, cli=None):
    CALLS.append("mark_unavailable")
    raise TypeError("boom in mark_unavailable")
"""
# A bug every call meets, whatever ccx asks.
BROKEN_ALL = BROKEN_MARK.replace("if quota:", "if True:").replace("if cli:", "if True:")
# An older copy: the arguments added since are not there.
OLD = SHIPPED + """
def route(b, pri, state, agents, tradeoff="balanced", verifiable=True, ctx_tokens=0, max_escalations=2):
    CALLS.append("route")
    return _new["route"](b, pri, state, agents, tradeoff, verifiable, ctx_tokens, max_escalations)

def three_way(b, pri, state, lead, delegate_agents, ctx_tokens, remaining_turns, tradeoff="balanced", needs=(),
              quota=None):
    CALLS.append("three_way")
    return _new["three_way"](b, pri, state, lead, delegate_agents, ctx_tokens, remaining_turns, tradeoff, needs, quota)

def self_vs_delegate(b, pri, state, lead, best, ctx_tokens, remaining_turns):
    CALLS.append("self_vs_delegate")
    return _new["self_vs_delegate"](b, pri, state, lead, best, ctx_tokens, remaining_turns)
"""
# Between the two: it knows the mode and the quota, not yet the risk and the kind.
HALF = SHIPPED + """
def route(b, pri, state, agents, tradeoff="balanced", verifiable=True, ctx_tokens=0, max_escalations=2, mode=None,
          quota=None):
    CALLS.append(("route", mode, quota))
    return _new["route"](b, pri, state, agents, tradeoff, verifiable, ctx_tokens, max_escalations, mode, quota=quota)
"""
LEAD, RUNG = "claude:opus:high", "codex:gpt-6-luna:low"
QUOTA = {"codex": 0.5}
ROUTE = ("route", "--b", "4", "--to", "codex", "--quota", "codex=0.5", "--risk", "critical")


class SkillCopy(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        name = "ccx_skill_task_routing"
        had, before = name in sys.modules, sys.modules.get(name)

        def restore():                      # a hub copy loaded here must not stay for the next test
            if had:
                sys.modules[name] = before
            else:
                sys.modules.pop(name, None)
        self.addCleanup(restore)

    def install(self, extra: str):
        folder = self.p.skills / "task-routing"
        shutil.copytree(data_dir("skills") / "task-routing", folder)
        self.script = folder / "scripts" / "task_routing.py"
        with open(self.script, "a", encoding="utf-8", newline="") as f:
            f.write(extra)

    def made(self, name: str) -> int:
        return learn.module(self.p, "routing").CALLS.count(name)


class TestErrorInsideTheSkill(SkillCopy):
    """(a) not retried, not hidden, and the message names the file it came from."""

    def setUp(self):
        super().setUp()
        self.install(BROKEN)

    def fails(self, name, call):
        with self.assertRaises(Exception) as e:
            call()
        self.assertEqual(self.made(name), 1)
        for part in (f"TypeError: boom in {name}", str(self.script)):
            self.assertIn(part, str(e.exception))
        self.assertIsInstance(e.exception, RuntimeError)        # the command line prints these as its error
        self.assertIsInstance(e.exception.__cause__, TypeError)

    def test_pick(self):
        self.fails("route", lambda: learn.pick(self.p, 4, ["codex"], "save", quota=QUOTA))

    def test_three_way(self):
        self.fails("three_way", lambda: learn.three_way(self.p, 4, LEAD, ["codex"], 0, 10, quota=QUOTA, risk="critical"))

    def test_self_vs_delegate(self):
        self.fails("self_vs_delegate", lambda: learn.self_vs_delegate(self.p, 4, LEAD, RUNG, 0, 10, lead_ctx=9000))

    def test_with_cli(self):
        self.fails("unavailable", lambda: learn._with_cli(learn.module(self.p, "routing").unavailable, {}, "codex",
                                                          "m", cli="1.2.3"))

    def test_the_command_says_so(self):
        r = self.ccx(*ROUTE)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        out = json.loads(r.stdout)
        self.assertIn("boom in route", out["error"])
        self.assertIn(str(self.script), out["error"])
        self.assertNotIn("Traceback", r.stderr)

    def test_a_running_job_still_falls_back_and_records_why(self):
        req = delegate.Request(brief="x", to="claude", cwd=self.work, route={"b": 4.0, "tradeoff": "save"}, mode="write", tier="T2")
        ranked = {"candidates": ["codex"], "eligible": ["codex"]}
        err = io.StringIO()
        with mock.patch.object(plan, "_switch_candidates", return_value=(ranked, ["codex"], [])), \
                mock.patch("ccx.learn.known_quota", return_value=QUOTA), redirect_stderr(err):
            fb = plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"})
        self.assertEqual((fb["agent"], fb.get("tier")), ("codex", "T2"))
        self.assertIn("boom in route", req.route["fallback"]["routing_error"])
        self.assertIn("boom in route", err.getvalue())

    def test_it_is_said_once_however_often_the_next_agent_is_asked_for(self):
        req = delegate.Request(brief="x", to="claude", cwd=self.work, route={"b": 4.0, "tradeoff": "save"}, mode="write", tier="T2")
        ranked = {"candidates": ["codex"], "eligible": ["codex"], "why": "most quota left"}
        err = io.StringIO()
        with mock.patch.object(plan, "_switch_candidates", return_value=(ranked, ["codex"], [])), \
                mock.patch.object(plan, "_without_a_model", return_value=["gemini"]), \
                mock.patch("ccx.learn.known_quota", return_value=QUOTA), redirect_stderr(err):
            for _ in range(2):
                plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"}, why={})
        self.assertEqual(err.getvalue().count("the fallback cannot be picked by difficulty"), 1, err.getvalue())
        self.assertIn("boom in route", req.route["fallback"]["routing_error"])
        self.assertEqual(req.route["fallback"]["why"], "most quota left")

    def test_the_reviewer_list_goes_on_and_says_so(self):
        err = io.StringIO()
        with mock.patch("ccx.learn.known_quota", return_value=QUOTA), redirect_stderr(err):
            got = review.reviewers(load_config(self.p), "codex", lambda a: a in ("codex", "claude"), self.p)
        self.assertTrue(got)
        self.assertIn("boom in route", err.getvalue())


LUNA = "gpt-6-luna"
NAMED = ("run", "--from", "claude", "--to", "codex", "--model", LUNA, "--effort", "low", "--mode", "read", "--new")


class TestModelNotAvailable(SkillCopy):
    """The two places a run asks the skill about a model this account cannot use: the run goes on, a model known to be
    missing is still swapped, and stderr and the run record say what broke."""

    def run_one(self, brief: str, env=None):
        r = self.ccx(*NAMED, brief, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        rec = json.loads((self.p.runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, rec, r.stderr

    def test_a_model_marked_before_the_skill_broke_is_still_swapped(self):
        for extra in (BROKEN, BROKEN_ALL):
            with self.subTest(always=extra is BROKEN_ALL):
                shutil.rmtree(self.p.skills / "task-routing", ignore_errors=True)
                self.run_one("a", {"FAKE_UNSUPPORTED": LUNA})                # the shipped copy marks it
                self.install(extra)
                out, rec, err = self.run_one("b", {"FAKE_UNSUPPORTED": LUNA})
                self.assertEqual([a["substituted_for"] for a in rec["attempts"]], [f"codex:{LUNA}:low"])
                self.assertNotEqual(rec["attempts"][0]["model"], LUNA)
                for where in (rec["route"]["routing_error"], out["route"]["routing_error"], err):
                    self.assertIn("boom in unavailable", where)
                    self.assertIn(str(self.script), where)

    def test_who_may_go_on_with_a_named_model_is_still_found(self):
        """The comparison by ability (`learn.as_able`) asks for marks too."""
        self.install(BROKEN_ALL)
        req = delegate.Request(brief="x", to="claude", model="opus", effort="high", mode="read", cwd=self.work, model_named=True)
        failed, err = {"agent": "claude", "model": "opus", "effort": "high", "rung": LEAD}, io.StringIO()
        with redirect_stderr(err):
            spec, _ = plan._rung_among(req, self.p, load_config(self.p), failed, ["codex"], None, True, {})
        self.assertEqual(spec["agent"], "codex")
        self.assertIn("boom in unavailable", req.route["routing_error"])
        self.assertEqual(err.getvalue().count("boom in unavailable"), 1)

    def test_a_run_without_a_route_records_it_when_another_agent_takes_over(self):
        """`ccx ask` has no route of its own; its record is written before the skill breaks."""
        self.install(BROKEN_ALL.replace("if True:\n        raise TypeError(\"boom in unavailable",
                                        "if agent == \"codex\":\n        raise TypeError(\"boom in unavailable"))
        r = self.ccx("ask", "--from", "user", "--to", "claude", "--model", "opus", "--effort", "high", "why?",
                     env={"FAKE_STATUS_CLAUDE": "quota"})
        out = json.loads(r.stdout)
        rec = json.loads((self.p.runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["attempts"][-1]["agent"], "codex", rec["attempts"])
        self.assertIn("boom in unavailable", (rec["route"] or {}).get("routing_error") or "")
        self.assertEqual(r.stderr.count("boom in unavailable"), 1, r.stderr)

    def test_a_model_found_missing_during_the_run_is_still_swapped(self):
        self.install(BROKEN_MARK)
        out, rec, err = self.run_one("a", {"FAKE_UNSUPPORTED": LUNA})
        self.assertEqual([a["kind"] for a in rec["attempts"]], ["model", "ok"])
        self.assertEqual(rec["attempts"][1]["substituted_for"], f"codex:{LUNA}:low")
        for where in (rec["route"]["routing_error"], out["route"]["routing_error"], err):
            self.assertIn("boom in mark_unavailable", where)

    def test_only_a_matching_mark_needs_the_cli_version(self):
        self.install("")
        tr = learn.module(self.p, "routing")
        state = tr.load_state()
        tr.mark_unavailable(state, "codex", LUNA, cli="codex 1.0")
        tr.save_state(state)
        key = f"codex:{LUNA}"
        with mock.patch.object(learn, "cli_version", return_value="codex 1.0") as version:
            self.assertFalse(learn.is_unavailable(self.p, "codex", "different-model"))
            self.assertFalse(learn.is_unavailable(self.p, "different-agent", LUNA))
            version.assert_not_called()
            self.assertTrue(learn.is_unavailable(self.p, "codex", LUNA))
            version.assert_called_once_with("codex")
            version.return_value = ""
            self.assertTrue(learn.is_unavailable(self.p, "codex", LUNA))
            self.assertIn(key, tr.load_state()["unavailable"])
            version.return_value = "codex 2.0"
            self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA))
            self.assertNotIn(key, tr.load_state()["unavailable"])
            version.reset_mock()
            self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA))
            version.assert_not_called()

    def test_a_wrapped_check_can_need_the_version_even_without_a_mark(self):
        self.install("")
        tr = learn.module(self.p, "routing")

        @functools.wraps(tr.unavailable)
        def check(state, agent, model, cli=None):
            return cli == "codex 1.0"

        with mock.patch.object(tr, "unavailable", check), mock.patch.object(learn, "cli_version", return_value="codex 1.0"):
            self.assertTrue(learn.is_unavailable(self.p, "codex", LUNA))

    def test_a_missing_check_and_invalid_marks_still_report_skill_errors(self):
        self.install("")
        tr = learn.module(self.p, "routing")
        with mock.patch.object(learn, "cli_version", return_value="codex 1.0"):
            errors = []
            with mock.patch.object(tr, "load_state", return_value={"unavailable": 1}):
                self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA, errors.append))
            self.assertEqual([type(e) for e in errors], [learn.SkillError])
            del tr.unavailable
            self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA, errors.append))
            self.assertEqual([type(e) for e in errors], [learn.SkillError, learn.SkillError])
            self.assertIn("unavailable", str(errors[-1]))

    def test_a_model_with_no_mark_is_used_and_the_skill_asked_once(self):
        self.install(BROKEN)
        tr = learn.module(self.p, "routing")
        err = io.StringIO()
        told = mock.patch.object(learn, "cli_version", return_value="codex 1.0")    # cached: another test may have left ""
        version = told.start()
        self.addCleanup(told.stop)
        with redirect_stderr(err):
            self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA))
        self.assertEqual(self.made("unavailable"), 1)
        version.assert_called_once_with("codex")
        self.assertIn("boom in unavailable", err.getvalue())
        tr.save_state({**tr.load_state(), "unavailable": {f"codex:{LUNA}": {"ts": 0, "cli": ""}}})
        with redirect_stderr(err):
            self.assertTrue(learn.is_unavailable(self.p, "codex", LUNA))
        self.assertEqual(self.made("unavailable"), 2)
        self.assertIn(f"codex:{LUNA}", tr.load_state()["unavailable"])       # not dropped on a guess

    def test_a_later_run_does_not_carry_the_error_on(self):
        """A resume shares the route of the run it goes on from; that run's record keeps its own."""
        old = {"b": 4.0, "routing_error": "old", "fallback": {"routing_error": "old", "not_considered": "old", "x": 1}}
        req = delegate.Request(brief="x", to="codex", model=LUNA, effort="low", mode="read", cwd=self.work, route=old)
        delegate.first_plan(req, self.p, load_config(self.p), 1)
        self.assertNotIn("routing_error", req.route)
        self.assertEqual(req.route["fallback"], {"x": 1})
        self.assertEqual((old["routing_error"], old["fallback"]["routing_error"]), ("old", "old"))


class TestCommandsWithABrokenSkill(SkillCopy):
    def setUp(self):
        super().setUp()
        self.install(BROKEN_ALL)

    def test_a_detached_run_leaves_a_finished_record(self):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--b", "4", "--bg", "--wait", "60", "add a helper")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out.get("kind"), out["ok"]), ("refused", False), out)
        rec = json.loads((self.p.runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertIn("boom in route", rec["error"])
        self.assertIn("ccx skills install", rec["result"]["next_step"])
        self.assertEqual(self.calls(), [])

    def test_the_queue_stops_and_counts_no_failure(self):
        for lanes in ((), ("--lanes", "1")):
            with self.subTest(lanes=lanes):
                r = self.ccx("q", "add", "--to", "codex", "--minutes", "20", "add a helper")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                r = self.ccx("q", "run", *lanes)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                out = json.loads(r.stdout)
                self.assertEqual((out["stopped"], out["kind"]), ("backpressure", "env"))
                self.assertIn("boom in route", out["ask"])
                items = queue.load(self.work)["items"].values()
                self.assertEqual({(i["status"], i.get("failures") or 0) for i in items}, {("todo", 0)}, items)
        self.assertEqual(self.calls(), [])

    def test_a_handoff_goes_on_without_the_summary_by_a_model(self):
        from ccx.commands.memory import _handoff_by_model
        f = self.work / "session.jsonl"
        f.write_text("not a session\n", encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(_handoff_by_model(self.p, self.work, "codex", f))
        self.assertIn("boom in route", err.getvalue())
        self.assertEqual(self.calls(), [])


class TestOlderCopy(SkillCopy):
    """(b) it works, and the answer names what was not considered."""

    def test_pick(self):
        self.install(OLD)
        got = learn.pick(self.p, 4, ["codex"], "save", mode="read", quota=QUOTA, risk="critical")
        self.assertTrue(got["rung"].startswith("codex:"))
        self.assertEqual(self.made("route"), 1)
        for word in ("quota", "risk", "kind", "mode", str(self.script)):
            self.assertIn(word, got["not_considered"])
        self.assertIsNone(got["advice"])        # advice means "do not delegate" to the callers: not the place for it

    def test_a_copy_in_between_keeps_what_it_takes(self):
        self.install(HALF)
        got = learn.pick(self.p, 4, ["codex"], "save", mode="read", quota=QUOTA, risk="critical")
        self.assertEqual(learn.module(self.p, "routing").CALLS, [("route", "read", QUOTA)])
        self.assertIn("risk, kind", got["not_considered"].replace("kind, risk", "risk, kind"))
        self.assertNotIn("quota", got["not_considered"])

    def test_what_nobody_asked_for_is_not_named(self):
        self.install(OLD)
        with mock.patch("ccx.learn.known_quota", return_value={}):
            for mode in (None, "write"):                    # code, low risk: what a copy without the arguments does
                self.assertNotIn("not_considered", learn.pick(self.p, 4, ["codex"], "save", mode=mode))
            self.assertNotIn("not_considered", learn.three_way(self.p, 4, LEAD, ["codex"], 0, 10))
            got = learn.pick(self.p, 4, ["codex"], "save", mode="read")
        self.assertIn("did not consider: mode, kind (", got["not_considered"])

    def test_a_copy_without_needs_or_verifiable_names_them_only_when_asked(self):
        def tool(b):
            return b
        self.assertEqual(learn._call(tool, 4, needs=(), verifiable=True), (4, []))
        self.assertEqual(learn._call(tool, 4, needs=("web",), verifiable=False), (4, ["needs", "verifiable"]))

    def test_the_tradeoff_of_the_lead_comparison(self):
        self.install(SHIPPED + """
def route(b, pri, state, agents, ctx_tokens=0):
    return _new["route"](b, pri, state, agents, ctx_tokens=ctx_tokens)
""")
        got = learn.self_vs_delegate(self.p, 4, LEAD, RUNG, 0, 10, tradeoff="fast")
        self.assertIn("tradeoff", got["not_considered"])

    def test_the_picks_inside_a_run_say_so(self):
        self.install(OLD)
        err = io.StringIO()
        with redirect_stderr(err):
            got = review.reviewers(load_config(self.p), "claude", lambda a: a == "codex", self.p)
        self.assertTrue(got)
        self.assertIn("did not consider: mode, kind", err.getvalue())
        req = delegate.Request(brief="x", to="claude", route={"b": 4.0, "tradeoff": "save"}, mode="read", tier="T2", cwd=self.work)
        ranked = {"candidates": ["codex"], "eligible": ["codex"]}
        err = io.StringIO()
        with mock.patch.object(plan, "_switch_candidates", return_value=(ranked, ["codex"], [])), redirect_stderr(err):
            plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"})
        self.assertIn("did not consider", req.route["fallback"]["not_considered"])
        self.assertIn("did not consider", err.getvalue())

    def test_comparisons(self):
        self.install(OLD)
        got = learn.three_way(self.p, 4, LEAD, ["codex"], 0, 10, quota=QUOTA, kind="read", risk="critical",
                              lead_ctx=9000)
        self.assertIn(got["recommend"], ("self", "builtin", "delegate"))
        for word in ("kind", "risk", "lead_ctx"):
            self.assertIn(word, got["not_considered"])
        self.assertNotIn("quota", got["not_considered"])
        got = learn.self_vs_delegate(self.p, 4, LEAD, RUNG, 0, 10, lead_ctx=9000)
        self.assertIn("self_usd", got)
        self.assertIn("lead_ctx", got["not_considered"])
        self.assertNotIn("not_considered", learn.self_vs_delegate(self.p, 4, LEAD, RUNG, 0, 10))   # nothing to leave out

    def test_the_shipped_copy_leaves_nothing_out(self):
        for got in (learn.pick(self.p, 4, ["codex"], "save", mode="read", quota=QUOTA, risk="critical"),
                    learn.three_way(self.p, 4, LEAD, ["codex"], 0, 10, quota=QUOTA, risk="critical", lead_ctx=9000),
                    learn.self_vs_delegate(self.p, 4, LEAD, RUNG, 0, 10, lead_ctx=9000)):
            self.assertNotIn("not_considered", got)

    def test_the_commands_show_it(self):
        self.install(OLD)

        def j(*args):
            r = self.ccx(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return json.loads(r.stdout), r.stderr
        out, _ = j(*ROUTE, "--lead", LEAD, "--lead-ctx", "9000")
        self.assertIn("quota", out["not_considered"])
        self.assertIn("lead_ctx", out["choice"]["not_considered"])
        from ccx.commands.delegation import _route_summary
        text = "\n".join(_route_summary(out))                              # what a person at a terminal reads
        self.assertIn("quota", text)
        self.assertIn("lead_ctx", text)
        out, _ = j("propose", *ROUTE[1:], "--lead", LEAD, "--lead-ctx", "9000", "a task")
        self.assertIsInstance(out["not_considered"], str)                  # one kind of value in every answer
        self.assertIn("quota", out["not_considered"])
        for args in (("--dry-run",), ()):
            out, err = j("run", *ROUTE[1:], "--force", *args, "add a helper")
            self.assertIn("quota", out["route"]["not_considered"])
            self.assertIn("quota", err)
        (self.work / "plan.json").write_text(json.dumps({"tasks": [
            {"brief": "add a helper", "to": "codex", "b": 4, "risk": "critical", "force": True}]}), encoding="utf-8")
        out, _ = j("batch", "plan.json")
        self.assertIsInstance(out["not_considered"], str)
        self.assertIn("risk", out["not_considered"])
        (self.work / "plan.json").write_text(json.dumps({"tasks": [
            {"brief": "add a helper", "to": "codex", "b": 1, "risk": "critical"}]}), encoding="utf-8")
        out, _ = j("batch", "plan.json", "--from", "claude")               # advised to do it yourself: said there too
        self.assertEqual((len(out["do_yourself"]), out["results"]), (1, []), out)
        self.assertIn("risk", out["not_considered"])
        j("q", "add", "--to", "codex", "--minutes", "20", "--mode", "read", "read a file")
        out, _ = j("q", "run")
        self.assertIn("kind", json.dumps(out))
        self.assertIn("not_considered", json.dumps(out))


class TestCall(unittest.TestCase):
    """The helper on functions whose signature is unusual."""

    def test_keywords_by_signature(self):
        def takes_all(a, **kw):
            return a, kw

        def takes_one(a, *, x=0):
            return a, x
        self.assertEqual(learn._call(takes_all, 1, x=2, y=3), ((1, {"x": 2, "y": 3}), []))
        self.assertEqual(learn._call(takes_one, 1, x=2, y=3), ((1, 2), ["y"]))
        self.assertEqual(learn._call(functools.partial(takes_one, 1), x=2, y=3), ((1, 2), ["y"]))
        self.assertEqual(learn._call(takes_one, 1, x=2, y=None, z={}), ((1, 2), []))     # they said nothing

    def test_no_signature_passes_everything(self):
        with mock.patch("inspect.signature", side_effect=ValueError("no signature found")):
            self.assertEqual(learn._call(lambda a, x=0: (a, x), 1, x=2), ((1, 2), []))

    def test_other_errors_keep_their_type(self):
        def none_left():
            raise ValueError("no rungs available")          # callers tell this one apart (the model list, #1059)
        with self.assertRaisesRegex(ValueError, "^no rungs available$"):
            learn._call(none_left)


if __name__ == "__main__":
    unittest.main()
