"""#1313: gpt-6.3-astra is a routing rung (so automatic picking can choose it, and an allow list that leaves only it
still gets a pick), but not a default: the tiers stay as they were and, with no measurements, it is not ranked
above gpt-6-astra. Fake state only; never a real CLI."""
import importlib.util
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("task_routing", ROOT / "skills" / "task-routing" / "scripts" / "task_routing.py")
tr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tr)

MODEL = "gpt-6.3-astra"


def rungs(pri, model):
    return {r["effort"]: r for r in pri["rungs"] if r["agent"] == "codex" and r["model"] == model}


class TestGpt63Rung(unittest.TestCase):
    def setUp(self):
        self.pri = {k: v for k, v in tr.load_priors().items() if k != "observed"}
        self.state = {"offsets": {}, "counts": {}, "outcomes": []}

    def test_is_a_priced_rung(self):
        got = rungs(self.pri, MODEL)
        self.assertEqual(set(got), {"low", "medium", "high", "xhigh", "max"})
        for r in got.values():
            self.assertIn(r["price"], self.pri["prices"])
            self.assertEqual(self.pri["prices"][r["price"]]["input"], 8.0)

    def test_not_ranked_above_gpt_6_astra_without_data(self):
        new, old = rungs(self.pri, MODEL), rungs(self.pri, "gpt-6-astra")
        order = [(r["model"], r["effort"]) for r in self.pri["rungs"]]
        for effort in ("xhigh", "max"):
            self.assertLessEqual(new[effort]["theta"], old[effort]["theta"])
            self.assertLess(order.index(("gpt-6-astra", effort)), order.index((MODEL, effort)))   # climbs reach it first

    def test_only_listed_model_still_gets_a_pick(self):
        only = {**self.pri, "rungs": [r for r in self.pri["rungs"] if r["model"] == MODEL]}
        res = tr.route(8, only, self.state, ["codex"], tradeoff="balanced")
        self.assertTrue(res["pick"]["rung"].startswith(f"codex:{MODEL}:"))
        for rung in res["pick"].get("escalates_to", []):
            self.assertIn(MODEL, rung)

    def test_only_listed_model_gets_less_effort_for_a_smaller_task(self):
        only = {**self.pri, "rungs": [r for r in self.pri["rungs"] if r["model"] == MODEL]}
        ability = {r["effort"]: r["theta"] for r in only["rungs"]}
        got = [ability[tr.route(b, only, self.state, ["codex"], tradeoff="fast")["pick"]["rung"].split(":")[-1]]
               for b in (2, 3, 4, 5, 6, 7, 8)]
        self.assertEqual(got, sorted(got))                          # never less for a harder one
        self.assertLess(got[0], got[-1])
        self.assertEqual(tr.route(2, only, self.state, ["codex"], tradeoff="save")["pick"]["rung"], f"codex:{MODEL}:low")
        tried = {**self.state, "counts": {f"codex:{MODEL}:xhigh": 5}}      # one effort with outcomes hides no other
        self.assertEqual(tr.route(2, only, tried, ["codex"], tradeoff="save")["pick"]["rung"], f"codex:{MODEL}:low")
        rows = tr.route(2, self.pri, tried, ["codex"])["rows"]             # with other models there: as before
        self.assertEqual([r["rung"] for r in rows if MODEL in r["rung"]], [f"codex:{MODEL}:xhigh"])

    def test_equal_strength_sibling_is_no_escalation(self):
        state = {**self.state, "counts": {f"codex:{MODEL}:xhigh": 3, f"codex:{MODEL}:max": 3}}   # measured: in the ladder
        res = tr.route(10, self.pri, state, ["codex"])
        rows = {r["rung"]: r for r in res["rows"]}
        self.assertEqual(rows["codex:gpt-6-astra:xhigh"]["escalates_to"], ["codex:gpt-6-astra:max"])
        self.assertEqual(rows[f"codex:{MODEL}:xhigh"]["escalates_to"], [f"codex:{MODEL}:max"])   # same model first
        self.assertTrue(res["advice"].startswith("split"))          # an impossible task still says so

    def test_automatic_picks_equal_those_without_the_rungs(self):
        base = {**self.pri, "rungs": [r for r in self.pri["rungs"] if r["model"] != MODEL]}
        n = 0
        for agents in (["codex"], ["codex", "claude"], ["codex", "claude", "deepseek", "gemini"]):
            for tradeoff in ("save", "balanced", "fast"):
                for b2 in range(0, 21):
                    for verifiable in (True, False):
                        a = tr.route(b2 / 2, self.pri, self.state, agents, tradeoff=tradeoff, verifiable=verifiable)
                        o = tr.route(b2 / 2, base, self.state, agents, tradeoff=tradeoff, verifiable=verifiable)
                        self.assertEqual((a["pick"]["rung"], a["advice"], a["pick"].get("escalates_to")),
                                         (o["pick"]["rung"], o["advice"], o["pick"].get("escalates_to")),
                                         (agents, tradeoff, b2, verifiable))
                        n += 1
        self.assertEqual(n, 378)

    def test_recorded_outcome_makes_it_pickable(self):
        state = {**self.state, "counts": {f"codex:{MODEL}:xhigh": 1, f"codex:{MODEL}:max": 1}}
        res = tr.route(9, self.pri, state, ["codex"], tradeoff="save")
        self.assertIn(MODEL, {r["rung"].split(":")[1] for r in res["rows"]})

    def test_substitute_skips_it_while_unmeasured(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from ccx import learn
        with tempfile.TemporaryDirectory() as d:
            from ccx.config import Paths
            self.assertNotEqual(learn.substitute(Paths(Path(d)), "codex", "gpt-6.1-sol", "xhigh")[0], MODEL)

    def test_climbs_and_swaps_equal_main_for_the_old_rungs(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from ccx import learn
        from ccx.config import Paths
        with tempfile.TemporaryDirectory() as d:
            p = Paths(Path(d))
            self.assertEqual(learn.ladder_after(p, "codex:gpt-6-astra:xhigh", 2), ["codex:gpt-6-astra:max"])
            self.assertEqual(learn.ladder_after(p, "codex:gpt-6.1-sol:xhigh", 2),
                             ["codex:gpt-6-astra:xhigh", "codex:gpt-6-astra:max"])
            self.assertEqual(learn.ladder_after(p, "codex:gpt-6-astra:max", 2), [])
            # an explicit 6.3 start climbs on 6.3, one strictly stronger step
            self.assertEqual(learn.ladder_after(p, f"codex:{MODEL}:xhigh", 2), [f"codex:{MODEL}:max"])
            for effort, then in (("low", ["medium", "high"]), ("medium", ["high", "xhigh"]), ("max", [])):
                self.assertEqual(learn.ladder_after(p, f"codex:{MODEL}:{effort}", 2), [f"codex:{MODEL}:{e}" for e in then])

    def test_swap_for_an_unavailable_model_skips_it_until_measured(self):
        import sys
        from unittest import mock
        sys.path.insert(0, str(ROOT))
        from ccx import learn
        from ccx.config import Paths
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"TASK_ROUTING_HOME": d}):
            p = Paths(Path(d))
            t = learn.module(p, "routing")
            st = t.load_state()
            t.mark_unavailable(st, "codex", "gpt-6-astra")
            t.save_state(st)
            self.assertEqual(learn.substitute(p, "codex", "gpt-6-astra", "xhigh"), ("gpt-6.1-sol", "xhigh"))   # as on main
            self.assertEqual(learn.substitute(p, "codex", "gpt-6-astra", "max"), ("gpt-6.1-sol", "xhigh"))
            # only 6.3 allowed: the unmeasured rung is the last resort, at the lowest effort that is as able
            self.assertEqual(learn.substitute(p, "codex", "gpt-6-astra", "xhigh", allow=lambda m: m == MODEL),
                             (MODEL, "xhigh"))

    def test_swap_from_it_goes_by_the_effort_that_was_asked(self):
        import sys
        from unittest import mock
        sys.path.insert(0, str(ROOT))
        from ccx import learn
        from ccx.config import Paths
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"TASK_ROUTING_HOME": d}):
            p = Paths(Path(d))
            t = learn.module(p, "routing")
            st = t.load_state()
            t.mark_unavailable(st, "codex", MODEL)
            t.save_state(st)
            self.assertEqual([learn.substitute(p, "codex", MODEL, e) for e in ("low", "medium", "xhigh")],
                             [("gpt-6.1-sol", "medium"), ("gpt-6.1-sol", "high"), ("gpt-6-astra", "xhigh")])

    def test_only_listed_model_climbs_on_itself_from_low(self):
        only = {**self.pri, "rungs": [r for r in self.pri["rungs"] if r["model"] == MODEL]}
        res = tr.route(2, only, self.state, ["codex"], tradeoff="save")
        self.assertEqual(res["pick"]["escalates_to"], [f"codex:{MODEL}:{e}" for e in ("medium", "high")])

    def test_reviews_and_critical_work_stay_at_xhigh(self):
        import sys
        from unittest import mock
        sys.path.insert(0, str(ROOT))
        from ccx import learn, review
        from ccx.commands.common import resolve
        from ccx.config import Paths, load_config
        from ccx.delegate import Request, first_plan
        only = lambda agent, model: agent != "codex" or model == MODEL      # noqa: E731
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"TASK_ROUTING_HOME": d}):
            p = Paths(Path(d))
            t = learn.module(p, "routing")
            st = t.load_state()
            st["counts"] = {f"codex:{MODEL}:low": 30}                       # outcomes on a guess change nothing here
            t.save_state(st)
            picked = lambda b, **kw: learn.pick(p, b, ["codex"], "save", allow=only, **kw)      # noqa: E731
            self.assertEqual([picked(3)["effort"], picked(3, risk="visible")["effort"]], ["low", "low"])
            for b in (1, 3, 6):
                got = picked(b, risk="critical")
                self.assertEqual(got["effort"], "xhigh")
                self.assertEqual(got["ladder"], [f"codex:{MODEL}:max"])
            rung = lambda **kw: [x["rung"].split(":")[2] for x in first_plan(Request(      # noqa: E731
                **{"to": "codex", "brief": "x", "mode": "write", **kw}), p, cfg, 1)[0]]
            cfg = load_config(p)
            named = dict(model=MODEL, effort="low")
            self.assertEqual([rung(**named), rung(risk="critical", **named)], [["low", "medium"], ["low", "xhigh"]])
            self.assertEqual(rung(label="review:mine", **named)[0], "low")              # the person's own label
            for caller, at in (("ccx-review", "xhigh"), ("ccx-test-review", "low")):    # not named for this review ...
                cfg["review"].update(by={}, tests_effort="low")
                self.assertEqual(rung(caller=caller, **named)[0], at)
            cfg["review"]["by"] = {"claude": f"codex:{MODEL}:low"}
            self.assertEqual(rung(caller="ccx-review", **named), ["low", "xhigh"])      # ... here it is
            is_there = lambda a: True      # noqa: E731
            self.assertEqual(review.named_reviewer(cfg, f"codex:{MODEL}", is_there)[2], "low")
            cfg = load_config(p)
            self.assertEqual([review.named_reviewer(cfg, f"codex:{MODEL}{e}", is_there)[2] for e in ("", ":low")],
                             ["xhigh", "low"])
            for tier, effort in (("T2", "low"), ("T3", "high")):
                cfg["tiers"][tier]["codex"] = {"model": MODEL, "effort": effort}
            self.assertEqual([rung(tier="T2"), rung(tier="T2", risk="critical")], [["low", "high"], ["xhigh", "max"]])
            cfg = load_config(p)
            cfg["tiers"]["T2"]["codex"] = {"model": MODEL, "effort": "medium"}
            for extra in (dict(risk="critical"), dict(route={"careful": True}), dict(route={"role": "review"})):
                self.assertEqual([rung(tier="T2")[0], rung(tier="T2", **extra)[0]], ["medium", "xhigh"])
            self.assertEqual(rung(tier="T2", effort="low", route={"role": "review"})[0], "low")      # the role wrote it
            for risk, effort in (("low", "medium"), ("critical", "xhigh")):          # `--model` without `--effort`
                self.assertEqual(resolve(dict(to="codex", model=MODEL, risk=risk), "claude", p, cfg)[0]["effort"], effort)
            self.assertEqual(resolve(dict(to="codex", model=MODEL, label="review:x"), "claude", p, cfg)[0]["effort"], "xhigh")
            with mock.patch("ccx.plan.cold_start", return_value=dict(
                    rung=f"codex:{MODEL}:low", agent="codex", model=MODEL, effort="low",
                    ladder=[f"codex:{MODEL}:xhigh", f"codex:{MODEL}:max"])):
                got = resolve(dict(to="codex", b=3, risk="critical"), "claude", p, cfg)[1]
            self.assertEqual([got["rung"], got["ladder"]], [f"codex:{MODEL}:xhigh", [f"codex:{MODEL}:max"]])
            self.assertEqual(rung(pinned=True, risk="critical", **named), ["low"])
            for model in {r["model"] for r in self.pri["rungs"] if r["agent"] == "codex"} - {MODEL}:
                t.mark_unavailable(st, "codex", model)                      # the only one this account has
            st["counts"] = {}
            t.save_state(st)
            cfg = load_config(p)
            self.assertEqual([rung(tier="T2")[0], rung(tier="T2", risk="critical")[0]], ["medium", "xhigh"])   # the swap
            for agent, model, effort in review.reviewers(cfg, "claude", lambda a: a == "codex", p):
                self.assertEqual(rung(to=agent, model=model, effort=effort, caller="ccx-review")[0], "xhigh")
            seen = {}
            for risk in ("low", "critical"):
                def fake(b, pri, *a, _risk=risk, **kw):
                    seen[_risk] = {r["effort"] for r in pri["rungs"] if r["model"] == MODEL}
                    return {"recommend": "delegate", "rung": f"codex:{MODEL}:low"}
                with mock.patch.object(t, "three_way", side_effect=fake):
                    got = learn.three_way(p, 3, f"codex:{MODEL}:low", ["codex"], 200000, 30, risk=risk, allow=only)
                self.assertEqual(got["rung"], f"codex:{MODEL}:" + ("low" if risk == "low" else "xhigh"))
            self.assertEqual(seen, {"low": {"low", "medium", "high", "xhigh", "max"}, "critical": {"low", "xhigh", "max"}})

    def test_an_effort_written_for_a_replaced_model_is_not_named_for_this_one(self):
        import sys
        from unittest import mock
        sys.path.insert(0, str(ROOT))
        from ccx import modeltable, review
        from ccx.config import load_config, paths
        from ccx.delegate import Request, first_plan
        from ccx.plan import plan_changes
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"CCX_HUB": d}):
            p = paths()
            modeltable.use(p, load_config(p), MODEL, "gpt-6-luna", "codex")
            cfg = load_config(p)
            self.assertIn(f"codex:{MODEL}:high", cfg["review"]["also"])                 # written for gpt-6-luna
            self.assertEqual(review.at_full_effort(p, cfg, [("codex", MODEL, "high"), ("codex", MODEL, "low"),
                                                            ("claude", "opus", "low")]),
                             [("codex", MODEL, "xhigh"), ("claude", "opus", "low")])
            plan = first_plan(Request(to="codex", model=MODEL, effort="high", brief="x", mode="read", escalate=False,
                                      caller="ccx-review"), p, cfg, 0)[0]
            self.assertEqual([x["rung"] for x in plan], [f"codex:{MODEL}:xhigh"])
            self.assertIn(f"codex:{MODEL}:high -> codex:{MODEL}:xhigh", plan_changes("", plan, False)[0])

    def test_default_tiers_do_not_name_it(self):
        text = (ROOT / "config" / "tiers.toml").read_text(encoding="utf-8")
        tiers = tomllib.loads(text)["tiers"]
        for name, tier in tiers.items():
            self.assertNotEqual(tier.get("codex", {}).get("model"), MODEL, name)
        self.assertNotEqual(tomllib.loads(text).get("lead", {}).get("codex"), MODEL)


if __name__ == "__main__":
    unittest.main()
