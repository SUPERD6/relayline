- A one-time yes (`ccx run --grant ID`, `ccx resume --grant ID`) is no longer used up when the run does not start because the
  folder cannot be copied first (`snapshots.no_git`: too large, no space, no git): ccx looks before the yes is spent (#1971).
- With `snapshots.end`, a run whose ccx died gets its second snapshot also when the look at today's money
  (`run.paid_daily_usd`, an agent's `daily_usd`) or `ccx run --after` is what closes it (#1971).
