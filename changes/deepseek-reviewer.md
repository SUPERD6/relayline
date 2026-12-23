- A provider in `[providers.*]` (DeepSeek, for one) can now review, not only be given work: write it in `[review] by` or
  `also` as `deepseek:deepseek-flash:high`, or name it for one run with `--reviewer`. It is asked only there, in `also`
  when those before it cannot review; each review may cost at most what is left of its `daily_usd` that day (and of the
  run's `--max-usd`) and is stopped while it works after the request that reaches it; without its key, a price for the
  model or budget left it is skipped, with the reason in `review.passed_over`. `dsh` in `also`
  is asked the same way now (before, only in `by`) (#1791). Tested with fake CLIs only.
- A read-only run or review through a provider on Claude Code has no shell any more: such a run starts with `--bare`,
  which runs no hook, so the check of each command was off there. It reads with Read, Grep and Glob.
- New setting `routing.auto_paid` (default `true`, as before): `false` keeps agents billed per token out of `--to auto`,
  so they work only when you name them or write them in `[review]`.
