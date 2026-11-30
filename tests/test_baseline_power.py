"""Issue #634: power simulation for the baseline comparison (scripts/eval/baseline_power.py).

Small n, few simulations, fixed seeds; synthetic data only; no model CLI. The statistics themselves are tested in
test_baseline_stats.py; here: the data model, reproducibility (also across `--workers`), budget arithmetic and
known-answer sanity checks (a true effect far better or far worse than the gates).
"""
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts/eval"
sys.path.insert(0, str(EVAL))
import baseline_power as P

BASE = dict(d=0.0, true_diff=0.0, e=-0.4, sigma=[0.05], icc=0.2, log_sd=0.626, mu=[-2.358] * 3,
            weights=[1 / 3] * 3, prices=[0.1204] * 3, budget_usd=20.0, margin=1.2, n_start=36, n_stop=36,
            n_step=6, n_extra=[], cluster_sharing="cross", sims=6, resamples=100, seed=7)


def params(**over):
    return {**BASE, **over}


# ---- allocation and layout (pre-registration 2.2, 3) ----

def test_allocate_largest_remainder_and_floor():
    assert P.allocate(24) == [8, 8, 8]
    assert P.allocate(25) == [9, 8, 8]            # remainder 1 goes to S1 (tie in layer order)
    assert P.allocate(26) == [9, 9, 8]
    assert P.allocate(67) == [23, 22, 22]
    assert P.allocate(30, (0.9, 0.05, 0.05)) == [22, 4, 4]       # the two small layers lifted to 4, taken from S1
    assert sum(P.allocate(101, (0.5, 0.3, 0.2))) == 101
    with pytest.raises(ValueError):
        P.allocate(11)


def test_layout_clusters_cross_layer_and_authored():
    layout = P.build_layout(60, (1 / 3,) * 3)     # 20/20/20: cap = min(4, 20 // 5) = 4 -> 5 repositories per layer
    assert len(layout) == 60
    s1 = {c for s, c in layout if s == "S1"}
    s2 = {c for s, c in layout if s == "S2"}
    assert s1 == s2 == {f"repo{i}" for i in range(5)}                  # same ranked repositories: one cluster each
    assert {c for s, c in layout if s == "S3"} == {"authored"}
    assert sum(c == "repo0" for s, c in layout if s == "S1") == 4       # at most 4 per repository per layer
    split = P.build_layout(60, (1 / 3,) * 3, "per-layer")
    assert len({c for _, c in split}) == 11                              # 5 + 5 + authored
    small = P.build_layout(24, (1 / 3,) * 3)                             # 8 per layer: cap 1 -> 8 repositories
    assert len({c for s, c in small if s == "S1"}) == 8


# ---- data model ----

def test_simulated_pairs_are_deterministic_and_follow_the_model():
    layout = P.build_layout(36, (1 / 3,) * 3)
    one = P.simulate_pairs(random.Random("a"), layout, params(d=0.3), 0.3)
    two = P.simulate_pairs(random.Random("a"), layout, params(d=0.3), 0.3)
    assert one == two and len(one) == 36
    assert [(p.stratum, p.cluster) for p in one] == layout
    assert all(p.a_cost > 0 and p.b_cost > 0 for p in one)


def test_cost_overhead_and_discordance_means():
    """Many tasks, one cluster-free setting: mean ratio ~ 1 + e (the -sigma^2/2 term), discordant share ~ d."""
    layout = [("S2", f"c{i}") for i in range(4000)]
    p = params(e=0.2, d=0.25, true_diff=0.1, icc=0.0)
    pairs = P.simulate_pairs(random.Random(11), layout, p, 0.5)
    ratio = sum(x.b_cost for x in pairs) / sum(x.a_cost for x in pairs)
    assert ratio == pytest.approx(1.2, abs=0.03)
    discordant = sum(x.a_ok != x.b_ok for x in pairs) / len(pairs)
    assert discordant == pytest.approx(0.25, abs=0.03)
    diff = (sum(x.b_ok for x in pairs) - sum(x.a_ok for x in pairs)) / len(pairs)
    assert diff == pytest.approx(0.1, abs=0.03)


def test_intracluster_correlation_of_log_cost():
    import math
    import statistics
    layout = [("S2", f"c{i}") for i in range(300) for _ in range(5)]
    pairs = P.simulate_pairs(random.Random(3), layout, params(icc=0.2, log_sd=1.0), 0.1)
    logs = [math.log(x.a_cost) for x in pairs]
    groups = [logs[i:i + 5] for i in range(0, len(logs), 5)]
    between = statistics.variance([sum(g) / 5 for g in groups])
    within = statistics.mean(statistics.variance(g) for g in groups)
    icc = (between - within / 5) / (between + within * 4 / 5)
    assert icc == pytest.approx(0.2, abs=0.08)
    assert statistics.variance(logs) == pytest.approx(1.0, abs=0.15)       # total sd is log_sd, not just the ICC


# ---- budget (3.2) ----

def test_budget_n_matches_preregistration_example():
    assert P.budget_n(params(e=0.061, budget_usd=20.0)) == 67          # floor(20 / ((0.1204 + 0.1277) * 1.2))
    assert P.budget_n(params(e=0.0, budget_usd=20.0, prices=[0.184] * 3)) == 45      # 0.368 per pair: the "45" there
    # measured ccx prices change only n_budget, never the simulated data
    assert P.budget_n(params(e=0.061, ccx_prices=[0.184] * 3)) == 54            # floor(20 / ((0.1204 + 0.184) * 1.2))


# ---- reproducibility ----

def test_same_seed_same_numbers_and_workers_do_not_matter():
    p = params(sigma=[0.3, 0.8], n_start=24, n_stop=30, n_step=6, d=0.1, e=0.0)
    first = P.run(p)
    again = P.run(p)
    parallel = P.run(p, workers=2)
    assert first["rows"] == again["rows"] == parallel["rows"]
    assert first["n_power"] == parallel["n_power"] and first["n_budget"] == parallel["n_budget"] == 69
    assert [row["n"] for row in first["rows"]] == [24, 30, 69]          # grid plus the budget n


def test_lower_of_the_sigma_values_is_reported():
    r = P.run(params(sigma=[0.05, 1.5], e=0.05, d=0.05, n_start=48, n_stop=48, n_extra=[], sims=10))
    for row in r["rows"]:
        per = row["per_sigma"]
        assert row["overall_power"] == min(v["overall_power"] for v in per.values())
        assert row["cost_power"] == min(v["cost_power"] for v in per.values())


# ---- known answers ----

def test_true_effect_far_better_than_the_gates_gives_power_one():
    r = P.run(params())                                    # e = -0.4 (ccxroute cheaper), no discordant tasks
    for row in r["rows"]:
        assert row["overall_power"] == 1.0 and row["cost_power"] == 1.0
    assert r["n_power"] == 36


def test_true_effect_far_worse_than_the_gates_gives_power_zero():
    cost = P.run(params(e=0.5))                            # ccxroute costs 1.5x: the cost gate must fail
    assert all(row["overall_power"] == 0.0 and row["cost_power"] == 0.0 for row in cost["rows"])
    assert cost["n_power"] == "> 36"
    corr = P.run(params(d=0.6, true_diff=-0.6))            # ccxroute wrong on 60% of the tasks: correctness fails
    assert all(row["overall_power"] == 0.0 for row in corr["rows"])
    assert all(row["cost_power"] == 1.0 for row in corr["rows"])        # cost alone is still fine


def test_correctness_power_matches_exact_enumeration():
    """Correctness-only power is exactly computable: sum over (b, c) of the multinomial probability x [Tango lower
    bound > -0.10]; checked at n = 60, d = 0.1 (layers 20/20/20). The cluster gate uses the same pairs, so the
    cluster-bootstrap part makes the simulated number a little LOWER; compare against the Tango-only exact value."""
    import math
    import baseline_stats as B
    n, d = 60, 0.1
    q = d / 2
    exact = 0.0
    for b in range(n + 1):
        for c in range(n + 1 - b):
            if B.tango_lower(b, c, n) > -0.10:
                exact += math.comb(n, b) * math.comb(n - b, c) * q ** (b + c) * (1 - 2 * q) ** (n - b - c)
    r = P.run(params(d=d, e=-0.4, n_start=60, n_stop=60, n_extra=[], sims=300, resamples=100, sigma=[0.05]))
    sim = next(row for row in r["rows"] if row["n"] == 60)["per_sigma"]["0.05"]["correctness_power"]
    assert 0.2 < exact < 0.95                                  # a mid-range value, so a wrong level would show
    assert sim <= exact + 3 * math.sqrt(exact * (1 - exact) / 300)
    assert sim >= exact - 0.12                                 # the cluster percentile gate can only remove a few


# ---- command line ----

def run_cli(*args):
    return subprocess.run([sys.executable, str(EVAL / "baseline_power.py"), *args], capture_output=True, text=True,
                          encoding="utf-8")


def test_cli_table_and_json(tmp_path):
    out = tmp_path / "power.json"
    args = ["--sims", "4", "--resamples", "50", "--n-start", "24", "--n-stop", "30", "--sigma", "0.3",
            "--e", "-0.4", "--d", "0", "--seed", "5", "--json", str(out)]
    done = run_cli(*args)
    assert done.returncode == 0, done.stderr
    assert "n_power" in done.stdout and "n_budget = 86" in done.stdout
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["params"]["seed"] == 5 and data["params"]["sims"] == 4
    assert [r["n"] for r in data["rows"]] == [24, 30, 86]
    again = run_cli(*args)
    assert json.loads(out.read_text(encoding="utf-8"))["rows"] == data["rows"]
    assert again.stdout.splitlines()[:5] == done.stdout.splitlines()[:5]


def test_cli_rejects_impossible_options():
    quick = ["--sims", "1", "--resamples", "10", "--n-stop", "24"]
    assert run_cli("--true-diff", "0.5", "--d", "0.1", *quick).returncode == 2
    assert run_cli("--sims", "0").returncode == 2
    assert run_cli("--icc", "1.5", *quick).returncode == 2
    assert run_cli("--n-extra", "8", *quick).returncode == 2
