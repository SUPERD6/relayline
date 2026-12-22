"""routing.guess_difficulty (experimental, off by default): a run nobody gave a difficulty gets one from the words of its
task, so that what was learned picks its model too. Fake CLIs and fake states only."""
import json

import pytest

from ccx import learn
from ccx.commands import common
from ccx.config import load_config, paths
from ccx.plan import COLD_START_TIERS, difficulty_of_tier, tier_for_difficulty
from test_adapters import AdapterEnv

BRIEF = "Add a parser for the new export format to the importer module, one function per field"


@pytest.fixture
def p(monkeypatch):
    monkeypatch.setattr(common, "auto_installed", lambda cfg=None: (["codex", "claude"], []))
    monkeypatch.setattr(common, "installed_agents", lambda: ["codex", "claude"], raising=False)
    return paths()


def conf(p, on=True, **routing):
    cfg = load_config(p)
    return {**cfg, "routing": {**cfg["routing"], "guess_difficulty": on, "require_ready": False, **routing}}


def ask(p, cfg, **spec):
    return common.resolve({"to": "auto", "brief": BRIEF, "mode": "write", **spec}, "claude", p, cfg)


def teach(p, rung, offset, n=20):
    tr = learn.module(p, "routing")
    st = tr.load_state()
    st["offsets"][rung], st["counts"][rung] = offset, n
    tr.save_state(st)


def test_a_tier_and_its_difficulty_are_each_others():
    cfg = load_config(paths())
    assert [tier_for_difficulty(cfg, "code", difficulty_of_tier(cfg, t)) for t in COLD_START_TIERS] == list(COLD_START_TIERS)
    assert difficulty_of_tier({"cold_start": {"default": {"T1": "x"}}}, "T1") is None
    assert difficulty_of_tier({}, "T2") is None


def test_off_nothing_changes(p):
    kw, route = ask(p, conf(p, on=False))
    assert route["source"] == "keywords" and kw["tier"] == "T2" and "b" not in route


def test_what_was_learned_picks_the_model(p):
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


def test_a_guess_sends_no_work_back(p, monkeypatch):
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
    ask(p, conf(p))
    assert seen and all("deepseek" not in a for a in seen)


def test_nothing_to_rank_goes_by_the_words(p, monkeypatch):
    monkeypatch.setattr(learn, "pick", lambda *a, **k: (_ for _ in ()).throw(ValueError("no rungs available")))
    assert ask(p, conf(p))[1]["source"] == "keywords"
    kw, route = ask(p, conf(p), to="antigravity")                # no price rows: its tier comes from the words
    assert route["source"] == "keywords" and "b" not in route


class TestRun(AdapterEnv):
    def test_the_outcome_teaches_the_model_and_not_the_leads_estimates(self):
        self.j("config", "set", "routing.guess_difficulty", "on")
        out = self.j("run", "--from", "claude", "--mode", "read", "--review", "off", "--new", "--check", "exit 0", BRIEF)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["route"]["b_from"], "keywords")
        self.assertIn("guessed from the words of the task", rec["rung_why"]["agent"])
        self.j("verify", out["run_id"], "--ok", "1")
        st = json.loads((self.hub / "ccx" / "routing-state.json").read_text(encoding="utf-8"))
        self.assertEqual(sum(st["counts"].values()), 1)
        self.assertFalse(st.get("lead_bias"))
        row = [json.loads(x) for x in (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()][0]
        self.assertEqual((row["b"], row["b_from"]), (4.0, "keywords"))
