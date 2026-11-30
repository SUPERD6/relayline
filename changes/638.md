- eval: new `scripts/eval/baseline_power.py` (standard library only), the formal power simulation of the baseline
  comparison pre-registration (sections 3.1, 3.2, 4; #634). Layered, repository-clustered, log-normal-cost data;
  the three analyses and both gates come from `baseline_stats.py` (#632), not a copy. Prints per-n cost-only and
  overall power (lower of the sigma values), the first n with power >= 0.80 (`> 240` if none) and the n the budget
  buys with its power; JSON with `--json`. `--sims`, `--resamples`, `--workers`: results are the same for any
  worker count. Nothing existing changed.
