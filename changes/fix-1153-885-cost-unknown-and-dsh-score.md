- Cost unknown, where only a ledger row is at hand (#1153): a run's row with a price (`ae_usd` is the known part) now
  counts the attempts beside it that have none (`ae_unknown`, #1214), in `ccx way` (`cost_chain.missing_cost_n`) and in
  the queue's "some cost unknown" mark; when a run record can be read, the queue judges attempt by attempt like `ccx
  way` (a timeout before a quota stop was missed). `cost_chain.cost_from_rows_only` says how many runs `ccx way`
  counted from a row alone (absent when every record was read). The queue's `_cost` and `_cost_unknown` skip an
  attempt that is not an object instead of raising. Normal records, `ok`, `state` and exit codes are unchanged.
