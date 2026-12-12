- `ccx repair` leaves a run alone, and counts it in `skipped_runs`, when its `ts` or one of its attempts' `ae_usd` is
  `inf`, `-inf` or `NaN`. Before, a `NaN` `ts` made the sort by `ts` unreliable, so the runs around it could be
  counted in the wrong order and a run that needed re-counting was silently left as it was; a non-finite `ae_usd`
  came out as `Infinity` / `NaN` in `ae_before` / `ae_after` (not valid JSON). The other runs are fixed as if the
  run were not there; its `run.json` and ledger row are not touched. A missing or `None` `ts`, `ae_usd: None`
  (cost unknown) and finite numbers are read as before, and a wrong `[billing]` config still raises. No command,
  option or config key changed (#1145).
