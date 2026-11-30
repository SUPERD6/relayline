"""Issue #632: baseline-comparison statistics (scripts/eval/baseline_stats.py and `unified_summary p4 --baseline`).

Every statistic is checked against a known answer: a hand calculation (shown in the comment), a textbook or
published value (cited), or an exact enumeration of the bootstrap distribution. Synthetic rows only; no model CLI.
"""
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts/eval"
sys.path.insert(0, str(EVAL))
import baseline_stats as B
import unified_summary as U

Z = 1.6448536269514722


def P(a, b, a_ok=True, b_ok=True, stratum="all", cluster="all"):
    return B.Pair(a, b, a_ok, b_ok, stratum, cluster)


# ---- percentile (Hyndman & Fan type 7) ----

def test_percentile_type7_hand_values():
    values = [1, 2, 3, 4]
    assert B.percentile(values, 0.5) == 2.5            # position 1.5 -> halfway between 2 and 3
    assert B.percentile(values, 0.9) == pytest.approx(3.7)   # position 2.7 -> 3 + 0.7 * (4 - 3)
    assert B.percentile(values, 0) == 1 and B.percentile(values, 1) == 4
    assert B.percentile([7], 0.95) == 7
    with pytest.raises(ValueError):
        B.percentile([], 0.5)


# ---- BCa pieces ----

def test_bca_level_reduces_to_percentile_and_hand_value():
    assert B.bca_level(0, 0, 0.05) == pytest.approx(0.05, abs=1e-12)
    assert B.bca_level(0, 0, 0.95) == pytest.approx(0.95, abs=1e-12)
    # z0 = 0.1, a = 0.05, alpha = 0.95: w = 0.1 + 1.644854 = 1.744854; 1 - a w = 0.912757;
    # 0.1 + w / 0.912757 = 2.011660; Phi(2.011660) = 0.97787 (normal table: Phi(2.01) = 0.97778, Phi(2.02) = 0.97831)
    assert B.bca_level(0.1, 0.05, 0.95) == pytest.approx(0.97787, abs=2e-5)
    # the formula leaves the real line when 1 - a w <= 0: the level saturates
    assert B.bca_level(0.0, 1.0, 0.95) == 1.0
    assert B.bca_level(0.0, -1.0, 0.05) == 0.0


def test_jackknife_acceleration_of_the_mean_matches_skewness_formula():
    """For the sample mean the leave-one-out values are (n xbar - x_i)/(n-1), so
    a = sum d^3 / (6 (sum d^2)^1.5) with d = x_i - xbar. x = 1, 2, 3, 4, 10: xbar = 4, d = -3 -2 -1 0 6,
    sum d^3 = -27 - 8 - 1 + 216 = 180, sum d^2 = 50: a = 180 / (6 * 50^1.5) = 0.0848528."""
    x = [1, 2, 3, 4, 10]
    jack = [(sum(x) - v) / 4 for v in x]
    assert B.jackknife_acceleration(jack) == pytest.approx(0.0848528, abs=1e-7)
    assert B.jackknife_acceleration([1, 2, 3, 4, 5]) == pytest.approx(0, abs=1e-12)   # symmetric data
    assert B.jackknife_acceleration([2.0, 2.0, 2.0]) == 0.0 and B.jackknife_acceleration([1.0]) == 0.0


def test_jackknife_acceleration_of_a_ratio_hand_value():
    """a = (1, 2, 3), b = (2, 2, 6): sum a = 6, sum b = 10; leave one out: 8/5 = 1.6, 8/4 = 2, 4/3.
    mean 1.644444; deviations (mean - x): 0.044444, -0.355556, 0.311111; cubes sum -0.014750; squares sum 0.225185;
    a = -0.014750 / (6 * 0.225185^1.5) = -0.023004."""
    assert B.jackknife_acceleration([1.6, 2.0, 4 / 3]) == pytest.approx(-0.023004, abs=2e-6)
    result = B.ratio_bca([P(1, 2), P(2, 2), P(3, 6)], reps=500)
    assert result["acceleration"] == pytest.approx(-0.023004, abs=2e-6)


def test_bias_correction_hand_values():
    boot = [1, 2, 3, 4]
    assert B.bias_correction(2.5, boot) == pytest.approx(0, abs=1e-12)            # half below
    assert B.bias_correction(3.5, boot) == pytest.approx(0.6744898, abs=1e-6)      # 3/4 below: Phi^-1(0.75)
    assert B.bias_correction(2, boot) == pytest.approx(B.bias_correction(2.0, boot))  # tie counts half: 1.5/4
    assert B.bias_correction(2, boot) == pytest.approx(-0.3186394, abs=1e-6)      # Phi^-1(0.375)
    assert math.isfinite(B.bias_correction(99, boot)) and math.isfinite(B.bias_correction(-99, boot))


def test_bca_bound_on_the_exact_bootstrap_distribution():
    """x = 1, 2, 3, 4, 10, statistic = mean. All 5^5 = 3125 resamples are equally likely, so listing every resample
    mean gives the exact (infinite-replicate) bootstrap distribution. Share below xbar = 4 gives z0 = 0.0811031,
    a = 0.0848528 (above). Upper 95%: w = 0.0811 + 1.644854 = 1.725965, 1 - a w = 0.853560, level
    Phi(0.0811 + 2.022 ...) = 0.98228, i.e. position 0.98228 * 3124 = 3068.7 in the sorted list: 7.2
    (the plain 95th percentile is 6.6). The lower 95% bound is 2.2."""
    x = [1, 2, 3, 4, 10]
    jack = [(sum(x) - v) / 4 for v in x]
    boot = [sum(c) / 5 for c in itertools.product(x, repeat=5)]
    assert len(boot) == 3125
    assert B.bias_correction(4.0, boot) == pytest.approx(0.0811031, abs=1e-6)
    assert B.bca_bound(4.0, boot, jack, 0.95) == pytest.approx(7.2, abs=1e-9)
    assert B.bca_bound(4.0, boot, jack, 0.05) == pytest.approx(2.2, abs=1e-9)
    assert B.percentile(sorted(boot), 0.95) == pytest.approx(6.6, abs=1e-9)
    assert B.bca_bound(4.0, boot, jack, 0.95) > B.percentile(sorted(boot), 0.95)   # right-skewed data: BCa is wider


# ---- stratified paired bootstrap of the total cost ratio ----

def test_identical_ratios_give_a_degenerate_interval():
    result = B.ratio_bca([P(1, 2), P(2, 4), P(5, 10)], reps=300)
    assert result["ratio"] == 2.0
    assert result["bca_lower_95"] == result["bca_upper_95"] == pytest.approx(2.0)
    assert result["acceleration"] == pytest.approx(0, abs=1e-12)


def test_seed_makes_the_bootstrap_reproducible():
    pairs = [P(1, 1.5), P(2, 2), P(3, 6), P(1.2, 1.1), P(4, 5)]
    first = B.ratio_bca(pairs, reps=500)
    assert B.ratio_bca(pairs, reps=500) == first
    assert B.ratio_bca(pairs, reps=500, seed=1)["bca_upper_95"] != first["bca_upper_95"]
    assert B.cluster_bootstrap([P(1, 2, cluster="x"), P(1, 3, cluster="y"), P(2, 2, cluster="z")], 200) == \
        B.cluster_bootstrap([P(1, 2, cluster="x"), P(1, 3, cluster="y"), P(2, 2, cluster="z")], 200)


def test_pairs_are_resampled_within_their_stratum():
    """S1 holds (1, 1) and (3, 3); S2 holds two identical pairs (100, 200). Resampling within the strata keeps S2's
    contribution fixed at (200, 400), so every replicate is (sb1 + 400) / (sa1 + 200) with (sa1, sb1) one of the four
    ways to draw two S1 pairs: sums 2, 4, 4, 6 (sa1 = sb1). A pool-everything bootstrap could draw 0 or 2 S2 pairs."""
    pairs = [P(1, 1, stratum="S1"), P(3, 3, stratum="S1"), P(100, 200, stratum="S2"), P(100, 200, stratum="S2")]
    boot, dropped = B.stratified_ratio_bootstrap(pairs, reps=2000)
    assert dropped == 0 and len(boot) == 2000
    allowed = {(s + 400) / (s + 200) for s in (2, 4, 6)}
    assert set(boot) <= allowed and set(boot) == allowed
    # the S1 draws are fair coin flips: sums 2, 4, 6 with probability 1/4, 1/2, 1/4
    share = {s: boot.count((s + 400) / (s + 200)) / 2000 for s in (2, 4, 6)}
    assert share[4] == pytest.approx(0.5, abs=0.05) and share[2] == pytest.approx(0.25, abs=0.05)


def test_monte_carlo_bca_matches_the_exact_distribution():
    """Four pairs, one stratum: the 4^4 = 256 resamples are enumerable. The 10 000-replicate BCa bounds from
    `ratio_bca` must be close to the same bounds computed on the exact distribution."""
    pairs = [P(1, 1.0), P(2, 3.0), P(3, 3.0), P(4, 12.0)]
    ratios = []
    for draw in itertools.product(pairs, repeat=4):
        ratios.append(sum(p.b_cost for p in draw) / sum(p.a_cost for p in draw))
    total_a, total_b = 10.0, 19.0
    jack = [(total_b - p.b_cost) / (total_a - p.a_cost) for p in pairs]
    theta = total_b / total_a
    exact_upper = B.bca_bound(theta, ratios, jack, 0.95)
    exact_lower = B.bca_bound(theta, ratios, jack, 0.05)
    got = B.ratio_bca(pairs, reps=10000)
    assert got["ratio"] == pytest.approx(theta)
    assert got["bca_upper_95"] == pytest.approx(exact_upper, rel=0.04)
    assert got["bca_lower_95"] == pytest.approx(exact_lower, rel=0.04)
    assert got["bca_lower_95"] < theta < got["bca_upper_95"]


def test_ratio_bca_edge_cases():
    assert B.ratio_bca([]) is None
    assert B.ratio_bca([P(1, 2)]) is None                      # one pair: no jackknife
    assert B.ratio_bca([P(0, 1), P(0, 2)]) is None             # sum A = 0: no ratio
    assert B.ratio_bca([P(0, 1), P(5, 2)]) is None             # one pair carries all of A's cost
    assert B.ratio_of_sums([P(0, 0)]) is None


# ---- delta method ----

def test_delta_log_ratio_hand_value():
    """a = (1, 2, 3), b = (2, 2, 6): R = 10/6; d_i = b - R a = 1/3, -4/3, 1 (mean 0); var(d) = 1.444444;
    var(R) = var(d) / (n mean(a)^2) = 1.444444 / 12 = 0.120370, SE(R) = 0.346944; SE(log R) = 0.346944 / R = 0.208167;
    CI = exp(ln(10/6) +- 1.959964 * 0.208167) = [1.1083, 2.5063]."""
    out = B.delta_log_ratio([P(1, 2), P(2, 2), P(3, 6)])
    assert out["se_log_ratio"] == pytest.approx(0.208167, abs=1e-6)
    assert out["ci95"] == pytest.approx([1.1083, 2.5063], abs=2e-4)
    assert B.delta_log_ratio([P(1, 2)]) is None


# ---- cluster bootstrap ----

def test_cluster_bootstrap_resamples_whole_clusters():
    """Cluster A: three pairs (1, 1), both right. Cluster B: one pair (1, 3) with only arm A right (b = 1).
    Two clusters are drawn: AA (prob 1/4): sums 6 / 6, ratio 1, n = 6, d = 0; AB or BA (1/2): sums 4 -> 6, ratio 1.5,
    n = 4, d = -1/4; BB (1/4): sums 2 -> 6, ratio 3, n = 2, both pairs lost, d = -1."""
    pairs = [P(1, 1, cluster="A"), P(1, 1, cluster="A"), P(1, 1, cluster="A"), P(1, 3, True, False, cluster="B")]
    got = B.cluster_bootstrap(pairs, reps=10000)
    assert got["n_clusters"] == 2 and got["dropped_reps"] == 0
    # masses 1/4, 1/2, 1/4: the top quarter of the ratios is 3 and the bottom quarter 1, so the 95th and 5th
    # percentiles are 3 and 1; for d the 5th percentile is -1 and the 95th is 0
    assert got["ratio_upper_95"] == pytest.approx(3.0)
    assert got["ratio_lower_95"] == pytest.approx(1.0)
    assert got["difference_lower_95"] == pytest.approx(-1.0)
    assert got["difference_upper_95"] == pytest.approx(0.0, abs=1e-9)


def test_cluster_bootstrap_replicates_come_from_the_cluster_values_only():
    """Same data, but read every replicate: use reps large and check the distribution through percentiles of a
    three-cluster table whose cluster totals are distinguishable: A (a=1, b=1), B (a=2, b=4), C (a=4, b=4)."""
    pairs = [P(1, 1, cluster="A"), P(2, 4, cluster="B"), P(4, 4, cluster="C")]
    got = B.cluster_bootstrap(pairs, reps=20000)
    # smallest possible ratio: CCC = 1, largest BBB = 2; percentiles must lie inside [1, 2]
    assert 1.0 <= got["ratio_lower_95"] <= got["ratio_upper_95"] <= 2.0
    assert got["difference_lower_95"] == got["difference_upper_95"] == 0.0     # no discordant pair anywhere


def test_cluster_bootstrap_needs_two_clusters():
    assert B.cluster_bootstrap([P(1, 2), P(1, 2)], reps=100) is None
    assert B.cluster_bootstrap([], reps=100) is None


# ---- Tango upper bound ----

@pytest.mark.parametrize("b, c, n", [(0, 0, 10), (3, 1, 10), (1, 4, 12), (5, 0, 5), (0, 7, 7)])
def test_tango_upper_is_the_mirror_of_the_lower_bound(b, c, n):
    upper = B.tango_upper(b, c, n)
    assert upper == pytest.approx(-B.tango_lower(c, b, n), abs=1e-12)
    if b < n and c < n:
        # it solves the score equation on the other side: Z(d_upper) = -z
        assert B.tango_z(c, b, n, upper) == pytest.approx(-Z, abs=1e-7)
    assert upper >= (c - b) / n >= B.tango_lower(b, c, n)


def test_tango_upper_closed_form_without_discordance_and_none():
    """b = c = 0: the interval is symmetric, upper = z^2 / (n + z^2) (the lower-bound test's closed form, mirrored)."""
    for n in (1, 10, 60):
        assert B.tango_upper(0, 0, n) == pytest.approx(Z * Z / (n + Z * Z), abs=1e-9)
    assert round(B.tango_upper(0, 0, 60), 6) == 0.043147
    assert B.tango_upper(0, 0, 0) is None
    assert B.tango_lower(1, 0, 3) == U.tango_lower(1, 0, 3)          # unified_summary re-exports the same function
    assert U.tango_z is B.tango_z and U.Z95 == B.Z95


# ---- Fisher exact test ----

def test_fisher_known_tables():
    # Fisher's tea-tasting table [[3, 1], [1, 3]]: two-sided p = 34/70 = 0.4857 (R fisher.test; Fisher 1935)
    assert B.fisher_exact_two_sided(3, 4, 1, 4) == pytest.approx(34 / 70, abs=1e-12)
    # Wikipedia's worked example (men/women dieting) [[1, 9], [11, 3]]: two-sided p = 0.002759456 (R fisher.test)
    assert B.fisher_exact_two_sided(1, 10, 11, 14) == pytest.approx(0.0027594561852, abs=1e-12)
    # [[5, 0], [0, 5]]: two tables as extreme as the observed one, 2 / C(10, 5) = 2/252
    assert B.fisher_exact_two_sided(5, 5, 0, 5) == pytest.approx(2 / 252, abs=1e-15)
    # [[0, 20], [3, 17]]: P(0) = P(3) = 20*19*18 / (40*39*38) = 3/26 each, P(1) is larger: p = 3/13
    assert B.fisher_exact_two_sided(0, 20, 3, 20) == pytest.approx(3 / 13, abs=1e-12)
    assert B.fisher_exact_two_sided(0, 10, 0, 10) == 1.0
    assert B.fisher_exact_two_sided(4, 8, 4, 8) == 1.0
    # symmetric in the two rows, and p is at most 1
    assert B.fisher_exact_two_sided(11, 14, 1, 10) == B.fisher_exact_two_sided(1, 10, 11, 14)


def test_fisher_rejects_bad_tables():
    for bad in ((-1, 5, 0, 5), (6, 5, 0, 5), (0, 0, 0, 0)):
        with pytest.raises(ValueError):
            B.fisher_exact_two_sided(*bad)


def test_interference_bias_needs_both_conditions():
    # 0/60 vs 8/60: share difference 0.133 > 0.05 and p = 0.0061 < 0.10 -> fails
    assert B.interference_bias(0, 60, 8, 60)["fails"] is True
    # 0/20 vs 3/20: difference 0.15 > 0.05 but Fisher p = 3/13 = 0.23 >= 0.10 -> does not fail
    ok = B.interference_bias(0, 20, 3, 20)
    assert ok["abs_share_difference"] == pytest.approx(0.15) and ok["fisher_p_two_sided"] == pytest.approx(3 / 13)
    assert ok["fails"] is False
    # 100/1000 vs 130/1000: p is small (0.042) but the difference 0.03 <= 0.05 -> does not fail
    big = B.interference_bias(100, 1000, 130, 1000)
    assert big["fisher_p_two_sided"] < 0.10 and big["fails"] is False
    assert B.interference_bias(0, 0, 1, 5) is None


# ---- rows -> baseline block ----

def row(arm, task, ok, usd, **extra):
    return {"arm": arm, "tag": "t", "round": 1, "episode": task, "task": f"task{task}", "ok": ok, "usd": usd,
            "lead_usd": usd, "ccx_usd": 0, "known_usd": usd or 0, "wall_s": 10 + task, "env_clean": True,
            "side_ledger": [], **extra}


def pair_rows(n, ratio=1.0, flag_both=(), flag_b=(), stratum=None, wrong_b=()):
    """n tasks over 4 repos: arm self costs 1 + task/100, ccxroute costs `ratio` times that."""
    rows = []
    for t in range(1, n + 1):
        extra = {"source": "upstream", "repo": f"r{t % 4}", "stratum": stratum or ("S1" if t % 2 else "S2"),
                 "interference_policy": "record"}
        a, b = 1 + t / 100, ratio * (1 + t / 100)
        mark = ["busy: x.exe"] if t in flag_both else []
        rows.append(row("self", t, True, a, **extra, **({"interference": mark} if mark else {})))
        mark_b = ["busy: x.exe"] if t in flag_both or t in flag_b else []
        rows.append(row("ccxroute", t, t not in wrong_b, b, **extra, **({"interference": mark_b} if mark_b else {})))
    return rows


PAIR = ("self", "ccxroute")


def block(rows, **kw):
    kw.setdefault("reps", 1000)
    return U.baseline_block(rows, PAIR, **kw)


def test_pass_when_every_analysis_clears_both_gates():
    out = block(pair_rows(60), planned_pairs=60)
    verdict = out["verdict"]
    assert verdict["verdict"] == "Pass" and verdict["reasons"] == [] and verdict["step"] == 3
    for name in ("primary", "sensitivity"):
        assert out[name]["n_pairs_valid"] == 60
        assert out[name]["valid_pairs"]["tango_lower_95"] == pytest.approx(-Z * Z / (60 + Z * Z), abs=1e-9)
        assert out[name]["valid_pairs"]["cost"]["bca"]["bca_upper_95"] == pytest.approx(1.0)
        assert out[name]["cluster"]["n_clusters"] == 4
    assert out["selection_bias"]["fails"] is False


def test_fail_when_the_cost_gate_fails():
    out = block(pair_rows(60, ratio=1.3), planned_pairs=60)
    assert out["verdict"]["verdict"] == "Fail" and out["verdict"]["step"] == 4
    assert out["primary"]["valid_pairs"]["cost"]["bca"]["bca_lower_95"] > 1.1


def test_fail_when_the_correctness_gate_fails():
    out = block(pair_rows(60, wrong_b=range(1, 21)), planned_pairs=60)     # 20 of 60 lost: difference -1/3
    assert out["verdict"]["verdict"] == "Fail"
    assert out["primary"]["valid_pairs"]["tango_lower_95"] < -0.10


def test_primary_drops_the_whole_pair_when_either_row_is_marked():
    """Pairs 1-10 are marked on both rows; pair 11 only on the ccxroute row. All 11 leave the primary analysis, the
    sensitivity analysis keeps them. An env_clean false row without a mark stays in the primary analysis."""
    rows = pair_rows(60, flag_both=range(1, 11), flag_b=(11,))
    rows[2 * 20]["env_clean"] = False                       # pair 21, self row: not marked, only not env_clean
    out = block(rows, planned_pairs=60)
    assert out["interference"] == {"record_mode_rows": 120, "pairs_total": 60, "pairs_dropped_from_primary": 11}
    assert out["primary"]["n_pairs_valid"] == 49 and out["sensitivity"]["n_pairs_valid"] == 60
    assert out["selection_bias"]["a_flagged"] == 10 and out["selection_bias"]["b_flagged"] == 11
    assert out["verdict"]["verdict"] == "Pass"     # 49 >= 80% of 60 = 48


def test_primary_below_eighty_percent_is_unknown_and_sensitivity_below_ninety():
    out = block(pair_rows(60, flag_both=range(1, 14)), planned_pairs=60)     # 47 clean pairs < 48
    assert out["verdict"]["verdict"] == "Unknown"
    assert any("primary valid pairs 47" in r for r in out["verdict"]["reasons"])
    out = block(pair_rows(50), planned_pairs=60)                                # 50 < 54
    assert any("sensitivity valid pairs 50" in r for r in out["verdict"]["reasons"])
    assert out["verdict"]["verdict"] == "Unknown"


def test_missing_planned_pairs_is_unknown_not_pass():
    out = block(pair_rows(60))
    assert out["verdict"]["verdict"] == "Unknown"
    assert any("planned_pairs not given" in r for r in out["verdict"]["reasons"])


def test_disagreement_between_primary_and_sensitivity_is_unknown():
    """The ten costly pairs carry a mark on both rows: the primary analysis (50 pairs, ratio 1) passes, the
    sensitivity analysis (60 pairs, ratio (50 + 20)/60 = 1.17) fails. Shares of marked rows are equal in both arms."""
    rows = pair_rows(60)
    for r in rows:
        if r["episode"] <= 10 and r["arm"] == "ccxroute":
            r["usd"] = 2 * r["usd"]
            r["known_usd"] = r["usd"]
        if r["episode"] <= 10:
            r["interference"] = ["busy: x.exe"]
    out = block(rows, planned_pairs=60)
    assert out["primary"]["valid_pairs"]["cost"]["bca"]["bca_upper_95"] <= 1.1
    assert out["sensitivity"]["valid_pairs"]["cost"]["bca"]["bca_upper_95"] > 1.1
    assert out["verdict"]["verdict"] == "Unknown"
    assert out["verdict"]["reasons"] == ["primary and sensitivity analyses disagree"]
    assert out["verdict"]["primary"]["verdict"] == "Pass" and out["verdict"]["sensitivity"]["verdict"] == "Fail"


def test_selection_bias_check_alone_makes_it_unknown():
    out = block(pair_rows(60, flag_b=range(1, 9)), planned_pairs=60)         # 0/60 vs 8/60 marked rows
    assert out["selection_bias"]["fails"] is True
    assert out["verdict"]["reasons"] == ["interference selection-bias check fails"]
    assert out["verdict"]["verdict"] == "Unknown"


def test_budget_stop_step_one_fail_and_otherwise_unknown():
    out = block(pair_rows(40, ratio=1.5), planned_pairs=60, budget_stopped=True)
    assert out["verdict"]["verdict"] == "Fail" and out["verdict"]["step"] == 1
    assert all(x > 1.1 for x in out["verdict"]["cost_lower_bounds"])
    out = block(pair_rows(40, ratio=1.0), planned_pairs=60, budget_stopped=True)
    assert out["verdict"]["verdict"] == "Unknown"
    assert "run stopped on budget and step 1 did not give Fail" in out["verdict"]["reasons"]


def test_more_than_three_unknown_cost_units_is_unknown():
    rows = pair_rows(60)
    for r in rows:
        if r["arm"] == "ccxroute" and r["episode"] <= 4:
            r["usd"] = None
            r["known_usd"] = 0
            r["reserved_usd"] = 1.0
    out = block(rows, planned_pairs=60)
    assert out["unknown_cost_units"] == 4
    assert any("4 units with unknown cost" in r for r in out["verdict"]["reasons"])
    assert out["primary"]["n_pairs_valid"] == 56               # the four unknown-cost pairs are not valid pairs
    assert out["primary"]["all_rows"]["n_pairs"] == 60 and out["primary"]["all_rows"]["cost_known"] is True


def test_all_rows_analysis_counts_invalid_rows_as_wrong_at_their_reservation():
    rows = pair_rows(10)
    for r in rows:
        if r["arm"] == "ccxroute" and r["episode"] == 3:
            r.update(environment_error=True, usd=None, known_usd=0, reserved_usd=5.0)
    out = block(rows, planned_pairs=10)
    sens = out["sensitivity"]
    assert sens["n_pairs_valid"] == 9 and sens["valid_pairs"]["n_pairs"] == 9
    assert sens["all_rows"]["n_pairs"] == 10 and sens["all_rows"]["b"] == 0 and sens["all_rows"]["c"] == 0 \
        or sens["all_rows"]["b"] == 1
    assert sens["all_rows"]["b"] == 1                           # self right, invalid ccxroute row counts as wrong
    # reservation 5.0 replaces the unknown cost of task 3 (self cost 1.03)
    expected_b = sum(1 + t / 100 for t in range(1, 11) if t != 3) + 5.0
    assert sens["all_rows"]["cost"]["total_b"] == pytest.approx(expected_b)
    # without any reserve the cost block is None and the gate on it cannot decide (Unknown)
    no_reserve = [dict(r) for r in rows]
    for r in no_reserve:
        r.pop("reserved_usd", None)
    out = block(no_reserve, planned_pairs=10)
    assert out["sensitivity"]["all_rows"]["cost"] is None and out["sensitivity"]["all_rows"]["cost_known"] is False
    assert out["verdict"]["verdict"] == "Unknown"


def test_layers_and_weighted_secondary_hand_values():
    """S1: a = (1, 1), b = (2, 2); S2: a = (10, 10), b = (10, 10). Per-layer cost per task: A 1 / 10, B 2 / 10.
    Weights S1 0.75, S2 0.25: ratio = (0.75*2 + 0.25*10) / (0.75*1 + 0.25*10) = 4 / 3.25 = 1.230769, while the
    unweighted total ratio is 24 / 22 = 1.0909. Difference: S1 both right (0), S2 one pair lost -> d_S2 = -1/2."""
    rows = []
    for t, (stratum, a, b) in enumerate([("S1", 1, 2), ("S1", 1, 2), ("S2", 10, 10), ("S2", 10, 10)], 1):
        extra = {"source": "upstream", "repo": f"r{t}", "stratum": stratum}
        rows.append(row("self", t, True, a, **extra))
        rows.append(row("ccxroute", t, not (t == 4), b, **extra))
    out = block(rows, planned_pairs=4, weights={"S1": 0.75, "S2": 0.25})
    sens = out["sensitivity"]
    assert set(sens["by_stratum"]) == {"S1", "S2"}
    assert sens["by_stratum"]["S2"]["correctness"]["difference"] == pytest.approx(-0.5)
    assert sens["weighted"]["total_ratio"] == pytest.approx(4 / 3.25)
    assert sens["weighted"]["difference"] == pytest.approx(0.25 * -0.5)
    assert sens["valid_pairs"]["cost"]["total_ratio"] == pytest.approx(24 / 22)
    assert block(rows, planned_pairs=4, weights={"S1": 0.5, "S3": 0.5})["sensitivity"]["weighted"]["total_ratio"] is None
    assert block(rows, planned_pairs=4)["sensitivity"]["weighted"] is None


def test_authored_tasks_form_one_cluster_and_missing_repo_is_an_error():
    rows = []
    for t in range(1, 7):
        extra = {"source": "authored", "stratum": "S3", "repo": f"made-up-{t}"} if t > 3 else \
                {"source": "upstream", "stratum": "S1", "repo": f"r{t}"}
        rows += [row("self", t, True, 1.0, **extra), row("ccxroute", t, True, 1.0, **extra)]
    out = block(rows, planned_pairs=6)
    assert out["sensitivity"]["cluster"]["n_clusters"] == 4        # r1, r2, r3 and one "authored"
    rows[0].pop("repo")
    rows[1].pop("repo")
    with pytest.raises(ValueError, match="no repo"):
        block(rows, planned_pairs=6)


def test_baseline_block_is_reproducible_and_seeded():
    rows = pair_rows(30, ratio=1.05)
    for r in rows:
        if r["arm"] == "ccxroute":                      # uneven ratios: a constant ratio has a degenerate interval
            r["usd"] *= 1 + 0.2 * (r["episode"] % 5)
            r["known_usd"] = r["usd"]
    first = block(rows, planned_pairs=30)
    assert block(rows, planned_pairs=30) == first
    other = block(rows, planned_pairs=30, seed=7)
    assert other["primary"]["valid_pairs"]["cost"]["bca"]["bca_upper_95"] != \
        first["primary"]["valid_pairs"]["cost"]["bca"]["bca_upper_95"]
    assert first["seed"] == 20261128 and U.BS.REPS == 10000


# ---- existing output unchanged, CLI ----

def golden_rows(interference=False):
    rows = []
    for t in range(1, 9):
        kw = {"source": "authored" if t > 5 else "upstream", "repo": f"r{t % 3}", "stratum": "S1" if t < 4 else "S2"}
        rows.append(row("self", t, t % 3 != 0, 1.0 + t / 10, **kw))
        rows.append(row("ccxroute", t, t % 4 != 0, 1.1 + t / 10, **kw))
    if interference:
        for r in rows:
            r["interference_policy"] = "record"
            if r["task"] in ("task2", "task5") and r["arm"] == "self":
                r["interference"] = ["busy: other.exe"]
                r["env_clean"] = False
    return rows


def canon(obj):
    """Floats rounded to 9 decimals: exp/log/pow in the C library differ in the last digit between platforms
    (Windows vs Linux), which would change a byte-exact hash although nothing changed."""
    if isinstance(obj, float):
        return round(obj, 9)
    if isinstance(obj, dict):
        return {k: canon(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [canon(v) for v in obj]
    return obj


def canon_text(text):
    return re.sub(r"-?\d+\.\d{10,}(?:e-?\d+)?", lambda m: repr(round(float(m.group()), 9)), text)


def sha(obj):
    return hashlib.sha256(json.dumps(canon(obj), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sha_text(text):
    return hashlib.sha256(canon_text(text).encode()).hexdigest()


# Captured from `ef08fcd9` (before #632) with the same fixture, floats rounded to 9 decimals (canon): p4 without
# --baseline must not change.
# "interference" (a record-mode run) was re-pinned in #641: primary_analysis now reads outside_free and the output has
# an outside_free subset (re-pinned again when that subset became whole pairs); "plain" and "paired" (no record mode) are unchanged.
GOLDEN = {
    "plain": ("da0aeb7b30a64ecc9e659091123bf25d16fc63413670de10943686a5dc362a42",
             "aaf7aba2c093830875c46c77688e5364eb53e85deb70592e231a2caa94e34a3e"),
    "paired": ("8a6270158c8394c261f0770bcc89eeb6c75107a97723762fd00d186e059eed75",
              "d99a4016fe43fe3b592321814e646f4b8a1aba6690623a63abc9c449e3f0e919"),
    "interference": ("af294b645ab525f4b837373fe86631c37bd88719d568f9c80be8090e1c707f9b",
                    "de0f584cb03136ab2d71fe8630d746810b913d9340d73240ac5685cc384bd77b"),
}


@pytest.mark.parametrize("name, interference, paired", [("plain", False, False), ("paired", False, True),
                                                        ("interference", True, True)])
def test_p4_output_without_baseline_is_byte_for_byte_unchanged(name, interference, paired):
    result = U.p4(golden_rows(interference), "t", PAIR, paired=paired, reserve_usd=1.5)
    assert "baseline" not in result
    assert (sha(result), sha_text(U.text_report(result))) == GOLDEN[name]


def run_cli(tmp_path, *args):
    return subprocess.run([sys.executable, str(EVAL / "unified_summary.py"), *map(str, args)],
                          cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=60)


def test_cli_baseline_json_text_and_flag_errors(tmp_path):
    path = tmp_path / "results.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in golden_rows(True)) + "\n", encoding="utf-8")
    base = ["p4", "--tag", "t", "--out", path, "--pair", "self,ccxroute"]
    plain = run_cli(tmp_path, *base, "--paired")
    both = run_cli(tmp_path, *base, "--paired", "--baseline", "--reps", "300", "--planned-pairs", "8",
                   "--weights", "S1=0.5,S2=0.5")
    assert plain.returncode == 0 and both.returncode == 0, both.stderr
    assert "baseline" not in json.loads(plain.stdout)
    data = json.loads(both.stdout)
    assert data["baseline"]["seed"] == 20261128 and data["baseline"]["reps"] == 300
    assert data["baseline"]["verdict"]["verdict"] in ("Pass", "Fail", "Unknown")
    # everything outside "baseline" is the same as without the flag
    assert {k: v for k, v in data.items() if k != "baseline"} == json.loads(plain.stdout)
    text = run_cli(tmp_path, "--text", *base, "--paired", "--baseline", "--reps", "300", "--planned-pairs", "8")
    assert "baseline (B/A; seed 20261128, 300 resamples)" in text.stdout and "primary / cluster" in text.stdout
    for args in (["--baseline"], ["--paired", "--seed", "5"], ["--paired", "--weights", "S1=1"],
                 ["--paired", "--baseline", "--reps", "5"], ["--paired", "--planned-pairs", "8"],
                 ["--paired", "--baseline", "--weights", "S1=0.5"]):
        result = run_cli(tmp_path, *base, *args)
        assert result.returncode == 2 and result.stderr, args


def test_task_with_only_one_arm_is_not_a_pair_and_does_not_crash():
    rows = pair_rows(10)
    rows.pop()                                               # the last task has no ccxroute row (run stopped)
    out = block(rows, planned_pairs=10)
    assert out["interference"]["pairs_total"] == 9 and out["sensitivity"]["n_pairs_complete"] == 9


def test_invalid_row_with_a_known_cost_is_charged_its_reservation():
    """Analysis 2: an environment_error row that cost 0.01 but reserved 5.0 counts 5.0, so a fast failure cannot
    lower an arm's total (pre-registration 4.1). A path_hits row is invalid the same way."""
    rows = pair_rows(10)
    for r in rows:
        if r["arm"] == "ccxroute" and r["episode"] == 3:
            r.update(environment_error=True, usd=0.01, known_usd=0.01, reserved_usd=5.0)
        if r["arm"] == "ccxroute" and r["episode"] == 4:
            r.update(path_hits=["/etc/passwd"], reserved_usd=4.0)
    out = block(rows, planned_pairs=10)["sensitivity"]
    expected = sum(1 + t / 100 for t in range(1, 11) if t not in (3, 4)) + 5.0 + 4.0
    assert out["all_rows"]["cost"]["total_b"] == pytest.approx(expected)
    assert out["n_pairs_valid"] == 8 and out["all_rows"]["b"] == 2
    # no reservation anywhere: the cost of an invalid row cannot be stated
    for r in rows:
        r.pop("reserved_usd", None)
    assert block(rows, planned_pairs=10)["sensitivity"]["all_rows"]["cost_known"] is False


def test_incomplete_cost_rows_count_as_unknown_cost_units():
    rows = pair_rows(10)
    for r in rows[:5]:
        r["cost_complete"] = False
    assert block(rows, planned_pairs=10)["unknown_cost_units"] == 5


def test_outside_free_subset_is_whole_pairs_and_matches_the_paired_block():
    """#641 review: with --paired the outside_free subset drops the partner of a marked row, so both arms keep the same
    units; the all subset keeps them."""
    result = U.p4(golden_rows(True), "t", PAIR, paired=True, reserve_usd=1.5)
    free = result["outside_free"]
    assert free["arms"][PAIR[0]]["attempted"] == free["arms"][PAIR[1]]["attempted"] == 6
    assert free["paired"]["n_tasks"] == 6 and result["all"]["paired"]["n_tasks"] == 8
    assert free["arms"][PAIR[0]]["attempted"] < result["all"]["arms"][PAIR[0]]["attempted"]
