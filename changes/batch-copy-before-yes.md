- A one-time yes (`ccx run --grant ID`, `ccx resume --grant ID`) is no longer used up when the run does not start because the
  folder could not be copied first (`snapshots.no_git`): the copy is made before the yes is spent (#1971).
- With `snapshots.end`, a run whose ccx died gets its second snapshot also when the look at today's money is what closes it
  (`run.paid_daily_usd`, an agent's `daily_usd`) (#1971).
