- An interrupted run now closes once even if its current attempt lacks an agent or model. Recovery keeps the recorded
  vendor and any usage tied to that attempt. Missing identity leaves the price unknown. Quota calculations and
  missing ledger rows now group every recovered attempt with no identifiable agent under `unknown`. Receipts for
  recovered attempts no longer borrow an earlier attempt's agent, model or effort (#1482).
  A saved attempt inherits missing fields only from the matching slot, with no conflict in agent, model,
  effort, vendor or CLI. Missing durations, including new attempts recovered without a usable start time,
  are counted in `seconds_unknown` and excluded from the total. During historical repair, a readable session
  total still counts toward the next run even if the original row must stay unchanged. Both repair and
  resume distinguish a recorded session total from the interrupted attempt's own usage. Recovery uses the same
  checks for all counters, retaining measured requests without estimating usage from a stale total.
  Recovery uses dated readings in time order. Damaged history does not imply a fresh session.
  Earlier session readings establish the starting count, even if the launch record is incomplete.
  A consistent undated count can advance the resume baseline without replacing a dated measurement.
  An invalid starting count cannot charge an interrupted attempt for the whole session. A later invalid
  reading cannot erase a confirmed increase. A request alone does not establish session growth.
  Zero-only session readings leave interrupted usage and price unknown.
  Repair ignores missing durations in unrelated, unchanged rows.
