"""`ccx models`: a model is replaced, and taken back, without a change in the program (ccx/modeltable.py). No CLI runs."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ccx import allowlist, doctor, learn, modeltable, plan, quotaprobe, tiermodels  # noqa: E402
from ccx.config import daily_cap, load_config, paths  # noqa: E402

SOL, NEW = "gpt-6.1-sol", "gpt-7-sol"
USAGE = {"input_tokens": 1_000_000}


@pytest.fixture
def p():
    return paths()


def priors(p):
    return learn.module(p, "routing").load_priors()


def rungs(p, model, agent="codex"):
    return {r["effort"]: r for r in priors(p)["rungs"] if (r["agent"], r["model"]) == (agent, model)}


def use(p, new, old, agent=None):
    return modeltable.use(p, load_config(p), new, old, agent)


def back(p, agent=None):
    return modeltable.back(p, load_config(p), agent)


def publish(p, **prices):
    f = learn.module(p, "routing").bench_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"prices": {k.replace("__", "/"): {"input": v, "cache_read": v / 10, "output": v * 4}
                                        for k, v in prices.items()}}), encoding="utf-8")


def picked(p, b, agents=("codex",)):
    got = learn.pick(p, b, list(agents), "save")
    return [got["rung"], *got["ladder"]]


def test_nothing_changes_without_the_file(p):
    tr = learn.module(p, "routing")
    assert tr.with_replacements(priors(p), {}) == priors(p)
    assert not modeltable.path(p).exists()
    assert not any(r.get("replaced_by") for r in priors(p)["rungs"])


def test_both_tables_and_the_pick_follow_a_replacement_and_go_back(p):
    before = load_config(p), priors(p)["rungs"], picked(p, 5)
    assert any(f":{SOL}:" in r for r in before[2])
    use(p, NEW, SOL)
    cfg = load_config(p)
    assert [cfg["tiers"][t]["codex"]["model"] for t in ("T1", "T2", "T3", "T4")] == \
        ["gpt-6-luna", NEW, NEW, "gpt-6-astra"]
    assert cfg["tiers"]["T2"]["codex"]["effort"] == "medium"
    assert picked(p, 5) == [r.replace(SOL, NEW) for r in before[2]]
    assert learn.ladder_after(p, f"codex:{NEW}:medium", 1) == [f"codex:{NEW}:high"]
    back(p)
    assert (load_config(p), priors(p)["rungs"], picked(p, 5)) == before


def test_what_was_learned_of_the_old_model_is_not_the_new_ones(p):
    tr = learn.module(p, "routing")
    tr.save_state({"offsets": {f"codex:{SOL}:medium": -3.0}, "counts": {f"codex:{SOL}:medium": 9}, "outcomes": []})
    use(p, NEW, SOL)
    row = next(r for r in tr.route(5, priors(p), tr.load_state(), ["codex"])["rows"] if r["rung"] == f"codex:{NEW}:medium")
    assert row["n"] == 0 and row["theta"] == rungs(p, SOL)["medium"]["theta"]
    back(p)                              # and it is still there after going back
    assert tr.load_state()["counts"] == {f"codex:{SOL}:medium": 9}


def test_replacing_a_replacement_leaves_no_chain(p):
    use(p, NEW, SOL)
    use(p, "gpt-8-sol", NEW)
    assert modeltable.in_use(p)["codex"] == {SOL: "gpt-8-sol", NEW: "gpt-8-sol"}
    assert load_config(p)["tiers"]["T2"]["codex"]["model"] == "gpt-8-sol"
    use(p, SOL, "gpt-8-sol")                        # by hand to where it started
    assert load_config(p)["tiers"]["T2"]["codex"]["model"] == SOL
    assert SOL not in modeltable.in_use(p)["codex"]
    for want in ("gpt-8-sol", NEW, SOL):
        back(p)
        assert load_config(p)["tiers"]["T2"]["codex"]["model"] == want
    with pytest.raises(ValueError, match="nothing to take back"):
        back(p)


def test_back_can_be_for_one_tool(p):
    use(p, NEW, SOL)
    use(p, "claude-opus-5-5", "opus")
    assert back(p, "codex") == {"agent": "codex", "runs": {SOL: SOL}, "notes": []}
    assert load_config(p)["tiers"]["T3"]["claude"]["model"] == "claude-opus-5-5"


def test_a_model_the_priors_rate_themselves_keeps_its_own_rating_and_price(p):
    own = rungs(p, "gpt-6.3-astra")
    assert all(r["unmeasured"] for r in own.values())
    assert use(p, "gpt-6.3-astra", "gpt-6-astra")["notes"] == []
    assert learn.price_usd(p, "codex", "gpt-6.3-astra", USAGE) == 8.0
    now = rungs(p, "gpt-6.3-astra")
    assert {e: (r["theta"], r["price"]) for e, r in now.items()} == {e: (r["theta"], r["price"]) for e, r in own.items()}
    assert not any(now[e].get("unmeasured") for e in rungs(p, "gpt-6-astra"))        # chosen by hand: not held back
    assert picked(p, 9.5)[0].startswith("codex:gpt-6.3-astra:")


@pytest.mark.parametrize("new", [NEW, SOL + "-next"])           # a name that contains the old one is no price either
def test_a_price_nobody_knows_stays_unknown_until_it_is_published(p, new):
    assert "unknown" in use(p, new, SOL)["notes"][0]
    assert learn.price_usd(p, "codex", new, USAGE) is None
    assert learn.price_usd(p, "codex", SOL, USAGE) == 2.0           # past runs keep theirs
    assert learn.pick(p, 5, ["codex"], "save")["expected_usd"] > 0          # the pick estimates with the old one's
    publish(p, **{"openai__" + new: 3})
    assert learn.price_usd(p, "codex", new, USAGE) == 3.0           # nothing to run again
    use(p, "gpt-8-sol", new)
    assert learn.price_usd(p, "codex", new, USAGE) == 3.0           # replaced itself: what it cost stays known
    assert learn.price_usd(p, "codex", new + "-fast", USAGE) == (2.0 if SOL in new else None)     # as without the file
    back(p), back(p)
    assert learn.price_usd(p, "codex", SOL, USAGE) == 2.0
    assert learn.price_usd(p, "codex", new, USAGE) == 3.0           # taken back: the runs it had keep their price


def test_an_estimated_price_is_no_other_models_price(p):
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")
    assert learn.price_usd(p, "deepseek", "deepseek-v5-pro", USAGE) is None
    use(p, NEW, SOL), use(p, NEW + "-fast", NEW), back(p)
    assert learn.price_usd(p, "codex", NEW + "-fast", USAGE) is None


def test_a_known_price_is_no_other_models_price_either(p):
    use(p, NEW, SOL)
    publish(p, **{f"openai/{NEW}": 3, "deepseek/deepseek-v5": 1})
    assert learn.price_usd(p, "codex", NEW, USAGE) == 3
    assert learn.price_usd(p, "codex", NEW + "-fast", USAGE) is None
    own_price(p, "{ input = 2, cached = 0.2, output = 4 }\n"
                 'prices."deepseek-v5-pro" = { input = 8, cached = 1, output = 20 }')
    price = learn.price_usd(p, "deepseek", "deepseek-v5", USAGE)         # 2, or less off peak
    assert price in (1, 2) and learn.price_usd(p, "deepseek", "deepseek-v5-pro", USAGE) == 4 * price
    assert learn.price_usd(p, "deepseek", "deepseek-v5-max", USAGE) is None


def test_a_full_claude_name_is_still_priced_by_its_alias_and_says_so(p):
    was = learn.price_usd(p, "claude", "claude-opus-5-5", USAGE)
    assert use(p, "claude-opus-5-5", "opus")["notes"] == ["no price of its own published yet: priced as opus"]
    use(p, "claude-opus-6", "claude-opus-5-5")
    use(p, "claude-opus-7", "sonnet")               # whichever it runs for
    for name in ("claude-opus-5-5", "claude-opus-6", "claude-opus-7"):
        assert was and learn.price_usd(p, "claude", name, USAGE) == was


def test_a_published_price_keeps_the_surcharge_on_long_prompts(p):
    long = {"input_tokens": 151_000}

    def cost():
        return learn.price_usd(p, "claude", "claude-haiku-5-5", long, requests=[long])
    was, flat = cost(), learn.price_usd(p, "claude", "claude-haiku-5-5", long)
    publish(p, **{"anthropic__claude-haiku-5-5": priors(p)["prices"]["haiku"]["input"]})
    use(p, "claude-haiku-5-5", "haiku")
    assert cost() == pytest.approx(was) and was > flat * 4


def test_a_tool_paid_per_token_without_rungs_of_its_own(p):
    assert "refuses to run it" in use(p, "deepseek-flash-2", "deepseek-flash", "dsh")["notes"][0]
    assert learn.price_usd(p, "dsh", "deepseek-flash-2", USAGE) is None
    publish(p, deepseek__deepseek_flash_2=1)                        # another name: not this one's price
    assert learn.price_usd(p, "dsh", "deepseek-flash-2", USAGE) is None
    publish(p, **{"deepseek__deepseek-flash-2": 1})
    assert learn.price_usd(p, "dsh", "deepseek-flash-2", USAGE) > 0


def test_every_table_that_starts_a_model_follows(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[review]\nby = { claude = "codex:gpt-6-luna:low" }\n', encoding="utf-8")
    cfg = load_config(p)
    assert "codex:gpt-6-luna:high" in cfg["review"]["also"] and cfg["providers"]["deepseek"]["models"] == ["deepseek-flash"]
    use(p, "gpt-7-luna", "gpt-6-luna")
    use(p, "deepseek-flash-2", "deepseek-flash", "deepseek")
    now = load_config(p)
    assert now["review"]["by"] == {"claude": "codex:gpt-7-luna:low"}
    assert now["review"]["also"] == [r.replace("gpt-6-luna", "gpt-7-luna") for r in cfg["review"]["also"]]
    assert now["providers"]["deepseek"]["models"] == ["deepseek-flash-2"]
    assert now["providers"]["deepseek-codex"]["models"] == ["deepseek-flash"]           # another tool: its own choice


def test_the_strict_floor_knows_the_new_cheap_model(p):
    from ccx.delegate import Request, _plan
    use(p, "gpt-7-luna", "gpt-6-luna")
    cfg = load_config(p)
    cfg["routing"]["strict_escalate"] = True
    cfg["tiers"]["T1"]["codex"] = {"model": SOL, "effort": "medium"}            # the person's own T1 is another one
    for start in ("gpt-7-luna", "gpt-6-luna"):
        req = Request(to="codex", tier="auto", model=start, effort="low", brief="must return exactly this", check="pytest")
        assert _plan(req, p, cfg, 0)[0]["rung"] != f"codex:{start}:low"


def test_the_old_model_goes_on_while_the_new_one_cannot_be_used(p, monkeypatch):
    before, tr = picked(p, 5), learn.module(p, "routing")
    monkeypatch.setattr(tr, "available_codex_models", lambda: {SOL, "gpt-6-luna", "gpt-6-astra"})
    assert "does not have gpt-7-sol" in " ".join(use(p, NEW, SOL)["notes"])
    assert picked(p, 5) == before
    monkeypatch.setattr(tr, "available_codex_models", lambda: None)
    assert picked(p, 5) != before
    learn.mark_unavailable(p, "codex", NEW)
    assert picked(p, 5) == before
    assert learn.substitute(p, "codex", NEW, "medium") == (SOL, "medium")


def test_a_swap_from_a_third_model_goes_to_the_old_one_when_the_new_one_cannot_be_used(p):
    learn.mark_unavailable(p, "codex", "gpt-6-astra")
    before = learn.substitute(p, "codex", "gpt-6-astra", "xhigh")
    assert before[0] == SOL
    use(p, NEW, SOL)
    assert learn.substitute(p, "codex", "gpt-6-astra", "xhigh") == (NEW, before[1])
    assert learn.substitute(p, "codex", "gpt-6-astra", "xhigh", allow=lambda m: m != NEW) == before
    learn.mark_unavailable(p, "codex", NEW)
    assert learn.substitute(p, "codex", "gpt-6-astra", "xhigh") == before


def test_a_list_without_the_new_model_leaves_the_old_one(p):
    use(p, NEW, SOL)
    got = learn.pick(p, 5, ["codex"], "save", allow=lambda a, m: m == SOL)
    assert got["model"] == SOL


def test_a_replacement_chosen_for_one_tool_is_not_swapped_in_on_another(p):
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")
    assert learn.substitute(p, "dsh", "deepseek-flash", "high") is None
    assert learn.substitute(p, "deepseek", "deepseek-flash", "high")[0] == "deepseek-v5"


def test_a_tool_paid_per_token_is_picked_on_the_old_model_until_the_new_ones_price_is_known(p):
    before = picked(p, 3, ["deepseek"])
    assert "deepseek-flash" in before[0]
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")
    assert picked(p, 3, ["deepseek"]) == before
    publish(p, deepseek__deepseek_v5=1)
    assert picked(p, 3, ["deepseek"]) == before                                           # another name
    publish(p, **{"deepseek/deepseek-v5": 0.1})
    assert "deepseek-v5" in picked(p, 3, ["deepseek"])[0]


OWN = '[providers.%s]\nagent = "claude"\nmodels = ["m"]\nprices."%s" = { input = 7.0, cached = 0.7, output = 9.0 }\n'


def test_a_price_the_person_wrote_counts_for_the_pick_and_before_the_published_one(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[providers.deepseek]\nprices."deepseek-v5" = { input = 0.1, cached = 0.01, output = 0.2 }\n',
                            encoding="utf-8")
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")
    assert "deepseek-v5" in picked(p, 3, ["deepseek"])[0]
    mine = learn.price_usd(p, "deepseek", "deepseek-v5", USAGE)
    publish(p, **{"deepseek/deepseek-v5": 50})
    assert mine and learn.price_usd(p, "deepseek", "deepseek-v5", USAGE) == mine


def own_price(p, row: str) -> None:
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(f'[providers.deepseek]\nprices."deepseek-v5" = {row}\n', encoding="utf-8")
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")


def test_learning_and_the_comparison_use_the_price_the_person_wrote(p):
    own_price(p, "{ input = 0.02, cached = 0.002, output = 0.05 }")
    tr = learn.module(p, "routing")
    pri = learn._priors(p, tr)
    rung = next(r for r in pri["rungs"] if r["model"] == "deepseek-v5")
    as_estimated = tr.attempt_cost(rung, 3, tr.with_benchmarks(pri, "code"))["usd"]
    learn.record_outcomes(p, {"route": {"b": 3}, "attempts": [
        {"agent": "deepseek", "model": "deepseek-v5", "effort": rung["effort"], "ae_usd": as_estimated}]}, True)
    assert tr.load_state()["cost_factor"][tr.rung_key(rung)] == 1.0

    seen = []
    whole, tr.self_vs_delegate = tr.self_vs_delegate, lambda b, pri, st, lead, best, *a: seen.append(best["rung"])
    try:
        learn.self_vs_delegate(p, 3, "claude", tr.rung_key(rung), 1000, 5)
    finally:
        tr.self_vs_delegate = whole
    assert seen == [tr.rung_key(rung)]


@pytest.mark.parametrize("row", ["0.3", "{ input = 0.1, output = 0.2 }", '{ input = "a", cached = 0, output = 1 }',
                                 "{ input = nan, cached = 0, output = 1 }", "{ input = -1, cached = 0, output = 1 }"])
def test_a_price_row_that_is_not_whole_is_no_price_and_stops_nothing_else(p, row):
    own_price(p, row)
    assert learn.price_usd(p, "deepseek", "deepseek-v5", USAGE) is None
    assert learn.price_usd(p, "claude", "opus", USAGE)
    assert "deepseek-flash" in picked(p, 3, ["deepseek"])[0]


def test_prices_that_are_no_table_stop_nothing_else(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text("[providers.deepseek]\nprices = 0.3\n", encoding="utf-8")
    use(p, "deepseek-v5", "deepseek-flash", "deepseek")
    assert learn.price_usd(p, "deepseek", "deepseek-v5", USAGE) is None
    assert learn.price_usd(p, "claude", "opus", USAGE)


def test_a_free_model_is_not_said_to_have_no_price(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[providers.deepseek]\nprices."deepseek-v5" = { input = 0, cached = 0, output = 0 }\n',
                            encoding="utf-8")
    said = modeltable.use(p, load_config(p), "deepseek-v5", "deepseek-flash", "deepseek")["notes"]
    assert not [n for n in said if "no price" in n]


def test_another_tools_price_for_the_same_name_is_its_own(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(OWN % ("gw", "claude-opus-5-5"), encoding="utf-8")
    assert learn.price_usd(p, "gw", "claude-opus-5-5", USAGE) == 7.0
    publish(p, **{"anthropic/claude-opus-5-5": 5})
    use(p, "claude-opus-5-5", "opus", "claude")
    assert learn.price_usd(p, "gw", "claude-opus-5-5", USAGE) == 7.0
    assert learn.price_usd(p, "claude", "claude-opus-5-5", USAGE) == 5
    assert learn.price_usd(p, "kimi", "claude-opus-5-5", USAGE) is None                # still refused there


def test_the_long_context_name_keeps_its_models_price(p):
    was = learn.price_usd(p, "claude", "opus[1m]", USAGE)
    use(p, "opus[1m]", "opus", "claude")
    assert was and learn.price_usd(p, "claude", "opus[1m]", USAGE) == was
    back(p)
    assert learn.price_usd(p, "claude", "opus[1m]", USAGE) == was


@pytest.mark.parametrize("new,old", [(NEW, SOL), ("gpt-6.3-astra", "gpt-6-astra")])    # its own are copies
def test_a_copied_ability_moves_no_other_model(p, new, old):
    tr = learn.module(p, "routing")
    names = {SOL: 60, "gpt-6-luna": 40, "gpt-6-astra": 75}
    rows = [{"benchmark": "frontiercode", "model": m, "effort": e, "score": s} for m, s in names.items()
            for e in ("low", "medium", "high", "xhigh")] + [
        {"benchmark": "frontiercode", "model": new, "effort": e, "score": 99} for e in ("medium", "xhigh")]
    publish(p)
    tr.bench_path().write_text(json.dumps({"prices": {}, "scores": rows}), encoding="utf-8")

    def thetas():
        return {tr.rung_key(r): r["theta"] for r in tr.with_benchmarks(tr.load_priors())["rungs"]}
    was = thetas()
    assert was[f"codex:{SOL}:medium"] != rungs(p, SOL)["medium"]["theta"]                 # the benchmark is in use
    use(p, new, old)
    now = thetas()
    assert {k: v for k, v in now.items() if new not in k} == {k: v for k, v in was.items() if new not in k}
    assert now[f"codex:{new}:xhigh"] > was[f"codex:{old}:xhigh"]


def test_a_guessed_effort_is_raised_never_lowered_when_one_model_replaced_two(p):
    for old in ("gpt-6.3-astra", "gpt-6-luna"):
        use(p, "gpt-7-all", old)
    assert rungs(p, "gpt-7-all")["medium"]["routine"] and rungs(p, "gpt-7-all")["low"]["theta"] < 3      # low: the weaker's
    assert [learn.not_routine(p, "codex", "gpt-7-all", e) for e in ("medium", "xhigh")] == ["xhigh", "xhigh"]


def test_the_persons_list_of_models_comes_first(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[security]\nallowed_models = ["codex:gpt-6.3-astra"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="allowed_models"):
        use(p, "gpt-7-astra", "gpt-6.3-astra")
    assert not modeltable.in_use(p)
    p.user_tiers.unlink()
    use(p, "gpt-6.3-astra", "gpt-6-astra")
    p.user_tiers.write_text('[security]\nallowed_models = ["codex:gpt-6.3-astra"]\n', encoding="utf-8")
    assert "gpt-6-astra: not in security.allowed_models" in back(p)["notes"][0]
    use(p, "claude-opus-5-5", "opus")               # a tool the list does not name is not limited


def test_refusals_say_what_is_there(p):
    with pytest.raises(ValueError, match="codex: gpt-6-astra, gpt-6-luna"):
        use(p, NEW, "gpt-6.1-sool", "codex")
    with pytest.raises(ValueError, match="add --agent"):
        use(p, "deepseek-flash-2", "deepseek-flash")
    with pytest.raises(ValueError, match="another one"):
        use(p, SOL, SOL)
    use(p, NEW, SOL)
    with pytest.raises(ValueError, match="already runs"):
        use(p, NEW, SOL)
    assert use(p, SOL, "gpt-6-luna")["no_longer_replaced"] == {SOL: NEW}


def test_a_routing_table_that_does_not_follow_is_said(p, monkeypatch, tmp_path):
    monkeypatch.setenv("TASK_ROUTING_HOME", str(tmp_path / "elsewhere"))
    assert "does not follow" in use(p, NEW, SOL)["notes"][0]
    assert doctor.routing_prior(p)[0] == "WARN" and SOL in doctor.routing_prior(p)[1]
    tr, shipped = learn.module(p, "routing"), priors(p)
    monkeypatch.setattr(tr, "load_priors", lambda: shipped)                               # an older copy of the skill
    for name in ("with_replacements", "published_prices", "listed_models"):
        monkeypatch.delattr(tr, name)
    assert "does not follow" in use(p, "sonnet-2", "sonnet", "claude")["notes"][0]
    was = modeltable.read(p)
    for paid in ("dsh", "deepseek"):                     # its cap would be counted at the old model's price
        with pytest.raises(ValueError, match="paid per token.*--replace --apply"):
            use(p, "deepseek-flash-2", "deepseek-flash", paid)
    assert modeltable.read(p) == was


@pytest.mark.parametrize("older_copy", [False, True])
def test_a_tool_paid_per_token_needs_a_routing_table_that_follows(p, monkeypatch, tmp_path, older_copy):
    if os.name != "nt":
        p.state.mkdir(parents=True, exist_ok=True)
        (tmp_path / "link").symlink_to(p.state, target_is_directory=True)
        monkeypatch.setenv("TASK_ROUTING_HOME", str(tmp_path / "link"))             # the same folder, spelled otherwise
    publish(p, deepseek__deepseek_flash_2=1)
    use(p, "deepseek_flash_2", "deepseek-flash", "dsh")
    spec = [{"agent": "dsh", "model": "deepseek_flash_2"}]
    assert plan._within_budget(p, load_config(p), spec)
    if older_copy:
        tr, shipped = learn.module(p, "routing"), priors(p)
        monkeypatch.setattr(tr, "load_priors", lambda: shipped)
        monkeypatch.delattr(tr, "with_replacements")
    else:
        monkeypatch.setenv("TASK_ROUTING_HOME", str(tmp_path / "elsewhere"))
        monkeypatch.setattr(learn, "price_usd", lambda *a, **k: 1.0)                      # the old model's
    with pytest.raises(ValueError, match="old model's price.*--replace --apply"):        # one put in use earlier
        plan._within_budget(p, load_config(p), spec)
    with pytest.raises(ValueError, match="paid per token.*--replace --apply"):
        use(p, "deepseek-flash-3", "deepseek_flash_2", "dsh")


def test_a_spend_cap_counts_an_unknown_price_as_the_old_models(p, monkeypatch):
    from ccx import subagents, usage
    from ccx.delegate import _spend_watch
    monkeypatch.setattr(usage, "codex_children", lambda *a, **k: {"kid": {"input": 1_000_000, "cached": 0, "output": 0}})
    use(p, NEW, SOL)
    assert learn.price_usd(p, "codex", NEW, USAGE) is None
    old = learn.price_usd(p, "codex", SOL, USAGE)
    assert old and learn.price_usd(p, "codex", NEW, USAGE, estimate=True) == old
    assert learn.price_usd(p, "codex", NEW + "-fast", USAGE, estimate=True) is None
    record = {"run_id": "r1", "session_id": "s1"}
    assert "--budget" in _spend_watch(p, load_config(p), "codex", {"model": NEW}, record, 0, old / 2)()
    assert _spend_watch(p, load_config(p), "codex", {"model": NEW}, record, 0, old * 2)() is None
    use(p, "novel-6[1m]", "opus", "claude")                        # its sub-agents report another spelling of the name
    monkeypatch.setattr(subagents, "claude_children", lambda *a, **k: [{"model": "novel-6-20270101", "usage": USAGE}])
    old = learn.price_usd(p, "claude", "opus", USAGE)
    assert "--budget" in _spend_watch(p, load_config(p), "claude", {"model": "novel-6[1m]"}, record, 0, old / 2)()
    assert _spend_watch(p, load_config(p), "claude", {"model": "novel-6[1m]"}, record, 0, old * 2)() is None


def test_an_unknown_price_of_a_built_in_agent_is_not_learned_as_free(p, monkeypatch):
    from ccx import sessions, verdicts
    use(p, NEW, SOL)
    one = {"role": "builtin", "session": "kid", "usage": USAGE}
    monkeypatch.setattr(sessions, "events", lambda *a: ([{**one, "model": SOL}, {**one, "model": NEW}], 0))
    out = verdicts.verify_builtin(p, f"codex-builtin:{NEW}:medium", 4, True, agent_id="kid")
    assert out["cost_usd"] is None and "not learned" in out["note"]
    assert not learn.module(p, "routing").load_state().get("cost_factor")
    error = {**one, "model": "<synthetic>", "usage": dict.fromkeys(USAGE, 0)}              # an API error's line
    monkeypatch.setattr(sessions, "events", lambda *a: ([{**one, "model": SOL}, error], 0))
    out = verdicts.verify_builtin(p, f"codex-builtin:{SOL}:medium", 4, True, agent_id="kid")
    assert out["cost_usd"] == round(learn.price_usd(p, "codex", SOL, USAGE), 6)
    monkeypatch.setattr(sessions, "events", lambda *a: ([error], 0))
    assert verdicts.verify_builtin(p, f"codex-builtin:{SOL}:medium", 4, True, agent_id="kid")["cost_usd"] is None


def test_the_one_for_a_held_back_model_is_held_back_too(p):
    before = picked(p, 6)
    use(p, "gpt-7-astra", "gpt-6.3-astra")
    assert {r.get("unmeasured") for r in rungs(p, "gpt-7-astra").values()} == {
        r.get("unmeasured") for r in rungs(p, "gpt-6.3-astra").values()}
    assert picked(p, 6) == before


def test_a_replaced_name_of_ones_own_still_finds_its_tool(p):
    from ccx.commands.common import _agent_of_model
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[tiers.T4.claude]\nmodel = "fable"\neffort = "high"\n', encoding="utf-8")
    assert _agent_of_model("fable", load_config(p)) == "claude"
    use(p, "claude-fable-6", "fable")
    assert _agent_of_model("fable", load_config(p)) == "claude"
    assert _agent_of_model("nobody", load_config(p)) is None
    p.user_tiers.write_text('[tiers.T4.antigravity]\nmodel = "gemini-own"\neffort = "high"\n', encoding="utf-8")
    assert _agent_of_model("gemini-own", load_config(p)) == "antigravity"
    use(p, "gemini-next", "gemini-own")
    assert _agent_of_model("gemini-own", load_config(p)) == "antigravity"
    publish(p, deepseek__deepseek_v5=1)
    use(p, "deepseek_v5", "deepseek-flash", "dsh")                 # paid per token: only when the person names the tool
    assert _agent_of_model("deepseek-flash", load_config(p)) is None


def test_dsh_can_have_a_price_of_its_own(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    row = 'prices."deepseek-v5" = { input = 2, cached = 0.2, output = 4 }'
    with pytest.raises(ValueError, match=r"\[pay_per_token.dsh\]"):
        plan._within_budget(p, load_config(p), [{"agent": "dsh", "model": "deepseek-v5"}])
    p.user_tiers.write_text(f"[pay_per_token.dsh]\n{row}\n", encoding="utf-8")
    cfg = load_config(p)
    assert plan._within_budget(p, cfg, [{"agent": "dsh", "model": "deepseek-v5"}])
    assert daily_cap(cfg, "dsh") == 1.0


def test_the_quota_probe_uses_the_old_model_when_the_account_has_not_the_new_one(p, monkeypatch):
    old = tiermodels.model(load_config(p), "T1", "claude")
    use(p, "haiku-9", old, "claude")
    asked = []
    monkeypatch.setattr(allowlist, "verdict", lambda cfg, agent, model: asked.append(model) or {
        "allowed": False, "allowed_models": []})
    quotaprobe._probe_agent(p, "claude")
    learn.mark_unavailable(p, "claude", "haiku-9")
    quotaprobe._probe_agent(p, "claude")
    assert asked == ["haiku-9", old]


def test_the_quota_probe_goes_back_to_the_weaker_old_model_also_when_only_the_list_says_so(p, monkeypatch):
    luna = tiermodels.model(load_config(p), "T1", "codex")
    for old in (SOL, luna):                                        # one new model for two
        use(p, "gpt-7-all", old)
    asked = []
    monkeypatch.setattr(allowlist, "verdict", lambda cfg, agent, model: asked.append(model) or {
        "allowed": False, "allowed_models": []})
    monkeypatch.setattr(learn.module(p, "routing"), "listed_models", lambda agent: {luna, SOL})
    quotaprobe._probe_agent(p, "codex")
    monkeypatch.setattr(learn.module(p, "routing"), "listed_models", lambda agent: None)       # it does not say
    quotaprobe._probe_agent(p, "codex")
    assert asked == [luna, "gpt-7-all"]


GOOD = '"use": {"codex": {"gpt-6.1-sol": "gpt-7-sol"}}, "seen": {}'


@pytest.mark.parametrize("text", [
    "{", "[]", "{}", '{"use": [], "seen": {}, "changes": []}', "{%s}" % GOOD, '{%s, "changes": "x"}' % GOOD,
    '{%s, "changes": [{"agent": "codex"}]}' % GOOD, '{%s, "changes": [{"agent": "codex", "before": {"a": 7}}]}' % GOOD,
    '{%s, "changes": [{"agent": 7, "before": {}}]}' % GOOD,
    '{"use": {"codex": {"gpt-6.1-sol": "gpt-7-sol", "gpt-6-luna": ""}}, "seen": {}, "changes": []}'])   # one bad: none applies
def test_a_damaged_file_is_said_and_not_written_over(p, text):
    shipped = load_config(p), priors(p)
    modeltable.path(p).parent.mkdir(parents=True, exist_ok=True)
    modeltable.path(p).write_text(text, encoding="utf-8")
    assert (load_config(p), priors(p)) == shipped
    with pytest.raises(ValueError, match="damaged"):
        use(p, NEW, SOL)
    assert modeltable.path(p).read_text(encoding="utf-8") == text
    assert doctor.routing_prior(p)[0] == "WARN"


def test_a_damaged_file_is_said_once(p, capsys):
    modeltable.path(p).parent.mkdir(parents=True, exist_ok=True)
    modeltable.path(p).write_text("{", encoding="utf-8")
    load_config(p), load_config(p)
    assert capsys.readouterr().err.count("is damaged") == 1


def test_two_at_once_lose_nothing(p):
    cfg = load_config(p)
    jobs = [threading.Thread(target=modeltable.use, args=(p, cfg, f"{old}-next", old, "codex"))
            for old in (SOL, "gpt-6-luna", "gpt-6-astra")]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join()
    assert set(modeltable.in_use(p)["codex"]) == {SOL, "gpt-6-luna", "gpt-6-astra"}
    assert len(modeltable.read(p)["changes"]) == 3


def test_the_commands(p):
    def ccx(*argv):
        return subprocess.run([sys.executable, str(ROOT / "ccx.py"), "models", *argv], capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    assert json.loads(ccx("use", NEW, "--for", SOL).stdout)["undo"] == "ccx models back --agent codex"
    shown = ccx().stdout
    assert f"T2 {NEW} medium" in shown and f"{NEW} runs in place of {SOL}" in shown
    row = next(r for r in json.loads(ccx("--json").stdout)["models"] if r["agent"] == "codex")
    assert row["replaced"] == {SOL: NEW}
    assert json.loads(ccx("back").stdout) == {"agent": "codex", "runs": {SOL: SOL}, "notes": []}
    r = ccx("back")
    assert r.returncode == 1 and "nothing to take back" in r.stderr
