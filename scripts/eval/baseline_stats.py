"""Pure statistics for the baseline comparison (pre-registration 2026-11-28, section 4; issue #632).

Standard library only, no I/O, no model calls, no dependency on the P4 runner, so that
`unified_summary.py` (the one place that prints decision numbers) and the power simulation
(`scripts/eval/baseline_power.py`, issue #634) import the same functions.

Conventions
-----------
- A *pair* is one task run by arm A and arm B (`Pair`). A is the reference arm (`self`), B the arm under test
  (`ccxroute`). Cost ratio = B / A. Correctness difference d = p(B right) - p(A right) = (c - b) / n, with
  b = A right and B wrong, c = A wrong and B right.
- Seed 20261128 and 10 000 resamples are the pre-registered defaults (`SEED`, `REPS`). Every function that draws
  numbers takes `seed` and uses its own `random.Random(seed)`: the same input and seed give the same output.
  Indices are drawn as `int(rng.random() * m)` (not `randrange`/`choices`) so the stream does not depend on the
  Python version's implementation of those helpers.
- Percentiles are Hyndman & Fan type 7 (linear interpolation, the default of R and numpy): `percentile`.

Public functions (for #634)
---------------------------
- `Pair`, `tango_lower`, `tango_upper`, `tango_z`
- `percentile`, `bca_level`, `jackknife_acceleration`, `bca_bound`
- `ratio_of_sums`, `stratified_ratio_bootstrap`, `ratio_bca` (stratified paired BCa bounds of sum B / sum A)
- `cluster_bootstrap` (cluster resampling: ratio and correctness difference percentiles)
- `delta_log_ratio` (log-ratio delta-method interval, descriptive)
- `fisher_exact_two_sided`, `interference_bias`
- `analyze_pairs` (everything above for one set of pairs), `baseline_verdict` (the statistical part of the gates)
"""
from __future__ import annotations

import math
import random
import statistics
from typing import NamedTuple

SEED = 20261128
REPS = 10_000
Z95 = statistics.NormalDist().inv_cdf(0.95)
_N = statistics.NormalDist()


class Pair(NamedTuple):
    """One task's two runs. Costs are floats (never None here: callers drop or fill unknown ones first);
    `stratum` is the layer (S1/S2/S3), `cluster` the resampling cluster across layers (repository; the
    newly written tasks share the single cluster "authored")."""
    a_cost: float
    b_cost: float
    a_ok: bool
    b_ok: bool
    stratum: str = "all"
    cluster: str = "all"


# ---- Tango score interval for a paired difference (moved here from unified_summary, behaviour unchanged) ----

def tango_z(n12: int, n21: int, n: int, d: float) -> float:
    """Tango's score statistic for H0: p12 - p21 = d (Fagerland et al. 2014's notation)."""
    a = 2 * n
    b = -n12 - n21 + (2 * n - n12 + n21) * d
    c = -n21 * d * (1 - d)
    q = (math.sqrt(max(b * b - 4 * a * c, 0.0)) - b) / (2 * a)
    var = n * (2 * q + d * (1 - d))
    num = n12 - n21 - n * d
    if var <= 0:
        return math.inf if num > 0 else -math.inf if num < 0 else 0.0
    return num / math.sqrt(var)


def tango_lower(b: int, c: int, n: int, z: float = Z95) -> float | None:
    """One-sided lower bound of p(B right) - p(A right); b = only A right, c = only B right."""
    if n <= 0:
        return None
    if b == n:
        return -1.0
    lo, hi = -1.0, (c - b) / n   # Z(hi) = 0 < z; Z decreases in d
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if tango_z(c, b, n, mid) > z else (lo, mid)
    return (lo + hi) / 2


def tango_upper(b: int, c: int, n: int, z: float = Z95) -> float | None:
    """One-sided upper bound of p(B right) - p(A right). Swapping the two arms turns the difference d into -d,
    so the upper bound of d is minus the lower bound of the swapped table: -tango_lower(c, b, n)."""
    lower = tango_lower(c, b, n, z)
    return None if lower is None else -lower


# ---- percentile and BCa pieces ----

def percentile(sorted_values: list[float], q: float) -> float:
    """Type 7 percentile of an ascending list, q in [0, 1] (clamped)."""
    if not sorted_values:
        raise ValueError("percentile of an empty list")
    q = min(1.0, max(0.0, q))
    pos = q * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (pos - lo) * (sorted_values[hi] - sorted_values[lo])


def bca_level(z0: float, accel: float, alpha: float) -> float:
    """BCa adjusted percentile level (Efron 1987; Efron & Tibshirani 1993, eq. 14.10):
    alpha1 = Phi(z0 + (z0 + z_alpha) / (1 - a (z0 + z_alpha))). z0 = a = 0 gives alpha itself (plain percentile).
    If 1 - a (z0 + z_alpha) <= 0 the formula leaves the real line: the level is 1 when z0 + z_alpha > 0, else 0."""
    w = z0 + _N.inv_cdf(alpha)
    denominator = 1 - accel * w
    if denominator <= 0:
        return 1.0 if w > 0 else 0.0
    return _N.cdf(z0 + w / denominator)


def jackknife_acceleration(jack: list[float]) -> float:
    """Acceleration constant from leave-one-out statistics theta_(i) (Efron & Tibshirani 1993, eq. 14.15):
    a = sum (m - theta_(i))^3 / (6 (sum (m - theta_(i))^2)^(3/2)), m = mean of the theta_(i). 0 if they are all equal."""
    if len(jack) < 2:
        return 0.0
    mean = sum(jack) / len(jack)
    num = sum((mean - x) ** 3 for x in jack)
    den = 6 * sum((mean - x) ** 2 for x in jack) ** 1.5
    return num / den if den > 0 else 0.0


def bias_correction(theta_hat: float, boot: list[float]) -> float:
    """z0 = Phi^-1(share of bootstrap values below theta_hat). Ties count half (mid-rank), and the share is kept
    inside [1/(2B), 1 - 1/(2B)] so that z0 stays finite."""
    below = sum(x < theta_hat for x in boot) + 0.5 * sum(x == theta_hat for x in boot)
    share = min(1 - 0.5 / len(boot), max(0.5 / len(boot), below / len(boot)))
    return _N.inv_cdf(share)


def bca_bound(theta_hat: float, boot: list[float], jack: list[float], alpha: float) -> float:
    """BCa bound at nominal level `alpha`: the adjusted percentile of the bootstrap values. alpha = 0.05 is the
    one-sided 95% lower bound, 0.95 the one-sided 95% upper bound."""
    z0 = bias_correction(theta_hat, boot)
    return percentile(sorted(boot), bca_level(z0, jackknife_acceleration(jack), alpha))


# ---- total cost ratio ----

def ratio_of_sums(pairs: list[Pair]) -> float | None:
    total_a = sum(p.a_cost for p in pairs)
    return sum(p.b_cost for p in pairs) / total_a if pairs and total_a > 0 else None


def _draw(rng: random.Random, m: int) -> int:
    return int(rng.random() * m)


def stratified_ratio_bootstrap(pairs: list[Pair], reps: int = REPS, seed: int = SEED) -> tuple[list[float], int]:
    """Replicates of sum B / sum A. Within each stratum the pairs are drawn with replacement, as many as the
    stratum has (stratum sizes stay fixed). Returns (replicates, number of resamples dropped because sum A was 0)."""
    groups: dict[str, list[tuple[float, float]]] = {}
    for p in pairs:
        groups.setdefault(p.stratum, []).append((p.a_cost, p.b_cost))
    ordered = [groups[key] for key in sorted(groups)]       # fixed order: the seed alone decides the stream
    rng = random.Random(seed)
    out, dropped = [], 0
    for _ in range(reps):
        sum_a = sum_b = 0.0
        for items in ordered:
            m = len(items)
            for _i in range(m):
                a, b = items[_draw(rng, m)]
                sum_a += a
                sum_b += b
        if sum_a > 0:
            out.append(sum_b / sum_a)
        else:
            dropped += 1
    return out, dropped


def ratio_bounds_from_replicates(theta_hat: float, boot: list[float], jack: list[float]) -> dict:
    return {"z0": bias_correction(theta_hat, boot), "acceleration": jackknife_acceleration(jack),
            "bca_lower_95": bca_bound(theta_hat, boot, jack, 0.05),
            "bca_upper_95": bca_bound(theta_hat, boot, jack, 0.95),
            "percentile_lower_95": percentile(sorted(boot), 0.05),
            "percentile_upper_95": percentile(sorted(boot), 0.95)}


def ratio_bca(pairs: list[Pair], reps: int = REPS, seed: int = SEED) -> dict | None:
    """Stratified paired bootstrap of sum B / sum A with BCa one-sided 95% bounds (pre-registration 4.2).
    The acceleration constant is the jackknife over pairs (each pair deleted in turn, all strata together).
    None when there is no ratio (no pairs or sum A = 0) or fewer than 2 pairs (no jackknife)."""
    theta = ratio_of_sums(pairs)
    if theta is None or len(pairs) < 2:
        return None
    total_a, total_b = sum(p.a_cost for p in pairs), sum(p.b_cost for p in pairs)
    jack = [(total_b - p.b_cost) / (total_a - p.a_cost) for p in pairs if total_a - p.a_cost > 0]
    if len(jack) != len(pairs):
        return None                                           # one pair carries all of A's cost: no jackknife
    boot, dropped = stratified_ratio_bootstrap(pairs, reps, seed)
    if not boot:
        return None
    return {"ratio": theta, "reps": reps, "dropped_reps": dropped, **ratio_bounds_from_replicates(theta, boot, jack)}


def delta_log_ratio(pairs: list[Pair]) -> dict | None:
    """Descriptive two-sided 95% interval of the total ratio from the delta method on log(sum B / sum A):
    with R = sum B / sum A and d_i = b_i - R a_i, Var(R) ~ var(d) / (n mean(a)^2) (ratio estimator, var with n - 1),
    SE(log R) = SE(R) / R. Needs n >= 2 and R > 0. Not used in any decision."""
    n = len(pairs)
    ratio = ratio_of_sums(pairs)
    if n < 2 or ratio is None or ratio <= 0:
        return None
    mean_a = sum(p.a_cost for p in pairs) / n
    se = math.sqrt(statistics.variance([p.b_cost - ratio * p.a_cost for p in pairs]) / n) / mean_a / ratio
    log_ratio = math.log(ratio)
    return {"se_log_ratio": se, "ci95": [math.exp(log_ratio - 1.959963984540054 * se),
                                         math.exp(log_ratio + 1.959963984540054 * se)]}


# ---- cluster bootstrap ----

def cluster_bootstrap(pairs: list[Pair], reps: int = REPS, seed: int = SEED) -> dict | None:
    """Resample whole clusters with replacement (as many as there are clusters), all their pairs together.
    Per resample: total cost ratio sum B / sum A and correctness difference (c - b) / n. Returns percentile
    bounds of both. None with fewer than 2 clusters (the resampling has nothing to vary)."""
    clusters: dict[str, list[float]] = {}
    for p in pairs:
        agg = clusters.setdefault(p.cluster, [0.0, 0.0, 0.0, 0.0])    # sum a, sum b, n, (c - b)
        agg[0] += p.a_cost
        agg[1] += p.b_cost
        agg[2] += 1
        agg[3] += (p.b_ok and not p.a_ok) - (p.a_ok and not p.b_ok)
    items = [clusters[key] for key in sorted(clusters)]
    k = len(items)
    if k < 2:
        return None
    rng = random.Random(seed)
    ratios, diffs, dropped = [], [], 0
    for _ in range(reps):
        sum_a = sum_b = n = delta = 0.0
        for _i in range(k):
            a, b, size, d = items[_draw(rng, k)]
            sum_a += a
            sum_b += b
            n += size
            delta += d
        diffs.append(delta / n)
        if sum_a > 0:
            ratios.append(sum_b / sum_a)
        else:
            dropped += 1
    ratios.sort()
    diffs.sort()
    return {"n_clusters": k, "reps": reps, "dropped_reps": dropped,
            "ratio_lower_95": percentile(ratios, 0.05) if ratios else None,
            "ratio_upper_95": percentile(ratios, 0.95) if ratios else None,
            "difference_lower_95": percentile(diffs, 0.05), "difference_upper_95": percentile(diffs, 0.95)}


# ---- Fisher exact test and the interference selection-bias check ----

def fisher_exact_two_sided(x1: int, n1: int, x2: int, n2: int) -> float:
    """Two-sided Fisher exact p for the 2x2 table [[x1, n1 - x1], [x2, n2 - x2]] (x = flagged count, n = rows):
    the sum of the hypergeometric probabilities of every table with the same margins that is no more likely than
    the observed one (the definition R's fisher.test uses; here compared as exact integers, no tolerance)."""
    if not (0 <= x1 <= n1 and 0 <= x2 <= n2) or n1 + n2 == 0:
        raise ValueError("fisher_exact_two_sided: need 0 <= x <= n in both rows and some rows")
    flagged, total = x1 + x2, n1 + n2

    def weight(k: int) -> int:                      # numerator of P(first row has k flagged); denominator is shared
        return math.comb(flagged, k) * math.comb(total - flagged, n1 - k)

    observed = weight(x1)
    favourable = sum(w for k in range(max(0, n1 - (total - flagged)), min(n1, flagged) + 1)
                     if (w := weight(k)) <= observed)
    return favourable / math.comb(total, n1)


def interference_bias(flagged_a: int, rows_a: int, flagged_b: int, rows_b: int,
                      max_share_diff: float = 0.05, max_p: float = 0.10) -> dict | None:
    """Pre-registration 4.4 step 2: the check fails (-> Unknown) when the two arms' flagged-row shares differ by
    more than 0.05 in absolute value AND the two-sided Fisher exact p is below 0.10 (both at once)."""
    if rows_a <= 0 or rows_b <= 0:
        return None
    diff = abs(flagged_b / rows_b - flagged_a / rows_a)
    p = fisher_exact_two_sided(flagged_a, rows_a, flagged_b, rows_b)
    return {"a_flagged": flagged_a, "a_rows": rows_a, "a_share": flagged_a / rows_a,
            "b_flagged": flagged_b, "b_rows": rows_b, "b_share": flagged_b / rows_b,
            "abs_share_difference": diff, "fisher_p_two_sided": p,
            "rule": f"fails when |share difference| > {max_share_diff} and Fisher p < {max_p}",
            "fails": diff > max_share_diff and p < max_p}


# ---- one analysis, and the statistical part of the verdict ----

def analyze_pairs(pairs: list[Pair], reps: int = REPS, seed: int = SEED, cluster: bool = False,
                  with_cost: bool = True) -> dict:
    """Everything the gates read for one set of pairs: Tango bounds of the correctness difference, the total
    cost ratio with stratified-paired BCa bounds (+ percentile and delta-method for reference), and, with
    `cluster`, the cluster bootstrap. `with_cost=False` (some cost unknown) leaves the cost block None and the
    pairs' cost fields unused. A statistic that cannot be computed is None, never a guess."""
    n = len(pairs)
    b = sum(p.a_ok and not p.b_ok for p in pairs)
    c = sum(p.b_ok and not p.a_ok for p in pairs)
    out = {"n_pairs": n, "a_right": sum(p.a_ok for p in pairs), "b_right": sum(p.b_ok for p in pairs), "b": b, "c": c,
           "difference": (c - b) / n if n else None,
           "tango_lower_95": tango_lower(b, c, n), "tango_upper_95": tango_upper(b, c, n),
           "cost": {"total_a": sum(p.a_cost for p in pairs) if n else None,
                    "total_b": sum(p.b_cost for p in pairs) if n else None,
                    "total_ratio": ratio_of_sums(pairs), "bca": ratio_bca(pairs, reps, seed),
                    "delta_log": delta_log_ratio(pairs)} if with_cost else None}
    if cluster:
        out["cluster"] = cluster_bootstrap(pairs, reps, seed)
    return out


def analysis_gates(result: dict, kind: str = "bca", min_difference: float = -0.10, max_ratio: float = 1.1) -> dict:
    """Pass/Fail of the two gates on one analysis (None = Unknown: a needed number is missing).
    Correctness: lower bound > -0.10. Cost: upper bound <= 1.1. `kind` says which bounds decide: "bca" (analyses 1
    and 2: Tango lower bound and BCa upper bound, `result` from `analyze_pairs`) or "cluster" (analysis 3:
    cluster-bootstrap percentiles, `result` = {"cluster": cluster_bootstrap(...)})."""
    if kind == "cluster":
        cl = result["cluster"]
        corr_bound = cl["difference_lower_95"] if cl else None
        cost_bound = cl["ratio_upper_95"] if cl else None
    else:
        corr_bound = result["tango_lower_95"]
        bca = result["cost"]["bca"] if result["cost"] else None
        cost_bound = bca["bca_upper_95"] if bca else None
    gate = {"correctness_lower": corr_bound, "cost_upper": cost_bound,
            "correctness_pass": None if corr_bound is None else corr_bound > min_difference,
            "cost_pass": None if cost_bound is None else cost_bound <= max_ratio}
    flags = (gate["correctness_pass"], gate["cost_pass"])
    gate["pass"] = None if None in flags else all(flags)
    return gate


def pass_fail_unknown(gates: list[dict]) -> str:
    """Intersection of analyses: Pass only if every one passes; any missing number -> Unknown; else Fail."""
    flags = [g["pass"] for g in gates]
    if None in flags:
        return "Unknown"
    return "Pass" if all(flags) else "Fail"


def baseline_verdict(passes: dict, planned_pairs: int | None = None, unknown_cost_units: int = 0,
                     bias: dict | None = None, budget_stopped: bool = False) -> dict:
    """The statistical part of pre-registration 4.4 (the dry-run, version and stop checks are not visible to a
    script and stay with the lead).

    `passes` = {"primary": {"valid": r1, "all_rows": r2, "cluster": {"cluster": r3}}, "sensitivity": {...}}: r1, r2
    come from `analyze_pairs`, r3 from `cluster_bootstrap` (all on pairs of that pass).
    Order, as in the pre-registration:
    1. `budget_stopped` and total B > 1.1 x total A on the completed pairs: both BCa lower bounds (valid pairs,
       primary and sensitivity) > 1.1 -> Fail.
    2. Unknown if: `planned_pairs` is missing (the floors cannot be checked); sensitivity valid pairs < 90% of
       planned_pairs; primary valid pairs < 80%; more than 3 units with unknown cost; a stopped run
       (`budget_stopped`) that step 1 did not fail; the two passes disagree (one Pass, the other not); a missing
       number; the selection-bias check fails.
    3. Pass when everything passes (3 analyses x 2 passes). 4. Otherwise Fail."""
    primary_valid, sens_valid = passes["primary"]["valid"], passes["sensitivity"]["valid"]
    reasons = []
    if budget_stopped:
        # a slightly stricter premise than "B > 1.1 x A on the completed pairs": the ratio must exceed 1.1 in both passes
        costs = [r["cost"] or {} for r in (primary_valid, sens_valid)]
        lowers = [(c["bca"] or {}).get("bca_lower_95") if c.get("bca") else None for c in costs]
        over = all(c.get("total_ratio") is not None and c["total_ratio"] > 1.1 for c in costs)
        if over and all(x is not None and x > 1.1 for x in lowers):
            return {"verdict": "Fail", "step": 1, "reasons": ["budget stop and both cost lower bounds > 1.1"],
                    "cost_lower_bounds": lowers, "statistical_only": True}
        reasons.append("run stopped on budget and step 1 did not give Fail")
    if not planned_pairs:
        reasons.append("planned_pairs not given: the valid-pair floors (90% / 80% of n) were not checked")
    else:
        if sens_valid["n_pairs"] < 0.9 * planned_pairs:
            reasons.append(f"sensitivity valid pairs {sens_valid['n_pairs']} < 90% of {planned_pairs}")
        if primary_valid["n_pairs"] < 0.8 * planned_pairs:
            reasons.append(f"primary valid pairs {primary_valid['n_pairs']} < 80% of {planned_pairs}")
    if unknown_cost_units > 3:
        reasons.append(f"{unknown_cost_units} units with unknown cost (> 3)")
    verdicts = {}
    for name in ("primary", "sensitivity"):
        gates = {key: analysis_gates(result, "cluster" if key == "cluster" else "bca")
                 for key, result in passes[name].items()}
        verdicts[name] = {"gates": gates, "verdict": pass_fail_unknown(list(gates.values()))}
    if "Unknown" in (verdicts["primary"]["verdict"], verdicts["sensitivity"]["verdict"]):
        reasons.append("a needed number is missing in some analysis")
    elif (verdicts["primary"]["verdict"] == "Pass") != (verdicts["sensitivity"]["verdict"] == "Pass"):
        reasons.append("primary and sensitivity analyses disagree")
    if bias is None:
        reasons.append("selection-bias check not computable")
    elif bias["fails"]:
        reasons.append("interference selection-bias check fails")
    if reasons:
        verdict = "Unknown"
    else:
        verdict = "Pass" if verdicts["primary"]["verdict"] == "Pass" else "Fail"
    return {"verdict": verdict, "step": 2 if reasons else 3 if verdict == "Pass" else 4, "reasons": reasons,
            "primary": verdicts["primary"], "sensitivity": verdicts["sensitivity"], "statistical_only": True}
