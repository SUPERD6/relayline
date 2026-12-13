- One rule for "this attempt's cost is unknown": it used tokens (some usage number above 0) but has no price
  (`learn.used_tokens_unpriced`). `ccx way`'s `missing_cost_n` (a step's own attempts, and `cost_chain` from the run
  records or, when a record is gone, the ledger row), the queue's unknown-cost mark and the `--max-usd` receipt now
  agree. An attempt that never started or reported no usage (empty or all-zero `usage`) is no longer counted by
  `ccx way`, and a `usage` value that is text or NaN no longer counts in the queue. `missing_cost_n` is narrower: it
  was "attempts whose `ae_usd` is None", it is now "attempts that used tokens but have no price" (the field was added in
  #925 and is in no release yet; the name and where it appears are unchanged, and the terminal line follows it). A
  record whose `usage` is not an object no longer stops the queue's mark or the receipt count: an attempt with no price
  and such a `usage` counts as unknown (new `learn.cost_unknown`, which calls `used_tokens_unpriced` and leaves it as
  it was) (#1124).
