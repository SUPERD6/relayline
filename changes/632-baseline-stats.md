- `scripts/eval/unified_summary.py p4 --paired --baseline` (opt-in, #632): baseline-comparison statistics for the
  pre-registration (2026-11-28, section 4): stratified paired BCa one-sided 95% bounds (jackknife acceleration) of the
  total cost ratio, cluster bootstrap by repository (newly written tasks form one cluster), Tango lower and upper
  bounds, primary (no interference mark on either row of a pair) and sensitivity (all pairs) analyses with three
  analyses each, per-layer and w_s-weighted secondary results, the interference selection-bias check (Fisher exact),
  and the statistical part of the verdict. Seed 20261128, 10 000 resamples. Without `--baseline` the output is
  unchanged (pinned by a hash test). The pure functions live in `scripts/eval/baseline_stats.py` for reuse by the
  power simulation (#634); the Tango functions moved there and are re-exported from `unified_summary`.
