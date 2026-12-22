"""#1565: which arguments an installed task-routing copy takes is read from its signature, never guessed from a
TypeError: an error inside the skill is shown and the call is made once, and what an older copy could not take is
named in the answer."""
import functools
import io
import json
import shutil
import sys
import types
import unittest
from contextlib import redirect_stderr
from unittest import mock

from test_ccx import Env
from ccx import learn, plan, review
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
        req = types.SimpleNamespace(route={"b": 4.0, "tradeoff": "save"}, mode="write", tier="T2")
        ranked = {"candidates": ["codex"], "eligible": ["codex"]}
        err = io.StringIO()
        with mock.patch.object(plan, "_switch_candidates", return_value=(ranked, ["codex"], [])), \
                mock.patch("ccx.learn.known_quota", return_value=QUOTA), redirect_stderr(err):
            fb = plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"})
        self.assertEqual((fb["agent"], fb.get("tier")), ("codex", "T2"))
        self.assertIn("boom in route", req.route["fallback"]["routing_error"])
        self.assertIn("boom in route", err.getvalue())

    def test_the_reviewer_list_goes_on_and_says_so(self):
        err = io.StringIO()
        with mock.patch("ccx.learn.known_quota", return_value=QUOTA), redirect_stderr(err):
            got = review.reviewers(load_config(self.p), "codex", lambda a: a in ("codex", "claude"), self.p)
        self.assertTrue(got)
        self.assertIn("boom in route", err.getvalue())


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

    def test_comparisons(self):
        self.install(OLD)
        got = learn.three_way(self.p, 4, LEAD, ["codex"], 0, 10, quota=QUOTA, risk="critical", lead_ctx=9000)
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
        self.assertIn("quota", " ".join(out["not_considered"]))
        for args in (("--dry-run",), ()):
            out, err = j("run", *ROUTE[1:], "--force", *args, "add a helper")
            self.assertIn("quota", out["route"]["not_considered"])
            self.assertIn("quota", err)
        (self.work / "plan.json").write_text(json.dumps({"tasks": [
            {"brief": "add a helper", "to": "codex", "b": 4, "risk": "critical", "force": True}]}), encoding="utf-8")
        out, _ = j("batch", "plan.json")
        self.assertIn("risk", " ".join(out["not_considered"]))
        j("q", "add", "--to", "codex", "--minutes", "20", "add a helper")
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
