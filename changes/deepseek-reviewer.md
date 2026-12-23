- Experimental: a provider in `[providers.*]` (DeepSeek, for one) can now review, not only be given work: write it in
  `[review] by` or `also` as `deepseek:deepseek-flash:high`, or name it for one run with `--reviewer`. It is asked only
  there; in `also` it comes after every subscription that can still review. One review may cost at most what is left of
  its `daily_usd` that day and of the run's `--max-usd`: it is stopped after the request that reaches that and not started
  with nothing left. Without its key, a `daily_usd`, a price for the model or budget left it is skipped, with the reason in
  `review.passed_over`. Its session is kept, so that its cost can be read while it works; `ccx archive` puts it away.
  `dsh` in `also` is asked the same way now (before, only in `by`) (#1791).
- A read-only run through a provider on Claude Code has no shell any more: such a run starts with `--bare`, which runs no
  hook, so the check of each command was off there. It gets a search of ccx's own that only reads (`ccx/readsearch.py`);
  before, it had neither Grep nor Glob.
- New setting `routing.auto_paid` (default `true`, as before): `false` keeps agents billed per token out of `--to auto`,
  so they work only when you name them or write them in `[review]`.
