- Fix: `ccx quota --probe` / `--refresh` / `--backfill` no longer crash when a Claude window's `utilization` is text,
  a list, an object, a boolean, `inf` or `NaN`: that window counts as "no reading" and the others are still kept; one
  invalid JSON line in a run's output no longer drops the quota readings of the other lines (#1115).
