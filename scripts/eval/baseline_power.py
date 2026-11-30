#!/usr/bin/env python3
"""Power simulation for the baseline comparison (pre-registration 2026-11-28, sections 3.1, 3.2 and 4; issue #634).

Standard library only, no model calls, no I/O besides the optional JSON file. It decides `n_power` (the first n
whose overall power is >= 0.80) and reports what the budget buys (`n_budget` and its power). The statistics are the
ones `unified_summary.py` prints: Tango, stratified paired BCa and the cluster bootstrap come from
`baseline_stats.py` (issue #632); nothing is reimplemented here.

Data-generating model (pre-registration 3.1, defaults in brackets; every number is a command-line option)
- Layers S1/S2/S3 with weights [1/3 each: the section 2.1 fallback]; n tasks are split by the largest remainder
  method (ties in S1, S2, S3 order), at least 4 per layer, the shortfall taken from the largest layer (2.2).
- Clusters (3): S1 and S2 tasks come from upstream repositories, taken in one fixed order, at most
  min(4, max(1, floor(n_s / 5))) tasks per repository per layer. Both layers walk the same repository list from
  the top, so a repository can appear in both layers and is ONE cluster across layers (`--cluster-sharing cross`).
  `per-layer` makes S1 and S2 repositories distinct clusters (what the numpy rough calculation in 3.4 did). All S3
  tasks are newly written by one session and form the single cluster "authored".
- Self cost: log-normal, log-cost = mu_layer + repository effect + noise, total sd [0.626], intra-cluster
  correlation [0.2] (variance share of the cluster effect), mu [-2.358] for every layer (S2 measured; S1/S3
  pending the smoke run, so overridable with `--mu S1 S2 S3`).
- ccxroute cost = self cost x (1 + e) x exp(N(0, sigma^2) - sigma^2 / 2) [e = 0.061]: the mean ratio is 1 + e for
  any sigma. The default runs sigma = 0.30 and 0.8; the reported power is the LOWER of the two (3.1/3.3).
- Correctness: a share d [0.10] of the tasks is discordant (one arm right, one wrong); the true difference
  p(ccxroute right) - p(self right) is `--true-diff` [0], so P(only self right) = (d - diff) / 2 and
  P(only ccxroute right) = (d + diff) / 2; all other tasks are right in both. Correctness and cost are independent.
- Per simulation: the three analyses of section 4.1 and both gates of 4.2 (correctness lower bound > -0.10, cost
  ratio upper bound <= 1.1). With no invalid rows and no interference in the simulated data, analyses (1) valid
  pairs and (2) all rows are the same computation (Tango lower bound + BCa upper bound), and the primary and
  sensitivity passes are identical, so a simulation passes overall when that analysis passes both gates AND the
  cluster bootstrap (analysis 3: 5% percentile of the difference > -0.10, 95% percentile of the ratio <= 1.1)
  passes both gates. The cost-only power counts a simulation when both cost gates pass (in both analyses), the
  correctness-only power likewise for both correctness gates.

Reproducibility: the random stream of simulation i at sample size n is `random.Random("{seed}|{n}|{i}")`
(string seeding is stable across Python versions); the bootstrap seeds are drawn from the same stream. A job
(sigma, n) therefore does not depend on which process or in which order it runs: `--workers` changes the time,
never the numbers. The simulated data do not depend on sigma except through its scale (common random numbers).

Formal-scale cost (2000 simulations x 1000 resamples, 37 sample sizes, 2 sigma values) is hours in pure Python;
use `--workers`, or `--sims` / `--resamples` for a coarser run. Do not run it on a machine that is running a paid
evaluation.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline_stats as B  # noqa: E402

LAYERS = ("S1", "S2", "S3")
_INV = statistics.NormalDist().inv_cdf
GATE_BOUND = 0.80


def _normal(rng: random.Random) -> float:
    return _INV(rng.random() or 2.0 ** -54)          # inverse CDF of a uniform: no use of rng.gauss's cached state


def allocate(n: int, weights: tuple[float, ...] = (1 / 3, 1 / 3, 1 / 3), floor: int = 4) -> list[int]:
    """Pre-registration 2.2: largest remainder method (ties in layer order), then at least `floor` per layer, the
    shortfall taken one by one from the currently largest layer (first on ties). The total stays n."""
    if n < floor * len(weights):
        raise ValueError(f"n = {n} cannot give {floor} tasks to each of {len(weights)} layers")
    total_w = sum(weights)
    exact = [n * w / total_w for w in weights]
    counts = [int(math.floor(x + 1e-12)) for x in exact]
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - counts[i]), i))
    for i in order[:n - sum(counts)]:
        counts[i] += 1
    for i in range(len(counts)):
        while counts[i] < floor:
            donor = max(range(len(counts)), key=lambda j: (counts[j], -j))
            counts[donor] -= 1
            counts[i] += 1
    return counts


def build_layout(n: int, weights: tuple[float, ...], sharing: str = "cross") -> list[tuple[str, str]]:
    """(stratum, cluster id) for each of the n tasks. S1/S2: repository index = position // per-repo cap, the same
    ranked repository list for both layers (`cross`) or separate lists (`per-layer`); S3: one cluster."""
    counts = allocate(n, weights)
    layout: list[tuple[str, str]] = []
    for layer, count in zip(LAYERS, counts):
        if layer == "S3":
            layout += [(layer, "authored")] * count
            continue
        cap = min(4, max(1, count // 5))
        for j in range(count):
            repo = f"repo{j // cap}" if sharing == "cross" else f"{layer}-repo{j // cap}"
            layout.append((layer, repo))
    return layout


def simulate_pairs(rng: random.Random, layout: list[tuple[str, str]], p: dict, sigma: float) -> list[B.Pair]:
    """One simulated study: len(layout) pairs. Draw order is fixed (cluster effects in sorted order, then tasks in
    layout order, per task: cluster-free noise, ccx noise, correctness) so a seed gives the same data."""
    rho, sd = p["icc"], p["log_sd"]
    mu = dict(zip(LAYERS, p["mu"]))
    effect = {c: _normal(rng) * math.sqrt(rho) * sd for c in sorted({c for _, c in layout})}
    p_self_only = (p["d"] - p["true_diff"]) / 2
    p_ccx_only = (p["d"] + p["true_diff"]) / 2
    out: list[B.Pair] = []
    for layer, cluster in layout:
        a = math.exp(mu[layer] + effect[cluster] + _normal(rng) * math.sqrt(1 - rho) * sd)
        b = a * (1 + p["e"]) * math.exp(sigma * _normal(rng) - sigma * sigma / 2)
        u = rng.random()
        if u < p_self_only:
            a_ok, b_ok = True, False
        elif u < p_self_only + p_ccx_only:
            a_ok, b_ok = False, True
        else:
            a_ok = b_ok = True
        out.append(B.Pair(a, b, a_ok, b_ok, layer, cluster))
    return out


def judge(pairs: list[B.Pair], reps: int, seed: int) -> dict:
    """Both gates on analysis (1)=(2) (Tango + stratified paired BCa) and on analysis (3) (cluster bootstrap)."""
    g12 = B.analysis_gates(B.analyze_pairs(pairs, reps, seed), "bca")
    g3 = B.analysis_gates({"cluster": B.cluster_bootstrap(pairs, reps, seed)}, "cluster")
    return {"overall": g12["pass"] is True and g3["pass"] is True,
            "cost": g12["cost_pass"] is True and g3["cost_pass"] is True,
            "correctness": g12["correctness_pass"] is True and g3["correctness_pass"] is True,
            "missing": None in (g12["pass"], g3["pass"])}


def run_job(job: dict) -> dict:
    """All simulations for one (sigma, n). Picklable in, picklable out (runs in worker processes)."""
    p, n, sigma = job["params"], job["n"], job["sigma"]
    layout = build_layout(n, tuple(p["weights"]), p["cluster_sharing"])
    counts = {"overall": 0, "cost": 0, "correctness": 0, "missing": 0}
    for i in range(p["sims"]):
        rng = random.Random(f"{p['seed']}|{n}|{i}")
        pairs = simulate_pairs(rng, layout, p, sigma)
        verdict = judge(pairs, p["resamples"], rng.getrandbits(32))
        for key in counts:
            counts[key] += verdict[key]
    sims = p["sims"]
    return {"sigma": sigma, "n": n, "sims": sims, "strata": allocate(n, tuple(p["weights"])),
            "clusters": len({c for _, c in layout}),
            **{f"{k}_power": counts[k] / sims for k in ("overall", "cost", "correctness")},
            "overall_se": math.sqrt(counts["overall"] / sims * (1 - counts["overall"] / sims) / sims),
            "missing_sims": counts["missing"]}


def budget_n(p: dict) -> int:
    """Section 3.2: floor(budget / (sum_s w_s (c_self_s + c_ccx_s) x margin)), c_ccx = c_self (1 + e)."""
    total_w = sum(p["weights"])
    ccx = p.get("ccx_prices") or [c * (1 + p["e"]) for c in p["prices"]]      # measured c_ccx if given (3.2)
    per_task = sum(w / total_w * (c + x) for w, c, x in zip(p["weights"], p["prices"], ccx)) * p["margin"]
    return int(math.floor(p["budget_usd"] / per_task + 1e-9))


def grid(p: dict) -> list[int]:
    return list(range(p["n_start"], p["n_stop"] + 1, p["n_step"]))


def run(p: dict, workers: int = 1, progress=None) -> dict:
    nb = budget_n(p)
    ns = sorted(set(grid(p)) | ({nb} if nb >= 12 else set()) | set(p["n_extra"]))
    jobs = [{"params": p, "n": n, "sigma": s} for s in p["sigma"] for n in ns]
    started = time.time()
    done: list[dict] = []
    if workers > 1:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(run_job, jobs):
                done.append(result)
                if progress:
                    progress(result, len(done), len(jobs), time.time() - started)
    else:
        for job in jobs:
            done.append(run_job(job))
            if progress:
                progress(done[-1], len(done), len(jobs), time.time() - started)
    by = {(r["sigma"], r["n"]): r for r in done}
    rows = []
    for n in ns:
        series = [by[(s, n)] for s in p["sigma"]]
        low = min(series, key=lambda r: (r["overall_power"], -r["sigma"]))
        rows.append({"n": n, "strata": series[0]["strata"], "clusters": series[0]["clusters"],
                     "per_sigma": {str(r["sigma"]): {k: r[k] for k in ("overall_power", "cost_power", "correctness_power",
                                                                       "overall_se", "missing_sims")} for r in series},
                     "overall_power": low["overall_power"], "overall_power_sigma": low["sigma"],
                     "cost_power": min(r["cost_power"] for r in series)})
    on_grid = set(grid(p))
    first = next((r["n"] for r in rows if r["n"] in on_grid and r["overall_power"] >= GATE_BOUND), None)
    at_budget = next((r for r in rows if r["n"] == nb), None)
    return {"params": p, "elapsed_seconds": round(time.time() - started, 1), "workers": workers, "rows": rows,
            "n_power": first if first is not None else f"> {grid(p)[-1]}",
            "n_power_found": first is not None,
            "n_budget": nb, "power_at_budget": at_budget["overall_power"] if at_budget else None,
            "cost_power_at_budget": at_budget["cost_power"] if at_budget else None,
            "note": "overall/cost power are each the lower of the sigma values (they may come from different sigma); correctness is simulated independent of clusters and without invalid rows or interference, so these are powers for complete data;  analyses (1) and (2) coincide in the "
                    "simulated data (no invalid rows, no interference), as do the primary and sensitivity passes"}


def render_table(result: dict) -> str:
    p = result["params"]
    sigmas = [str(s) for s in p["sigma"]]
    head = ["n", "S1/S2/S3", "clusters"] + [f"sigma={s} overall (cost)" for s in sigmas] + ["overall(min)", "cost(min)"]
    lines = [head]
    for r in result["rows"]:
        lines.append([str(r["n"]), "/".join(map(str, r["strata"])), str(r["clusters"])]
                     + [f"{r['per_sigma'][s]['overall_power']:.3f} ({r['per_sigma'][s]['cost_power']:.3f})" for s in sigmas]
                     + [f"{r['overall_power']:.3f}", f"{r['cost_power']:.3f}"])
    widths = [max(len(row[i]) for row in lines) for i in range(len(head))]
    out = ["  ".join(cell.rjust(w) for cell, w in zip(row, widths)) for row in lines]
    out.append("")
    out.append(f"n_power (first grid n with overall power >= {GATE_BOUND:.2f}, lower of the sigma values): {result['n_power']}")
    bp = result["power_at_budget"]
    out.append(f"n_budget = {result['n_budget']} (budget ${p['budget_usd']}); overall power there: "
               + ("n/a" if bp is None else f"{bp:.3f}, cost-only {result['cost_power_at_budget']:.3f}"))
    out.append(f"sims={p['sims']} resamples={p['resamples']} seed={p['seed']} workers={result['workers']} "
               f"elapsed={result['elapsed_seconds']}s")
    return "\n".join(out)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--d", type=float, default=0.10, help="share of discordant tasks")
    ap.add_argument("--true-diff", type=float, default=0.0, help="true p(ccxroute right) - p(self right)")
    ap.add_argument("--e", type=float, default=0.061, help="overhead cost share of the ccxroute arm")
    ap.add_argument("--sigma", type=float, nargs="+", default=[0.30, 0.8],
                    help="sd of the log cost difference of one task run twice; power is the lowest over these")
    ap.add_argument("--icc", type=float, default=0.2, help="intra-repository correlation of the log cost")
    ap.add_argument("--log-sd", type=float, default=0.626, help="total sd of the log self cost")
    ap.add_argument("--mu", type=float, nargs=3, default=[-2.358] * 3, metavar=("S1", "S2", "S3"),
                    help="mean log self cost per layer")
    ap.add_argument("--weights", type=float, nargs=3, default=[1 / 3] * 3, metavar=("S1", "S2", "S3"),
                    help="layer shares of the tasks")
    ap.add_argument("--prices", type=float, nargs=3, default=[0.1204] * 3, metavar=("S1", "S2", "S3"),
                    help="mean self cost per task and layer in USD, for n_budget")
    ap.add_argument("--ccx-prices", type=float, nargs=3, default=None, metavar=("S1", "S2", "S3"),
                    help="measured ccxroute cost per task and layer, for n_budget only (default: prices x (1 + e)); "
                         "never changes the simulation")
    ap.add_argument("--budget-usd", type=float, default=20.0, help="money for the formal run (3.2: $22.5 minus reserve)")
    ap.add_argument("--margin", type=float, default=1.2, help="safety factor of n_budget")
    ap.add_argument("--n-start", type=int, default=24)
    ap.add_argument("--n-stop", type=int, default=240)
    ap.add_argument("--n-step", type=int, default=6)
    ap.add_argument("--n-extra", type=int, nargs="*", default=[], help="more sample sizes to simulate (off the grid)")
    ap.add_argument("--cluster-sharing", choices=("cross", "per-layer"), default="cross")
    ap.add_argument("--sims", type=int, default=2000, help="simulations per (sigma, n)")
    ap.add_argument("--resamples", type=int, default=1000, help="bootstrap resamples per analysis")
    ap.add_argument("--seed", type=int, default=B.SEED)
    ap.add_argument("--workers", type=int, default=1, help="processes over (sigma, n) jobs; never changes the numbers")
    ap.add_argument("--json", metavar="FILE", help="also write the full result as JSON ('-' = stdout instead of the table)")
    return ap


def params_from(args: argparse.Namespace) -> dict:
    return {"d": args.d, "true_diff": args.true_diff, "e": args.e, "sigma": list(args.sigma), "icc": args.icc,
            "log_sd": args.log_sd, "mu": list(args.mu), "weights": list(args.weights), "prices": list(args.prices),
            "ccx_prices": list(args.ccx_prices) if args.ccx_prices else None,
            "budget_usd": args.budget_usd, "margin": args.margin, "n_start": args.n_start, "n_stop": args.n_stop,
            "n_step": args.n_step, "n_extra": list(args.n_extra), "cluster_sharing": args.cluster_sharing,
            "sims": args.sims, "resamples": args.resamples, "seed": args.seed}


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    p = params_from(args)
    if abs(p["true_diff"]) > p["d"]:
        print("--true-diff must not exceed --d in absolute value", file=sys.stderr)
        return 2
    if min(p["sims"], p["resamples"], args.workers) < 1:
        print("--sims, --resamples and --workers must be >= 1", file=sys.stderr)
        return 2
    if not 0 <= p["icc"] <= 1 or not 0 <= p["d"] <= 1 or p["log_sd"] < 0 or min(p["sigma"]) < 0:
        print("--icc and --d must be in [0, 1]; --log-sd and --sigma >= 0", file=sys.stderr)
        return 2
    if min(grid(p) + p["n_extra"], default=12) < 12 or p["n_step"] < 1 or min(p["weights"]) < 0:
        print("every n must be >= 12 (4 tasks per layer), --n-step >= 1, weights >= 0", file=sys.stderr)
        return 2

    def progress(result: dict, done: int, total: int, elapsed: float) -> None:
        print(f"[{done}/{total}] sigma={result['sigma']} n={result['n']} overall={result['overall_power']:.3f} "
              f"({elapsed:.0f}s)", file=sys.stderr, flush=True)

    result = run(p, args.workers, progress)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json == "-":
        sys.stdout.write(text)
        return 0
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    print(render_table(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
