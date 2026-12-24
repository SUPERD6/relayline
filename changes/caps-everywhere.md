- **Changed:** `[run] max_usd` holds every job, whichever command or connection starts it: `batch`, `q run`, `way` without
  `--preset`, `task resume` and `discuss` did not read it (shipped value still 0 = no limit, so nothing changes until it is set). It is
  what a job's tokens would cost at API prices; a subscription is not charged for them. `--max-usd` for a job still wins.
- **Added:** `[run] paid_daily_usd` (0 = none): real money, one amount a day for all agents billed per token together, beside each
  account's `daily_usd`. A run at work is stopped when it is used up, its changes kept. `ccx agents` shows it.
- **Added:** `ccx q run --max-usd USD`, the cap of each piece it starts.
- **Changed:** a queue piece that has used up its cap is `blocked` and waits for a person instead of being tried again with the full
  amount; all its runs count. `ccx q run --retry ID --max-usd N` goes on with it. The parts of a split piece share what is left of a
  cap named for it.
- **Changed:** a queue piece that cannot start because today's money is used up stays as it was and is tried by a later `ccx q run`;
  that no longer counts as a failure of the piece. In a batch, a merged batch and the fix of a planned way the same (or a full disk)
  keeps the receipts of what is done.
- **Changed:** what is waiting for the person (page and `ccx q`) says how much a job at its cap has used and which amount goes on.
- **Changed:** an MCP entry without `--max-usd` uses `[run] max_usd`, or $2 while that is 0; `config` no longer writes the 2 into the
  entry. Entries that have a number keep it.
- **Changed:** a cap typed for a queue's pieces (`ccx q run --max-usd`) counts among the things only you decide: a sub-agent's waits
  for you. When the AI you lead with raises the cap of a piece or of a job that goes on, the next session's start says so.
- **When you upgrade with `[run] max_usd` set:** jobs from `batch`, `q run`, `task resume`, `way` and `discuss` start to stop at it, too;
  a queue piece at its cap waits for you; and an MCP entry that has `--max-usd 2.0` written in it keeps 2 until you remove that part or
  print the entry again.
