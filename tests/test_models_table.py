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

from ccx import doctor, learn, modeltable  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402

SOL, NEW = "gpt-6.1-sol", "gpt-7-sol"


@pytest.fixture
def p():
    return paths()


def priors(p):
    return learn.module(p, "routing").load_priors()


def rungs(p, model, agent="codex"):
    return {r["effort"]: r for r in priors(p)["rungs"] if (r["agent"], r["model"]) == (agent, model)}


def use(p, new, old, agent=None):
    return modeltable.use(p, load_config(p), new, old, agent)


def picked(p, b, agents=("codex",)):
    got = learn.pick(p, b, list(agents), "save")
    return [got["rung"], *got["ladder"]]


def test_nothing_changes_without_the_file(p):
    tr = learn.module(p, "routing")
    assert tr.with_replacements(priors(p), {}) == priors(p)
    assert not modeltable.path(p).exists()
    assert not any(r.get("replaced_by") for r in priors(p)["rungs"])


def test_both_tables_and_the_pick_follow_a_replacement_and_go_back(p):
    before = load_config(p), priors(p), picked(p, 5)
    assert any(f":{SOL}:" in r for r in before[2])
    use(p, NEW, SOL)
    cfg = load_config(p)
    assert [cfg["tiers"][t]["codex"]["model"] for t in ("T1", "T2", "T3", "T4")] == \
        ["gpt-6-luna", NEW, NEW, "gpt-6-astra"]
    assert cfg["tiers"]["T2"]["codex"]["effort"] == "medium"
    assert picked(p, 5) == [r.replace(SOL, NEW) for r in before[2]]
    assert learn.ladder_after(p, f"codex:{NEW}:medium", 1) == [f"codex:{NEW}:high"]
    modeltable.back(p)
    assert (load_config(p), priors(p), picked(p, 5)) == before


def test_what_was_learned_of_the_old_model_is_not_the_new_ones(p):
    tr = learn.module(p, "routing")
    tr.save_state({"offsets": {f"codex:{SOL}:medium": -3.0}, "counts": {f"codex:{SOL}:medium": 9}, "outcomes": []})
    use(p, NEW, SOL)
    row = next(r for r in tr.route(5, priors(p), tr.load_state(), ["codex"])["rows"] if r["rung"] == f"codex:{NEW}:medium")
    assert row["n"] == 0 and row["theta"] == rungs(p, SOL)["medium"]["theta"]
    modeltable.back(p)                              # and it is still there after going back
    assert tr.load_state()["counts"] == {f"codex:{SOL}:medium": 9}


def test_replacing_a_replacement_leaves_no_chain(p):
    use(p, NEW, SOL)
    use(p, "gpt-8-sol", NEW)
    assert {k: v["model"] for k, v in modeltable.in_use(p)["codex"].items()} == {SOL: "gpt-8-sol", NEW: "gpt-8-sol"}
    assert load_config(p)["tiers"]["T2"]["codex"]["model"] == "gpt-8-sol"
    use(p, SOL, "gpt-8-sol")                        # by hand to where it started
    assert load_config(p)["tiers"]["T2"]["codex"]["model"] == SOL
    assert SOL not in modeltable.in_use(p)["codex"]
    for want in ("gpt-8-sol", NEW, SOL):
        modeltable.back(p)
        assert load_config(p)["tiers"]["T2"]["codex"]["model"] == want
    with pytest.raises(ValueError, match="nothing to take back"):
        modeltable.back(p)


def test_back_can_be_for_one_tool(p):
    use(p, NEW, SOL)
    use(p, "claude-opus-5-5", "opus")
    assert modeltable.back(p, "codex") == {"agent": "codex", "runs": {SOL: SOL}}
    assert load_config(p)["tiers"]["T3"]["claude"]["model"] == "claude-opus-5-5"


def test_a_model_the_priors_rate_themselves_keeps_its_own_rating_and_price(p):
    own = rungs(p, "gpt-6.3-astra")
    assert all(r["unmeasured"] for r in own.values())
    got = use(p, "gpt-6.3-astra", "gpt-6-astra")
    assert got["price"]["input"] == 8.0
    now = rungs(p, "gpt-6.3-astra")
    assert {e: (r["theta"], r["price"]) for e, r in now.items()} == {e: (r["theta"], r["price"]) for e, r in own.items()}
    assert not any(r.get("unmeasured") for r in now.values())      # chosen by hand: no longer held back
    assert picked(p, 9.5)[0].startswith("codex:gpt-6.3-astra:")


USAGE = {"input_tokens": 1_000_000}


def test_a_price_nobody_knows_stays_unknown(p):
    use(p, NEW, SOL)
    assert learn.price_usd(p, "codex", NEW, USAGE) is None
    assert learn.price_usd(p, "codex", SOL, USAGE) == 2.0           # past runs keep theirs
    assert learn.pick(p, 5, ["codex"], "save")["expected_usd"] > 0          # the pick estimates with the old one's


def test_a_full_claude_name_is_still_priced_by_its_alias(p):
    was = learn.price_usd(p, "claude", "claude-opus-5-5", USAGE)
    use(p, "claude-opus-5-5", "opus")
    assert was and learn.price_usd(p, "claude", "claude-opus-5-5", USAGE) == was


def test_a_published_price_is_kept_with_the_replacement(p):
    tr = learn.module(p, "routing")
    tr.bench_path().parent.mkdir(parents=True, exist_ok=True)
    tr.bench_path().write_text(json.dumps({"prices": {"openai/" + NEW: {"input": 3, "cache_read": 0.3, "output": 12}}}),
                               encoding="utf-8")
    assert use(p, NEW, SOL)["price"] == {"input": 3.0, "cached": 0.3, "output": 12.0}
    tr.bench_path().unlink()
    assert learn.price_usd(p, "codex", NEW, USAGE) == 3.0


def test_the_persons_list_of_models_comes_first(p):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[security]\nallowed_models = ["codex:gpt-6.3-astra"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="allowed_models"):
        use(p, "gpt-7-astra", "gpt-6.3-astra")
    assert not modeltable.in_use(p)
    use(p, "claude-opus-5-5", "opus")               # a tool the list does not name is not limited


def test_refusals_say_what_is_there(p):
    with pytest.raises(ValueError, match="codex: gpt-6-astra, gpt-6-luna"):
        use(p, NEW, "gpt-6.1-sool", "codex")
    with pytest.raises(ValueError, match="add --agent"):
        use(p, "deepseek-flash-2", "deepseek-flash")
    with pytest.raises(ValueError, match="another one"):
        use(p, SOL, SOL)


@pytest.mark.parametrize("text", ["{", "[]", '{"use": {"codex": {"gpt-6.1-sol": "gpt-7-sol"}}}', '{"use": []}',
                                  '{"use": {"codex": {"gpt-6.1-sol": {"model": 7}}}}'])
def test_a_damaged_file_is_said_and_not_written_over(p, text):
    shipped = load_config(p), priors(p)
    modeltable.path(p).parent.mkdir(parents=True, exist_ok=True)
    modeltable.path(p).write_text(text, encoding="utf-8")
    assert (load_config(p), priors(p)) == shipped
    with pytest.raises(ValueError, match="damaged"):
        use(p, NEW, SOL)
    assert modeltable.path(p).read_text(encoding="utf-8") == text
    assert doctor.routing_prior(p)[0] == "WARN"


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
    assert json.loads(ccx("back").stdout) == {"agent": "codex", "runs": {SOL: SOL}}
    r = ccx("back")
    assert r.returncode == 1 and "nothing to take back" in r.stderr
