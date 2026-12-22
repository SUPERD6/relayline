"""routing.guess_difficulty (experimental, off by default): a run nobody gave a difficulty gets one from the words of its
task, so that what was learned picks its model too. Fake CLIs and fake states only."""
import json
from types import SimpleNamespace

import pytest

from ccx import learn, plan
from ccx.commands import common
from ccx.config import load_config, paths
from ccx.plan import COLD_START_TIERS, difficulty_of_tier, tier_for_difficulty
from test_adapters import AdapterEnv

BRIEF = "Add a parser for the new export format to the importer module, one function per field"


@pytest.fixture
def p(monkeypatch):
    monkeypatch.setattr(common, "auto_installed", lambda cfg=None: (["codex", "claude"], []))
    monkeypatch.setattr(common, "installed_agents", lambda: ["codex", "claude"], raising=False)
    monkeypatch.setenv("CCX_AB_RATE", "0")          # no random do-it-yourself sample in what is compared
    return paths()


def conf(p, on=True, **routing):
    cfg = load_config(p)
    return {**cfg, "routing": {**cfg["routing"], "guess_difficulty": on, "require_ready": False, **routing}}


def ask(p, cfg, **spec):
    return common.resolve({"to": "auto", "brief": BRIEF, "mode": "write", **spec}, "claude", p, cfg)


def teach(p, rung, offset, n=20, kind="code"):
    tr = learn.module(p, "routing")
    st = tr.load_state()
    st["offsets"][rung], st["counts"][rung] = offset, n
    st.setdefault("kind_counts", {}).setdefault(kind, {})[rung] = n
    tr.save_state(st)


def test_a_tier_and_its_difficulty_are_each_others():
    cfg = load_config(paths())
    assert [tier_for_difficulty(cfg, "code", difficulty_of_tier(cfg, t)) for t in COLD_START_TIERS] == list(COLD_START_TIERS)
    assert difficulty_of_tier({"cold_start": {"default": {"T1": "x"}}}, "T1") is None
    assert difficulty_of_tier({}, "T2") is None


def test_off_nothing_changes(p):
    kw, route = ask(p, conf(p, on=False))
    assert route["source"] == "keywords" and kw["tier"] == "T2" and "b" not in route


def test_until_something_was_learned_the_words_pick(p):
    teach(p, "codex:gpt-6.1-sol:medium", 0.0, kind="read")         # of another kind of work
    kw, route = ask(p, conf(p))
    off, _ = ask(p, conf(p, on=False))
    assert (route["source"], route["b"], route["b_from"]) == ("keywords", 4.0, "keywords")      # b: to learn from it
    assert {k: v for k, v in kw.items() if k != "route"} == {k: v for k, v in off.items() if k != "route"}


def test_what_was_learned_picks_the_model(p):
    teach(p, "codex:gpt-6.1-sol:medium", 0.0)
    kw, route = ask(p, conf(p))
    assert (route["source"], route["b"], route["b_from"]) == ("task-routing", 4.0, "keywords")
    assert "policy" not in route
    for rung in {route["rung"], *(r for r in route["ladder"])}:
        teach(p, rung, -6.0)                       # what it would have used has failed again and again
    now, after = ask(p, conf(p))
    assert after["rung"] != route["rung"]
    assert ask(p, conf(p, on=False))[0]["tier"] == "T2"          # without the setting it goes on as if nothing was learned


def test_a_given_choice_or_difficulty_is_left_alone(p):
    for spec in ({"b": 6}, {"minutes": 30}, {"tier": "T3"}, {"model": "sonnet"}):
        with_, without = ask(p, conf(p), **spec), ask(p, conf(p, on=False), **spec)
        assert "b_from" not in with_[1]
        assert {k: v for k, v in (with_[0] or {}).items() if k != "route"} == \
            {k: v for k, v in (without[0] or {}).items() if k != "route"}


def test_only_models_of_the_tiers_table_and_the_list(p):
    teach(p, "codex:gpt-6.1-sol:medium", 0.0)
    own = conf(p)
    own["tiers"] = {t: {**row, **({"codex": {"model": "gpt-6.3-astra", "effort": "xhigh"}} if "codex" in row else {})}
                    for t, row in own["tiers"].items()}
    kw, route = ask(p, own, to="codex")
    assert (kw["to"], kw["model"], route["source"]) == ("codex", "gpt-6.3-astra", "task-routing")
    listed = {**conf(p), "security": {**conf(p)["security"], "allowed_models": ["codex:gpt-6-astra"]}}
    kw, route = ask(p, listed, to="codex")
    assert (kw["model"], route["source"]) == ("gpt-6-astra", "task-routing")
    assert all(":gpt-6-astra:" in r for r in route["ladder"])
    # one model for every tier: nothing stronger of it is left, and the climb after a failure stays on it too
    small = conf(p)
    small["tiers"] = {t: {**row, **({"claude": {"model": "haiku", "effort": "low"}} if "claude" in row else {})}
                      for t, row in small["tiers"].items()}
    teach(p, "claude:haiku:low", 0.0)
    kw, route = ask(p, small, to="claude")
    assert (route["rung"], route["ladder"]) == ("claude:haiku:low", [])
    req = SimpleNamespace(to="claude", model="haiku", effort="low", pinned=False, route=route, mode="write", check="x",
                          brief=BRIEF)
    assert [r["rung"] for r in plan._plan(req, p, small, 2)] == ["claude:haiku:low"]
    req.route = {k: v for k, v in route.items() if k != "b_from"}               # a given difficulty: as before
    assert [r["model"] for r in plan._plan(req, p, small, 2)][:2] == ["haiku", "sonnet"]
    none = {**own, "security": {**own["security"], "allowed_models": ["codex:gpt-6-astra"]}}      # not in the table
    assert ask(p, none, to="codex")[1]["source"] == "keywords"


def test_the_strict_start_keeps_to_the_tiers_table_too(p):
    cfg = conf(p, strict_escalate=True)
    cfg["tiers"] = {t: {**row, **({"claude": {"model": "opus", "effort": "high"}} if t != "T1" else {})}
                    for t, row in cfg["tiers"].items()}
    route = {"b": 2.5, "b_from": "keywords", "source": "task-routing", "rung": "claude:haiku:low", "ladder": []}
    req = SimpleNamespace(to="claude", model="haiku", effort="low", pinned=False, route=route, mode="write", check=None,
                          brief=BRIEF)
    assert [r["model"] for r in plan._plan(req, p, cfg, 0)] == ["opus"]         # no step was planned: not sonnet


def test_a_model_not_rated_yet_does_not_shut_its_tool_out(p):
    teach(p, "claude:sonnet:medium", 0.0)
    cfg = conf(p)
    cfg["tiers"] = {**cfg["tiers"], "T2": {**cfg["tiers"]["T2"], "codex": {"model": "gpt-9-new", "effort": "medium"}}}
    kw, route = ask(p, cfg)
    assert (kw["to"], kw["tier"], route["source"]) == ("codex", "T2", "keywords") and "b" not in route


@pytest.mark.parametrize("tier", ["T2", None])
def test_the_swap_after_a_quota_stop_keeps_to_the_tiers_table(p, monkeypatch, tier):
    cfg = conf(p)
    cfg["tiers"] = {**cfg["tiers"], **{t: {**cfg["tiers"][t], "claude": {"model": f"new-{t}", "effort": "high"}}
                                       for t in ("T1", "T2", "T3", "T4")}}           # models nothing rates yet
    monkeypatch.setattr(plan, "_switch_candidates", lambda *a: ({"candidates": ["claude"]}, ["claude"], []))
    req = SimpleNamespace(route={"b": 4.0, "b_from": "keywords"}, tier=tier or "auto", mode="write")
    got = plan._fallback_target(req, p, cfg, {"agent": "codex", "tier": tier})
    assert (got["rung"], got["tier"]) == ("claude:new-T2:high", "T2")
    req.route.pop("b_from")                                                    # a given difficulty: as before
    assert plan._fallback_target(req, p, cfg, {"agent": "codex", "tier": tier})["model"] == "sonnet"


def test_a_guess_sends_no_work_back(p, monkeypatch):
    teach(p, "codex:gpt-6.1-sol:medium", 0.0)
    real = learn.pick
    monkeypatch.setattr(learn, "pick", lambda *a, **k: {**real(*a, **k), "advice": "split: no model is likely to finish"})
    monkeypatch.setenv("CCX_AB_RATE", "1")          # every routed task would be a do-it-yourself sample
    kw, route = ask(p, conf(p))
    assert kw and "advice" not in route and "ab" not in route


def test_a_task_too_small_to_hand_over_is_told_as_before(p):
    for on in (True, False):
        kw, route = ask(p, conf(p, on=on), brief="fix typo")
        assert kw is None and route["advice"].startswith("do-it-yourself: delegating costs more") and "b" not in route
    assert ask(p, conf(p), brief="fix typo", force=True)[1]["b"] == 2.5


def test_no_guess_puts_real_money_to_work(p, monkeypatch):
    monkeypatch.setattr(common, "cash_ready", lambda *a: ["deepseek"])
    seen = []
    real = learn.pick
    monkeypatch.setattr(learn, "pick", lambda p_, b, agents, *a, **k: seen.append(list(agents)) or real(p_, b, agents, *a, **k))
    teach(p, "codex:gpt-6.1-sol:medium", 0.0)
    ask(p, conf(p))
    assert seen and all("deepseek" not in a for a in seen)


@pytest.mark.parametrize("error", [ValueError("no rungs available"), KeyError("rungs"), FileNotFoundError("priors")])
def test_nothing_to_rank_goes_by_the_words(p, monkeypatch, error):
    teach(p, "codex:gpt-6.1-sol:medium", 0.0)
    monkeypatch.setattr(learn, "pick", lambda *a, **k: (_ for _ in ()).throw(error))
    kw, route = ask(p, conf(p))
    assert (route["source"], route["b_from"], kw["tier"]) == ("keywords", "keywords", "T2")
    kw, route = ask(p, conf(p), to="antigravity")                # no price rows: its tier comes from the words
    assert route["source"] == "keywords" and "b" not in route


class TestRun(AdapterEnv):
    def test_the_outcome_teaches_the_model_and_not_the_leads_estimates(self):
        self.j("config", "set", "routing.guess_difficulty", "on")
        out = self.j("run", "--from", "claude", "--mode", "read", "--review", "off", "--new", "--check", "exit 0", BRIEF)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["route"]["b_from"], "keywords")
        self.j("verify", out["run_id"], "--ok", "1")
        st = json.loads((self.hub / "ccx" / "routing-state.json").read_text(encoding="utf-8"))
        self.assertEqual((sum(st["counts"].values()), st["outcomes"][0]["b_from"]), (1, "keywords"))
        self.assertFalse(st.get("lead_bias"))
        row = [json.loads(x) for x in (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()][0]
        self.assertEqual((row["b"], row["b_from"]), (4.0, "keywords"))
        out = self.j("run", "--from", "claude", "--mode", "read", "--review", "off", "--new", "--check", "exit 0", BRIEF + "s")
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["route"]["source"], "task-routing")            # now something was learned
        self.assertIn("guessed from the words of the task", rec["rung_why"]["agent"])


def test_a_guess_is_no_measure_of_difficulty():
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval"))
    try:
        import routing_calibration as cal
    finally:
        sys.path.pop(0)
    assert cal.signals_of({"b": 4.0}) == {"b": 4.0}
    assert cal.signals_of({"b": 4.0, "b_from": "keywords"}) == cal.signals_of({"route": {"b": 4.0, "b_from": "keywords"}}) == {}
