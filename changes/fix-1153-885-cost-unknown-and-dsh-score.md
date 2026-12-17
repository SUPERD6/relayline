- Cost unknown, where only a ledger row is at hand (#1153): a run's row with a price (`ae_usd` is the known part) now
  counts the attempts beside it that have none (`ae_unknown`, #1214), in `ccx way` (`cost_chain.missing_cost_n`) and in
  the queue's "some cost unknown" mark; when a run record can be read, the queue judges attempt by attempt like `ccx
  way` (a timeout before a quota stop was missed). `cost_chain.cost_from_rows_only` says how many runs `ccx way`
  counted from a row alone (absent when every record was read). The queue's `_cost` and `_cost_unknown` skip an
  attempt that is not an object instead of raising. Normal records, `ok`, `state` and exit codes are unchanged.
- `dsh` models find their rating (#885): the adapter says which agent name its models are rated under in the price
  table (`Adapter.rated_as`, "deepseek" for dsh; "" for every other agent), and `learn.substitute` (a model this
  account cannot use) and `learn.unrated_refusal` (the refusal for a model the table does not rate) look there when the
  agent has no rung of its own. The shipped table has one DeepSeek model, so no swap changes today; a model dsh cannot
  use and the table does not rate is now refused with the models ccx rates, as for the other agents, instead of
  silently. No auto pick changes (routing lists only the table's own rung agents), and a dsh run's outcome is still
  learned under its own `dsh:` key, not on the DeepSeek-through-Claude-Code rung.
