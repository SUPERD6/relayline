- Cost unknown, where only a ledger row is at hand (#1153): a run's row with a price (`ae_usd` is the known part) now
  counts the attempts beside it that have none (`ae_unknown`, #1214), in `ccx way` (`cost_chain.missing_cost_n`) and in
  the queue's "some cost unknown" mark. When a run record with readable attempts is there, the queue now judges attempt
  by attempt like `ccx way` instead of by the row (the row's `kind` is the run's last one): this can turn the mark on
  (a timeout before a quota stop) and off (a refused-on-the-spot attempt beside one that never started). `ccx way`'s
  `cost_chain.cost_from_rows_only` says how many runs it counted from a row alone (absent when every record was
  read). The queue's `_cost` and `_cost_unknown` skip an attempt that is not an object instead of raising. No
  command, option or config key; `ok`, `state` and exit codes are unchanged.
- `dsh` models find their rating for a model swap (#885): the adapter says which agent name its models are rated under
  in the price table (`Adapter.rated_as`, "deepseek" for dsh; "" for every other agent), and `learn.substitute` (a model
  this account cannot use) looks there when the agent has no rung of its own. The shipped table has one DeepSeek model,
  so no swap changes today. No auto pick changes (routing lists only the table's own rung agents), a dsh run's outcome
  is still learned under its own `dsh:` key, and `learn.unrated_refusal` is left as it was for dsh (it would add a
  sentence on dsh's default top tier, `deepseek-v4-pro`: waits for the maintainer's yes).
